import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

ORIGIN = "https://chrisvu1007.github.io"


def test_cloud_browser_origin():
    config = Settings(
        _env_file=None,
        app_env="production",
        data_mode="live",
        enable_public_live_data=True,
        pages_origin=ORIGIN,
    )
    with TestClient(create_app(config)) as client:
        for origin, expected in [(ORIGIN, 200), ("https://other.example", 400)]:
            response = client.options(
                "/api/v1/recommendations",
                headers={
                    "Origin": origin,
                    "Access-Control-Request-Method": "POST",
                    "Access-Control-Request-Headers": "content-type",
                },
            )
            assert response.status_code == expected
            assert response.headers.get("access-control-allow-origin") == (
                ORIGIN if expected == 200 else None
            )
    local = Settings(_env_file=None, pages_origin=ORIGIN)
    with TestClient(create_app(local)) as client:
        assert (
            "access-control-allow-origin"
            not in client.get("/health/live", headers={"Origin": ORIGIN}).headers
        )


def test_build_cloud(tmp_path: Path):
    out = tmp_path / "tcg"
    host = "https://sample-tcg.onrender.com"
    subprocess.run(
        [sys.executable, "scripts/build_pages.py", "--api-origin", host, "--out", str(out)],
        check=True,
    )
    for name in ("app", "collection", "recommend", "preview", "menu"):
        script = (out / f"{name}.js").read_text("utf8")
        assert host + "/api/v1" in script
        assert "offline.js" not in script
    assert not (out / "snapshot.js").exists()
    assert "app.js" in (out / "explorer.html").read_text("utf8")
    assert "recommend.html" in (out / "index.html").read_text("utf8")
