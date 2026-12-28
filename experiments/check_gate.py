#!/usr/bin/env python3
"""Evaluate the pre-registered threadferry gate from checked-in reports."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
REPORTS = PROJECT_ROOT / "reports"
EVIDENCE_FILES = [
    "classification.json",
    "repro.json",
    "controls.json",
    "repairs.json",
    "backends.json",
    "perf.json",
    "scan_time_v.log",
]
TIME_LIMIT_S = 600.0
RSS_LIMIT_KB = 2 * 1024 * 1024
MIN_SCAN_CHECKPOINTS = 10_000


def _load(name: str) -> dict[str, Any] | None:
    path = REPORTS / name
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _evaluate_s1(classification: dict[str, Any] | None) -> tuple[bool, dict[str, Any], float | None]:
    if classification is None:
        return False, {"missing": "reports/classification.json"}, None
    rows = classification.get("rows")
    if not isinstance(rows, list):
        rows = []
    cases = [r for r in rows if isinstance(r, dict)]
    total = len(cases)
    correct = sum(
        1
        for r in cases
        if (r.get("predicted_class") != "SAFE") == (r.get("actual_resume_ok") is not True)
    )
    accuracy = correct / total if total else 0.0
    change_types = sorted({str(r.get("change_type")) for r in cases if r.get("change_type")})
    pairs = sorted({str(r.get("pair")) for r in cases if r.get("pair")})
    failures = [r for r in cases if r.get("actual_resume_ok") is not True]
    caught = sum(1 for r in failures if r.get("baseline_caught") is True)
    baseline_recall = caught / len(failures) if failures else None
    summary = classification.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    observed = {
        "total": total,
        "correct": correct,
        "accuracy": accuracy,
        "change_types": len(change_types),
        "version_pairs": len(pairs),
        "actual_failures": len(failures),
        "baseline_caught_failures": caught,
        "baseline_recall": baseline_recall,
        "reported_summary": summary,
        "reported_baseline": classification.get("baseline"),
    }
    passed = (
        total >= 200
        and len(change_types) >= 8
        and len(pairs) >= 4
        and accuracy >= 0.95
        and summary.get("total") == total
        and summary.get("correct") == correct
        and isinstance(summary.get("accuracy"), (int, float))
        and abs(float(summary["accuracy"]) - accuracy) <= 1e-12
        and summary.get("change_types") == len(change_types)
        and summary.get("version_pairs") == len(pairs)
    )
    return bool(passed), observed, baseline_recall


def _evaluate_s2(repro: dict[str, Any] | None) -> tuple[bool, dict[str, Any]]:
    if repro is None:
        return False, {"missing": "reports/repro.json"}
    r7695 = repro.get("repro_7695")
    if not isinstance(r7695, dict):
        r7695 = {}
    strict = repro.get("strict_mode_silent")
    if not isinstance(strict, dict):
        strict = {}
    versions = r7695.get("versions")
    if not isinstance(versions, dict):
        versions = {}
    broken = r7695.get("broken")
    if not isinstance(broken, dict):
        broken = {}
    control = r7695.get("control")
    if not isinstance(control, dict):
        control = {}
    ok_7695 = (
        r7695.get("reproduced") is True
        and versions.get("langgraph") == "1.2.9"
        and versions.get("langgraph-checkpoint") == "4.1.1"
        and broken.get("payload_type") == "dict"
        and broken.get("resume_ok") is False
        and "AttributeError" in str(broken.get("error") or "")
        and control.get("resume_ok") is True
    )
    ok_strict = (
        strict.get("reproduced") is True
        and strict.get("blocked_loaded_type") == "dict"
        and strict.get("control_loaded_type") == "UserModel"
    )
    observed = {
        "reproduced": repro.get("reproduced"),
        "repro_7695": {
            "reproduced": r7695.get("reproduced"),
            "versions": versions,
            "payload_type": broken.get("payload_type"),
            "resume_ok": broken.get("resume_ok"),
            "error": broken.get("error"),
            "control_resume_ok": control.get("resume_ok"),
        },
        "strict_mode_silent": {
            "reproduced": strict.get("reproduced"),
            "blocked_loaded_type": strict.get("blocked_loaded_type"),
            "control_loaded_type": strict.get("control_loaded_type"),
            "blocked_raised": strict.get("blocked_raised"),
        },
        "versions_ok": bool(
            versions.get("langgraph") == "1.2.9"
            and versions.get("langgraph-checkpoint") == "4.1.1"
        ),
    }
    passed = bool(repro.get("reproduced") is True and ok_7695 and ok_strict)
    return passed, observed


def _evaluate_s3(controls: dict[str, Any] | None) -> tuple[bool, dict[str, Any], float | None]:
    if controls is None:
        return False, {"missing": "reports/controls.json"}, None
    rows = controls.get("cases")
    if not isinstance(rows, list):
        rows = []
    cases = [r for r in rows if isinstance(r, dict)]
    total = len(cases)
    fp = sum(1 for r in cases if r.get("predicted_class") != "SAFE")
    rate = fp / total if total else None
    summary = controls.get("controls")
    if not isinstance(summary, dict):
        summary = {}
    observed = {
        "total": total,
        "false_positives": fp,
        "false_positive_rate": rate,
        "reported": summary,
    }
    passed = (
        total >= 50
        and rate is not None
        and rate <= 0.02
        and summary.get("total") == total
        and summary.get("false_positives") == fp
        and isinstance(summary.get("false_positive_rate"), (int, float))
        and abs(float(summary["false_positive_rate"]) - rate) <= 1e-12
    )
    return bool(passed), observed, rate


def _evaluate_s4(repairs: dict[str, Any] | None) -> tuple[bool, dict[str, Any]]:
    if repairs is None:
        return False, {"missing": "reports/repairs.json"}
    rows = repairs.get("rows")
    if not isinstance(rows, list):
        rows = []
    entries = [r for r in rows if isinstance(r, dict)]
    repairable = sum(1 for r in entries if r.get("classification") == "REPAIRABLE")
    repaired = sum(
        1
        for r in entries
        if r.get("classification") == "REPAIRABLE" and r.get("actual_resume_ok") is True
    )
    rate = repaired / repairable if repairable else None
    false_claims = sum(
        1
        for r in entries
        if r.get("claimed_repaired") is True and r.get("actual_resume_ok") is not True
    )
    observed = {
        "repairable_total": repairable,
        "repaired": repaired,
        "repair_rate": rate,
        "false_repaired_claims": false_claims,
        "reported": {
            k: repairs.get(k)
            for k in ("repairable_total", "repaired", "repair_rate", "false_repaired_claims")
        },
    }
    passed = (
        repairable > 0
        and rate is not None
        and rate >= 0.80
        and false_claims == 0
        and repairs.get("repairable_total") == repairable
        and repairs.get("repaired") == repaired
        and repairs.get("false_repaired_claims") == 0
    )
    return bool(passed), observed


def _evaluate_s5(backends: dict[str, Any] | None) -> tuple[bool, dict[str, Any]]:
    if backends is None:
        return False, {"missing": "reports/backends.json"}
    sqlite = backends.get("sqlite")
    pg = backends.get("postgresql")
    if not isinstance(sqlite, dict):
        sqlite = {}
    if not isinstance(pg, dict):
        pg = {}
    sqlite_ok = (
        sqlite.get("unchanged") is True
        and isinstance(sqlite.get("sha256_before"), str)
        and sqlite.get("sha256_before") == sqlite.get("sha256_after")
        and sqlite.get("scan_ok") is True
        and isinstance(sqlite.get("scanned_checkpoints"), int)
        and sqlite.get("scanned_checkpoints", 0) > 0
    )
    pg_ok = (
        pg.get("unchanged") is True
        and isinstance(pg.get("dump_sha256_before"), str)
        and pg.get("dump_sha256_before") == pg.get("dump_sha256_after")
        and pg.get("scan_ok") is True
        and isinstance(pg.get("scanned_checkpoints"), int)
        and pg.get("scanned_checkpoints", 0) > 0
    )
    observed = {
        "sqlite": sqlite,
        "postgresql": pg,
        "sqlite_ok": bool(sqlite_ok),
        "postgresql_ok": bool(pg_ok),
    }
    passed = bool(sqlite_ok and pg_ok and backends.get("passed") is True)
    return passed, observed


def _parse_time_log(text: str) -> tuple[float | None, int | None, int | None]:
    elapsed = None
    rss = None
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
        rss = int(m.group(1))
    m = re.search(r"Exit status:\s*(\d+)", text)
    if m:
        exit_status = int(m.group(1))
    return elapsed, rss, exit_status


def _evaluate_s6(perf: dict[str, Any] | None) -> tuple[bool, dict[str, Any]]:
    if perf is None:
        return False, {"missing": "reports/perf.json"}
    scan = perf.get("scan")
    if not isinstance(scan, dict):
        scan = {}
    checkpoints = scan.get("checkpoints")
    threads = scan.get("threads")
    wall = scan.get("wall_s")
    rss_kb = scan.get("max_rss_kb")
    exit_code = scan.get("exit_code")
    log_path = REPORTS / "scan_time_v.log"
    log_text = log_path.read_text(encoding="utf-8") if log_path.is_file() else None
    log_wall = log_rss = log_exit = None
    if log_text is not None:
        log_wall, log_rss, log_exit = _parse_time_log(log_text)
    log_matches = (
        log_text is not None
        and isinstance(wall, (int, float))
        and log_wall is not None
        and abs(float(wall) - log_wall) <= 0.01
        and rss_kb == log_rss
        and exit_code == 0
        and log_exit == 0
    )
    observed = {
        "checkpoints": checkpoints,
        "threads": threads,
        "wall_s": wall,
        "max_rss_kb": rss_kb,
        "exit_code": exit_code,
        "time_log_present": log_text is not None,
        "time_log_wall_s": log_wall,
        "time_log_max_rss_kb": log_rss,
        "time_log_exit_status": log_exit,
        "time_log_matches_report": bool(log_matches),
        "passed_field": perf.get("passed"),
    }
    passed = (
        isinstance(checkpoints, int)
        and checkpoints >= MIN_SCAN_CHECKPOINTS
        and threads == checkpoints
        and isinstance(wall, (int, float))
        and wall <= TIME_LIMIT_S
        and isinstance(rss_kb, int)
        and rss_kb <= RSS_LIMIT_KB
        and exit_code == 0
        and log_matches
        and perf.get("passed") is True
    )
    return bool(passed), observed


def build_gate() -> dict[str, Any]:
    classification = _load("classification.json")
    repro = _load("repro.json")
    controls = _load("controls.json")
    repairs = _load("repairs.json")
    backends = _load("backends.json")
    perf = _load("perf.json")

    s1_pass, s1_obs, baseline_recall = _evaluate_s1(classification)
    s2_pass, s2_obs = _evaluate_s2(repro)
    s3_pass, s3_obs, fp_rate = _evaluate_s3(controls)
    s4_pass, s4_obs = _evaluate_s4(repairs)
    s5_pass, s5_obs = _evaluate_s5(backends)
    s6_pass, s6_obs = _evaluate_s6(perf)

    criteria = [
        {
            "id": "S1",
            "description": (
                "classify >=95% of 200+ threads correctly across 8+ change types and "
                "4+ version pairs against actual resume results"
            ),
            "threshold": (
                "total>=200, change_types>=8, version_pairs>=4, accuracy>=0.95"
            ),
            "observed": s1_obs,
            "passed": bool(s1_pass),
        },
        {
            "id": "S2",
            "description": (
                "reproduce #7695 on langgraph 1.2.9 with checkpoint 4.1.1, and "
                "strict-mode silent change"
            ),
            "threshold": (
                "both reproduced; langgraph==1.2.9, checkpoint==4.1.1; strict returns dict "
                "with no exception while control restores UserModel"
            ),
            "observed": s2_obs,
            "passed": bool(s2_pass),
        },
        {
            "id": "S3",
            "description": "<=2% false alarms on 50+ safe changes",
            "threshold": "total>=50, false_positive_rate<=0.02",
            "observed": s3_obs,
            "passed": bool(s3_pass),
        },
        {
            "id": "S4",
            "description": (
                "repair >=80% of threads labelled repairable with 0 false 'repaired' claims"
            ),
            "threshold": "repair_rate>=0.80, false_repaired_claims==0",
            "observed": s4_obs,
            "passed": bool(s4_pass),
        },
        {
            "id": "S5",
            "description": (
                "source DB unchanged on both backends (SQLite sha256 and PostgreSQL dump "
                "hash before/after)"
            ),
            "threshold": (
                "sqlite sha256 before==after; postgresql dump hash before==after; scans ok"
            ),
            "observed": s5_obs,
            "passed": bool(s5_pass),
        },
        {
            "id": "S6",
            "description": "scan 10,000 checkpoints in <=10 min and <=2 GB",
            "threshold": (
                "checkpoints>=10000, wall_s<=600, max_rss_kb<=2097152, exit 0, time log matches"
            ),
            "observed": s6_obs,
            "passed": bool(s6_pass),
        },
    ]

    k1_triggered = not s2_pass
    k2_triggered = bool(
        baseline_recall is None or baseline_recall >= 0.95
    )
    kill_criteria = [
        {
            "id": "K1",
            "description": "either reproduction (#7695 or strict-mode silent change) fails",
            "observed": {
                "reproduced_7695": s2_obs.get("repro_7695", {}).get("reproduced"),
                "reproduced_strict": s2_obs.get("strict_mode_silent", {}).get("reproduced"),
                "versions_ok": s2_obs.get("versions_ok"),
            },
            "triggered": bool(k1_triggered),
        },
        {
            "id": "K2",
            "description": (
                "simply loading each thread in new env already catches >=95% failures "
                "(baseline.recall)"
            ),
            "observed": {
                "baseline_recall": baseline_recall,
                "threshold": 0.95,
                "actual_failures": s1_obs.get("actual_failures"),
                "caught_failures": s1_obs.get("baseline_caught_failures"),
            },
            "triggered": bool(k2_triggered),
        },
    ]
    all_success_passed = all(c["passed"] for c in criteria)
    kill_triggered = any(k["triggered"] for k in kill_criteria)
    return {
        "schema": "threadferry.gate/v1",
        "gate_source": "GATE.md (pre-registered, copied from proposals/batch-10-selected.md)",
        "criteria": criteria,
        "kill_criteria": kill_criteria,
        "all_success_passed": bool(all_success_passed),
        "kill_triggered": bool(kill_triggered),
        "gate_passed": bool(all_success_passed and not kill_triggered),
    }


def render_gate(gate: dict[str, Any]) -> str:
    payload = dict(gate)
    payload["evidence_sha256"] = {
        name: _sha256(REPORTS / name)
        for name in EVIDENCE_FILES
        if (REPORTS / name).is_file()
    }
    return json.dumps(payload, indent=2, sort_keys=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    gate = build_gate()
    out = REPORTS / "gate.json"
    text = render_gate(gate)
    if args.check:
        if not out.is_file():
            print("reports/gate.json missing", file=sys.stderr)
            return 1
        if out.read_text(encoding="utf-8") != text:
            print("reports/gate.json is stale relative to reports", file=sys.stderr)
            return 1
        if not gate["gate_passed"]:
            print("gate is fresh but gate_passed=false", file=sys.stderr)
            return 1
        print(json.dumps({"fresh": True, "gate_passed": True}))
        return 0
    REPORTS.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(
        json.dumps(
            {
                "gate_passed": gate["gate_passed"],
                "all_success_passed": gate["all_success_passed"],
                "kill_triggered": gate["kill_triggered"],
            }
        )
    )
    for c in gate["criteria"]:
        observed = json.dumps(c["observed"], sort_keys=True)
        print(f"  {c['id']}: passed={c['passed']} observed={observed}")
    for k in gate["kill_criteria"]:
        observed = json.dumps(k["observed"], sort_keys=True)
        print(f"  {k['id']}: triggered={k['triggered']} observed={observed}")
    return 0 if gate["gate_passed"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
