# AGENTS.md — threadferry

## Project

Classify and repair paused LangGraph threads across version upgrades using
read-only SQLite/PostgreSQL checkpoint scans, target-spec static classification,
and copy-only repair plans. Public repo `openbenchwork/threadferry` (Apache-2.0),
Python 3.12.13.

## Rules

- Work only in this repo. CPU-only; no model weights/paid APIs/secrets/public
  listeners. Source DBs are never modified: SQLite opened `mode=ro&immutable=1`;
  PG session read-only; repair writes a new copy + plan sidecar.
- Pre-registered gate is `GATE.md` (copied from batch-10-selected). Never weaken
  S1–S6/K1–K2. Reports must come from real runs; `check_gate.py` recomputes rows
  and fails closed.
- Keep reports path-free; persistent envs/DBs/temp logs live under ignored
  `.runtime/`. Pinned worker envs e0–e3 (`5.3` etc: langgraph 0.6.11/1.0.7/
  1.2.9/1.3.6) created by `experiments/setup_venvs.sh`; PG backend uses
  `postgres:18-bookworm` on loopback with cleanup in `finally`. Strip PG18
  random `\restrict`/`\unrestrict` lines before hashing dumps.
- Keep SQLite/PostgreSQL scanning read-only and bounded; no Docker containers left.

## Commands

```bash
uv sync --locked --extra dev
uv run ruff check .
uv run pytest -q -m "not live"          # 16 offline tests
uv run --extra probe pytest -q -m live   # 2 live tests
uv run --extra probe pytest -q           # 18 tests
uv run python experiments/check_gate.py --check
uv build

# Full evidence (needs pinned venvs + postgres:18-bookworm image):
bash experiments/setup_venvs.sh
uv run python experiments/build_fixtures.py
uv run python experiments/run_repro.py
uv run python experiments/run_classification.py
uv run python experiments/run_repairs.py
uv run python experiments/run_backends.py
uv run python experiments/run_scan.py
uv run python experiments/check_gate.py
uv run python experiments/check_gate.py --check
```

## Snapshot

S1 216 threads / 9 change types / 4 pairs, accuracy 1.0; baseline load recall
24/90=26.7% (<95% kill). S2 #7695 on langgraph 1.2.9/checkpoint 4.1.1 and
strict-mode silent change both reproduced. S3 0/126 safe false alarms. S4
18/18 repairable repaired, 0 false claims. S5 SQLite sha256 + PG dump hash
unchanged. S6 10,000 checkpoints in 0.2s / 71,888 KiB RSS. K1–K2 clear.
CI main/tag evidence tracked in workspace ledger after release.
