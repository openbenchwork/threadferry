# Changelog

## [0.1.0] - 2026-12-28

Initial public release.

### Added

- Read-only SQLite (`mode=ro&immutable=1`) and PostgreSQL (read-only session)
  checkpoint scanners parsing `checkpoints`/`writes` msgpack blobs, channels,
  paused `branch:to:` nodes, typed Pydantic object identities, and corruption.
- Target-spec static classifier (`SAFE`/`REPAIRABLE`/`BROKEN`) using target
  nodes, required channels, serializer allowlist blocking, and payload access.
- Copy-only SQLite repair (`repair_sqlite_copy`) with serializer-allowlist plan
  sidecar; source DB untouched.
- CLI `threadferry scan|repair|version` and Python API.
- Pinned LangGraph environments e0–e3 (0.6.11/1.0.7/1.2.9/1.3.6 with matching
  checkpoint/sqlite/postgres packages) and tiny stub graphs/Pydantic models.
- 216-case real-thread evidence matrix (9 change types × 4 version pairs × 6
  seeds) with actual cross-version resume results: 100% classification accuracy;
  baseline load recall 24/90 (26.7%).
- Reproductions: #7695 on langgraph 1.2.9/checkpoint 4.1.1 and strict-mode
  silent change (blocked Pydantic type loads as dict without raising).
- Repair verification: 18/18 repairable threads resumed on copies with 0 false
  claims; source unchanged on SQLite sha256 and PostgreSQL dump hash.
- 10,000-checkpoint scan benchmark: 0.2s / 71,888 KiB peak RSS.
- 18 tests (16 offline + 2 live), docs, Makefile, setup script, CI.
