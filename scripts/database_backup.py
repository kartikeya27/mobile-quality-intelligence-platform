import fcntl
import hashlib
import json
import os
import subprocess
import tempfile

from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]

ROOT = Path.home() / (
    "Library/Logs/mobile-quality/"
    "database-backups/automated"
)


def main():
    os.umask(0o077)

    ROOT.mkdir(parents=True, exist_ok=True)
    ROOT.chmod(0o700)

    with (ROOT / ".backup.lock").open("a") as lock:
        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )

        started = datetime.now(timezone.utc)

        stamp = started.strftime(
            "%Y%m%dT%H%M%S%fZ"
        )

        compose = [
            "docker", "compose",
            "exec", "-T", "db"
        ]

        with tempfile.TemporaryDirectory(
            prefix=".pending-",
            dir=ROOT
        ) as temp:

            staging = Path(temp) / stamp
            staging.mkdir(mode=0o700)

            archive = staging / "quality.dump"

            print("Creating PostgreSQL backup...",
                  flush=True)

            with archive.open("wb") as output:
                subprocess.run(
                    compose + [
                        "pg_dump",
                        "--no-password",
                        "--username=quality",
                        "--dbname=quality",
                        "--format=custom",
                    ],
                    cwd=PROJECT,
                    stdout=output,
                    check=True,
                    timeout=600,
                )

                output.flush()
                os.fsync(output.fileno())

            if archive.stat().st_size == 0:
                raise RuntimeError("Empty backup archive")

            print("Validating archive...",
                  flush=True)

            with archive.open("rb") as source:
                result = subprocess.run(
                    compose + [
                        "pg_restore",
                        "--list"
                    ],
                    cwd=PROJECT,
                    stdin=source,
                    stdout=subprocess.PIPE,
                    check=True,
                    timeout=120,
                )

            entries = [
                line for line in result.stdout.splitlines()
                if line.strip()
                and not line.startswith(b";")
            ]

            if not entries:
                raise RuntimeError("Empty archive inventory")

            with archive.open("rb") as source:
                checksum = hashlib.file_digest(
                    source, "sha256"
                ).hexdigest()

            (staging / "SHA256SUMS").write_text(
                f"{checksum}  quality.dump\n"
            )

            manifest = {
                "database": "quality",
                "format": "postgresql-custom",
                "created_at": started.isoformat(),
                "completed_at": datetime.now(
                    timezone.utc
                ).isoformat(),
                "size_bytes": archive.stat().st_size,
                "sha256": checksum,
                "archive_entries": len(entries),
                "archive_validation": "pass",
                "restore_validation": "pending",
            }

            (staging / "manifest.json").write_text(
                json.dumps(manifest, indent=2) + "\n"
            )

            destination = ROOT / stamp
            staging.rename(destination)

            print(json.dumps(manifest, indent=2))
            print("Backup:", destination)
            print("PASS: Database backup completed.")


if __name__ == "__main__":
    main()
