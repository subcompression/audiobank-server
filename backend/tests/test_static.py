import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


def _client(tmp_path, fake_lms, frontend_dir: str) -> TestClient:
    settings = Settings(
        _env_file=None,
        lms_url="http://lms.test:9000",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'test.db'}",
        data_dir=str(tmp_path),
        background_enabled=False,
        lms_events_enabled=False,
        frontend_dir=frontend_dir,
    )
    return TestClient(create_app(settings, lms_transport=httpx.MockTransport(fake_lms)))


def test_serves_pwa_and_keeps_api(tmp_path, fake_lms):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Linernotes</title>")
    (dist / "assets" / "index-abc123.js").write_text("console.log(1)")
    (dist / "sw.js").write_text("// sw")

    with _client(tmp_path, fake_lms, str(dist)) as c:
        root = c.get("/")
        assert root.status_code == 200
        assert "Linernotes" in root.text
        assert root.headers["cache-control"] == "no-cache"

        asset = c.get("/assets/index-abc123.js")
        assert "immutable" in asset.headers["cache-control"]

        sw = c.get("/sw.js")
        assert sw.headers["service-worker-allowed"] == "/"

        # API routes still win over the catch-all mount
        assert c.get("/api/health/live").status_code == 200
        assert c.get("/api/does-not-exist").status_code == 404


def test_api_only_when_disabled(tmp_path, fake_lms):
    with _client(tmp_path, fake_lms, "off") as c:
        assert c.get("/").status_code == 404
        assert c.get("/api/health/live").status_code == 200
