# Methodology

## Question

When a LangGraph deployment is upgraded, which paused threads can safely resume, which can be repaired by adding serializer allowlist entries, and which are broken by graph/schema/corruption changes? The tool must inspect SQLite and PostgreSQL checkpoint databases read-only, classify threads accurately against actual resume results across multiple LangGraph versions, reproduce known serializer failures, repair repairable threads on copies without false claims, leave source DBs unchanged, and scan 10k checkpoints within time/memory bounds.

## Pinned environments and stub graphs

- `experiments/setup_venvs.sh` creates four isolated `.runtime/venvs/e0..e3` with pinned packages:
  - e0: langgraph 0.6.11, checkpoint 2.1.2, sqlite 2.0.11, postgres 2.0.11;
  - e1: 1.0.7 / 3.0.1 / 3.0.1 / 3.0.1;
  - e2: 1.2.9 / 4.1.1 / 3.0.3 / 3.0.3;
  - e3: 1.3.6 / 4.4.2 / 3.2.0 / 3.2.0;
  - pydantic 2.14.4 in all.
- `src/threadferry/graph_cases.py` defines tiny stub graphs: state with `payload` (Pydantic `Payload` or dict), `note`, `count`; nodes `prepare → review (interrupt) → finish`; variants for extra channel, renamed required channel (`summary`), removed paused node, dict-access consumer, and the #7695 repro (`populate → suspend`, `UserModel` in state).
- `experiments/worker.py` runs inside a pinned venv and supports `create` (invoke until interrupt, write SQLite DB), `resume` (compile target graph, invoke `Command(resume='yes')`, require final note `done:alpha:7`), `baseline` (default `SqliteSaver.get_tuple` + access `checkpoint["channel_values"]`; exception counts as caught), and `repro` (`7695` and `strict_silent`).

## Change-type matrix (S1/S3)

`experiments/build_fixtures.py` generates `fixtures/cases.json`: 216 cases = 9 change types × 4 version pairs × 6 seeds. Pairs: `p1=e0→e1`, `p2=e0→e2`, `p3=e1→e2`, `p4=e2→e3`. Each case carries an app-level target spec (nodes, required channels, serializer block/allowlist behavior, payload access style), not a ground-truth label.

Change types and actual outcomes (verified by real workers):

| Change type | Target graph/serializer | Actual outcome | Predicted |
|---|---|---|---|
| `identity` | same graph, default serializer | resume OK | SAFE |
| `extra` | extra optional state channel | resume OK | SAFE |
| `dict_payload` | dict payload state | resume OK | SAFE |
| `allowlist_present` | target e2/e3 explicit allowlist includes Payload/Attachment; e0/e1 default | resume OK | SAFE |
| `missing_allowlist` | e2/e3 empty/unlisted allowlist + attr node; e0/e1 default | broken in p2–p4 (18), OK in p1 (6) | SAFE or REPAIRABLE |
| `field_missing` | target requires `summary` channel, old has `note` | KeyError / failure | BROKEN |
| `removed_node` | target graph has no `review`; old paused at review | resume output not done (failure) | BROKEN |
| `strict_dict_node` | e2/e3 unlisted payload becomes dict, node accepts dict; e0/e1 model object | resume OK | SAFE |
| `corrupt_blob` | latest checkpoint blob replaced with invalid payload | resume fails; baseline catches corrupt | BROKEN |

`run_classification.py` creates source DBs in old envs (seed-specific initial note), corrupts designated blobs, copies DBs for resume/baseline, runs target workers grouped by env, scans original source DBs read-only, and classifies from target spec + scan summary. Classification accuracy is predicted-unsafe (`REPAIRABLE`/`BROKEN`) vs actual `not actual_resume_ok`; observed 216/216 (100%), 9 types, 4 pairs. Safe changes in `controls.json` are the 126 actual-safe rows; false alarm if predicted != SAFE (observed 0/126 = 0%).

Baseline load recall = number of actual failure rows where `baseline_caught` / actual failures = 24/90 = 26.67% (only corrupt blob load errors are caught; resume-time schema/node failures and silent type changes are not). K2 triggers if baseline recall >=95%; observed 26.67%.

