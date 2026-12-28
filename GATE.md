# Pre-registered gate — threadferry

Copied verbatim from `proposals/batch-10-selected.md` (batch 10, project 97)
before implementation. Criteria are not weakened.

## Success criteria

- **S1**: classify >=95% of 200+ threads correctly across 8+ change types and 4+ version pairs (accuracy against actual resume results).
- **S2**: reproduce #7695 on langgraph 1.2.9 with checkpoint 4.1.1, and strict-mode silent change.
- **S3**: <=2% false alarms on 50+ safe changes.
- **S4**: repair >=80% of threads labelled repairable with 0 false "repaired" claims.
- **S5**: source DB unchanged on both backends (SQLite sha256 and PostgreSQL dump hash before/after).
- **S6**: scan 10,000 checkpoints in <=10 min and <=2 GB.

## Kill criteria

- **K1**: either reproduction (#7695 or strict-mode silent change) fails.
- **K2**: simply loading each thread in new env already catches >=95% failures (`baseline.recall`).

## Scope constraints

- Copies only; SQLite + PostgreSQL local/loopback pinned; stub tools; no model weights/paid APIs.
- Checked by `uv run python experiments/check_gate.py`, which emits `reports/gate.json`.
