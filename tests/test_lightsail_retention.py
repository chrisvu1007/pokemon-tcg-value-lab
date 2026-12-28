from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest

from deploy.lightsail import host

NOW = datetime(2026, 12, 27, tzinfo=UTC)
BUCKET = "tcg-test"


def archive(day):
    return (NOW - timedelta(days=day)).strftime("tcg-%Y%m%dT%H%M%SZ-00000000.dump")


def record(day):
    return {
        "Key": "backups/" + archive(day),
        "VersionId": str(day),
        "LastModified": NOW - timedelta(days=day),
        "IsLatest": True,
        "Size": 1,
    }


@pytest.fixture
def storage(tmp_path, monkeypatch):
    monkeypatch.setattr(host, "BACKUPS", tmp_path)
    receipts = tmp_path / ".verified" / BUCKET
    receipts.mkdir(parents=True)
    for i in range(1, 10):
        (receipts / archive(i * 10)).write_text(str(i * 10))
    client = Mock()
    client.list_object_versions.return_value = {
        "IsTruncated": False,
        "Versions": [record(i * 10) for i in range(10)],
    }
    return client


def test_version_and_age_guards(storage):
    rows = storage.list_object_versions.return_value
    rows["Versions"].extend([record(110), record(70), dict(record(99), Key="other/" + archive(99))])
    rows["DeleteMarkers"] = [record(80)]
    host.retain_remote(storage, BUCKET, archive(0), "0", "0", NOW)
    storage.delete_object.assert_called_once_with(
        Bucket=BUCKET, Key="backups/" + archive(90), VersionId="90"
    )


@pytest.mark.parametrize(
    "issue", ["truncated", "missing", "mismatch", "unversioned", "unavailable"]
)
def test_no_ambiguous_removal(storage, issue):
    listing = storage.list_object_versions.return_value
    if issue == "truncated":
        listing["IsTruncated"] = True
    if issue == "missing":
        listing["Versions"].pop(0)
    if issue == "unavailable":
        storage.list_object_versions.side_effect = PermissionError
    version = "null" if issue == "unversioned" else "0"
    with pytest.raises((SystemExit, PermissionError)):
        host.retain_remote(
            storage, BUCKET, archive(0), version, "x" if issue == "mismatch" else version, NOW
        )
    storage.delete_object.assert_not_called()


def test_retention_failure_keeps_verified_backup(storage, monkeypatch, capsys):
    import io
    import sys

    storage.list_object_versions.side_effect = PermissionError
    storage.put_object.return_value = {"VersionId": "latest"}
    storage.get_object.return_value = {"VersionId": "latest", "Body": io.BytesIO(b"dump")}
    monkeypatch.setitem(sys.modules, "boto3", Mock(client=Mock(return_value=storage)))
    monkeypatch.setattr(host, "settings", lambda: {"TCG_DB": "tcg_test", "BACKUP_BUCKET": BUCKET})
    monkeypatch.setattr(host, "verify", Mock())

    def db(cmd, *args, **kwargs):
        if cmd == "pg_dump":
            kwargs["stdout"].write(b"dump")

    monkeypatch.setattr(host, "db", db)
    monkeypatch.setattr(
        host, "datetime", type("Clock", (datetime,), {"now": staticmethod(lambda tz: NOW)})
    )
    monkeypatch.setattr(host, "prune_local", Mock(side_effect=PermissionError))
    assert host.backup().read_bytes() == b"dump"
    assert "remote retention incomplete" in capsys.readouterr().err
    storage.delete_object.assert_not_called()


def test_local_retention(storage):
    import os

    for day in (0, 14, 20, 22, 25):
        p = host.BACKUPS / archive(day)
        p.write_bytes(b"dump")
        stamp = (NOW - timedelta(days=day)).timestamp()
        os.utime(p, (stamp, stamp))
    unrelated = host.BACKUPS / "tcg-manual.dump"
    unrelated.write_bytes(b"dump")
    os.utime(unrelated, (stamp, stamp))
    host.prune_local(NOW)
    assert unrelated.exists()
    assert all((host.BACKUPS / archive(d)).exists() for d in (0, 14, 20))
    assert all(not (host.BACKUPS / archive(d)).exists() for d in (22, 25))
