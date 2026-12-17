#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT_DIR"

if [[ -x ".venv/bin/ruff" ]]; then
  RUFF=".venv/bin/ruff"
  MYPY=".venv/bin/mypy"
  PYTEST=".venv/bin/pytest"
else
  RUFF="ruff"
  MYPY="mypy"
  PYTEST="pytest"
fi

echo "==> ruff check"
"$RUFF" check .

echo "==> ruff format --check"
"$RUFF" format --check .

echo "==> mypy"
"$MYPY" src tests

echo "==> pytest (unit)"
"$PYTEST" -v -m "not integration"
