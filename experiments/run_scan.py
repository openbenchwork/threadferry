#!/usr/bin/env python3
"""S6: scan 10,000 checkpoints in <=10 min and <=2 GB."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
sys.path.insert(0, str(ROOT / "src"))

from common import CASES, RUNTIME, write_report  # noqa: E402

TARGET_CHECKPOINTS = 10_000
TIME_LIMIT_S = 600.0
RSS_LIMIT_KB = 2 * 1024 * 1024
SOURCE_CASE = "p1-identity-00"


def parse_time_log(text: str) -> tuple[float, int, int]:
    elapsed = None
    rss_kb = None
    exit_status = None
    m = re.search(r"Elapsed \(wall clock\) time.*?:\s*([0-9:.]+)", text)
    if m:
        parts = m.group(1).split(":")
        if len(parts) == 3:
            h, mi, s = parts
            elapsed = int(h) * 3600 + int(mi) * 60 + float(s)
        elif len(parts) == 2:
            mi, s = parts
            elapsed = int(mi) * 60 + float(s)
        else:
            elapsed = float(parts[0])
    m = re.search(r"Maximum resident set size \(kbytes\):\s*(\d+)", text)
    if m:
        rss_kb = int(m.group(1))
    m = re.search(r"Exit status:\s*(\d+)", text)
    if m:
        exit_status = int(m.group(1))
    if elapsed is None or rss_kb is None or exit_status is None:
        raise ValueError("could not parse /usr/bin/time -v log")
    return float(elapsed), int(rss_kb), int(exit_status)


def main() -> int:
    source = CASES / SOURCE_CASE / "source.sqlite"
    if not source.exists():
        raise SystemExit(f"missing {source}; run run_classification.py first")
    scan_db = RUNTIME / "scan10k.sqlite"
    if scan_db.exists():
        scan_db.unlink()
    src_con = sqlite3.connect(f"file:{source}?mode=ro&immutable=1", uri=True)
    schema_sql = [
        r[0]
        for r in src_con.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name IN ('checkpoints','writes')"
        ).fetchall()
        if r[0]
    ]
    ck = src_con.execute(
        "SELECT thread_id, checkpoint_ns, checkpoint_id, parent_checkpoint_id, type, "
        "checkpoint, metadata FROM checkpoints ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    src_con.close()
    if ck is None:
        raise SystemExit("source DB has no checkpoint row")
    _tid, ns, cid, parent, ctype, blob, meta = ck
    con = sqlite3.connect(str(scan_db))
    for stmt in schema_sql:
        con.execute(stmt)
    rows = [
        (f"scan-{i:05d}", ns, f"c-{i:05d}", None, ctype, blob, meta)
        for i in range(TARGET_CHECKPOINTS)
    ]
    con.executemany("INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?)", rows)
    con.commit()
    con.close()

    out_path = RUNTIME / "scan10k.out.json"
    raw_log = RUNTIME / "scan10k.time.log"
    cmd = [
        "/usr/bin/time",
        "-v",
        "-o",
        str(raw_log),
        sys.executable,
        "-m",
        "threadferry",
        "scan",
        "--db",
        ".runtime/scan10k.sqlite",
        "--json",
    ]
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with open(out_path, "wb") as out_f:
        proc = subprocess.run(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=out_f,
            stderr=subprocess.PIPE,
            timeout=700,
            check=False,
        )
    raw_text = raw_log.read_text(encoding="utf-8", errors="replace")
    sanitized = raw_text.replace(str(ROOT) + os.sep, "").replace(str(ROOT), ".")
    time_log_path = ROOT / "reports" / "scan_time_v.log"
    time_log_path.parent.mkdir(parents=True, exist_ok=True)
    time_log_path.write_text(sanitized, encoding="utf-8")
    wall_s, rss_kb, exit_status = parse_time_log(raw_text)
    output = json.loads(out_path.read_text(encoding="utf-8"))
    reported_threads = output.get("thread_count")
    reported_checkpoints = output.get("checkpoint_count")
    passed = bool(
        proc.returncode == 0
        and exit_status == 0
        and reported_checkpoints == TARGET_CHECKPOINTS
        and reported_threads == TARGET_CHECKPOINTS
        and wall_s <= TIME_LIMIT_S
        and rss_kb <= RSS_LIMIT_KB
    )
    report = {
        "criterion": "S6",
        "description": "scan 10,000 checkpoints in <=10 min and <=2 GB",
        "threshold": {
            "checkpoints": TARGET_CHECKPOINTS,
            "wall_s": TIME_LIMIT_S,
            "max_rss_kb": RSS_LIMIT_KB,
        },
        "scan": {
            "checkpoints": reported_checkpoints,
            "threads": reported_threads,
            "wall_s": wall_s,
            "max_rss_kb": rss_kb,
            "max_rss_bytes": rss_kb * 1024,
            "exit_code": exit_status,
            "time_log": "reports/scan_time_v.log",
        },
        "passed": passed,
    }
    path = write_report("perf.json", report)
    print(json.dumps(report, sort_keys=True) + f"\nwrote {path}")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
