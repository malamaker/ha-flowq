#!/usr/bin/env bash
# Everything CI runs, runnable on a machine without Python 3.14.
#
# Home Assistant's test plugin needs Python 3.14 or newer. When this host's
# python3 is older, the Python half runs inside a throwaway python:3.14-slim
# container that removes itself when it exits; nothing is installed on the host.
# The guard half (bash and git) always runs on the host.
#
#   tools/check.sh            # guard, then lint and tests
#   HA_FLOWQ_NO_DOCKER=1 tools/check.sh   # never fall back to a container
set -euo pipefail

cd "$(dirname "$0")/.."
REQUIRED="3.14"
IMAGE="python:3.14-slim"

python_ok() {
  "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 14) else 1)' 2>/dev/null
}

python_half() {
  local py="$1" venv=".venv"
  local stamp
  stamp="$(sha256sum requirements_test.txt | cut -c1-16)"
  if [ ! -x "$venv/bin/python" ] || [ "$(cat "$venv/.stamp" 2>/dev/null)" != "$stamp" ]; then
    echo "== installing dev dependencies into $venv (first run takes a few minutes)"
    "$py" -m venv --clear "$venv"
    "$venv/bin/pip" install -q --disable-pip-version-check -r requirements_test.txt
    echo "$stamp" > "$venv/.stamp"
  fi
  echo "== $("$venv/bin/python" --version)"
  echo "== ruff"
  "$venv/bin/ruff" format --check .
  "$venv/bin/ruff" check .
  echo "== pytest"
  # config_flow.py full branch coverage, every other module above 95%.
  "$venv/bin/python" -m pytest -q -p no:cacheprovider \
    --cov=custom_components.flowq --cov-branch --cov-report=term-missing:skip-covered \
    --cov-report=json:.cache/coverage.json
  "$venv/bin/python" tools/coverage_gate.py .cache/coverage.json
}

if [ "${1:-}" = "--python-only" ]; then
  python_half python3
  exit 0
fi

echo "== guard"
bash tools/leak-check.sh
bash tools/test-guard.sh

for candidate in python3.14 python3; do
  if command -v "$candidate" >/dev/null && python_ok "$candidate"; then
    python_half "$candidate"
    exit 0
  fi
done

found="$(python3 --version 2>&1 || echo 'no python3')"
if [ -z "${HA_FLOWQ_NO_DOCKER:-}" ] && command -v docker >/dev/null; then
  echo "== $found here; running lint and tests in $IMAGE"
  # The venv lives in the repository (.venv, git-ignored) so later runs reuse it.
  docker run --rm --name "e2e-haflowq-check-$$" \
    --user "$(id -u):$(id -g)" \
    -e HOME=/work/.cache/home \
    -v "$PWD":/work -w /work \
    "$IMAGE" bash tools/check.sh --python-only
  exit 0
fi

echo "error: the tests need Python ${REQUIRED} or newer (found: ${found})." >&2
echo "Install Python ${REQUIRED}, or install Docker and re-run: the check then" >&2
echo "runs in a throwaway ${IMAGE} container. See CONTRIBUTING.md." >&2
exit 2
