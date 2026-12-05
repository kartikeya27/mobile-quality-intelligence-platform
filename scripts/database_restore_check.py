import fcntl
import hashlib
import json
import os
import subprocess
import time
import uuid

from datetime import datetime, timezone
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]

ROOT = Path.home() / (
    "Library/Logs/mobile-quality/"
    "database-backups/automated"
)

EXPECTED_TABLES = {
    "executions",
    "failure_evidence",
    "test_case_history",
    "security_users",
    "security_sessions",
    "security_audit_events",
    "security_bootstrap_guard",
    "security_login_limits",
    "security_schema_versions",
}


def run(args, **kwargs):
    return subprocess.run(
        args,
        cwd=PROJECT,
        check=True,
        timeout=600,
        **kwargs
    )


def output(args):
    return run(
        args,
        stdout=subprocess.PIPE,
        text=True
    ).stdout.strip()


def validate():
    started = time.monotonic()

    backups = sorted(
        p for p in ROOT.glob("20*Z")
        if p.is_dir()
        and (p / "manifest.json").is_file()
    )

    if not backups:
        raise RuntimeError("No automated backups found")

    latest = backups[-1]
    archive = latest / "quality.dump"
    manifest_path = latest / "manifest.json"

    manifest = json.loads(manifest_path.read_text())

    with archive.open("rb") as source:
        digest = hashlib.file_digest(
            source, "sha256"
        ).hexdigest()

    recorded = (
        latest / "SHA256SUMS"
    ).read_text().split()[0]

    if digest != manifest["sha256"] or digest != recorded:
        raise RuntimeError("Backup checksum mismatch")

    if archive.stat().st_size != manifest["size_bytes"]:
        raise RuntimeError("Backup size mismatch")

    print("PASS: Backup integrity verified.", flush=True)

    live = output([
        "docker", "compose", "ps", "-q", "db"
    ])

    if not live:
        raise RuntimeError("Live database unavailable")

    image = output([
        "docker", "inspect",
        "--format", "{{.Image}}", live
    ])

    live_started = output([
        "docker", "inspect",
        "--format", "{{.State.StartedAt}}", live
    ])

    name = "mqi-restore-check-" + uuid.uuid4().hex[:12]

    created = False
    counts = {}

    try:
        run([
            "docker", "run",
            "--detach", "--rm",
            "--name", name,
            "--network", "none",
            "--env", "POSTGRES_USER=quality",
            "--env", "POSTGRES_DB=quality",
            "--env", "POSTGRES_HOST_AUTH_METHOD=trust",
            image
        ], stdout=subprocess.PIPE)

        created = True

        print("Isolated recovery container started.",
              flush=True)

        for attempt in range(60):
            result = subprocess.run([
                "docker", "exec", name,
                "pg_isready",
                "-h", "127.0.0.1",
                "-U", "quality",
                "-d", "quality"
            ], stdout=subprocess.DEVNULL,
               stderr=subprocess.DEVNULL,
               timeout=5)

            if result.returncode == 0:
                break

            time.sleep(2)
        else:
            raise RuntimeError(
                "Recovery database readiness timeout"
            )

        print("Restoring database...", flush=True)

        with archive.open("rb") as source:
            run([
                "docker", "exec", "-i", name,
                "pg_restore",
                "--exit-on-error",
                "--username=quality",
                "--dbname=quality"
            ], stdin=source)

        def query(sql):
            return output([
                "docker", "exec", name,
                "psql", "-X", "-A", "-t",
                "-v", "ON_ERROR_STOP=1",
                "-U", "quality",
                "-d", "quality",
                "-c", sql
            ])

        tables = set(query(
            "SELECT tablename FROM pg_tables "
            "WHERE schemaname = 'public';"
        ).splitlines())

        missing = EXPECTED_TABLES - tables

        if missing:
            raise RuntimeError(
                "Missing tables: " + ", ".join(sorted(missing))
            )

        for table in sorted(EXPECTED_TABLES):
            counts[table] = int(query(
                f'SELECT COUNT(*) FROM public."{table}";'
            ))

            print(table, counts[table])

        print("PASS: All nine required tables restored.")

    finally:
        if created:
            run([
                "docker", "rm", "-f", "-v", name
            ], stdout=subprocess.PIPE)

            print("PASS: Temporary recovery container removed.")

    current_started = output([
        "docker", "inspect",
        "--format", "{{.State.StartedAt}}", live
    ])

    if live_started != current_started:
        raise RuntimeError(
            "Live database restart detected during validation"
        )

    report = {
        "status": "pass",
        "validated_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "sha256": digest,
        "postgres_image_id": image,
        "required_tables_restored": len(counts),
        "record_counts": counts,
        "duration_seconds": round(
            time.monotonic() - started, 3
        ),
        "live_database_restart_detected": False,
    }

    report_path = latest / "restore-report.json"

    report_path.write_text(
        json.dumps(report, indent=2) + "\n"
    )

    manifest["restore_validation"] = "pass"

    manifest["restore_validated_at"] = (
        report["validated_at"]
    )

    temporary = latest / ".manifest.tmp"

    temporary.write_text(
        json.dumps(manifest, indent=2) + "\n"
    )

    temporary.replace(manifest_path)

    print(json.dumps(report, indent=2))

    print("Recovery report:", report_path)

    print("PASS: Automated disaster recovery validation.")


def main():
    os.umask(0o077)

    with (ROOT / ".backup.lock").open("a") as lock:
        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )

        validate()


if __name__ == "__main__":
    main()
