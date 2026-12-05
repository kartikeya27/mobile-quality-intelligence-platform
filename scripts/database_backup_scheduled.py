import fcntl
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path

os.umask(0o077)

ROOT = Path(__file__).resolve().parents[1]

BACKUPS = Path.home() / (
    "Library/Logs/mobile-quality/"
    "database-backups/automated"
)

HEALTH = BACKUPS / "latest-health.json"

COMPOSE_FILES = [
    ROOT / "compose.yaml",
    ROOT / "compose.override.yaml",
    ROOT / "compose.monitoring.yaml"
]

os.environ["COMPOSE_FILE"] = ":".join(
    str(p) for p in COMPOSE_FILES
)


def successful_today():
    try:
        report = json.loads(HEALTH.read_text())

        completed = datetime.fromisoformat(
            report["completed_at"]
        )

        now = datetime.now().astimezone()

        return (
            report["status"] == "pass"
            and bool(report.get("backup"))
            and completed.astimezone().date() == now.date()
            and completed <= now
        )

    except (OSError, ValueError, KeyError, TypeError):
        return False


def ready(command):
    try:
        result = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            timeout=20
        )

        return result.returncode == 0

    except (OSError, subprocess.TimeoutExpired):
        return False


def main():
    BACKUPS.mkdir(parents=True, exist_ok=True)

    with (BACKUPS / ".scheduler.lock").open("a") as lock:

        try:
            fcntl.flock(
                lock,
                fcntl.LOCK_EX | fcntl.LOCK_NB
            )

        except BlockingIOError:
            return 0

        now = datetime.now().astimezone()

        if (now.hour, now.minute) < (2, 30):
            return 0

        if successful_today():
            print("PASS: Today's backup already validated.")
            return 0

        print(
            "Scheduled backup attempt:",
            now.isoformat(),
            flush=True
        )

        if not ready([
            "docker", "info",
            "--format", "{{.ServerVersion}}"
        ]):
            print(
                "DEFERRED: Docker daemon unavailable.",
                flush=True
            )
            return 75

        print("PASS: Docker daemon available.")

        if not ready([
            "docker", "compose", "exec", "-T",
            "db", "pg_isready",
            "-U", "quality", "-d", "quality"
        ]):
            print(
                "DEFERRED: PostgreSQL unavailable.",
                flush=True
            )
            return 75

        print("PASS: PostgreSQL ready.", flush=True)

        result = subprocess.run([
            sys.executable,
            "-m", "scripts.database_backup_daily"
        ], cwd=ROOT)

        if result.returncode != 0:
            print(
                "FAIL: Daily backup execution failed.",
                flush=True
            )
            return result.returncode

        if not successful_today():
            print("FAIL: Current backup validation missing.")
            return 1

        print("PASS: Scheduled backup and recovery validated.")

        return 0


if __name__ == "__main__":
    raise SystemExit(main())
