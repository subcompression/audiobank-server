from __future__ import annotations

import logging
import time

from fastapi import APIRouter, Request

from app.config import APP_VERSION
from app.db.session import ping_db
from app.deps import LMS, SettingsDep
from app.lms.client import LMSError

router = APIRouter(prefix="/api/health", tags=["health"])
log = logging.getLogger(__name__)


@router.get("/live")
async def live() -> dict:
    """Liveness for the container healthcheck – no external dependencies."""
    return {"status": "ok"}


@router.get("")
async def ready(request: Request, lms: LMS, settings: SettingsDep) -> dict:
    """Readiness: database, LMS reachability and provider configuration."""
    checks: dict[str, dict] = {}

    try:
        await ping_db(request.app.state.db_engine)
        checks["database"] = {"ok": True}
    except Exception as exc:  # pragma: no cover - defensive
        log.exception("db health check failed")
        checks["database"] = {"ok": False, "error": repr(exc)}

    t0 = time.perf_counter()
    try:
        status = await lms.server_status()
        checks["lms"] = {
            "ok": True,
            "url": lms.base_url,
            "version": status.version,
            "players": status.player_count,
            "rescan_running": status.rescan,
            "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
        }
    except LMSError as exc:
        checks["lms"] = {"ok": False, "url": lms.base_url, "error": str(exc)}

    checks["providers"] = {
        "ok": True,
        "scrapers_enabled": settings.scrapers_enabled,
        "contact_set": settings.contact != "unset",
    }

    healthy = all(c["ok"] for c in checks.values())
    return {"status": "ok" if healthy else "degraded", "version": APP_VERSION, "checks": checks}
