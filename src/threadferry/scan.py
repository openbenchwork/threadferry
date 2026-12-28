"""Read-only checkpoint database scanner for SQLite and PostgreSQL."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any


class ScanError(RuntimeError):
    """Raised when a checkpoint database cannot be scanned."""


@dataclass
class ThreadScan:
    thread_id: str
    checkpoint_count: int = 0
    write_count: int = 0
    checkpoint_types: list[str] = field(default_factory=list)
    channels: list[str] = field(default_factory=list)
    typed_objects: list[str] = field(default_factory=list)
    paused_nodes: list[str] = field(default_factory=list)
    corrupted: bool = False
    blob_errors: list[str] = field(default_factory=list)
    latest_checkpoint_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ScanResult:
    backend: str
    threads: list[ThreadScan]
    checkpoint_count: int
    write_count: int
    corrupted_threads: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend,
            "thread_count": len(self.threads),
            "checkpoint_count": self.checkpoint_count,
            "write_count": self.write_count,
            "corrupted_threads": self.corrupted_threads,
            "threads": [t.to_dict() for t in self.threads],
        }


def _decode_blob(value: Any, type_name: str | None) -> tuple[Any, list[str], str | None]:
    """Decode one serialized checkpoint/write value, returning (value, typed, error)."""
    if type_name in (None, "null", ""):
        return None, [], None
    if isinstance(value, memoryview):
        value = bytes(value)
    if isinstance(value, str):
        raw = value.encode("utf-8")
    elif isinstance(value, (bytes, bytearray)):
        raw = bytes(value)
    else:
        return None, [], f"unsupported blob type {type(value).__name__}"

    if type_name == "json":
        try:
            return json.loads(raw.decode("utf-8")), [], None
        except Exception as exc:  # noqa: BLE001
            return None, [], f"json decode error: {type(exc).__name__}: {exc}"

    if type_name in ("msgpack", "msgpack5"):
        typed: set[str] = set()
        try:
            import ormsgpack
        except Exception as exc:  # pragma: no cover
            return None, [], f"ormsgpack unavailable: {exc}"

        def ext_hook(code: int, data: bytes) -> Any:
            inner = None
            try:
                inner = ormsgpack.unpackb(
                    data, option=ormsgpack.OPT_NON_STR_KEYS, ext_hook=ext_hook
                )
            except Exception:
                inner = None
            if (
                isinstance(inner, (list, tuple))
                and len(inner) >= 2
                and isinstance(inner[0], str)
                and isinstance(inner[1], str)
            ):
                typed.add(f"{inner[0]}.{inner[1]}")
            # Keep only small metadata, never giant payloads, in returned wrapper.
            wrapped = inner if isinstance(inner, (str, int, float, bool, type(None))) else None
            return {"__ext__": code, "value": wrapped or (inner if isinstance(inner, list) and len(inner) <= 2 else None)}

        try:
            decoded = ormsgpack.unpackb(
                raw, option=ormsgpack.OPT_NON_STR_KEYS, ext_hook=ext_hook
            )
            return decoded, sorted(typed), None
        except Exception as exc:  # noqa: BLE001
            return None, [], f"msgpack decode error: {type(exc).__name__}: {exc}"

    # Unknown serializer: attempt msgpack as a best effort, else report error.
    try:
        import ormsgpack

        decoded = ormsgpack.unpackb(raw, option=ormsgpack.OPT_NON_STR_KEYS)
        return decoded, [], None
    except Exception as exc:  # noqa: BLE001
        return None, [], f"unknown serializer {type_name!r}: {type(exc).__name__}: {exc}"


def _summarize_thread(thread_id: str, checkpoint_rows: Iterable[dict], write_rows: Iterable[dict]) -> ThreadScan:
    scan = ThreadScan(thread_id=thread_id)
    latest_decoded: Any = None
    latest_rowid = -1
    for row in checkpoint_rows:
        scan.checkpoint_count += 1
        ctype = row.get("type")
        if ctype and ctype not in scan.checkpoint_types:
            scan.checkpoint_types.append(str(ctype))
        decoded, typed, err = _decode_blob(row.get("checkpoint"), ctype)
        if err:
            scan.corrupted = True
            if len(scan.blob_errors) < 20:
                scan.blob_errors.append(f"checkpoint {row.get('checkpoint_id')}: {err}")
        elif decoded is not None and not isinstance(decoded, dict):
            scan.corrupted = True
            if len(scan.blob_errors) < 20:
                scan.blob_errors.append(
                    f"checkpoint {row.get('checkpoint_id')}: payload is "
                    f"{type(decoded).__name__}, expected mapping"
                )
        elif decoded is not None:
            if row.get("rowid", 0) >= latest_rowid:
                latest_rowid = int(row.get("rowid", 0))
                latest_decoded = (row.get("checkpoint_id"), decoded, typed)
    for row in write_rows:
        scan.write_count += 1
        ctype = row.get("type")
        if ctype in ("msgpack", "msgpack5", "json"):
            _decoded, _typed, err = _decode_blob(row.get("value"), ctype)
            if err:
                scan.corrupted = True
                if len(scan.blob_errors) < 20:
                    scan.blob_errors.append(f"write {row.get('task_id')}: {err}")
    if latest_decoded is not None:
        cid, decoded, typed = latest_decoded
        scan.latest_checkpoint_id = str(cid) if cid is not None else None
        scan.typed_objects = sorted(set(typed))
        if isinstance(decoded, dict):
            channel_values = decoded.get("channel_values")
            if isinstance(channel_values, dict):
                scan.channels = sorted(str(k) for k in channel_values.keys())
                paused = []
                for k, v in channel_values.items():
                    if isinstance(k, str) and k.startswith("branch:to:") and v is None:
                        paused.append(k.split("branch:to:", 1)[1])
                scan.paused_nodes = sorted(set(paused))
    return scan


def scan_sqlite(path: str | Path) -> ScanResult:
    path = Path(path)
    if not path.is_file():
        raise ScanError(f"SQLite database not found: {path}")
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error as exc:
        raise ScanError(f"cannot open SQLite database: {exc}") from exc
    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        if "checkpoints" not in tables:
            raise ScanError("missing checkpoints table")
        rows = conn.execute(
            "SELECT rowid, thread_id, checkpoint_ns, checkpoint_id, type, checkpoint "
            "FROM checkpoints ORDER BY rowid"
        ).fetchall()
        write_rows: list[tuple] = []
        if "writes" in tables:
            write_rows = conn.execute(
                "SELECT rowid, thread_id, task_id, type, value FROM writes ORDER BY rowid"
            ).fetchall()
    except sqlite3.Error as exc:
        raise ScanError(f"SQLite scan failed: {exc}") from exc
    finally:
        conn.close()

    grouped: dict[str, list[dict]] = {}
    for rowid, thread_id, ns, checkpoint_id, ctype, checkpoint in rows:
        grouped.setdefault(str(thread_id), []).append(
            {
                "rowid": rowid,
                "ns": ns,
                "checkpoint_id": checkpoint_id,
                "type": ctype,
                "checkpoint": checkpoint,
            }
        )
    writes: dict[str, list[dict]] = {}
    for rowid, thread_id, task_id, wtype, value in write_rows:
        writes.setdefault(str(thread_id), []).append(
            {"rowid": rowid, "task_id": task_id, "type": wtype, "value": value}
        )
    threads = [
        _summarize_thread(tid, grouped.get(tid, []), writes.get(tid, []))
        for tid in sorted(grouped)
    ]
    return ScanResult(
        backend="sqlite",
        threads=threads,
        checkpoint_count=len(rows),
        write_count=len(write_rows),
        corrupted_threads=sum(1 for t in threads if t.corrupted),
    )


def scan_postgres(dsn: str, schema: str = "public") -> ScanResult:
    try:
        import psycopg
    except Exception as exc:  # pragma: no cover
        raise ScanError("psycopg is required for PostgreSQL scanning") from exc
    try:
        conn = psycopg.connect(dsn, autocommit=True)
    except Exception as exc:  # noqa: BLE001
        raise ScanError(f"cannot connect to PostgreSQL: {type(exc).__name__}: {exc}") from exc
    try:
        with conn.cursor() as cur:
            cur.execute("SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY")
            cur.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = %s",
                (schema,),
            )
            tables = {r[0] for r in cur.fetchall()}
            if "checkpoints" not in tables:
                raise ScanError("missing checkpoints table")
            cur.execute(
                f'SELECT ctid::text, thread_id, checkpoint_ns, checkpoint_id, type, checkpoint '
                f'FROM "{schema}".checkpoints'
            )
            rows = cur.fetchall()
            write_rows: list[tuple] = []
            if "writes" in tables:
                cur.execute(
                    f'SELECT ctid::text, thread_id, task_id, type, value '
                    f'FROM "{schema}".writes'
                )
                write_rows = cur.fetchall()
    except ScanError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise ScanError(f"PostgreSQL scan failed: {type(exc).__name__}: {exc}") from exc
    finally:
        conn.close()

    grouped: dict[str, list[dict]] = {}
    rowid = 0
    for _ctid, thread_id, ns, checkpoint_id, ctype, checkpoint in rows:
        rowid += 1
        grouped.setdefault(str(thread_id), []).append(
            {
                "rowid": rowid,
                "ns": ns,
                "checkpoint_id": checkpoint_id,
                "type": ctype,
                "checkpoint": checkpoint,
            }
        )
    writes: dict[str, list[dict]] = {}
    for _ctid, thread_id, task_id, wtype, value in write_rows:
        writes.setdefault(str(thread_id), []).append(
            {"task_id": task_id, "type": wtype, "value": value}
        )
    threads = [
        _summarize_thread(tid, grouped.get(tid, []), writes.get(tid, []))
        for tid in sorted(grouped)
    ]
    return ScanResult(
        backend="postgresql",
        threads=threads,
        checkpoint_count=len(rows),
        write_count=len(write_rows),
        corrupted_threads=sum(1 for t in threads if t.corrupted),
    )
