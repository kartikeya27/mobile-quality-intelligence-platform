import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys

from datetime import datetime
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]

ROOT = Path.home() / (
    "Library/Logs/mobile-quality/"
    "database-backups/automated"
)


def run(module):
    subprocess.run(
        [sys.executable, "-m", module],
        cwd=PROJECT,
        check=True,
        timeout=1800,
    )


def inventory():
    return sorted(
        p for p in ROOT.iterdir()
        if p.is_dir()
        and not p.is_symlink()
        and re.fullmatch(r"\d{8}T\d{12}Z", p.name)
    )


def verified_backups():
    verified = []
    protected = []

    for p in inventory():
        try:
            manifest = json.loads(
                (p / "manifest.json").read_text()
            )

            report = json.loads(
                (p / "restore-report.json").read_text()
            )

            with (p / "quality.dump").open("rb") as f:
                digest = hashlib.file_digest(
                    f, "sha256"
                ).hexdigest()

            if not (
                manifest["archive_validation"] == "pass"
                and manifest["restore_validation"] == "pass"
                and report["status"] == "pass"
                and report["required_tables_restored"] >= 9
                and report["sha256"] == digest
                and manifest["sha256"] == digest
            ):
                raise ValueError("Validation incomplete")

            created = datetime.fromisoformat(
                manifest["created_at"]
            ).astimezone()

            verified.append((created, p))

        except (OSError, ValueError, KeyError, TypeError):
            protected.append(p)

    return sorted(verified, reverse=True), protected


def retention_preview():
    verified, protected = verified_backups()

    keep = set()
    daily = set()
    weekly = set()

    for created, path in verified:
        day = created.date()

        if day not in daily and len(daily) < 7:
            daily.add(day)
            keep.add(path)

    for created, path in verified:
        if created.date() in daily:
            continue

        iso = created.isocalendar()
        week = (iso.year, iso.week)

        if week not in weekly and len(weekly) < 4:
            weekly.add(week)
            keep.add(path)

    candidates = [
        path.name
        for _, path in verified
        if path not in keep
    ]

    return {
        "mode": "preview_only",
        "daily_recovery_points": len(daily),
        "weekly_recovery_points": len(weekly),
        "retained": sorted(p.name for p in keep),
        "protected_unverified": [
            p.name for p in protected
        ],
        "retention_candidates": candidates,
        "deleted": 0,
    }


def main():
    os.umask(0o077)

    ROOT.mkdir(parents=True, exist_ok=True)
    ROOT.chmod(0o700)

    with (ROOT / ".daily.lock").open("a") as lock:
        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )

        before = set(inventory())

        print("===== DATABASE BACKUP =====", flush=True)

        run("scripts.database_backup")

        created = set(inventory()) - before

        if len(created) != 1:
            raise RuntimeError(
                "Expected exactly one new backup"
            )

        backup = created.pop()

        print("===== RECOVERY VALIDATION =====",
              flush=True)

        run("scripts.database_restore_check")

        verified, _ = verified_backups()

        if backup not in {
            p for _, p in verified
        }:
            raise RuntimeError(
                "New backup was not restore-validated"
            )

        report = {
            "status": "pass",
            "completed_at": datetime.now().astimezone().isoformat(),
            "backup": backup.name,
            "retention": retention_preview(),
        }

        temporary = ROOT / ".latest-health.tmp"
        temporary.write_text(
            json.dumps(report, indent=2) + "\n"
        )

        temporary.replace(ROOT / "latest-health.json")

        print(json.dumps(report, indent=2))
        print("PASS: Daily backup workflow.")


if __name__ == "__main__":
    main()
