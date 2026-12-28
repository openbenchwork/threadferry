#!/usr/bin/env python3
"""S4: repair repairable threads on copies and verify resumes with 0 false claims."""

from __future__ import annotations

import json
import shutil
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
sys.path.insert(0, str(ROOT / "src"))

from common import CASES, read_fixture, run_worker, write_report  # noqa: E402

from threadferry.classify import classify_thread  # noqa: E402
from threadferry.repair import repair_sqlite_copy  # noqa: E402
from threadferry.scan import scan_sqlite  # noqa: E402


def main() -> int:
    cases = read_fixture("cases.json")["cases"]
    repairable = []
    for case in cases:
        src = CASES / case["id"] / "source.sqlite"
        if not src.exists():
            raise SystemExit(
                f"missing {src}; run experiments/run_classification.py first"
            )
        scan = scan_sqlite(src)
        thread = scan.threads[0].to_dict() if scan.threads else {}
        verdict = classify_thread(thread, case["target_spec"])
        if verdict["classification"] == "REPAIRABLE":
            repairable.append((case, src, thread, verdict))

    tasks_by_env: dict[str, list[dict]] = defaultdict(list)
    prep: dict[str, dict] = {}
    for case, src, _thread, _verdict in repairable:
        work = CASES / case["id"]
        repaired_db = work / "repaired.sqlite"
        if repaired_db.exists():
            repaired_db.unlink()
        plan = repair_sqlite_copy(src, repaired_db, case["target_spec"])
        # Extract allowlist additions for the target env serializer.
        allowlist_add = []
        for thread_plan in plan["threads"]:
            for mod, name in thread_plan.get("allowlist_add", []):
                full = f"{mod}.{name}"
                if full not in allowlist_add:
                    allowlist_add.append(full)
        verify_db = work / "repair_verify.sqlite"
        if verify_db.exists():
            verify_db.unlink()
        shutil.copy2(repaired_db, verify_db)
        prep[case["id"]] = {
            "case": case,
            "src": src,
            "plan": plan,
            "allowlist_add": allowlist_add,
            "verify_db": verify_db,
        }
        tasks_by_env[case["new_env"]].append(
            {
                "id": case["id"],
                "db_path": str(verify_db),
                "variant": case["target_variant"],
                "serde_mode": "allowlist",
                "allowed_types": allowlist_add,
                "thread_id": "t1",
            }
        )

    resume_results = {}
    for env, tasks in sorted(tasks_by_env.items()):
        if tasks:
            for res in run_worker(env, "resume", tasks, f"repair-verify-{env}"):
                resume_results[res["id"]] = res

    rows = []
    repaired_count = 0
    false_claims = 0
    for case_id, info in sorted(prep.items()):
        case = info["case"]
        rr = resume_results.get(case_id, {})
        actual_ok = bool(rr.get("resume_ok") is True)
        claimed = bool(info["plan"].get("can_repair") is True)
        if actual_ok:
            repaired_count += 1
        if claimed and not actual_ok:
            false_claims += 1
        rows.append(
            {
                "id": case_id,
                "pair": case["pair"],
                "old_env": case["old_env"],
                "new_env": case["new_env"],
                "change_type": case["change_type"],
                "classification": "REPAIRABLE",
                "repair_action": "serializer_allowlist_sidecar",
                "allowlist_add": info["allowlist_add"],
                "claimed_repaired": claimed,
                "actual_resume_ok": actual_ok,
                "output_note": rr.get("output_note"),
                "error": rr.get("error"),
                "repair_plan_can_repair": bool(info["plan"].get("can_repair")),
            }
        )
    total_repairable = len(rows)
    rate = repaired_count / total_repairable if total_repairable else 0.0
    report = {
        "criterion": "S4",
        "description": (
            "repair >=80% of threads labelled repairable with 0 false 'repaired' claims"
        ),
        "threshold": {"min_repair_rate": 0.80, "false_repaired_claims": 0},
        "repairable_total": total_repairable,
        "repaired": repaired_count,
        "repair_rate": rate,
        "false_repaired_claims": false_claims,
        "rows": rows,
    }
    path = write_report("repairs.json", report)
    print(
        json.dumps(
            {
                "repairable_total": total_repairable,
                "repaired": repaired_count,
                "repair_rate": rate,
                "false_repaired_claims": false_claims,
            },
            sort_keys=True,
        )
        + f"\nwrote {path}"
    )
    return 0 if total_repairable > 0 and rate >= 0.80 and false_claims == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
