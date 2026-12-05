"""Publish non-sensitive backup and recovery metrics."""

import json
import os
import re
import tempfile
import time

from datetime import datetime
from pathlib import Path

ROOT = Path.home() / (
    "Library/Logs/mobile-quality/"
    "database-backups/automated"
)

OUTPUT = Path.home() / (
    "Library/Logs/mobile-quality/"
    "monitoring/backup-metrics"
)


def timestamp(value):
    dt = datetime.fromisoformat(value)

    if dt.tzinfo is None:
        raise ValueError("Timezone missing")

    return dt.timestamp()


def collect():
    metrics = {
        "mqi_backup_report_valid": 0,
        "mqi_backup_archive_validated": 0,
        "mqi_backup_restore_validated": 0,
        "mqi_backup_completed_timestamp_seconds": 0,
        "mqi_backup_restore_timestamp_seconds": 0,
        "mqi_backup_size_bytes": 0,
        "mqi_backup_restore_duration_seconds": 0,
        "mqi_backup_daily_success_timestamp_seconds": 0,
        "mqi_backup_metrics_generated_timestamp_seconds": time.time(),
    }

    try:
        health = json.loads(
            (ROOT / "latest-health.json").read_text()
        )

        if health["status"] == "pass":
            metrics[
                "mqi_backup_daily_success_timestamp_seconds"
            ] = timestamp(health["completed_at"])

    except (OSError, ValueError, KeyError, TypeError):
        pass

    try:
        backups = sorted(
            p for p in ROOT.iterdir()
            if p.is_dir()
            and not p.is_symlink()
            and re.fullmatch(r"\d{8}T\d{12}Z", p.name)
        )

        if not backups:
            return metrics

        latest = backups[-1]

        manifest = json.loads(
            (latest / "manifest.json").read_text()
        )

        archive = latest / "quality.dump"
        size = archive.stat().st_size

        if size <= 0 or size != manifest["size_bytes"]:
            return metrics

        metrics.update({
            "mqi_backup_report_valid": 1,
            "mqi_backup_size_bytes": size,
            "mqi_backup_completed_timestamp_seconds":
                timestamp(manifest["completed_at"]),
            "mqi_backup_archive_validated":
                int(manifest["archive_validation"] == "pass"),
        })

        report = json.loads(
            (latest / "restore-report.json").read_text()
        )

        restored = (
            manifest["restore_validation"] == "pass"
            and report["status"] == "pass"
            and report["required_tables_restored"] >= 9
            and report["sha256"] == manifest["sha256"]
            and report["live_database_restart_detected"] is False
        )

        if restored:
            metrics.update({
                "mqi_backup_restore_validated": 1,
                "mqi_backup_restore_timestamp_seconds":
                    timestamp(report["validated_at"]),
                "mqi_backup_restore_duration_seconds":
                    float(report["duration_seconds"]),
            })

    except (OSError, ValueError, KeyError, TypeError):
        pass

    return metrics


def main():
    OUTPUT.mkdir(parents=True, exist_ok=True)
    OUTPUT.chmod(0o755)

    metrics = collect()

    lines = []

    for name, value in metrics.items():
        lines.append(f"# TYPE {name} gauge")
        lines.append(f"{name} {value}")

    with tempfile.NamedTemporaryFile(
        mode="w",
        dir=OUTPUT,
        prefix=".backup-",
        delete=False,
    ) as f:
        temporary = Path(f.name)
        f.write("\n".join(lines) + "\n")
        f.flush()
        os.fsync(f.fileno())

    temporary.chmod(0o644)
    temporary.replace(OUTPUT / "backup.prom")

    print(json.dumps(metrics, indent=2))
    print("PASS: Backup metrics published.")


if __name__ == "__main__":
    main()
