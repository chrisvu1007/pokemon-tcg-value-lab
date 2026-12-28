"""Root-owned single-host operations. Invoke through host.sh for serialization."""

import argparse
import hashlib
import json
import os
import re
import secrets
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import urlopen

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CONFIG = Path("/etc/tcg/lightsail.env")
BACKUPS = Path("/var/backups/tcg")
PROJECT = "tcg-lightsail"


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def init(domain):
    require(
        re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9][a-z0-9-]{0,61}[a-z0-9]?\.)+[a-z]{2,63}", domain),
        "Specify a lowercase DNS hostname",
    )
    CONFIG.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with CONFIG.open("x", encoding="utf8") as fp:
        for role in ("ADMIN", "READER", "WRITER"):
            print(f"{role}_PASSWORD={secrets.token_hex(32)}", file=fp)
        print(f"TCG_DOMAIN={domain}", file=fp)
        print("TCG_DB=tcg_live\nENABLE_PUBLIC_LIVE_DATA=false\nPRICE_PROVIDER=none", file=fp)
        print("LIMITLESS_API_KEY=\nBACKUP_BUCKET=", file=fp)


def settings():
    # Keep this a simple key=value file, never shell-evaluate credentials.
    values = {}
    for line in CONFIG.read_text(encoding="utf8").splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition("=")
            require(key not in values and re.fullmatch("[A-Z_]+", key), "Bad config key")
            values[key] = value
    require(re.fullmatch("tcg_[a-z0-9_]{1,42}", values["TCG_DB"]), "Invalid TCG_DB")
    require(values["PRICE_PROVIDER"] in ("none", "tcgdex"), "Use none or tcgdex")
    return values


def compose(*args, **kw):
    # Do not inherit shell overrides of the dedicated env file.
    env = {
        k: v for k, v in os.environ.items() if k not in settings() and not k.startswith("COMPOSE_")
    }
    env.pop("LOOPBACK_PORT", None)
    return subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            PROJECT,
            "--env-file",
            str(CONFIG),
            "-f",
            "compose.lightsail.yaml",
            *args,
        ],
        cwd=ROOT,
        env=env,
        check=True,
        **kw,
    )


def db(*args, **kw):
    return compose("exec", "-T", "db", *args, **kw)


def sql(database, statement):
    return (
        db(
            "psql",
            "-XqAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            "tcg_admin",
            "-d",
            database,
            "-c",
            statement,
            stdout=subprocess.PIPE,
        )
        .stdout.decode()
        .strip()
    )


def verify(database):
    require(
        sql(database, "SELECT mode FROM dataset WHERE id=1") == "live",
        "Expected a populated live archive",
    )
    print(
        sql(
            database,
            """SELECT json_build_object('database', current_database(),
        'revision',(SELECT version_num FROM alembic_version),
        'events',(SELECT count(*) FROM tournaments),
        'decks',(SELECT count(*) FROM decks),
        'observations',(SELECT count(*) FROM price_observations),
        'latest_price',(SELECT max(observed_at) FROM price_observations))""",
        ),
        flush=True,
    )


def restore(archive, target):
    require(re.fullmatch("tcg_[a-z0-9_]{1,42}", target), "Choose a fresh tcg_ database")
    require(archive.is_file() and archive.stat().st_size > 0, "Missing archive")
    compose("up", "-d", "--wait", "db")
    with archive.open("rb") as fp:
        db("pg_restore", "--list", stdin=fp, stdout=subprocess.DEVNULL)
    # createdb refuses an existing name. Never clean or replace an active database.
    db("createdb", "-U", "tcg_admin", "-T", "template0", target)
    with archive.open("rb") as fp:
        db(
            "pg_restore",
            "-U",
            "tcg_admin",
            "-d",
            target,
            "--no-owner",
            "--no-acl",
            "--exit-on-error",
            "--single-transaction",
            stdin=fp,
        )
    verify(target)


