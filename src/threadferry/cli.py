"""Command-line interface for threadferry."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .classify import classify_thread
from .repair import repair_sqlite_copy
from .scan import ScanError, scan_postgres, scan_sqlite


def _load_target(path: str | None) -> dict | None:
    if not path:
        return None
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _cmd_version(_args: argparse.Namespace) -> int:
    print(__version__)
    return 0


def _cmd_scan(args: argparse.Namespace) -> int:
    try:
        target = _load_target(args.target_spec)
        if args.db:
            scan = scan_sqlite(args.db)
        elif args.dsn:
            scan = scan_postgres(args.dsn, schema=args.schema)
        else:
            print("threadferry scan: one of --db or --dsn is required", file=sys.stderr)
            return 2
    except (ScanError, OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"threadferry scan: error: {exc}", file=sys.stderr)
        return 2
    payload = scan.to_dict()
    if target is not None:
        rows = []
        for thread in payload["threads"]:
            verdict = classify_thread(thread, target)
            rows.append(
                {
                    "thread_id": thread["thread_id"],
                    "classification": verdict["classification"],
                    "reasons": verdict["reasons"],
                    "scan": thread,
                }
            )
        payload = {
            "backend": payload["backend"],
            "thread_count": payload["thread_count"],
            "checkpoint_count": payload["checkpoint_count"],
            "write_count": payload["write_count"],
            "corrupted_threads": payload["corrupted_threads"],
            "threads": rows,
        }
    if args.json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(
            f"backend={payload['backend']} threads={payload['thread_count']} "
            f"checkpoints={payload['checkpoint_count']} "
            f"corrupted={payload['corrupted_threads']}"
        )
        for row in payload["threads"]:
            if "classification" in row:
                print(f"  {row['thread_id']}: {row['classification']} {row['reasons']}")
            else:
                print(
                    f"  {row['thread_id']}: checkpoints={row['checkpoint_count']} "
                    f"paused={row['paused_nodes']} typed={row['typed_objects']}"
                )
    return 0


def _cmd_repair(args: argparse.Namespace) -> int:
    try:
        target = _load_target(args.target_spec)
        if target is None:
            print("threadferry repair: --target-spec is required", file=sys.stderr)
            return 2
        result = repair_sqlite_copy(args.db, args.out, target)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"threadferry repair: error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["can_repair"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="threadferry",
        description=(
            "Scan paused LangGraph SQLite/PostgreSQL checkpoint databases and classify "
            "threads for upgrade safety."
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_version = sub.add_parser("version", help="print package version")
    p_version.set_defaults(func=_cmd_version)

    p_scan = sub.add_parser("scan", help="scan SQLite or PostgreSQL checkpoints read-only")
    p_scan.add_argument("--db", help="SQLite checkpoint database path")
    p_scan.add_argument("--dsn", help="PostgreSQL connection DSN")
    p_scan.add_argument("--schema", default="public")
    p_scan.add_argument("--target-spec", help="target graph/serializer manifest JSON")
    p_scan.add_argument("--json", action="store_true")
    p_scan.set_defaults(func=_cmd_scan)

    p_repair = sub.add_parser("repair", help="create a repairable DB copy + migration plan")
    p_repair.add_argument("--db", required=True)
    p_repair.add_argument("--out", required=True)
    p_repair.add_argument("--target-spec", required=True)
    p_repair.set_defaults(func=_cmd_repair)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
