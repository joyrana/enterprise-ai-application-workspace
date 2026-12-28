#!/usr/bin/env bash
# Starts the production Compose file from nothing and checks what a visitor and an attacker see.
set -euo pipefail
cd "$(dirname "$0")/../.."
export POSTGRES_PASSWORD=ci0admin APP_DB_PASSWORD=ci0app OIDC_ISSUER=https://login.example.com \
  OIDC_AUDIENCE=workspace-api OIDC_WEB_CLIENT_ID=web CSP_IDENTITY=https://login.example.com
compose() { docker compose -f deploy/compose.yml "$@"; }
trap 'status=$?; [[ $status -eq 0 ]] || compose logs --tail 60; compose down -v >/dev/null 2>&1; exit $status' EXIT
compose up -d --wait api web
base=http://127.0.0.1:8080
expect() { # expect <what> <wanted> <actual>
  [[ "$2" == "$3" ]] || { echo "::error title=compose smoke::$1: wanted '$2', got '$3'"; exit 1; }
  echo "ok: $1"
}
code() { curl -s -o /dev/null -w '%{http_code}' "$@"; }
expect "the page loads" 200 "$(code --retry 15 --retry-delay 1 --retry-all-errors $base/)" # the port opens a moment later
expect "deep links load" 200 "$(code $base/projects/x/code)"
expect "missing assets are 404" 404 "$(code $base/assets/none.js)"
cache() { curl -sD - -o /dev/null "$1" | tr -d '\r' | grep -i '^cache-control:' | tr '[:upper:]' '[:lower:]'; }
expect "API answers are never cached" "cache-control: no-store" "$(cache $base/api/v1/auth/config)"
expect "the page is checked for updates" "cache-control: no-cache" "$(cache $base/)"
asset="$(curl -s $base/ | grep -o '/assets/[^"]*\.js' | head -1)"
expect "hashed files are cached" "cache-control: public, max-age=31536000, immutable" "$(cache "$base$asset")"
expect "sign-in is configured" oidc "$(curl -s $base/api/v1/auth/config | python3 -c 'import json,sys; print(json.load(sys.stdin)["mode"])')"
expect "forged identities are refused" 401 "$(code -H 'X-Dev-Tenant: a' -H 'X-Dev-User: b' -H 'X-Dev-Roles: org-admin' $base/api/v1/projects)"
expect "API docs are not served" 404 "$(docker compose -f deploy/compose.yml exec -T api python -c "
import urllib.request, urllib.error
try: print(urllib.request.urlopen('http://127.0.0.1:8000/docs').status)
except urllib.error.HTTPError as e: print(e.code)")"
expect "metrics are not public" 404 "$(code $base/api/metrics)"
expect "metrics are served inside" 1.0 "$(compose exec -T api python -c "import urllib.request as u; print(next(l.split()[-1] for l in u.urlopen('http://127.0.0.1:9090/metrics').read().decode().splitlines() if l.startswith('workspace_database_up ')))")"
expect "no source maps are published" 0 "$(compose exec -T web sh -c 'find /usr/share/nginx/html -name "*.map" | wc -l' | tr -d ' ')"
headers="$(curl -sI $base/)"
grep -qi "content-security-policy: default-src 'none'.*https://login.example.com" <<<"$headers" || { echo "::error::no CSP"; exit 1; }
expect "the API runs as an unprivileged user" 10001 "$(compose exec -T api id -u)"
# An upgrade of the API only: it gets a new container, usually with a new address.
docker tag "${API_IMAGE:-workspace-api:local}" workspace-api:next
API_IMAGE=workspace-api:next compose up -d --wait api web
expect "the web app finds a replaced API" 200 "$(code --retry 15 --retry-delay 1 --retry-all-errors $base/api/v1/auth/config)"
expect "row-level security is in force" f "$(compose exec -T postgres psql -U postgres -Atc "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname='workspace'")"
echo "::notice title=compose smoke::production Compose file starts and passes every check"
