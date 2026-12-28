.PHONY: setup-venvs fixtures gate test test-offline test-live build

setup-venvs:
	bash experiments/setup_venvs.sh

fixtures:
	uv run python experiments/build_fixtures.py

gate:
	uv run python experiments/build_fixtures.py
	uv run python experiments/run_repro.py
	uv run python experiments/run_classification.py
	uv run python experiments/run_repairs.py
	uv run python experiments/run_backends.py
	uv run python experiments/run_scan.py
	uv run python experiments/check_gate.py
	uv run python experiments/check_gate.py --check

test:
	uv run --extra probe pytest -q

test-offline:
	uv run pytest -q -m "not live"

test-live:
	uv run --extra probe pytest -q -m live

build:
	uv build
