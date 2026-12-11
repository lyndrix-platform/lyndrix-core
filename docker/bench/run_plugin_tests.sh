#!/bin/bash
# Runs inside the bench's `tester` container (see compose.yml): the plugin checkout is
# mounted read-only at /src and copied to /work/plugin, so pytest caches, __pycache__
# and test artefacts never land in the developer's checkout.
set -euo pipefail

mkdir -p /work/plugin
tar -C /src --exclude=./.git --exclude=./node_modules --exclude=./vendor --exclude='*/__pycache__' \
    --exclude=./.pytest_cache -cf - . | tar -C /work/plugin -xf -
cd /work/plugin

# Test tooling the core image does not ship, plus the plugin's runtime requirements
# (what the core would vendor on install). BENCH_TEST_PIP adds more (space separated).
want=(pytest pytest-asyncio httpx)
if [ -n "${BENCH_TEST_PIP:-}" ]; then
    read -r -a extra <<<"$BENCH_TEST_PIP"
    want+=("${extra[@]}")
fi
pip_args=(--quiet --disable-pip-version-check --root-user-action=ignore)
python3 -m pip install "${pip_args[@]}" "${want[@]}"
if [ -f requirements.txt ] && grep -qvE '^\s*(#|$)' requirements.txt; then
    python3 -m pip install "${pip_args[@]}" -r requirements.txt
fi

# Import order: `core.services` must be imported before `core.api` (circular import
# otherwise). A tiny pytest plugin, loaded before any conftest/test module, does that so a
# plugin suite needs no hint of its own. Best effort: a failure shows up in the suite.
mkdir -p /tmp/bench-preload
cat >/tmp/bench-preload/bench_preload.py <<'PY'
try:
    import core.services  # noqa: F401
except Exception as exc:  # pragma: no cover - reported, the suite decides
    import sys
    print(f"bench-test: preloading core.services failed: {exc!r}", file=sys.stderr)
PY
export PYTHONPATH="/tmp/bench-preload${PYTHONPATH:+:$PYTHONPATH}"

echo "bench-test: core $(python3 -c 'import sys; sys.path.insert(0, "/app"); import core.services; from core.api import __api_version__ as v; print("API", v)' 2>/dev/null || echo '?'), plugin copy in /work/plugin, single mode"
exec python3 -m pytest -p bench_preload -p no:cacheprovider "$@"
