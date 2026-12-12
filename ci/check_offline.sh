#!/usr/bin/env bash
# Run from the repository root in an isolated job with a populated uv cache.
set -euo pipefail
export UV_OFFLINE=1 UV_NO_CONFIG=1 UV_PYTHON_DOWNLOADS=never
work=$(mktemp -d)
trap 'rm -r -- "$work"' EXIT
mkdir "$work/src"
git archive --format=tar HEAD | tar -xf - -C "$work/src"
cd "$work/src"
uv venv --python "${TEST_PYTHON:-3.13.18}" "$work/venv"
python="$work/venv/bin/python"
uv pip install --python "$python" --require-hashes --only-binary=:all: -r requirements.lock
uv build --python "$python" --no-build-isolation --out-dir "$work/dist"
"$python" -IB tests/check_distribution.py "$work/dist"
uv pip install --python "$python" --no-deps "$work"/dist/*.whl
uv pip check --python "$python"
cd "$work"
for suite in project_compatibility project_layout requirements release_candidate; do
  test -s "$work/src/tests/test_$suite.py"
  "$python" -IB -m unittest discover -s "$work/src/tests" -p "test_$suite.py" -v
done
