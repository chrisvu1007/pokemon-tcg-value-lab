"""Exercise the Actions Python step without network access or a database."""

from textwrap import dedent
from unittest.mock import Mock

import pytest

from app import db, ingest
from app.config import ROOT

WORKFLOW = (ROOT / ".github/workflows/refresh.yml").read_text(encoding="utf8")
CLOUD = WORKFLOW.split("  cloud:\n")[1]
STEP = compile(dedent(CLOUD.split("        run: |\n")[1]), "refresh.yml", "exec")
URL = "postgresql+psycopg://writer:test@db.example.com/tcg?sslmode=verify-full&sslrootcert=system"


@pytest.fixture
def cloud(monkeypatch, tmp_path):
    summary = tmp_path / "summary"
    for line in CLOUD.split("        env:\n")[1].split("        shell: python")[0].splitlines():
        key, _, value = line.strip().partition(": ")
        if "${{" not in value:
            monkeypatch.setenv(key, value.strip('"'))
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("ENABLE_PUBLIC_LIVE_DATA", "true")
    monkeypatch.setenv("OPERATION", "refresh")
    monkeypatch.setenv("PRICE_PROVIDER", "none")
    monkeypatch.setenv("PRICE_COLLECT_DAILY", "false")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    engine = Mock()
    execute = Mock(return_value={"status": "succeeded", "run_id": 13, "counts": {}})
    monkeypatch.setattr(db, "engine_for", engine)
    monkeypatch.setattr(ingest, "run_ingest", execute)
    return engine, execute, summary


@pytest.mark.parametrize(
    "key,value",
    [
        ("DATABASE_URL", ""),
        ("DATABASE_URL", URL.replace("verify-full", "require")),
        ("DATABASE_URL", URL.replace("db.", "db-pooler.")),
        ("DATABASE_URL", URL.split("?")[0]),
        ("ENABLE_PUBLIC_LIVE_DATA", "false"),
        ("OPERATION", "prices"),
    ],
)
def test_cloud_rejects_invalid_config_before_connecting(cloud, monkeypatch, key, value):
    engine, execute, _ = cloud
    monkeypatch.setenv(key, value)
    with pytest.raises(SystemExit):
        exec(STEP, {})
    engine.assert_not_called()
    execute.assert_not_called()


def test_cloud_daily_tournaments_without_prices(cloud):
    engine, execute, summary = cloud
    exec(STEP, {})
    _, config, op = execute.call_args.args
    assert op == "refresh" and config.provider == "none"
    assert config.data_mode == "live" and config.app_env == "production"
    assert (config.max_pages, config.max_tournaments, config.catalog_max_calls) == (2, 5, 50)
    engine.return_value.dispose.assert_called_once()
    assert "succeeded" in summary.read_text(encoding="utf8")


def test_cloud_price_batch_reports_incomplete_coverage(cloud, monkeypatch, capsys):
    _, execute, summary = cloud
    monkeypatch.setenv("OPERATION", "prices")
    monkeypatch.setenv("PRICE_PROVIDER", "tcgdex")
    monkeypatch.setenv("PRICE_COLLECT_DAILY", "true")
    execute.return_value.update(status="partial", counts={"price_remaining": 678})
    exec(STEP, {})
    _, config, op = execute.call_args.args
    assert op == "prices" and config.provider == "tcgdex"
    assert config.max_price_calls == 100 and config.price_collect_daily
    assert "::warning::" in capsys.readouterr().out
    assert "price_remaining: 678" in summary.read_text(encoding="utf8")
    execute.return_value["counts"]["errors"] = 1
    with pytest.raises(SystemExit, match="reported errors"):
        exec(STEP, {})


def test_cloud_writer_does_not_print_errors_containing_credentials(cloud):
    engine, execute, _ = cloud
    execute.side_effect = RuntimeError(URL)
    with pytest.raises(SystemExit) as error:
        exec(STEP, {})
    engine.return_value.dispose.assert_called_once()
    assert URL not in str(error.value)
