"""Shared helpers for threadferry experiments."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

RUNTIME = ROOT / ".runtime"
REPORTS = ROOT / "reports"
FIXTURES = ROOT / "fixtures"
TMP = RUNTIME / "tmp"
CASES = RUNTIME / "cases"
ENVS = {"e0": "e0", "e1": "e1", "e2": "e2", "e3": "e3"}


def env_python(env: str) -> Path:
    path = RUNTIME / "venvs" / ENVS[env] / "bin" / "python"
    if not path.exists():
        raise FileNotFoundError(f"missing pinned venv {path}; run experiments/setup_venvs.sh")
    return path


def read_fixture(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def write_report(name: str, payload: Any) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    path = REPORTS / name
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return path


def run_worker(env: str, mode: str, tasks: list[dict], tag: str, timeout: int = 600) -> list[dict]:
    TMP.mkdir(parents=True, exist_ok=True)
    tp = TMP / f"{tag}.tasks.json"
    op = TMP / f"{tag}.out.json"
    tp.write_text(json.dumps({"mode": mode, "tasks": tasks}), encoding="utf-8")
    e = dict(os.environ)
    e["PYTHONDONTWRITEBYTECODE"] = "1"
    e["PYTHONPATH"] = str(SRC)
    proc = subprocess.run(
        [str(env_python(env)), str(ROOT / "experiments" / "worker.py"), str(tp), str(op)],
        cwd=str(ROOT),
        env=e,
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(
            f"worker {mode} {env} rc={proc.returncode}: {proc.stderr[-500:]}"
        )
    return list(json.loads(op.read_text(encoding="utf-8"))["results"])


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()
