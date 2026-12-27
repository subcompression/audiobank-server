"""Serve the built PWA from the backend: one port, same origin for /api and SSE."""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI
from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

log = logging.getLogger(__name__)

_BACKEND_ROOT = Path(__file__).resolve().parent.parent
CANDIDATES = (_BACKEND_ROOT / "static", _BACKEND_ROOT.parent / "frontend" / "dist")


class PwaFiles(StaticFiles):
    """Hashed assets are immutable; the shell, manifest and service worker must always revalidate."""

    async def get_response(self, path: str, scope: Scope) -> Response:
        response = await super().get_response(path, scope)
        path = path.replace("\\", "/")  # StaticFiles normalises with os.sep
        if path.startswith("assets/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache"
        if path == "sw.js":
            response.headers["Service-Worker-Allowed"] = "/"
        return response


def resolve_frontend_dir(setting: str) -> Path | None:
    if setting.strip().lower() in {"off", "none", "false", "0"}:
        return None
    paths = [Path(setting)] if setting.strip() else list(CANDIDATES)
    for p in paths:
        if (p / "index.html").is_file():
            return p
    if setting.strip():
        log.warning("FRONTEND_DIR %s has no index.html – serving API only", setting)
    return None


def mount_frontend(app: FastAPI, setting: str) -> Path | None:
    """Mount after all API routers so /api/* always wins."""
    directory = resolve_frontend_dir(setting)
    if directory is None:
        log.info("no built frontend found – API only (run `npm run build` in frontend/)")
        return None
    app.mount("/", PwaFiles(directory=directory, html=True), name="frontend")
    log.info("serving PWA from %s", directory)
    return directory
