"""Pull CI-approved application code. The host launcher and compose file stay operator-owned."""

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

REPO = "chrisvu1007/pokemon-tcg-value-lab"
URL = f"https://github.com/{REPO}.git"
API = f"https://api.github.com/repos/{REPO}"
WORKFLOW = 436423211
REPO_ID = 1478685721
BASE = "f46d016ae34b56c7ccb57c99eabd9d0e937955a0"
STATE = Path("/var/lib/tcg-release")
CURRENT = "tcg-lightsail:local"
PREVIOUS = "tcg-lightsail:previous"
CANDIDATE = "tcg-lightsail:candidate"
LOCKED = (
    "Dockerfile",
    ".dockerignore",
    "requirements.lock",
    "pyproject.toml",
    "alembic.ini",
    "migrations",
    "compose.lightsail.yaml",
    ".github/workflows/ci.yml",
    ".gitattributes",
    ":(glob)**/.gitattributes",
)


def output(*args):
    return subprocess.check_output(args, text=True, timeout=90).strip()


def run(*args, **kw):
    subprocess.run(args, check=True, timeout=420, **kw)


def main_sha():
    fields = output("git", "ls-remote", "--exit-code", URL, "refs/heads/main").split()
    if (
        len(fields) != 2
        or fields[1] != "refs/heads/main"
        or not re.fullmatch("[0-9a-f]{40}", fields[0])
    ):
        raise RuntimeError("Unrecognized repository response")
    return fields[0]


def passed(sha, run_info):
    return (
        run_info.get("workflow_id") == WORKFLOW
        and run_info.get("head_sha") == sha
        and run_info.get("head_branch") == "main"
        and run_info.get("event") == "push"
        and run_info.get("path") == ".github/workflows/ci.yml"
        and run_info.get("status") == "completed"
        and run_info.get("conclusion") == "success"
        and all(
            (run_info.get(k) or {}).get("id") == REPO_ID for k in ["repository", "head_repository"]
        )
    )


def approved(sha):
    url = (
        f"{API}/actions/workflows/{WORKFLOW}/runs?event=push&branch=main&head_sha={sha}&per_page=1"
    )
    with urlopen(
        Request(url, headers={"Accept": "application/vnd.github+json"}), timeout=30
    ) as response:
        runs = json.load(response)["workflow_runs"]
    return bool(runs and passed(sha, runs[0]))


def build(sha):
    if shutil.disk_usage("/var/lib/docker").free < 4 * 1024**3:
        raise RuntimeError("Insufficient space for a safe build")
    with TemporaryDirectory() as folder:
        run(
            "git",
            "clone",
            "--no-checkout",
            "--no-tags",
            "--single-branch",
            "--branch",
            "main",
            URL,
            folder,
        )
        git = ("git", "-C", folder)
        if output(*git, "rev-parse", "HEAD") != sha:
            raise RuntimeError("Branch changed during clone")
        run(*git, "merge-base", "--is-ancestor", BASE, sha)
        if output(*git, "diff", "--no-renames", "--name-only", BASE, sha, "--", *LOCKED):
            raise RuntimeError(
                "Deployment contract changed. Review infrastructure or migrations manually."
            )
        # No fetched host script or compose file is executed. Build only the app context.
        archive = Path(folder) / "context.tar"
        run(*git, "archive", f"--output={archive}", sha, "--", "app", "config", *LOCKED[:6])
        with archive.open("rb") as fp:
            run(
                "docker",
                "build",
                "--label",
                f"org.opencontainers.image.revision={sha}",
                "-t",
                CANDIDATE,
                "-",
                stdin=fp,
            )


def mark(name, value):
    tmp = STATE / (name + ".tmp")
    tmp.write_text(value + "\n")
    tmp.replace(STATE / name)


def read(name):
    file = STATE / name
    return file.read_text().strip() if file.exists() else ""


def image_id(name):
    return output("docker", "image", "inspect", "--format={{.Id}}", name)


def switch(host, image):
    run("docker", "tag", image, CURRENT)
    host.compose(
        "up", "-d", "--no-deps", "--no-build", "--wait", "--wait-timeout", "90", "api", timeout=135
    )
    host.check()
    with urlopen("http://127.0.0.1:8000/api/v1/rankings/usage?limit=1", timeout=20) as response:
        report = json.load(response)
        if report.get("data_mode") != "live" or not report["data"]:
            raise RuntimeError("Usage probe failed")


def rollback(host):
    target = read("previous")
    if not read("pending") and target == read("current"):
        raise RuntimeError("Already rolled back")
    if not target or read("previous_id") != image_id(PREVIOUS):
        raise RuntimeError("No verified rollback image")
    # Hold the failed or manually reverted revision until a newer push or explicit retry.
    if not read("pending"):
        mark("pending", read("current"))
    mark("blocked", read("pending"))
    switch(host, PREVIOUS)
    mark("current", target)
    mark("pending", "")
    print("Restored", target)


def promote(host, sha):
    actual = output("docker", "inspect", "--format={{.Image}}", "tcg-lightsail-api-1")
    if actual != image_id(CURRENT):
        raise RuntimeError("Running API image differs from collector tag")
    host.backup()
    run("docker", "tag", actual, PREVIOUS)
    mark("previous_id", actual)
    mark("previous", read("current") or BASE)
    mark("pending", sha)
    try:
        switch(host, CANDIDATE)
    except (Exception, SystemExit):
        rollback(host)
        raise
    mark("current", sha)
    mark("pending", "")
    mark("blocked", "")
    print("Released", sha)


def release(host, action):
    STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
    if read("pending") or action == "rollback":
        rollback(host)
        return
    sha = main_sha()
    if sha == read("current") or (sha == read("blocked") and action != "retry"):
        print("No new revision", sha)
        return
    if not approved(sha):
        print("Waiting for successful main push CI", sha)
        return
    build(sha)
    if main_sha() != sha:
        raise RuntimeError("Branch moved before release")
    promote(host, sha)


if __name__ == "__main__":
    if sys.argv[1:] not in (["poll"], ["rollback"], ["retry"]):
        raise SystemExit("Expected poll, retry or rollback")
    os.umask(0o077)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import host

    release(host, sys.argv[1])
