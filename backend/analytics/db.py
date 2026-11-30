"""Local SQLite store for recorded simulation runs (stdlib ``sqlite3`` only).

``$FLOWGENCY_ANALYTICS_DB`` (or an explicit ``path``) selects the file. The one
table, ``runs``, has one row per simulation run started from the UI, written by
the simulation service (``backend.analytics.runs``). These rows exist only here:
deleting the file deletes recorded runs. The committed analytics JSON in
``frontend/public/analytics/`` is served statically and never stored here.
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
DB_ENV_VAR = "FLOWGENCY_ANALYTICS_DB"
DEFAULT_DB = Path("data") / "analytics.sqlite3"
RUN_STATUSES = ("finished", "stopped", "error")
# Controller modes of SimulationConfiguration (backend/simulation/scenarios.py).
FIXED_MODES = ("fixed_timing",)
# latest-pair compares like with like: emergency preemption is not on the adaptive side.
ADAPTIVE_MODES = ("adaptive_network",)

RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    scenario_id TEXT NOT NULL,
    control_mode TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('finished', 'stopped', 'error')),
    started_at TEXT NOT NULL,
    ended_at TEXT NOT NULL,
    sim_duration_s REAL,
    payload TEXT NOT NULL
)
"""


class AnalyticsDatabaseUnavailable(RuntimeError):
    """The database cannot be read: not a local path, missing file or missing table."""


class AnalyticsDatabaseMissing(AnalyticsDatabaseUnavailable):
    """The SQLite file does not exist yet (before the first recorded run)."""


def db_path(path: str | Path | None = None) -> Path:
    """Explicit value, else $FLOWGENCY_ANALYTICS_DB, else data/analytics.sqlite3.

    Relative paths resolve against the repository root, not the working directory.
    """
    value: str | Path = path if path is not None else os.environ.get(DB_ENV_VAR) or DEFAULT_DB
    if "://" in str(value):
        # Never echo the value: an old URL may contain a password.
        raise AnalyticsDatabaseUnavailable(f"{DB_ENV_VAR} must be a local file path, not a URL")
    resolved = Path(value)
    return resolved if resolved.is_absolute() else REPOSITORY_ROOT / resolved


@contextmanager
def _connect(path: Path, *, readonly: bool = False) -> Iterator[sqlite3.Connection]:
    """One new connection per call; commits on success, rolls back on error, always closes."""
    if readonly:
        # mode=ro never creates a file, so a missing database stays detectable.
        if not path.is_file():
            raise AnalyticsDatabaseMissing(f"analytics database not found at {path}")
        connection = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
    else:
        connection = sqlite3.connect(path)
    try:
        with connection:
            yield connection
    finally:
        connection.close()


def _read(path: str | Path | None, sql: str, params: tuple[Any, ...] = ()) -> Any:
    """One row of a read-only query; storage failures become :class:`AnalyticsDatabaseUnavailable`."""
    try:
        with _connect(db_path(path), readonly=True) as connection:
            return connection.execute(sql, params).fetchone()
    except sqlite3.DatabaseError as exc:  # e.g. no such table, not a database
        raise AnalyticsDatabaseUnavailable(f"analytics database is not readable ({type(exc).__name__})") from exc


def init_db(path: str | Path | None = None) -> Path:
    """Create the folder and the table if missing; return the file path."""
    target = db_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with _connect(target) as connection:
        connection.execute(RUNS_SCHEMA)
    return target


def insert_run(
    *, run_id: str, scenario_id: str, control_mode: str, status: str, started_at: str,
    ended_at: str, sim_duration_s: float | None, payload: str, path: str | Path | None = None,
) -> None:
    """Insert one recorded run, creating the table if needed. A duplicate run_id raises."""
    if status not in RUN_STATUSES:
        raise ValueError(f"status must be one of {RUN_STATUSES}, got {status!r}")
    target = init_db(path)
    with _connect(target) as connection:
        connection.execute(
            """
            INSERT INTO runs (run_id, scenario_id, control_mode, status, started_at, ended_at,
                              sim_duration_s, payload)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, scenario_id, control_mode, status, started_at, ended_at, sim_duration_s, payload),
        )


def latest_run_payload(path: str | Path | None = None) -> str | None:
    """Payload of the run with the latest ``ended_at``, or ``None`` if no run is recorded."""
    row = _read(path, "SELECT payload FROM runs ORDER BY ended_at DESC, rowid DESC LIMIT 1")
    return row[0] if row else None


def latest_run_payload_for(
    scenario_id: str, control_modes: tuple[str, ...], path: str | Path | None = None,
    *, status: str | None = None,
) -> str | None:
    """Latest run of ``scenario_id`` whose control_mode is one of ``control_modes``,
    optionally only runs with the given ``status``."""
    placeholders = ", ".join("?" for _ in control_modes)
    status_clause = " AND status = ?" if status is not None else ""
    row = _read(
        path,
        f"SELECT payload FROM runs WHERE scenario_id = ? AND control_mode IN ({placeholders}){status_clause}"
        " ORDER BY ended_at DESC, rowid DESC LIMIT 1",
        (scenario_id, *control_modes, *((status,) if status is not None else ())),
    )
    return row[0] if row else None
