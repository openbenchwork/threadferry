"""Offline tests for checked-in evidence and pre-registered threadferry gate."""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path
from types import ModuleType

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "reports"
EVIDENCE = [
    "classification.json",
    "repro.json",
    "controls.json",
    "repairs.json",
    "backends.json",
    "perf.json",
    "scan_time_v.log",
]


def _load_gate_module() -> ModuleType:
    path = ROOT / "experiments" / "check_gate.py"
    spec = importlib.util.spec_from_file_location("threadferry_check_gate", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _copy_reports(tmp_path: Path) -> None:
    tmp_path.mkdir(parents=True, exist_ok=True)
    for name in EVIDENCE + ["gate.json"]:
        shutil.copy2(REPORTS / name, tmp_path / name)


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def test_gate_fresh_and_passed() -> None:
    module = _load_gate_module()
    gate = module.build_gate()
    assert module.render_gate(gate) == (REPORTS / "gate.json").read_text(encoding="utf-8")
    assert gate["gate_passed"] is True
    assert gate["all_success_passed"] is True
    assert gate["kill_triggered"] is False
    assert all(c["passed"] for c in gate["criteria"])
    assert all(not k["triggered"] for k in gate["kill_criteria"])
    assert module.main(["--check"]) == 0


def test_reports_present_and_path_free() -> None:
    for name in EVIDENCE + ["gate.json"]:
        path = REPORTS / name
        assert path.is_file(), name
        text = path.read_text(encoding="utf-8")
        assert "/home/" not in text
        assert "/workspaces/" not in text
        assert 0 < len(text)


def test_tampered_classification_fails_s1(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    _copy_reports(tmp_path)
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    data = _read(tmp_path / "classification.json")
    wrong = 0
    for row in data["rows"]:
        if row["actual_resume_ok"] and wrong < 20:
            row["predicted_class"] = "BROKEN"
            wrong += 1
    _write(tmp_path / "classification.json", data)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    crit = {c["id"]: c for c in gate["criteria"]}
    assert crit["S1"]["passed"] is False


def test_tampered_repro_fails_s2_and_k1(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    _copy_reports(tmp_path)
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    repro = _read(tmp_path / "repro.json")
    repro["repro_7695"]["reproduced"] = False
    _write(tmp_path / "repro.json", repro)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    crit = {c["id"]: c for c in gate["criteria"]}
    kills = {k["id"]: k for k in gate["kill_criteria"]}
    assert crit["S2"]["passed"] is False
    assert kills["K1"]["triggered"] is True


def test_high_baseline_recall_triggers_k2(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    _copy_reports(tmp_path)
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    data = _read(tmp_path / "classification.json")
    for row in data["rows"]:
        if not row["actual_resume_ok"]:
            row["baseline_caught"] = True
    _write(tmp_path / "classification.json", data)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    kills = {k["id"]: k for k in gate["kill_criteria"]}
    assert kills["K2"]["triggered"] is True
    assert kills["K2"]["observed"]["baseline_recall"] == 1.0


def test_tampered_controls_fails_s3(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    _copy_reports(tmp_path)
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    controls = _read(tmp_path / "controls.json")
    for row in controls["cases"][:5]:
        row["predicted_class"] = "BROKEN"
    controls["controls"]["false_positives"] = 5
    controls["controls"]["false_positive_rate"] = 5 / len(controls["cases"])
    _write(tmp_path / "controls.json", controls)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    crit = {c["id"]: c for c in gate["criteria"]}
    assert crit["S3"]["passed"] is False


def test_tampered_repairs_fails_s4(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    _copy_reports(tmp_path)
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    repairs = _read(tmp_path / "repairs.json")
    repairs["rows"][0]["actual_resume_ok"] = False
    _write(tmp_path / "repairs.json", repairs)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    crit = {c["id"]: c for c in gate["criteria"]}
    assert crit["S4"]["passed"] is False


def test_tampered_backends_fails_s5(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    _copy_reports(tmp_path)
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    backends = _read(tmp_path / "backends.json")
    backends["postgresql"]["dump_sha256_after"] = "0" * 64
    _write(tmp_path / "backends.json", backends)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    crit = {c["id"]: c for c in gate["criteria"]}
    assert crit["S5"]["passed"] is False


def test_tampered_perf_fails_s6(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    _copy_reports(tmp_path)
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    perf = _read(tmp_path / "perf.json")
    perf["scan"]["wall_s"] = 601.0
    _write(tmp_path / "perf.json", perf)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    crit = {c["id"]: c for c in gate["criteria"]}
    assert crit["S6"]["passed"] is False


def test_missing_reports_fail_closed(tmp_path: Path, monkeypatch) -> None:
    module = _load_gate_module()
    monkeypatch.setattr(module, "REPORTS", tmp_path)
    gate = module.build_gate()
    assert gate["gate_passed"] is False
    assert gate["kill_triggered"] is True
    assert all(not c["passed"] for c in gate["criteria"])
