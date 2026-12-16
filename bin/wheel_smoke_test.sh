#!/usr/bin/env bash
# Build the wheel, install it into a clean venv the way a downstream project would, and
# check its contents and imports with bin/check_wheel.py.
#
# Dependency versions come from uv.lock, so the result does not depend on what PyPI
# published since the last lock.
#
# Usage: bin/wheel_smoke_test.sh
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$repo"

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

uv build --out-dir "$work/dist"
uv export --frozen --no-dev --no-emit-project --no-hashes --quiet --output-file "$work/constraints.txt"
uv venv --quiet "$work/venv"
uv pip install --quiet --python "$work/venv" --constraint "$work/constraints.txt" "$work"/dist/*.whl

"$work/venv/bin/python" -I bin/check_wheel.py "$repo"
