"""Offline tests for scanner, classifier, repair and CLI."""

from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from synth import TARGET_ATTR, TARGET_DICT, TARGET_SAFE, dict_blob, write_db  # noqa: E402

from threadferry.classify import classify_thread  # noqa: E402
from threadferry.cli import main as cli_main  # noqa: E402
from threadferry.repair import repair_sqlite_copy  # noqa: E402
from threadferry.scan import scan_sqlite  # noqa: E402


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_scan_typed_paused_thread(tmp_path: Path) -> None:
    db = write_db(tmp_path / "source.sqlite")
    before = _sha(db)
    result = scan_sqlite(db)
    assert result.checkpoint_count == 1
    assert result.write_count == 1
    thread = result.threads[0]
    assert thread.thread_id == "t1"
    assert thread.corrupted is False
    assert thread.paused_nodes == ["review"]
    assert thread.typed_objects == ["threadferry.graph_cases.Payload"]
    assert set(thread.channels) >= {"payload", "note", "count", "branch:to:review"}
    assert _sha(db) == before


def test_scan_dict_thread_and_corrupt_blob(tmp_path: Path) -> None:
    good = scan_sqlite(write_db(tmp_path / "dict.sqlite", dict_blob()))
    assert good.threads[0].typed_objects == []
    assert good.threads[0].paused_nodes == ["review"]
    corrupt = scan_sqlite(write_db(tmp_path / "bad.sqlite", b"\x00\x01\x02"))
    assert corrupt.corrupted_threads == 1
    assert corrupt.threads[0].corrupted is True
    assert corrupt.threads[0].blob_errors


def test_classifier_rules(tmp_path: Path) -> None:
    typed = scan_sqlite(write_db(tmp_path / "typed.sqlite")).threads[0].to_dict()
    simple = scan_sqlite(write_db(tmp_path / "dict.sqlite", dict_blob())).threads[0].to_dict()
    corr = scan_sqlite(write_db(tmp_path / "corr.sqlite", b"\x00\x01\x02")).threads[0].to_dict()
    assert classify_thread(corr, TARGET_ATTR)["classification"] == "BROKEN"
    assert classify_thread(typed, TARGET_ATTR)["classification"] == "REPAIRABLE"
    assert classify_thread(typed, TARGET_DICT)["classification"] == "SAFE"
    assert classify_thread(typed, TARGET_SAFE)["classification"] == "SAFE"
    missing = dict(simple)
    missing["channels"] = ["payload", "note", "count", "branch:to:review"]
    spec = dict(TARGET_ATTR)
    spec["required_channels"] = ["payload", "summary", "count"]
    assert classify_thread(missing, spec)["classification"] == "BROKEN"
    removed = dict(simple)
    removed["typed_objects"] = []
    spec2 = dict(TARGET_SAFE)
    spec2["nodes"] = ["prepare", "finish"]
    assert classify_thread(removed, spec2)["classification"] == "BROKEN"


def test_repair_copy_preserves_source_and_plans_allowlist(tmp_path: Path) -> None:
    import pytest

    source = write_db(tmp_path / "source.sqlite")
    before = _sha(source)
    dest = tmp_path / "repaired.sqlite"
    plan = repair_sqlite_copy(source, dest, TARGET_ATTR)
    assert _sha(source) == before
    assert dest.exists()
    assert plan["can_repair"] is True
    assert plan["threads"][0]["classification"] == "REPAIRABLE"
    assert plan["threads"][0]["allowlist_add"] == [["threadferry.graph_cases", "Payload"]]
    assert Path(plan["plan_path"]).exists()
    with pytest.raises(ValueError):
        repair_sqlite_copy(source, source, TARGET_ATTR)


def test_repair_clean_dict_not_repairable(tmp_path: Path) -> None:
    source = write_db(tmp_path / "dict.sqlite", dict_blob())
    plan = repair_sqlite_copy(source, tmp_path / "copy.sqlite", TARGET_ATTR)
    assert plan["can_repair"] is False
    assert plan["threads"][0]["classification"] == "SAFE"


def test_cli_scan_and_repair(tmp_path: Path, capsys) -> None:
    source = write_db(tmp_path / "cli.sqlite")
    spec_path = tmp_path / "spec.json"
    spec_path.write_text(json.dumps(TARGET_ATTR), encoding="utf-8")
    assert cli_main(["version"]) == 0
    assert capsys.readouterr().out.strip() == "0.1.0"
    assert cli_main(["scan", "--db", str(source), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["thread_count"] == 1
    assert payload["threads"][0]["paused_nodes"] == ["review"]
    assert cli_main(["scan", "--db", str(source), "--target-spec", str(spec_path), "--json"]) == 0
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["threads"][0]["classification"] == "REPAIRABLE"
    out = tmp_path / "out.sqlite"
    assert cli_main(["repair", "--db", str(source), "--out", str(out), "--target-spec", str(spec_path)]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["can_repair"] is True
    assert cli_main(["scan", "--db", str(tmp_path / "missing.sqlite")]) == 2
