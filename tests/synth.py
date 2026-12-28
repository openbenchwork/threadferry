"""Synthetic checkpoint DB builders for offline threadferry tests."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import ormsgpack


def typed_blob(mod: str = "threadferry.graph_cases", cls: str = "Payload") -> bytes:
    inner = ormsgpack.packb([mod, cls, {"value": 7, "label": "alpha"}, "model_validate_json"])
    checkpoint = {
        "v": 4,
        "id": "cp-1",
        "channel_values": {
            "payload": ormsgpack.Ext(5, inner),
            "note": "init",
            "count": 1,
            "branch:to:review": None,
        },
        "channel_versions": {},
        "versions_seen": {},
    }
    return ormsgpack.packb(checkpoint)


def dict_blob() -> bytes:
    checkpoint = {
        "v": 4,
        "id": "cp-1",
        "channel_values": {
            "payload": {"value": 7, "label": "alpha"},
            "note": "init",
            "count": 1,
            "branch:to:review": None,
        },
    }
    return ormsgpack.packb(checkpoint)


def write_db(path: Path, blob: bytes | None = None) -> Path:
    if blob is None:
        blob = typed_blob()
    conn = sqlite3.connect(str(path))
    conn.executescript(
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
    conn.execute(
        "INSERT INTO checkpoints VALUES (?,?,?,?,?,?,?)",
        ("t1", "", "cp-1", None, "msgpack", blob, ormsgpack.packb({})),
    )
    conn.execute(
        "INSERT INTO writes VALUES (?,?,?,?,?,?,?,?)",
        ("t1", "", "cp-1", "task-1", 0, "note", "msgpack", ormsgpack.packb("init")),
    )
    conn.commit()
    conn.close()
    return path


TARGET_ATTR = {
    "target_env": "e2",
    "nodes": ["prepare", "review", "finish"],
    "required_channels": ["payload", "note", "count"],
    "node_payload_access": "attr",
    "serde": {
        "mode": "empty_allowlist",
        "blocks_unlisted_types": True,
        "allowed_types": [],
    },
}

TARGET_DICT = {
    "target_env": "e2",
    "nodes": ["prepare", "review", "finish"],
    "required_channels": ["payload", "note", "count"],
    "node_payload_access": "dict",
    "serde": {
        "mode": "empty_allowlist",
        "blocks_unlisted_types": True,
        "allowed_types": [],
    },
}

TARGET_SAFE = {
    "target_env": "e1",
    "nodes": ["prepare", "review", "finish"],
    "required_channels": ["payload", "note", "count"],
    "node_payload_access": "attr",
    "serde": {
        "mode": "default",
        "blocks_unlisted_types": False,
        "allowed_types": [],
    },
}
