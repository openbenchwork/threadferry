#!/usr/bin/env python3
"""S1/S3: create 216 real paused threads, resume across version pairs, classify."""

from __future__ import annotations

import json
import shutil
import sqlite3
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
sys.path.insert(0, str(ROOT / "src"))

from common import CASES, read_fixture, run_worker, write_report  # noqa: E402

from threadferry.classify import classify_thread  # noqa: E402
from threadferry.scan import scan_sqlite  # noqa: E402


def corrupt_latest_checkpoint(db_path: Path) -> None:
    conn = sqlite3.connect(str(db_path))
    row = conn.execute(
        "SELECT rowid FROM checkpoints ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if row is not None:
        conn.execute(
            "UPDATE checkpoints SET checkpoint=? WHERE rowid=?",
            (b"\x00\x01\x02", row[0]),
        )
        conn.commit()
    conn.close()


def main() -> int:
    cases = read_fixture("cases.json")["cases"]
    CASES.mkdir(parents=True, exist_ok=True)

    # 1. Create source DBs in each old environment (grouped worker per old env).
    by_old: dict[str, list[dict]] = defaultdict(list)
    source_paths: dict[str, Path] = {}
    for case in cases:
        db = CASES / case["id"] / "source.sqlite"
        db.parent.mkdir(parents=True, exist_ok=True)
        source_paths[case["id"]] = db
        by_old[case["old_env"]].append(
            {
                "id": case["id"],
                "db_path": str(db),
                "variant": case["old_variant"],
                "init_note": f"init-{case['seed']}",
                "thread_id": "t1",
            }
        )
    create_results = {}
    for old_env, tasks in sorted(by_old.items()):
        for res in run_worker(old_env, "create", tasks, f"create-{old_env}"):
            create_results[res["id"]] = res
            if not res.get("ok"):
                raise RuntimeError(f"creation failed for {res['id']}: {res}")

    # 2. Corrupt designated blobs and make resume/baseline copies.
    for case in cases:
        src = source_paths[case["id"]]
        if case["change_type"] == "corrupt_blob":
            corrupt_latest_checkpoint(src)
        for sub in ("resume.sqlite", "baseline.sqlite"):
            dst = src.parent / sub
            if dst.exists():
                dst.unlink()
            shutil.copy2(src, dst)

    # 3. Actual resume + baseline-load worker runs grouped by target env.
    resume_tasks_by_env: dict[str, list[dict]] = defaultdict(list)
    baseline_tasks_by_env: dict[str, list[dict]] = defaultdict(list)
    for case in cases:
        base = source_paths[case["id"]].parent
        resume_tasks_by_env[case["new_env"]].append(
            {
                "id": case["id"],
                "db_path": str(base / "resume.sqlite"),
                "variant": case["target_variant"],
                "serde_mode": case["serde_mode"],
                "allowed_types": case["allowed_types"],
                "thread_id": "t1",
            }
        )
        baseline_tasks_by_env[case["new_env"]].append(
            {
                "id": case["id"],
                "db_path": str(base / "baseline.sqlite"),
                "thread_id": "t1",
            }
        )
    resume_results = {}
    baseline_results = {}
    target_versions = {}
    for env, tasks in sorted(resume_tasks_by_env.items()):
        for res in run_worker(env, "resume", tasks, f"resume-{env}"):
            resume_results[res["id"]] = res
            target_versions[env] = res.get("versions")
        for res in run_worker(env, "baseline", baseline_tasks_by_env[env], f"baseline-{env}"):
            baseline_results[res["id"]] = res

    # 4. Scan original source DBs and classify from target manifest.
    rows = []
    for case in cases:
        src = source_paths[case["id"]]
        scan = scan_sqlite(src)
        thread = scan.threads[0].to_dict() if scan.threads else {}
        verdict = classify_thread(thread, case["target_spec"])
        rr = resume_results[case["id"]]
        br = baseline_results[case["id"]]
        predicted_unsafe = verdict["classification"] != "SAFE"
        actual_resume_ok = bool(rr.get("resume_ok") is True)
        correct = predicted_unsafe == (not actual_resume_ok)
        rows.append(
            {
                "id": case["id"],
                "pair": case["pair"],
                "old_env": case["old_env"],
                "new_env": case["new_env"],
                "change_type": case["change_type"],
                "seed": case["seed"],
                "target_variant": case["target_variant"],
                "serde_mode": case["serde_mode"],
                "predicted_class": verdict["classification"],
                "predicted_unsafe": predicted_unsafe,
                "prediction_reasons": verdict["reasons"],
                "actual_resume_ok": actual_resume_ok,
                "output_note": rr.get("output_note"),
                "actual_error": rr.get("error"),
                "baseline_caught": bool(br.get("baseline_caught") is True),
                "baseline_error": br.get("error"),
                "correct": bool(correct),
                "scan": {
                    "checkpoint_count": thread.get("checkpoint_count"),
                    "write_count": thread.get("write_count"),
                    "channels": thread.get("channels"),
                    "typed_objects": thread.get("typed_objects"),
                    "paused_nodes": thread.get("paused_nodes"),
                    "corrupted": thread.get("corrupted"),
                },
                "old_versions": create_results[case["id"]].get("versions"),
                "new_versions": rr.get("versions"),
            }
        )

    total = len(rows)
    correct_n = sum(1 for r in rows if r["correct"])
    accuracy = correct_n / total if total else 0.0
    failures = [r for r in rows if not r["actual_resume_ok"]]
    baseline_caught_failures = sum(1 for r in failures if r["baseline_caught"])
    baseline_recall = baseline_caught_failures / len(failures) if failures else 0.0
    change_types = sorted({r["change_type"] for r in rows})
    pairs = sorted({r["pair"] for r in rows})
    per_type = {}
    for ct in change_types:
        sub = [r for r in rows if r["change_type"] == ct]
        per_type[ct] = {
            "total": len(sub),
            "correct": sum(1 for r in sub if r["correct"]),
            "accuracy": sum(1 for r in sub if r["correct"]) / len(sub),
            "actual_failures": sum(1 for r in sub if not r["actual_resume_ok"]),
        }
    per_pair = {}
    for pair in pairs:
        sub = [r for r in rows if r["pair"] == pair]
        per_pair[pair] = {
            "total": len(sub),
            "correct": sum(1 for r in sub if r["correct"]),
            "accuracy": sum(1 for r in sub if r["correct"]) / len(sub),
            "actual_failures": sum(1 for r in sub if not r["actual_resume_ok"]),
            "old_env": sub[0]["old_env"],
            "new_env": sub[0]["new_env"],
        }
    report = {
        "criterion": "S1",
        "description": (
            "classify >=95% of 200+ threads correctly across 8+ change types and "
            "4+ version pairs against actual resume results"
        ),
        "threshold": {
            "min_total": 200,
            "min_change_types": 8,
            "min_version_pairs": 4,
            "min_accuracy": 0.95,
        },
        "summary": {
            "total": total,
            "correct": correct_n,
            "accuracy": accuracy,
            "change_types": len(change_types),
            "version_pairs": len(pairs),
            "actual_failures": len(failures),
            "predicted_safe": sum(1 for r in rows if r["predicted_class"] == "SAFE"),
            "predicted_repairable": sum(
                1 for r in rows if r["predicted_class"] == "REPAIRABLE"
            ),
            "predicted_broken": sum(1 for r in rows if r["predicted_class"] == "BROKEN"),
        },
        "baseline": {
            "definition": (
                "load each thread in target env with default SqliteSaver.get_tuple and "
                "access checkpoint['channel_values']; exception counts as caught"
            ),
            "actual_failures": len(failures),
            "caught_failures": baseline_caught_failures,
            "recall": baseline_recall,
        },
        "per_change_type": per_type,
        "per_pair": per_pair,
        "rows": rows,
    }
    path = write_report("classification.json", report)

    # S3 safe controls derived from actual safe cases.
    safe_rows = [r for r in rows if r["actual_resume_ok"]]
    fp = sum(1 for r in safe_rows if r["predicted_class"] != "SAFE")
    controls = {
        "criterion": "S3",
        "description": "<=2% false alarms on 50+ safe changes",
        "threshold": {"min_total": 50, "max_false_positive_rate": 0.02},
        "controls": {
            "total": len(safe_rows),
            "false_positives": fp,
            "false_positive_rate": fp / len(safe_rows) if safe_rows else 1.0,
        },
        "cases": [
            {
                "id": r["id"],
                "pair": r["pair"],
                "change_type": r["change_type"],
                "actual_resume_ok": r["actual_resume_ok"],
                "predicted_class": r["predicted_class"],
                "false_alarm": r["predicted_class"] != "SAFE",
            }
            for r in safe_rows
        ],
    }
    write_report("controls.json", controls)
    print(
        json.dumps(
            {
                "S1": report["summary"],
                "accuracy": accuracy,
                "baseline": report["baseline"],
                "S3": controls["controls"],
                "per_pair": per_pair,
                "per_change_type": per_type,
            },
            sort_keys=True,
        )
        + f"\nwrote {path}"
    )
    ok = (
        total >= 200
        and len(change_types) >= 8
        and len(pairs) >= 4
        and accuracy >= 0.95
        and len(safe_rows) >= 50
        and controls["controls"]["false_positive_rate"] <= 0.02
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