## Reproductions (S2)

`run_repro.py` runs worker `repro` in e2 (langgraph 1.2.9, checkpoint 4.1.1):

- **#7695**: async `AsyncSqliteSaver`, graph `populate → suspend` with `UserModel(value=100,label='test_label')` stored then interrupted; serializer allowlist includes only `FrameworkInterrupt`. `aget_state` shows payload as dict; resume node accesses `state["payload"].label` and raises `AttributeError: 'dict' object has no attribute 'label'`. Control with allowlist including `UserModel` resumes cleanly.
- **Strict-mode silent change**: `JsonPlusSerializer(allowed_msgpack_modules=[])` dumps/loads `UserModel`; load does not raise but returns `dict` ("Blocked deserialization..." logged). Control with allowlist returns `UserModel`.

Gate requires both reproduced and #7695 versions exactly 1.2.9/4.1.1; K1 triggers if either fails.

## Repair (S4)

`run_repairs.py` selects all cases predicted `REPAIRABLE` (18 missing-allowlist cases in e2/e3 targets). For each, `repair_sqlite_copy` copies source DB to `.runtime/cases/<id>/repaired.sqlite` and writes a plan sidecar with `allowlist_add` (e.g. `[["threadferry.graph_cases","Payload"]]`). A fresh copy is then resumed in the target env with `JsonPlusSerializer(allowed_msgpack_modules=<plan allowlist>)`. A case counts repaired only if actual resume returns `done:alpha:7`; `claimed_repaired` comes from the repair plan (`can_repair`), so false claims = plan-claimed but actual-not-resumed. Observed 18/18 (100%) verified, 0 false claims; sources unchanged.

## Source DB unchanged (S5)

`run_backends.py`:

- **SQLite**: source `p2-missing_allowlist-00/source.sqlite`; sha256 before, read-only scan (`mode=ro&immutable=1`), repair copy to new file, sha256 after; requires digest equality and scan ok.
- **PostgreSQL**: starts `postgres:18-bookworm` container (`--rm`, loopback port, DB `threadferry`), creates `checkpoints`/`writes` tables matching SQLite schema, copies rows from the SQLite source, computes `pg_dump --no-owner --no-privileges` hash before/after stripping random PG18 `\restrict`/`\unrestrict` meta-token lines (only volatile tokens are removed; data/DDL lines remain), scans via read-only session (`SET SESSION CHARACTERISTICS AS TRANSACTION READ ONLY`), also exports PG rows to a SQLite copy and repairs that copy. Container removed in `finally`. Observed identical hashes and scan parity; image pinned by ID `sha256:d010eedf...c0bc`.

Gate requires both backends unchanged and scans ok.

## 10,000-checkpoint scan (S6)

`run_scan.py` builds `.runtime/scan10k.sqlite` by duplicating a real checkpoint row into 10,000 unique threads/checkpoints (same valid blob) and runs `threadferry scan --db .runtime/scan10k.sqlite --json` under `/usr/bin/time -v`. Parses wall time/max RSS/exit status, sanitizes the log to `reports/scan_time_v.log` (project root replaced), verifies thread/checkpoint counts = 10,000, and checks limits 600 s / 2,097,152 KiB. Observed 0.2 s, 71,888 KiB, exit 0.

## Gate evaluation and limitations

`experiments/check_gate.py` recomputes all criteria from report rows (accuracy, baseline recall, safe false alarms, repair rate/false claims, backend hashes, scan limits and time-log values), writes `reports/gate.json` with evidence SHA-256s, and supports `--check`. Missing/tampered reports fail closed. Kills: K1 not both reproductions/versions; K2 baseline recall >=95%.

Limitations: tiny stub graphs only; target manifest is required (no arbitrary graph introspection); repair is limited to serializer-allowlist sidecar for missing Pydantic allowlist (does not auto-fix renamed/removed state fields or missing nodes); four pinned version pairs; PostgreSQL 18 local container only; no async/PostgresSaver-specific table variants beyond standard `checkpoints`/`writes`; no weights/paid APIs.
