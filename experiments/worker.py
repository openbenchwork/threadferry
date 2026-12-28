#!/usr/bin/env python3
"""Worker executed inside a pinned LangGraph environment (e0-e3)."""

from __future__ import annotations

import asyncio
import json
import sys
import warnings
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
warnings.filterwarnings("ignore")


def _versions() -> dict[str, str]:
    import importlib.metadata as m

    out = {}
    for p in ["langgraph", "langgraph-checkpoint", "langgraph-checkpoint-sqlite", "pydantic"]:
        try:
            out[p] = m.version(p)
        except Exception:
            pass
    return out


def _make_saver(db_path: str, serde_mode: str = "default", allowed_types: list[str] | None = None):
    from langgraph.checkpoint.sqlite import SqliteSaver

    saver_ctx = SqliteSaver.from_conn_string(db_path)
    saver = saver_ctx.__enter__()
    if serde_mode in ("allowlist", "empty_allowlist"):
        from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

        allowed = [] if serde_mode == "empty_allowlist" else [
            tuple(x.rsplit(".", 1)) for x in (allowed_types or [])
        ]
        try:
            saver.serde = JsonPlusSerializer(allowed_msgpack_modules=allowed)
        except TypeError:
            pass
    return saver_ctx, saver


def do_create(task: dict) -> dict:
    from threadferry.graph_cases import build_graph

    db_path = task["db_path"]
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    if Path(db_path).exists():
        Path(db_path).unlink()
    ctx, saver = _make_saver(db_path)
    try:
        saver.setup()
        app = build_graph(task.get("variant", "old_default")).compile(checkpointer=saver)
        cfg = {"configurable": {"thread_id": task.get("thread_id", "t1")}}
        out = app.invoke({"note": task.get("init_note", "init")}, cfg)
        snap = app.get_state(cfg)
        return {
            "id": task["id"],
            "ok": True,
            "versions": _versions(),
            "next": list(snap.next or []),
            "interrupts": len(snap.interrupts or []),
            "out_note": out.get("note") if isinstance(out, dict) else None,
        }
    except Exception as exc:  # noqa: BLE001
        return {"id": task["id"], "ok": False, "error": f"{type(exc).__name__}: {exc}"[:300], "versions": _versions()}
    finally:
        ctx.__exit__(None, None, None)


def do_resume(task: dict) -> dict:
    from langgraph.types import Command

    from threadferry.graph_cases import build_graph

    db_path = task["db_path"]
    ctx, saver = _make_saver(
        db_path,
        task.get("serde_mode", "default"),
        task.get("allowed_types", []),
    )
    try:
        app = build_graph(task.get("variant", "default")).compile(checkpointer=saver)
        cfg = {
            "configurable": {
                "thread_id": task.get("thread_id", "t1"),
            }
        }
        try:
            out = app.invoke(Command(resume="yes"), cfg)
            note = out.get("note") if isinstance(out, dict) else None
            ok = note == "done:alpha:7"
            return {
                "id": task["id"],
                "resume_ok": bool(ok),
                "error": None,
                "output_note": note,
                "returned": True,
                "versions": _versions(),
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "id": task["id"],
                "resume_ok": False,
                "error": f"{type(exc).__name__}: {exc}"[:300],
                "output_note": None,
                "returned": False,
                "versions": _versions(),
            }
    finally:
        ctx.__exit__(None, None, None)


def do_baseline(task: dict) -> dict:
    db_path = task["db_path"]
    ctx, saver = _make_saver(db_path)
    try:
        cfg = {"configurable": {"thread_id": task.get("thread_id", "t1")}}
        try:
            tup = saver.get_tuple(cfg)
            if tup is not None:
                _ = tup.checkpoint["channel_values"]
            return {"id": task["id"], "baseline_caught": False, "error": None}
        except Exception as exc:  # noqa: BLE001
            return {"id": task["id"], "baseline_caught": True, "error": f"{type(exc).__name__}: {exc}"[:200]}
    finally:
        ctx.__exit__(None, None, None)


