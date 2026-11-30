from __future__ import annotations

import asyncio
import unittest

import httpx
from fastapi import FastAPI

from backend.api.app import create_app


class StubSimulationService:
    def __init__(self) -> None:
        self.started: dict[str, object] | None = None

    def open(self) -> None:
        pass

    def shutdown(self) -> None:
        pass

    def status(self) -> dict[str, object]:
        return {
            "state": "idle",
            "simulation_speed": 4.0,
            "control_mode": "fixed",
            "scenario_id": "single_intersection",
            "simulation_time_s": None,
            "has_snapshot": False,
            "error": None,
        }

    def start(self, speed: float, network: str, profile: str, controller: str, emergency: bool) -> dict[str, object]:
        self.started = {
            "speed": speed,
            "network": network,
            "profile": profile,
            "controller": controller,
            "emergency": emergency,
        }
        return {"state": "running", **self.started}


def make_app() -> FastAPI:
    return create_app(service=StubSimulationService())


def request(app: FastAPI, method: str, path: str, **kwargs: object) -> httpx.Response:
    async def send() -> httpx.Response:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as api:
            return await api.request(method, path, **kwargs)

    return asyncio.run(send())


class SimulationControlApiTests(unittest.TestCase):
    def test_control_endpoints_need_no_credentials(self) -> None:
        api = make_app()
        self.assertEqual(request(api, "POST", "/api/simulation/start").status_code, 200)
        # Validation, not authorization, rejects an empty speed command.
        self.assertEqual(request(api, "POST", "/api/simulation/speed").status_code, 422)

    def test_api_declares_no_security_schemes(self) -> None:
        schema = make_app().openapi()
        self.assertNotIn("securitySchemes", schema.get("components", {}))

    def test_can_start_full_validated_configuration(self) -> None:
        service = StubSimulationService()
        response = request(
            create_app(service=service),
            "POST",
            "/api/simulation/start",
            json={
                "network": "london",
                "traffic_profile": "unbalanced",
                "controller_mode": "adaptive_emergency_priority",
                "emergency_vehicles_enabled": True,
                "simulation_speed": 8,
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(service.started["network"], "london")
        self.assertTrue(service.started["emergency"])

    def test_invalid_configuration_is_rejected_before_control(self) -> None:
        response = request(
            make_app(),
            "POST",
            "/api/simulation/start",
            json={"network": "unknown", "emergency_vehicles_enabled": 1},
        )
        self.assertEqual(response.status_code, 422)

    def test_public_status_remains_available(self) -> None:
        response = request(make_app(), "GET", "/api/simulation/status")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["state"], "idle")


if __name__ == "__main__":
    unittest.main()
