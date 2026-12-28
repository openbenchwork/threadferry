#!/usr/bin/env bash
# Create pinned LangGraph environments e0-e3 under ignored .runtime/venvs/.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT/.runtime/venvs"
install_env() {
  local name="$1" lg="$2" ck="$3" sql="$4" pg="$5"
  local venv="$ROOT/.runtime/venvs/$name"
  if [ ! -x "$venv/bin/python" ]; then
    uv venv --python 3.12 "$venv"
  fi
  uv pip install --python "$venv/bin/python" \
    "langgraph==$lg" "langgraph-checkpoint==$ck" \
    "langgraph-checkpoint-sqlite==$sql" "langgraph-checkpoint-postgres==$pg" \
    "pydantic==2.14.4"
}
install_env e0 0.6.11 2.1.2 2.0.11 2.0.11
install_env e1 1.0.7 3.0.1 3.0.1 3.0.1
install_env e2 1.2.9 4.1.1 3.0.3 3.0.3
install_env e3 1.3.6 4.4.2 3.2.0 3.2.0
echo "pinned LangGraph environments ready under $ROOT/.runtime/venvs"