async def _repro_7695_async() -> dict:
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
    from langgraph.types import Command

    from threadferry.graph_cases import FrameworkInterrupt, UserModel, build_graph

    async def run_once(allow_model: bool):
        db = ":memory:"
        thread = {"configurable": {"thread_id": "demo-thread"}}
        async with AsyncSqliteSaver.from_conn_string(db) as memory:
            await memory.setup()
            allowed = [(FrameworkInterrupt.__module__, FrameworkInterrupt.__name__)]
            if allow_model:
                allowed.append((UserModel.__module__, UserModel.__name__))
            memory.serde = JsonPlusSerializer(allowed_msgpack_modules=allowed)
            app = build_graph("repro").compile(checkpointer=memory)
            await app.ainvoke({"payload": None}, config=thread)
            state = await app.aget_state(thread)
            payload = None
            if isinstance(state.values, dict):
                payload = state.values.get("payload")
            try:
                result = await app.ainvoke(Command(resume="interrupt result"), config=thread)
                return {"resume_ok": True, "payload_type": type(payload).__name__, "result": str(result)[:200], "error": None}
            except Exception as exc:  # noqa: BLE001
                return {"resume_ok": False, "payload_type": type(payload).__name__, "result": None, "error": f"{type(exc).__name__}: {exc}"[:300]}

    broken = await run_once(False)
    control = await run_once(True)
    reproduced = (
        broken["payload_type"] == "dict"
        and not broken["resume_ok"]
        and "AttributeError" in (broken["error"] or "")
        and control["resume_ok"] is True
        and control["payload_type"] == "UserModel"
    )
    return {
        "id": "repro-7695",
        "issue": "langgraph-7695",
        "versions": _versions(),
        "reproduced": bool(reproduced),
        "broken": broken,
        "control": control,
    }


def do_repro(task: dict) -> dict:
    kind = task.get("kind", "7695")
    if kind == "7695":
        return asyncio.run(_repro_7695_async())
    if kind == "strict_silent":
        from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

        from threadferry.graph_cases import UserModel

        model = UserModel(value=100, label="test")
        result: dict = {
            "id": "repro-strict-silent",
            "issue": "strict-mode-silent-change",
            "versions": _versions(),
        }
        try:
            blocked = JsonPlusSerializer(allowed_msgpack_modules=[])
            t, b = blocked.dumps_typed(model)
            loaded = blocked.loads_typed((t, b))
            control = JsonPlusSerializer(
                allowed_msgpack_modules=[(UserModel.__module__, UserModel.__name__)]
            )
            t2, b2 = control.dumps_typed(model)
            loaded2 = control.loads_typed((t2, b2))
            result.update(
                {
                    "reproduced": bool(type(loaded) is dict and type(loaded2).__name__ == "UserModel"),
                    "blocked_loaded_type": type(loaded).__name__,
                    "blocked_loaded": loaded if isinstance(loaded, (dict, str, int, float, bool)) else str(loaded),
                    "blocked_raised": False,
                    "control_loaded_type": type(loaded2).__name__,
                    "control_value": {"value": loaded2.value, "label": loaded2.label},
                }
            )
        except Exception as exc:  # noqa: BLE001
            result.update({"reproduced": False, "error": f"{type(exc).__name__}: {exc}"[:300]})
        return result
    return {"id": task.get("id"), "error": f"unknown repro kind {kind}"}


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: worker.py TASKS_JSON OUT_JSON", file=sys.stderr)
        return 2
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    mode = payload["mode"]
    results = []
    if mode == "create":
        for task in payload["tasks"]:
            results.append(do_create(task))
    elif mode == "resume":
        for task in payload["tasks"]:
            results.append(do_resume(task))
    elif mode == "baseline":
        for task in payload["tasks"]:
            results.append(do_baseline(task))
    elif mode == "repro":
        for task in payload["tasks"]:
            results.append(do_repro(task))
    else:
        print(f"unknown mode {mode}", file=sys.stderr)
        return 2
    Path(sys.argv[2]).write_text(
        json.dumps({"mode": mode, "results": results}, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
