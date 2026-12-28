#!/usr/bin/env python3
"""S5: source DB unchanged on SQLite (sha256) and PostgreSQL (dump hash)."""

from __future__ import annotations

import hashlib
import json
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
sys.path.insert(0, str(ROOT / "src"))

from common import CASES, RUNTIME, read_fixture, sha256_file, write_report  # noqa: E402

from threadferry.repair import repair_sqlite_copy  # noqa: E402
from threadferry.scan import scan_postgres, scan_sqlite  # noqa: E402

PG_IMAGE = "postgres:18-bookworm"
CASE_ID = "p2-missing_allowlist-00"


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _docker_exec(name: str, args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "exec", name, *args], capture_output=True, check=False, timeout=120
    )


def _pg_dump_sha(name: str) -> str:
    proc = _docker_exec(
        name,
        ["pg_dump", "-U", "postgres", "-d", "threadferry", "--no-owner", "--no-privileges"],
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {proc.stderr[-300:]!r}")
    # PostgreSQL 18 pg_dump emits random \restrict/\unrestrict tokens; strip
    # those volatile meta-commands before hashing the data dump.
    text = proc.stdout.decode("utf-8", errors="replace")
    lines = [
        line
        for line in text.splitlines()
        if not line.startswith("\\restrict ") and not line.startswith("\\unrestrict ")
    ]
    normalized = ("\n".join(lines) + "\n").encode("utf-8")
    return hashlib.sha256(normalized).hexdigest()


def _create_pg_schema(dsn: str) -> None:
    import psycopg

    ddl = [
        """CREATE TABLE checkpoints (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            checkpoint_id TEXT NOT NULL,
            parent_checkpoint_id TEXT,
            type TEXT,
            checkpoint BYTEA,
            metadata BYTEA,
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id)
        )""",
        """CREATE TABLE writes (
            thread_id TEXT NOT NULL,
            checkpoint_ns TEXT NOT NULL DEFAULT '',
            checkpoint_id TEXT NOT NULL,
            task_id TEXT NOT NULL,
            idx INTEGER NOT NULL,
            channel TEXT NOT NULL,
            type TEXT,
            value BYTEA,
            PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx)
        )""",
    ]
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            for stmt in ddl:
                cur.execute(stmt)


def _copy_sqlite_to_pg(sqlite_path: Path, dsn: str) -> None:
    import psycopg

    con = sqlite3.connect(str(sqlite_path))
    ck_rows = con.execute(
        "SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, "
        "checkpoint, metadata FROM checkpoints"
    ).fetchall()
    wr_rows = con.execute(
        "SELECT thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, type, value "
        "FROM writes"
    ).fetchall()
    con.close()
    with psycopg.connect(dsn, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.executemany(
                "INSERT INTO checkpoints VALUES (%s,%s,%s,%s,%s,%s,%s)", ck_rows
            )
            cur.executemany("INSERT INTO writes VALUES (%s,%s,%s,%s,%s,%s,%s,%s)", wr_rows)


def main() -> int:
    cases = read_fixture("cases.json")["cases"]
    case = next(c for c in cases if c["id"] == CASE_ID)
    sqlite_source = CASES / CASE_ID / "source.sqlite"
    if not sqlite_source.exists():
        raise SystemExit(f"missing {sqlite_source}; run run_classification.py first")
    target_spec = case["target_spec"]

    # --- SQLite source unchanged check ---
    sha_before = sha256_file(sqlite_source)
    sqlite_scan = scan_sqlite(sqlite_source)
    sqlite_scan_ok = len(sqlite_scan.threads) == 1 and sqlite_scan.corrupted_threads == 0
    repair_dir = RUNTIME / "backend"
    repair_dir.mkdir(parents=True, exist_ok=True)
    repair_dest = repair_dir / "sqlite_repair.sqlite"
    if repair_dest.exists():
        repair_dest.unlink()
    repair_plan = repair_sqlite_copy(sqlite_source, repair_dest, target_spec)
    sha_after = sha256_file(sqlite_source)
    sqlite_result = {
        "backend": "sqlite",
        "source_db_id": CASE_ID,
        "sha256_before": sha_before,
        "sha256_after": sha_after,
        "unchanged": sha_before == sha_after,
        "scanned_threads": len(sqlite_scan.threads),
        "scanned_checkpoints": sqlite_scan.checkpoint_count,
        "scan_ok": sqlite_scan_ok,
        "repair_copy_created": repair_dest.exists(),
        "repair_plan_can_repair": bool(repair_plan.get("can_repair")),
    }

    # --- PostgreSQL source unchanged check ---
    name = f"threadferry-pg-{__import__('os').getpid()}"
    port = _free_port()
    dsn = f"host=127.0.0.1 port={port} user=postgres password=postgres dbname=threadferry"
    docker_image_id = subprocess.run(
        ["docker", "image", "inspect", PG_IMAGE, "--format", "{{.Id}}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    pg_result: dict = {"backend": "postgresql", "source_db_id": CASE_ID, "image": PG_IMAGE}
    try:
        start = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "-d",
                "--name",
                name,
                "-e",
                "POSTGRES_PASSWORD=postgres",
                "-e",
                "POSTGRES_DB=threadferry",
                "-p",
                f"127.0.0.1:{port}:5432",
                PG_IMAGE,
            ],
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        if start.returncode != 0:
            raise RuntimeError(f"docker start failed: {start.stderr[-300:]}")
        import psycopg

        deadline = time.time() + 60
        last_err = None
        while time.time() < deadline:
            try:
                with psycopg.connect(dsn, connect_timeout=2):
                    break
            except Exception as exc:  # noqa: BLE001
                last_err = exc
                time.sleep(0.5)
        else:
            raise RuntimeError(f"PostgreSQL did not become ready: {last_err}")
        _create_pg_schema(dsn)
        _copy_sqlite_to_pg(sqlite_source, dsn)
        dump_before = _pg_dump_sha(name)
        pg_scan = scan_postgres(dsn)
        scan_ok = (
            len(pg_scan.threads) == len(sqlite_scan.threads)
            and pg_scan.checkpoint_count == sqlite_scan.checkpoint_count
            and pg_scan.corrupted_threads == 0
        )
        # Export PG rows back to SQLite copy + repair it, without touching PG source.
        pg_export = repair_dir / "pg_export.sqlite"
        if pg_export.exists():
            pg_export.unlink()
        con = sqlite3.connect(str(pg_export))
        con.executescript(
            """
            CREATE TABLE checkpoints (
                thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
                checkpoint_id TEXT NOT NULL, parent_checkpoint_id TEXT, type TEXT,
                checkpoint BLOB, metadata BLOB,
                PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id));
            CREATE TABLE writes (
                thread_id TEXT NOT NULL, checkpoint_ns TEXT NOT NULL DEFAULT '',
                checkpoint_id TEXT NOT NULL, task_id TEXT NOT NULL, idx INTEGER NOT NULL,
                channel TEXT NOT NULL, type TEXT, value BLOB,
                PRIMARY KEY (thread_id, checkpoint_ns, checkpoint_id, task_id, idx));
            """
        )
        with psycopg.connect(dsn, autocommit=True) as pconn:
            with pconn.cursor() as cur:
                cur.execute(
                    "SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, "
                    "type, checkpoint, metadata FROM checkpoints"
                )
                ck_rows = cur.fetchall()
                cur.execute(
                    "SELECT thread_id, checkpoint_ns, checkpoint_id, task_id, idx, channel, "
                    "type, value FROM writes"
                )
                wr_rows = cur.fetchall()
        con.executemany("INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?)", ck_rows)
        con.executemany("INSERT INTO writes VALUES (?,?,?,?,?,?,?,?)", wr_rows)
        con.commit()
        con.close()
        pg_repair = repair_sqlite_copy(
            pg_export, repair_dir / "pg_export_repaired.sqlite", target_spec
        )
        dump_after = _pg_dump_sha(name)
        pg_result.update(
            {
                "image_id": docker_image_id,
                "dump_sha256_before": dump_before,
                "dump_sha256_after": dump_after,
                "unchanged": dump_before == dump_after,
                "scanned_threads": len(pg_scan.threads),
                "scanned_checkpoints": pg_scan.checkpoint_count,
                "scan_ok": bool(scan_ok),
                "paused_nodes": pg_scan.threads[0].paused_nodes if pg_scan.threads else [],
                "typed_objects": pg_scan.threads[0].typed_objects if pg_scan.threads else [],
                "repair_copy_from_pg_can_repair": bool(pg_repair.get("can_repair")),
            }
        )
    except Exception as exc:  # noqa: BLE001
        pg_result.update(
            {
                "unchanged": False,
                "scan_ok": False,
                "error": f"{type(exc).__name__}: {exc}"[:400],
            }
        )
    finally:
        subprocess.run(
            ["docker", "rm", "-f", name], capture_output=True, check=False, timeout=60
        )

    report = {
        "criterion": "S5",
        "description": (
            "source DB unchanged on both backends (SQLite sha256 and PostgreSQL dump hash "
            "before/after)"
        ),
        "threshold": {
            "sqlite_unchanged": True,
            "postgresql_unchanged": True,
        },
        "sqlite": sqlite_result,
        "postgresql": pg_result,
        "passed": bool(
            sqlite_result.get("unchanged") is True
            and sqlite_result.get("scan_ok") is True
            and pg_result.get("unchanged") is True
            and pg_result.get("scan_ok") is True
        ),
    }
    path = write_report("backends.json", report)
    print(json.dumps(report, sort_keys=True, default=str)[:1200] + f"\nwrote {path}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
