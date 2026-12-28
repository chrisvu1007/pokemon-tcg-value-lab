import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from scripts.build_pages import publish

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


@pytest.mark.parametrize(
    "host",
    [
        "https://sample-tcg.onrender.com",
        "https://tcg-api.us-east-2.example.com",
        "https://tcg.192-0-2-1.sslip.io",
    ],
)
def test_build_cloud(tmp_path: Path, host):
    out = tmp_path / "tcg"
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

    assert not (out / "offline.js").exists()
    assert "methodology.html#mapping" in (out / "explorer.html").read_text("utf8")
    for filename in out.glob("*.js"):
        assert '"/api/v1' not in filename.read_text("utf8")


@pytest.mark.parametrize(
    "host",
    [
        "",
        "http://api.example.com",
        "https://localhost",
        "https://api.localhost",
        "https://127.0.0.1",
        "https://user:pass@api.example.com",
        "https://api.example.com:8443",
        "https://api.example.com/",
        "https://api.example.com/path",
        "https://api.example.com?token=foo",
        "https://api.example.com#secret",
        "https://bad-.example.com",
        "https://api.example.com\n",
        'https://api.example.com";alert(1);//',
    ],
)
def test_bad_api_origin_leaves_no_build(tmp_path, host):
    out = tmp_path / "tcg"
    with pytest.raises(ValueError, match="HTTPS hostname"):
        publish(out, api_origin=host)
    assert not out.exists()
