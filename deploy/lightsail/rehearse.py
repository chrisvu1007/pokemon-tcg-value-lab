"""Optional local integration rehearsal with a trusted live pg_dump and isolated volumes."""

import json
import os
import secrets
import socket
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import host


def rehearsal(archive):
    with TemporaryDirectory(dir=host.ROOT / ".local") as folder:
        host.CONFIG = Path(folder) / "env"
        host.BACKUPS = Path(folder) / "backup"
        host.PROJECT = "tcg-host-test-" + secrets.token_hex(5)
        host.init("sample.example.org")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        host.CONFIG.write_text(
            host.CONFIG.read_text().replace("=false", "=true").replace("=none", "=tcgdex")
            + f"LOOPBACK_PORT={port}\n"
        )
        try:
            host.restore(archive, "tcg_live")
            try:
                host.restore(archive, "tcg_live")
            except subprocess.CalledProcessError:
                print("Refused a second restore into the existing database")
            else:
                raise RuntimeError("Existing target accepted")
            host.deploy(public=False)
            with urlopen(f"http://127.0.0.1:{port}/api/v1/collection/cards", timeout=30) as r:
                result = json.load(r)
                assert result["mode"] == "live" and result["cards"]
                print(
                    f"Returned {len(result['cards'])} card identities, {len(result['quotes'])} quotes"
                )
            host.compose(
                "run",
                "--rm",
                "--no-deps",
                "-T",
                "collector",
                "tcg",
                "quality",
                stdout=subprocess.DEVNULL,
            )
            host.restore(host.backup(), "tcg_rehearsal")
            for name in ["tournaments", "decks", "price_observations"]:
                stmt = f"SELECT count(*) FROM {name}"
                assert host.sql("tcg_live", stmt) == host.sql("tcg_rehearsal", stmt)
            print("Restore, migration, read API, collector access and round trip passed")
        finally:
            host.compose("down", "--volumes")


if __name__ == "__main__":
    os.umask(0o077)
    rehearsal(Path(sys.argv[1]))
