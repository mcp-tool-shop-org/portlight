#!/usr/bin/env bash
# Portlight verify script — test + lint + build in one command
set -e

echo "=== Portlight Verify ==="

echo ""
echo "--- Tests ---"
python -m pytest -W error tests/ -q

echo ""
echo "--- Lint ---"
python -m ruff check src/ tests/ fuzz/

echo ""
echo "--- Build ---"
if command -v uv >/dev/null 2>&1; then
  rm -rf dist
  uv build
else
  python -m build --wheel --sdist
fi

echo ""
echo "--- Smoke test (installed wheel) ---"
shopt -s nullglob
wheels=(dist/*.whl)
if (( ${#wheels[@]} != 1 )); then
  echo "ERROR: expected exactly one wheel in dist/, found ${#wheels[@]}" >&2
  ls -la dist/ >&2 || true
  exit 1
fi
# Extract the built wheel archive directly rather than running unpinned pip install.
SMOKE_DIR="$(mktemp -d)"
python -m zipfile -e "${wheels[0]}" "$SMOKE_DIR"
PYTHONPATH="$SMOKE_DIR${PYTHONPATH:+:$PYTHONPATH}" python -c "from portlight.app.cli import app; print('CLI entrypoint: OK')"
PYTHONPATH="$SMOKE_DIR${PYTHONPATH:+:$PYTHONPATH}" python -c "from portlight.stress.invariants import check_all_invariants; print('Stress module: OK')"
PYTHONPATH="$SMOKE_DIR${PYTHONPATH:+:$PYTHONPATH}" python -c "from portlight.balance.runner import run_balance_simulation; print('Balance module: OK')"

echo ""
echo "=== All checks passed ==="
