#!/usr/bin/env bash
# Run the whole stack in Docker for local testing: development mode, mock
# events, a known Admin. Rebuilds from the checkout it is run in.
# Usage: scripts/dev-up.sh          start (or rebuild) it and print the addresses
#        scripts/dev-up.sh --down   stop it and discard its data
# It has its own containers, volumes and ports, and ignores deploy/.env, so it
# never touches a stack started from deploy/. Only this computer can reach it.
set -euo pipefail

cd "$(dirname "$0")/../deploy"

if ! docker info >/dev/null 2>&1; then
  echo "Docker is not running. Start Docker Desktop, then run this again." >&2
  exit 1
fi

api=http://localhost:8101
app=http://localhost:8100

export ENV=development
export API_PORT=127.0.0.1:8101 FRONTEND_PORT=127.0.0.1:8100
export API_URL="$api" APP_URL="$app" CORS_ORIGINS=
export MONGO_USER=dev MONGO_PASSWORD=dev REDIS_PASSWORD=dev
export INITIAL_ADMIN_USERNAME=admin INITIAL_ADMIN_PASSWORD=localdev
# Any fixed Fernet key will do, so saved booking credentials survive a restart
SECRETS_KEY="$(printf dev | openssl dgst -sha256 -binary | openssl base64 | tr '+/' '-_')"
export SECRETS_KEY

compose=(docker compose --project-name tapnswitch-dev --env-file /dev/null)

if [ "${1:-}" = "--down" ]; then
  exec "${compose[@]}" down --volumes
fi

api_logs() {
  echo "The API's last log lines:" >&2
  "${compose[@]}" logs --tail 40 api >&2
}

# Waits for the API to be healthy, and fails if it never is
if ! "${compose[@]}" up --detach --build; then
  api_logs
  exit 1
fi

for _ in $(seq 60); do
  if curl -fsS "$api/healthz" >/dev/null 2>&1 && curl -fsS "$app" >/dev/null 2>&1; then
    echo "App:         $app"
    echo "Admin panel: $api/admin/"
    echo "Sign in to either as admin / localdev"
    exit 0
  fi
  sleep 1
done

echo "The stack did not answer within 60 seconds." >&2
api_logs
exit 1
