"""Static classification of paused threads against a target environment spec."""

from __future__ import annotations

from typing import Any

CLASSIFICATIONS = ("SAFE", "REPAIRABLE", "BROKEN")


def classify_thread(scan: dict[str, Any], target_spec: dict[str, Any]) -> dict[str, Any]:
    """Classify one thread scan as SAFE, REPAIRABLE, or BROKEN.

    ``scan`` is a ThreadScan dict. ``target_spec`` describes the target graph and
    serializer policy (not a ground-truth label):
      - ``nodes``: available graph node names;
      - ``required_channels``: state channels required by target schema/nodes;
      - ``serde.blocks_unlisted_types`` / ``serde.allowed_types``;
      - ``node_payload_access``: ``attr`` or ``dict``.
    """
    reasons: list[str] = []
    if scan.get("corrupted"):
        reasons.append("corrupted_checkpoint_blob")
        return {"classification": "BROKEN", "reasons": reasons}
    required = set(target_spec.get("required_channels", []))
    channels = set(scan.get("channels", []))
    missing_channels = sorted(required - channels)
    if missing_channels:
        reasons.append("missing_required_channels:" + ",".join(missing_channels))
        return {"classification": "BROKEN", "reasons": reasons}
    nodes = set(target_spec.get("nodes", []))
    missing_nodes = sorted(set(scan.get("paused_nodes", [])) - nodes)
    if missing_nodes:
        reasons.append("paused_node_missing:" + ",".join(missing_nodes))
        return {"classification": "BROKEN", "reasons": reasons}
    serde = target_spec.get("serde") or {}
    typed = set(scan.get("typed_objects", []))
    blocked: list[str] = []
    if serde.get("blocks_unlisted_types"):
        allowed = set(serde.get("allowed_types", []))
        blocked = sorted(typed - allowed)
    if blocked:
        access = target_spec.get("node_payload_access", "attr")
        if access == "dict":
            reasons.append("blocked_types_become_dict_but_consumer_accepts_dict")
            return {"classification": "SAFE", "reasons": reasons}
        reasons.append("unlisted_types_blocked:" + ",".join(blocked))
        return {"classification": "REPAIRABLE", "reasons": reasons}
    return {"classification": "SAFE", "reasons": reasons}


def is_unsafe(classification: str) -> bool:
    return classification in ("REPAIRABLE", "BROKEN")


__all__ = ["CLASSIFICATIONS", "classify_thread", "is_unsafe"]
