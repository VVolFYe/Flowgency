"""Safeguards for the public demo: idle auto-restart and control rate limiting.

Both are configured through environment variables (see ``backend/.env.example``).
Standard library only; one process owns the simulation, so in-memory state is enough.
"""

from __future__ import annotations

import asyncio
import ipaddress
import logging
import math
import os
import time
from collections import deque
from collections.abc import Callable
from typing import Any

from fastapi import HTTPException, Request, status

from backend.simulation.service import InvalidTransition, SimulationService

LOGGER = logging.getLogger(__name__)

IDLE_RESTART_ENV = "FLOWGENCY_IDLE_RESTART_S"
RATE_LIMIT_ENV = "FLOWGENCY_CONTROL_RATE_LIMIT"
DEFAULT_RATE_LIMIT = 10  # control requests per client IP per window; 0 disables
RATE_WINDOW_S = 60.0
POLL_INTERVAL_S = 1.0
# Nothing is running and no visitor is holding the run. Paused and error are left alone.
RESTARTABLE_STATES = ("idle", "finished")


def env_number(name: str, default: float) -> float:
    """Non-negative number from the environment; unset or empty means ``default``."""
    raw = os.getenv(name, "").strip()
    try:
        value = float(raw) if raw else float(default)
    except ValueError:
        value = math.nan
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be a number >= 0, got {raw!r}")
    return value


class IdleRestarter:
    """Start the default scenario after the simulation has been idle for ``idle_s`` (0 = disabled)."""

    def __init__(
        self,
        simulation: SimulationService,
        idle_s: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._simulation = simulation
        self._idle_s = idle_s
        self._clock = clock
        self._idle_since: float | None = None

    @property
    def enabled(self) -> bool:
        return self._idle_s > 0

    def check(self) -> bool:
        """Poll once; return True if the default scenario was started."""
        state = self._simulation.status()["state"]
        now = self._clock()
        if not self.enabled or state not in RESTARTABLE_STATES:
            self._idle_since = None
            return False
        if self._idle_since is None:
            self._idle_since = now
        if now - self._idle_since < self._idle_s:
            return False
        # A failed attempt waits another full period instead of retrying every poll.
        self._idle_since = None
        try:
            if state == "finished":
                self._simulation.stop()  # start is only valid from idle
            self._simulation.start()
        except InvalidTransition:
            return False  # a visitor acted first
        LOGGER.info("simulation was %s for %g s; started the default scenario", state, self._idle_s)
        return True

    async def run(self) -> None:
        while True:
            await asyncio.sleep(POLL_INTERVAL_S)
            try:
                await asyncio.to_thread(self.check)
            except Exception:
                LOGGER.exception("idle auto-restart failed")


class ControlRateLimiter:
    """Sliding-window limit per client IP, usable as a FastAPI dependency.

    Only called on the event loop, so it needs no lock.
    """

    def __init__(
        self,
        limit: int,
        window_s: float = RATE_WINDOW_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._limit = limit
        self._window_s = window_s
        self._clock = clock
        self._requests: dict[str, deque[float]] = {}

    @staticmethod
    def client_key(host: str) -> str:
        """The IP; IPv6 clients are grouped by /64 because one client usually owns a whole /64."""
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            return host
        if isinstance(address, ipaddress.IPv6Address):
            if address.ipv4_mapped is not None:
                return str(address.ipv4_mapped)
            return str(ipaddress.ip_network((int(address), 64), strict=False))
        return str(address)

    def retry_after(self, host: str) -> int | None:
        """Record a request; return seconds to wait if it is over the limit, else None."""
        if self._limit <= 0:
            return None
        now = self._clock()
        expired = now - self._window_s
        # Dropping expired clients keeps memory bounded by clients active in one window.
        for key in [key for key, times in self._requests.items() if times[-1] <= expired]:
            del self._requests[key]
        times = self._requests.setdefault(self.client_key(host), deque())
        while times and times[0] <= expired:
            times.popleft()
        if len(times) >= self._limit:
            return max(1, math.ceil(times[0] + self._window_s - now))
        times.append(now)
        return None

    async def __call__(self, request: Request) -> None:
        # Uvicorn replaces request.client with X-Forwarded-For only when the peer is a
        # trusted proxy (default: 127.0.0.1), so the header is not parsed here.
        host = request.client.host if request.client else "unknown"
        wait_s = self.retry_after(host)
        if wait_s is not None:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=(
                    f"Too many simulation commands (limit {self._limit} per {self._window_s:g} s). "
                    f"Try again in {wait_s} s."
                ),
                headers={"Retry-After": str(wait_s)},
            )


def idle_restarter_from_env(simulation: Any) -> IdleRestarter:
    return IdleRestarter(simulation, env_number(IDLE_RESTART_ENV, 0))


def rate_limiter_from_env() -> ControlRateLimiter:
    limit = env_number(RATE_LIMIT_ENV, DEFAULT_RATE_LIMIT)
    if not limit.is_integer():
        raise ValueError(f"{RATE_LIMIT_ENV} must be a whole number, got {limit:g}")
    return ControlRateLimiter(int(limit))
