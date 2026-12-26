#!/usr/bin/env bash
# Sends thousands of valid, broken and hostile requests to every operation in the API's own contract.
# Any 5xx answer fails. Needs a migrated database in DATABASE_URL.
set -euo pipefail
cd "$(dirname "$0")/../.."
python="${E2E_PYTHON:-.venv/bin/python}"
export APP_ENV=test AUTH_MODE=dev RATE_LIMIT_PER_MINUTE=0 LOG_LEVEL=WARNING RUN_EXECUTION=worker \
  MODEL_PROFILE=self-hosted MODEL_BASE_URL=http://127.0.0.1:9/v1 MODEL_ID=none MODEL_REMOTE=false
"$python" -m uvicorn workspace_api.main:app --port 8030 --no-access-log > fuzz-api.log 2>&1 &
api=$!
trap 'kill $api 2>/dev/null || true' EXIT
curl -fsS --retry 30 --retry-delay 1 --retry-all-errors -o /dev/null http://127.0.0.1:8030/readyz
status=0
uvx --from "schemathesis==4.36.5" schemathesis run http://127.0.0.1:8030/openapi.json \
  -H "X-Dev-Tenant: fuzz" -H "X-Dev-User: fuzz" -H "X-Dev-Roles: org-admin" \
  --checks not_a_server_error --max-examples 40 --workers 4 --no-color --exclude-path-regex '/code/upgrade$' \
  > fuzz.log 2>&1 || status=$?
grep -E "generated,|Tested:|ST101" fuzz.log || true
if [[ $status -ne 0 ]]; then
  sed -n '/ FAILURES /,/ WARNINGS /p' fuzz.log | head -60
  grep '"level": "error"' fuzz-api.log | tail -5 | cut -c1-2000
  echo "::error title=API fuzzing::a request caused a server error (or the fuzzer failed); see the log"
  exit 1
fi
