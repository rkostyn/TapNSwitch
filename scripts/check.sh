#!/usr/bin/env bash
# Run every check CI runs (.github/workflows/ci.yml; keep the two in step).
# Usage: scripts/check.sh [base-ref]   base-ref is for the glossary check (default: origin/main)
# Prints one line a step, and a step's output only when it fails. Every step
# runs; exits 1 if any failed. The MongoDB tests get a throwaway container,
# or use TEST_MONGODB_URI if it is set.
# Building the two images needs Docker either way.
set -uo pipefail

root="$(cd "$(dirname "$0")/.." && pwd)"
base="${1:-origin/main}"
python="$root/api/venv/bin/python"
log="$(mktemp)"
mongo=""
failed=()

cleanup() {
  rm -f "$log"
  if [ -n "$mongo" ]; then docker rm --force --volumes "$mongo" >/dev/null 2>&1; fi
}
trap cleanup EXIT
trap 'exit 130' INT TERM

fail() {
  echo "FAIL  $1"
  failed+=("$1")
}

# step <name> <directory> <command...>
step() {
  local name="$1" dir="$2"
  shift 2
  if (cd "$root/$dir" && "$@") >"$log" 2>&1; then
    echo "ok    $name"
  else
    fail "$name"
    sed 's/^/      /' "$log"
  fi
}

start_mongo() {
  local port
  mongo="$(docker run --detach --publish 127.0.0.1::27017 mongo:8.0)" || return 1
  for _ in $(seq 30); do
    if docker exec "$mongo" mongosh --quiet --eval 'db.runCommand({ping: 1}).ok' >/dev/null 2>&1; then
      port="$(docker port "$mongo" 27017/tcp | head -n 1)"
      export TEST_MONGODB_URI="mongodb://$port"
      return 0
    fi
    sleep 1
  done
  echo "MongoDB did not answer within 30 seconds"
  return 1
}

no_test_imports_another() {
  ! grep -rnE '^ *(from app\.tests\.test_|from app\.tests import .*test_|import app\.tests\.test_)' app/tests
}

for needed in api/venv app/node_modules; do
  if [ ! -e "$root/$needed" ]; then
    echo "$needed is missing. In a worktree, run scripts/worktree-setup.sh; otherwise install it first." >&2
    exit 1
  fi
done

# The Node in .nvmrc, when nvm has it, whatever the shell's default is
for bin in "${NVM_DIR:-$HOME/.nvm}/versions/node/v$(cat "$root/.nvmrc")".*/bin; do
  if [ -d "$bin" ]; then PATH="$bin:$PATH"; fi
done

step "glossary" . "$python" scripts/check-glossary.py "$base"
step "glossary check tests" . "$python" -m pytest -q scripts/tests
step "splash page tests" . "$python" -m pytest -q site/tests
step "API lint" api "$python" -m ruff check .
step "no API test file imports another" api no_test_imports_another
if [ -z "${TEST_MONGODB_URI:-}" ] && ! start_mongo >"$log" 2>&1; then
  fail "MongoDB for the API tests marked mongo (is Docker running?)"
  sed 's/^/      /' "$log"
fi
step "API tests" api "$python" -m pytest -q
step "app lint" app npm run lint
step "app tests" app npm run test
step "app type check and build" app npm run build
# Build cache only: leaves no image behind
step "API image" . docker build --output type=cacheonly api
step "app image" . docker build --output type=cacheonly app

if [ ${#failed[@]} -gt 0 ]; then
  echo "${#failed[@]} failed"
  exit 1
fi
echo "All checks passed"
