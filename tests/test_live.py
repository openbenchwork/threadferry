"""Live end-to-end test using real LangGraph SQLite checkpoints."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from threadferry.classify import classify_thread
from threadferry.repair import repair_sqlite_copy
from threadferry.scan import scan_sqlite

pytestmark = pytest.mark.live


def test_live_create_scan_repair_resume(tmp_path: Path) -> None:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite import SqliteSaver
    from langgraph.types import Command

    from threadferry.graph_cases import build_graph

    source = tmp_path / "source.sqlite"
    ctx = SqliteSaver.from_conn_string(str(source))
    saver = ctx.__enter__()
    try:
        saver.setup()
        app = build_graph("old_default").compile(checkpointer=saver)
        cfg = {"configurable": {"thread_id": "t1"}}
        app.invoke({"note": "live-init"}, cfg)
    finally:
        ctx.__exit__(None, None, None)

    scan = scan_sqlite(source)
    assert scan.checkpoint_count >= 2
    thread = scan.threads[0]
    assert thread.corrupted is False
    assert thread.paused_nodes == ["review"]
    assert "threadferry.graph_cases.Payload" in thread.typed_objects

    target_spec = {
        "target_env": "live",
        "nodes": ["prepare", "review", "finish"],
        "required_channels": ["payload", "note", "count"],
        "node_payload_access": "attr",
        "serde": {
            "mode": "empty_allowlist",
            "blocks_unlisted_types": True,
            "allowed_types": [],
        },
    }
    verdict = classify_thread(thread.to_dict(), target_spec)
    assert verdict["classification"] == "REPAIRABLE"

    repaired = tmp_path / "repaired.sqlite"
    plan = repair_sqlite_copy(source, repaired, target_spec)
    assert plan["can_repair"] is True
    allow = plan["threads"][0]["allowlist_add"]
    allowed = [(m, n) for m, n in allow]

    verify_db = tmp_path / "verify.sqlite"
    shutil.copy2(repaired, verify_db)
    ctx2 = SqliteSaver.from_conn_string(str(verify_db))
    saver2 = ctx2.__enter__()
    try:
        saver2.serde = JsonPlusSerializer(allowed_msgpack_modules=allowed)
        app2 = build_graph("default").compile(checkpointer=saver2)
        out = app2.invoke(
            Command(resume="yes"), {"configurable": {"thread_id": "t1"}}
        )
        assert out.get("note") == "done:alpha:7"
    finally:
        ctx2.__exit__(None, None, None)


def test_live_strict_mode_silent_dict() -> None:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    from threadferry.graph_cases import UserModel

    model = UserModel(value=100, label="test")
    blocked = JsonPlusSerializer(allowed_msgpack_modules=[])
    t, b = blocked.dumps_typed(model)
    loaded = blocked.loads_typed((t, b))
    assert type(loaded) is dict
    control = JsonPlusSerializer(
        allowed_msgpack_modules=[(UserModel.__module__, UserModel.__name__)]
    )
    t2, b2 = control.dumps_typed(model)
    loaded2 = control.loads_typed((t2, b2))
    assert type(loaded2) is UserModel
    assert loaded2.label == "test"
