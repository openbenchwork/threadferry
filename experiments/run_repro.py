#!/usr/bin/env python3
"""S2: reproduce LangGraph #7695 on 1.2.9/4.1.1 and strict-mode silent change."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "experiments"))
sys.path.insert(0, str(ROOT / "src"))

from common import run_worker, write_report  # noqa: E402


def main() -> int:
    results = run_worker(
        "e2",
        "repro",
        [{"id": "repro-7695", "kind": "7695"}, {"id": "repro-strict-silent", "kind": "strict_silent"}],
        "repro-e2",
    )
    by_issue = {r.get("issue"): r for r in results}
    r7695 = by_issue.get("langgraph-7695", {})
    strict = by_issue.get("strict-mode-silent-change", {})
    versions = r7695.get("versions", {})
    versions_ok = (
        versions.get("langgraph") == "1.2.9"
        and versions.get("langgraph-checkpoint") == "4.1.1"
    )
    reproduced_7695 = bool(r7695.get("reproduced") is True and versions_ok)
    reproduced_strict = bool(strict.get("reproduced") is True)
    report = {
        "criterion": "S2",
        "description": (
            "reproduce #7695 on langgraph 1.2.9 with checkpoint 4.1.1, and "
            "strict-mode silent change"
        ),
        "threshold": {
            "issue_7695_reproduced": True,
            "versions": {"langgraph": "1.2.9", "langgraph-checkpoint": "4.1.1"},
            "strict_mode_silent_reproduced": True,
        },
        "reproduced": bool(reproduced_7695 and reproduced_strict),
        "repro_7695": r7695,
        "strict_mode_silent": strict,
        "rows": results,
    }
    path = write_report("repro.json", report)
    print(
        json.dumps(
            {
                "reproduced": report["reproduced"],
                "repro_7695": reproduced_7695,
                "versions_ok": versions_ok,
                "strict_mode_silent": reproduced_strict,
                "versions": versions,
            },
            sort_keys=True,
        )
        + f"\nwrote {path}"
    )
    return 0 if report["reproduced"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
