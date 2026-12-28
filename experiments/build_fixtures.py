#!/usr/bin/env python3
"""Generate deterministic 216-thread change-type fixture matrix."""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures"

PAIRS = [
    {"id": "p1", "old_env": "e0", "new_env": "e1"},
    {"id": "p2", "old_env": "e0", "new_env": "e2"},
    {"id": "p3", "old_env": "e1", "new_env": "e2"},
    {"id": "p4", "old_env": "e2", "new_env": "e3"},
]
CHANGE_TYPES = [
    "identity",
    "extra",
    "dict_payload",
    "allowlist_present",
    "missing_allowlist",
    "field_missing",
    "removed_node",
    "strict_dict_node",
    "corrupt_blob",
]
SEEDS = 6

TARGET_CONFIGS = {
    "identity": {
        "variant": "default",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "attr",
        "serde_kind": "default",
    },
    "extra": {
        "variant": "extra",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "attr",
        "serde_kind": "default",
    },
    "dict_payload": {
        "variant": "dict",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "dict",
        "serde_kind": "default",
    },
    "allowlist_present": {
        "variant": "default",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "attr",
        "serde_kind": "allowlist_allowed",
    },
    "missing_allowlist": {
        "variant": "default",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "attr",
        "serde_kind": "blocked",
    },
    "field_missing": {
        "variant": "summary",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "summary", "count"],
        "node_payload_access": "attr",
        "serde_kind": "default",
    },
    "removed_node": {
        "variant": "removed",
        "nodes": ["prepare", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "attr",
        "serde_kind": "default",
    },
    "strict_dict_node": {
        "variant": "dict_access",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "dict",
        "serde_kind": "blocked",
    },
    "corrupt_blob": {
        "variant": "default",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "attr",
        "serde_kind": "default",
    },
}
ALLOWED_TYPES = [
    "threadferry.graph_cases.Payload",
    "threadferry.graph_cases.Attachment",
]
SUPPORTS_ALLOWLIST = {"e2", "e3"}


def build_case(pair: dict, change_type: str, seed: int) -> dict:
    cfg = TARGET_CONFIGS[change_type]
    new_env = pair["new_env"]
    if cfg["serde_kind"] == "default" or new_env not in SUPPORTS_ALLOWLIST:
        serde_mode = "default"
        blocks = False
        allowed: list[str] = []
    elif cfg["serde_kind"] == "allowlist_allowed":
        serde_mode = "allowlist"
        blocks = True
        allowed = list(ALLOWED_TYPES)
    else:
        serde_mode = "empty_allowlist"
        blocks = True
        allowed = []
    target_spec = {
        "target_env": new_env,
        "nodes": cfg["nodes"],
        "required_channels": cfg["required_channels"],
        "node_payload_access": cfg["node_payload_access"],
        "serde": {
            "mode": serde_mode,
            "blocks_unlisted_types": bool(blocks),
            "allowed_types": allowed,
        },
    }
    return {
        "id": f"{pair['id']}-{change_type}-{seed:02d}",
        "pair": pair["id"],
        "old_env": pair["old_env"],
        "new_env": new_env,
        "change_type": change_type,
        "seed": seed,
        "old_variant": "old_dict" if change_type == "dict_payload" else "old_default",
        "target_variant": cfg["variant"],
        "serde_mode": serde_mode,
        "allowed_types": allowed,
        "target_spec": target_spec,
    }


def main() -> int:
    cases = []
    for pair in PAIRS:
        for ct in CHANGE_TYPES:
            for seed in range(SEEDS):
                cases.append(build_case(pair, ct, seed))
    assert len(cases) == 216
    FIXTURES.mkdir(parents=True, exist_ok=True)
    payload = {
        "pairs": PAIRS,
        "change_types": CHANGE_TYPES,
        "seeds_per_cell": SEEDS,
        "cases": cases,
    }
    (FIXTURES / "cases.json").write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({"cases": len(cases), "pairs": len(PAIRS), "change_types": len(CHANGE_TYPES), "bytes": (FIXTURES / "cases.json").stat().st_size}, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
