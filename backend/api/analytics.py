"""Read-only routes for recorded simulation runs (backend/analytics/db.py).

The database path is read on every request.
"""

from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Query, Response, status

from backend.analytics import db

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


def _unavailable(exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Recorded runs are not available; check FLOWGENCY_ANALYTICS_DB (unset = data/analytics.sqlite3)",
    )


@router.get("/runs/latest")
def get_latest_run() -> Response:
    try:
        payload = db.latest_run_payload()
    except db.AnalyticsDatabaseUnavailable as exc:
        raise _unavailable(exc) from exc
    if payload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="no simulation run recorded yet")
    return Response(payload, media_type="application/json", headers={"Cache-Control": "no-store"})


@router.get("/runs/latest-pair")
def get_latest_run_pair(scenario_id: str = Query(min_length=1)) -> Response:
    try:
        # Like main's RunComparison: finished runs only, adaptive_network only.
        fixed = db.latest_run_payload_for(scenario_id, db.FIXED_MODES, status="finished")
        adaptive = db.latest_run_payload_for(scenario_id, db.ADAPTIVE_MODES, status="finished")
    except db.AnalyticsDatabaseUnavailable as exc:
        raise _unavailable(exc) from exc
    body = {
        "scenario_id": scenario_id,
        "fixed": json.loads(fixed) if fixed is not None else None,
        "adaptive": json.loads(adaptive) if adaptive is not None else None,
    }
    return Response(json.dumps(body), media_type="application/json", headers={"Cache-Control": "no-store"})
