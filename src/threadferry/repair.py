"""Copy-only repair planning for SQLite threads."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from .classify import classify_thread
from .scan import scan_sqlite


def repair_sqlite_copy(
    source_db: str | Path, dest_db: str | Path, target_spec: dict[str, Any]
) -> dict[str, Any]:
    """Copy source DB and prepare a migration plan for repairable threads.

    The source database is never opened for writing. For threads classified as
    REPAIRABLE due to blocked unlisted Pydantic types, the plan lists serializer
    allowlist entries required by the target environment; the target worker
    verifies the repaired copy actually resumes before any claim is made.
    """
    source = Path(source_db)
    dest = Path(dest_db)
    if source.resolve() == dest.resolve():
        raise ValueError("repair destination must differ from source")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, dest)
    scan = scan_sqlite(dest)
    thread_plans: list[dict[str, Any]] = []
    any_repairable = False
    for thread in scan.threads:
        scan_dict = thread.to_dict()
        verdict = classify_thread(scan_dict, target_spec)
        plan: dict[str, Any] = {
            "thread_id": thread.thread_id,
            "classification": verdict["classification"],
            "reasons": verdict["reasons"],
            "repairable": verdict["classification"] == "REPAIRABLE",
        }
        if verdict["classification"] == "REPAIRABLE":
            any_repairable = True
            allowed = set((target_spec.get("serde") or {}).get("allowed_types", []))
            add = sorted(set(thread.typed_objects) - allowed)
            plan["allowlist_add"] = [item.rsplit(".", 1) for item in add]
            plan["repair_action"] = "serializer_allowlist_sidecar"
        thread_plans.append(plan)
    result = {
        "source_db": str(source),
        "dest_db": str(dest),
        "threads": thread_plans,
        "can_repair": any_repairable,
    }
    plan_path = dest.with_suffix(dest.suffix + ".plan.json")
    plan_path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    result["plan_path"] = str(plan_path)
    return result


def load_plan(plan_path: str | Path) -> dict[str, Any]:
    return json.loads(Path(plan_path).read_text(encoding="utf-8"))


__all__ = ["load_plan", "repair_sqlite_copy"]
