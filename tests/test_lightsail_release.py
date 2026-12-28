import json
from unittest.mock import Mock

import pytest

from deploy.lightsail import host, release


def status(**counts):
    return (
        "stage log\n"
        + json.dumps(
            dict(status="partial", operation="refresh", data_mode="live", errors=[], counts=counts)
        )
        + "\n"
    )


def test_catalog_cap_requires_progress_without_failures():
    counts = dict(catalog_incomplete=1, catalog_printings=37)
    assert host.job_exit(2, status(**counts), "refresh") == 0
    assert host.job_exit(2, status(catalog_incomplete=1), "refresh") == 2
    assert host.job_exit(2, status(**counts, errors=1), "refresh") == 2
    assert host.job_exit(2, status(**counts, deferred_jobs=1), "refresh") == 2


def test_clean_batch():
    report = status(event_attempts=3, window_incomplete=1, events_remaining=218)
    assert host.job_exit(2, report, "refresh") == 0
    assert host.job_exit(2, report, "prices") == 2
    assert host.job_exit(1, report, "refresh") == 1
    assert (
        host.job_exit(
            2, status(price_remaining=5, price_attempted=2).replace("refresh", "prices"), "prices"
        )
        == 0
    )


@pytest.mark.parametrize(
    "report",
    [
        "",
        "bad log",
        "[]",
        "{}",
        status(),
        status(window_incomplete=1),
        status(price_remaining=5),
        status(event_attempts=1, window_incomplete=1).replace("[]", '["error"]'),
        *[
            status(window_incomplete=1, event_attempts=2, **{key: 1})
            for key in ("price_failed", "price_failed_deferred", "errors", "deferred_jobs")
        ],
    ],
)
def test_genuine_errors(report):
    assert host.job_exit(2, report, "refresh") == 2


def test_exact_ci_required():
    run = dict(
        workflow_id=release.WORKFLOW,
        repository={"id": release.REPO_ID},
        head_repository={"id": release.REPO_ID},
        head_branch="main",
        head_sha="sha",
        event="push",
        path=".github/workflows/ci.yml",
        status="completed",
        conclusion="success",
    )
    assert release.passed("sha", run)
    for field in run:
        assert not release.passed("sha", {**run, field: None})


@pytest.fixture
def worker(tmp_path, monkeypatch):
    monkeypatch.setattr(release, "STATE", tmp_path)
    runner = Mock()
    for key in ["main_sha", "approved", "build", "switch", "run", "output", "image_id"]:
        monkeypatch.setattr(release, key, getattr(runner, key))
    runner.main_sha.return_value = "new"
    runner.output.return_value = runner.image_id.return_value = "old-id"
    release.mark("current", "old")
    return runner


def test_pending_ci_and_stale_head(worker):
    worker.approved.return_value = False
    release.release(worker, "poll")
    worker.build.assert_not_called()
    worker.approved.return_value = True
    worker.main_sha.side_effect = ["new", "later"]
    with pytest.raises(RuntimeError, match="moved"):
        release.release(worker, "poll")
    worker.switch.assert_not_called()


@pytest.mark.parametrize("error", [SystemExit("readiness"), RuntimeError("compose")])
def test_recover_and_hold(worker, error):
    worker.switch.side_effect = [error, None, None, None]
    with pytest.raises(type(error)):
        release.release(worker, "poll")
    worker.backup.assert_called_once()
    worker.switch.assert_called_with(worker, release.PREVIOUS)
    assert release.read("current") == "old" and not release.read("pending")
    release.release(worker, "poll")
    assert worker.switch.call_count == 2
    release.release(worker, "retry")
    worker.switch.assert_called_with(worker, release.CANDIDATE)
    assert release.read("current") == "new" and not release.read("blocked")
    release.release(worker, "rollback")
    assert release.read("current") == "old" and release.read("blocked") == "new"
    with pytest.raises(RuntimeError, match="Already"):
        release.release(worker, "rollback")


def test_interrupted_release(worker):
    release.mark("pending", "new")
    release.mark("previous", "old")
    release.mark("previous_id", "bad-id")
    with pytest.raises(RuntimeError, match="verified"):
        release.release(worker, "poll")
    worker.switch.assert_not_called()
    release.mark("previous_id", "old-id")
    release.release(worker, "poll")
    worker.switch.assert_called_once_with(worker, release.PREVIOUS)
    worker.build.assert_not_called()