def backup():
    config = settings()
    database = config["TCG_DB"]
    verify(database)
    BACKUPS.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = datetime.now(UTC).strftime("tcg-%Y%m%dT%H%M%SZ-") + secrets.token_hex(4) + ".dump"
    final = BACKUPS / name
    staging = final.with_suffix(".partial")
    try:
        with staging.open("xb") as fp:
            db(
                "pg_dump",
                "-U",
                "tcg_admin",
                "-d",
                database,
                "-Fc",
                "--no-owner",
                "--no-acl",
                stdout=fp,
            )
        with staging.open("rb") as fp:
            db("pg_restore", "--list", stdin=fp, stdout=subprocess.DEVNULL)
        staging.rename(final)
    finally:
        staging.unlink(missing_ok=True)
    print("Verified archive directory", final, flush=True)
    bucket = config.get("BACKUP_BUCKET")
    if bucket:
        require(re.fullmatch("[a-z0-9-]{3,63}", bucket), "Invalid bucket name")
        # The systemd unit forbids privilege changes, including snap profile transitions.
        import boto3

        storage = boto3.client("s3", region_name="us-east-2")
        key = "backups/" + name
        with final.open("rb") as body:
            local_hash = hashlib.file_digest(body, "sha256").digest()
            body.seek(0)
            storage.put_object(Bucket=bucket, Key=key, Body=body, ServerSideEncryption="AES256")
        remote = storage.get_object(Bucket=bucket, Key=key)
        with remote["Body"] as body:
            digest = hashlib.sha256()
            while block := body.read(65536):
                digest.update(block)
            require(digest.digest() == local_hash, "Remote dump checksum mismatch")
        print("Verified private backup checksum", name, flush=True)
    for old in BACKUPS.glob("tcg-*.dump"):
        if (
            re.fullmatch(r"tcg-\d{8}T\d{6}Z-[0-9a-f]{8}\.dump", old.name)
            and old != final
            and old.stat().st_mtime < time.time() - 14 * 86400
        ):
            old.unlink()
    return final


def check():
    config = settings()
    verify(config["TCG_DB"])
    require(
        sql(
            config["TCG_DB"],
            """SELECT
        has_table_privilege('tcg_reader','price_observations','SELECT')
        AND NOT has_table_privilege('tcg_reader','price_observations','INSERT')
        AND has_table_privilege('tcg_collector','price_observations','INSERT')""",
        )
        == "t",
        "Database privileges differ",
    )
    with urlopen(
        "http://127.0.0.1:" + config.get("LOOPBACK_PORT", "8000") + "/health/ready", timeout=15
    ) as r:
        require(json.load(r) == {"status": "ready", "data_mode": "live"}, "Readiness failed")
    compose("run", "--rm", "--no-deps", "-T", "collector", "tcg", "refresh", "--dry-run")


def deploy(*, public=True):
    config = settings()
    require(config["ENABLE_PUBLIC_LIVE_DATA"] == "true", "Explicit public data opt-in required")
    compose("config", "--quiet")
    compose("up", "-d", "--wait", "db")
    compose("build", "api")
    backup()
    compose("run", "--rm", "--no-deps", "-T", "migrate")
    with (HERE / "grants.sql").open("rb") as fp:
        db(
            "psql",
            "-Xq",
            "-U",
            "tcg_admin",
            "-d",
            config["TCG_DB"],
            "-v",
            "ON_ERROR_STOP=1",
            stdin=fp,
        )
    compose("up", "-d", "--wait", "api")
    check()
    if public:
        compose("up", "-d", "--wait", "edge")


def schedule():
    check()
    for unit in (HERE / "systemd").iterdir():
        subprocess.run(["install", "-m", "644", str(unit), "/etc/systemd/system/"], check=True)
    subprocess.run(["systemctl", "daemon-reload"], check=True)
    subprocess.run(
        [
            "systemctl",
            "enable",
            "--now",
            "tcg-lightsail-refresh.timer",
            "tcg-lightsail-backup.timer",
            "tcg-lightsail-prices.timer",
        ],
        check=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("init").add_argument("domain")
    recover = sub.add_parser("restore")
    recover.add_argument("archive", type=Path)
    recover.add_argument("database")
    commands = {"check": check, "backup": backup, "schedule": schedule, "deploy": deploy}
    for name in (*commands, "refresh", "prices"):
        sub.add_parser(name)
    args = parser.parse_args()
    os.umask(0o077)
    if args.action == "init":
        init(args.domain)
    elif args.action == "restore":
        restore(args.archive, args.database)
    elif args.action in commands:
        commands[args.action]()
    else:
        config = settings()
        verify(config["TCG_DB"])
        if args.action == "prices" and config["PRICE_PROVIDER"] == "none":
            return
        stage = ["refresh"] if args.action == "refresh" else ["ingest", "prices"]
        try:
            compose("run", "--rm", "--no-deps", "-T", "collector", "tcg", *stage)
        except subprocess.CalledProcessError as exc:
            # Preserve the distinction between bounded partial work and failure.
            raise SystemExit(exc.returncode) from None


if __name__ == "__main__":
    main()
