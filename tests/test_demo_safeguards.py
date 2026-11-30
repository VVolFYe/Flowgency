"""Idle auto-restart and control rate limiting (backend/api/demo_safeguards.py)."""

from __future__ import annotations

import asyncio
import unittest
from unittest import mock

import httpx

from backend.api import demo_safeguards
from backend.api.app import create_app
from backend.api.demo_safeguards import (
    IDLE_RESTART_ENV,
    RATE_LIMIT_ENV,
    ControlRateLimiter,
    IdleRestarter,
    idle_restarter_from_env,
    rate_limiter_from_env,
)
from backend.simulation.service import InvalidTransition
from tests.test_api_control import StubSimulationService, request
from tests.test_simulation_service import ServiceFixture


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class FakeSimulation:
    def __init__(self, state: str = "idle") -> None:
        self.state = state
        self.calls: list[str] = []
        self.error: Exception | None = None

    def status(self) -> dict[str, object]:
        return {"state": self.state}

    def start(self) -> None:
        self.calls.append("start")
        if self.error is not None:
            raise self.error
        self.state = "running"

    def stop(self) -> None:
        self.calls.append("stop")
        self.state = "idle"


class IdleRestarterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.simulation = FakeSimulation()
        self.restarter = IdleRestarter(self.simulation, 60, self.clock)  # type: ignore[arg-type]

    def check_at(self, offset: float) -> bool:
        self.clock.now = 1000.0 + offset
        return self.restarter.check()

    def test_starts_only_after_the_full_idle_period(self) -> None:
        self.assertFalse(self.check_at(0))
        self.assertFalse(self.check_at(59.9))
        self.assertTrue(self.check_at(60))
        self.assertEqual(self.simulation.calls, ["start"])
        self.assertFalse(self.check_at(500))  # running now

    def test_finished_run_is_stopped_first(self) -> None:
        self.simulation.state = "finished"
        self.check_at(0)
        self.assertTrue(self.check_at(60))
        self.assertEqual(self.simulation.calls, ["stop", "start"])

    def test_activity_resets_the_timer(self) -> None:
        self.check_at(0)
        self.simulation.state = "running"
        self.check_at(30)
        self.simulation.state = "idle"
        self.check_at(40)
        self.assertFalse(self.check_at(99))
        self.assertTrue(self.check_at(100))

    def test_running_paused_and_error_are_left_alone(self) -> None:
        for state in ("running", "paused", "error"):
            with self.subTest(state):
                self.simulation.state = state
                self.check_at(0)
                self.assertFalse(self.check_at(10_000))
        self.assertEqual(self.simulation.calls, [])

    def test_failed_start_waits_another_period(self) -> None:
        self.simulation.error = RuntimeError("SUMO is missing")
        self.check_at(0)
        with self.assertRaises(RuntimeError):
            self.check_at(60)
        self.assertFalse(self.check_at(61))
        self.assertFalse(self.check_at(120))
        self.assertEqual(self.simulation.calls, ["start"])

    def test_losing_the_race_to_a_visitor_is_not_an_error(self) -> None:
        self.simulation.error = InvalidTransition("cannot start simulation while running")
        self.check_at(0)
        self.assertFalse(self.check_at(60))

    def test_zero_disables_it(self) -> None:
        restarter = IdleRestarter(self.simulation, 0, self.clock)  # type: ignore[arg-type]
        self.assertFalse(restarter.enabled)
        restarter.check()
        self.clock.now += 10_000
        self.assertFalse(restarter.check())
        self.assertEqual(self.simulation.calls, [])

    def test_environment(self) -> None:
        for raw, enabled in ((None, False), ("", False), ("0", False), ("60", True)):
            with self.subTest(raw), mock.patch.dict("os.environ", {} if raw is None else {IDLE_RESTART_ENV: raw}, clear=True):
                self.assertIs(idle_restarter_from_env(self.simulation).enabled, enabled)
        for raw in ("-1", "soon", "nan", "inf"):
            with self.subTest(raw), mock.patch.dict("os.environ", {IDLE_RESTART_ENV: raw}):
                with self.assertRaisesRegex(ValueError, IDLE_RESTART_ENV):
                    idle_restarter_from_env(self.simulation)

    def test_real_service_starts_the_default_scenario_and_speed(self) -> None:
        fixture = ServiceFixture()
        service = fixture.service()
        service.open()
        self.addCleanup(service.shutdown)
        restarter = IdleRestarter(service, 60, self.clock)
        restarter.check()
        self.clock.now += 60
        self.assertTrue(restarter.check())
        status = service.status()
        self.assertEqual(status["state"], "running")
        self.assertEqual(status["simulation_speed"], 0.1)  # the fixture's default speed
        self.assertEqual(fixture.created_scenarios, ["single_intersection_normal"])

    def test_app_lifespan_runs_the_restarter_only_when_enabled(self) -> None:
        async def lifespan(service: StubSimulationService) -> None:
            app = create_app(service=service)  # type: ignore[arg-type]
            async with app.router.lifespan_context(app):
                await asyncio.sleep(0.2)

        class Service(StubSimulationService):
            def start(self, *args: object) -> dict[str, object]:  # type: ignore[override]
                self.started = {"args": args}
                return {}

        for value, started in (("0", False), ("0.01", True)):
            service = Service()
            with (
                self.subTest(value),
                mock.patch.dict("os.environ", {IDLE_RESTART_ENV: value}),
                mock.patch.object(demo_safeguards, "POLL_INTERVAL_S", 0.02),
            ):
                asyncio.run(lifespan(service))
                self.assertIs(service.started is not None, started)


class ControlRateLimiterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = Clock()
        self.limiter = ControlRateLimiter(3, clock=self.clock)

    def test_limit_window_and_separate_clients(self) -> None:
        for _ in range(3):
            self.assertIsNone(self.limiter.retry_after("203.0.113.1"))
        self.clock.now += 10
        self.assertEqual(self.limiter.retry_after("203.0.113.1"), 50)
        self.assertIsNone(self.limiter.retry_after("203.0.113.2"))
        self.clock.now += 50  # rejected requests do not extend the wait
        self.assertIsNone(self.limiter.retry_after("203.0.113.1"))

    def test_expired_clients_are_forgotten(self) -> None:
        self.limiter.retry_after("203.0.113.1")
        self.clock.now += 61
        self.limiter.retry_after("203.0.113.2")
        self.assertEqual(list(self.limiter._requests), ["203.0.113.2"])

    def test_client_keys(self) -> None:
        key = ControlRateLimiter.client_key
        self.assertEqual(key("2001:db8::1"), key("2001:db8::ffff"))
        self.assertNotEqual(key("2001:db8::1"), key("2001:db8:0:1::1"))
        self.assertEqual(key("::ffff:203.0.113.1"), "203.0.113.1")
        self.assertEqual(key("testclient"), "testclient")

    def test_zero_disables_it(self) -> None:
        limiter = ControlRateLimiter(0)
        self.assertTrue(all(limiter.retry_after("203.0.113.1") is None for _ in range(100)))

    def test_environment(self) -> None:
        with mock.patch.dict("os.environ", {}, clear=True):
            self.assertEqual(rate_limiter_from_env()._limit, 10)
        with mock.patch.dict("os.environ", {RATE_LIMIT_ENV: "2.5"}), self.assertRaisesRegex(ValueError, RATE_LIMIT_ENV):
            rate_limiter_from_env()

    def test_every_control_endpoint_shares_the_limit_and_reads_do_not(self) -> None:
        for command in ("start", "pause", "resume", "reset", "stop", "speed"):
            with self.subTest(command):
                limiter = ControlRateLimiter(1, clock=self.clock)
                app = create_app(service=StubSimulationService(), control_limiter=limiter)  # type: ignore[arg-type]
                self.assertEqual(request(app, "POST", "/api/simulation/start").status_code, 200)
                response = request(app, "POST", f"/api/simulation/{command}")
                self.assertEqual(response.status_code, 429)
                self.assertEqual(response.headers["retry-after"], "60")
                self.assertEqual(
                    response.json()["detail"],
                    "Too many simulation commands (limit 1 per 60 s). Try again in 60 s.",
                )
                self.assertEqual(request(app, "GET", "/api/simulation/status").status_code, 200)

    def test_forwarded_address_is_used_only_behind_a_trusted_proxy(self) -> None:
        from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

        async def post(peer: str, forwarded: str) -> int:
            transport = httpx.ASGITransport(app=self.proxied, client=(peer, 1234))
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
                return (await api.post("/api/simulation/start", headers={"X-Forwarded-For": forwarded})).status_code

        app = create_app(service=StubSimulationService(), control_limiter=ControlRateLimiter(1))  # type: ignore[arg-type]
        self.proxied = ProxyHeadersMiddleware(app, trusted_hosts="127.0.0.1")  # Uvicorn's default
        self.assertEqual(asyncio.run(post("127.0.0.1", "203.0.113.1")), 200)
        self.assertEqual(asyncio.run(post("127.0.0.1", "203.0.113.2")), 200)
        self.assertEqual(asyncio.run(post("127.0.0.1", "203.0.113.1")), 429)
        # An untrusted peer cannot pick its own address.
        self.assertEqual(asyncio.run(post("198.51.100.9", "203.0.113.50")), 200)
        self.assertEqual(asyncio.run(post("198.51.100.9", "203.0.113.51")), 429)


if __name__ == "__main__":
    unittest.main()
