#!/usr/bin/env bash
# Generates the example apps the browser tests use, runs their own tests, and builds them with the
# locked toolchains. Used by CI and on a developer's machine (needs `npm ci` in apps/workspace-web
# and toolchains/angular).
set -euo pipefail
cd "$(dirname "$0")/../.."
export NG_CLI_ANALYTICS=false
out="$PWD/apps/workspace-web/.generated"
finance=packages/application-spec/examples/finance-operations.json
access=packages/application-spec/examples/access-rules.json

generate() { # package spec app [flags]
  local package=$1 spec=$2 app=$3
  shift 3
  uv run python -m "$package" --spec "$spec" --revision 2 --out "$out/$app" "$@"
}
generate codegen_react "$finance" finance-screens
generate codegen_react "$finance" finance-entities --without-screens
generate codegen_react "$finance" finance-entities-http --without-screens
generate codegen_react "$access" access-react
generate codegen_angular "$finance" finance-angular-screens
generate codegen_angular "$finance" finance-angular --without-screens
generate codegen_angular "$access" access-angular

for app in finance-screens finance-entities finance-entities-http access-react; do
  echo "== $app"
  (cd "$out/$app" && npm test --silent > test.log 2>&1) || { cat "$out/$app/test.log"; exit 1; }
  (cd apps/workspace-web && npx tsc -p "$out/$app/tsconfig.json" && npx vite build "$out/$app" --logLevel error)
done
for app in finance-angular-screens finance-angular access-angular; do
  echo "== $app"
  ln -s "$PWD/toolchains/angular/node_modules" "$out/$app/node_modules"
  (cd "$out/$app" && npm test --silent > test.log 2>&1) || { cat "$out/$app/test.log"; exit 1; }
  (cd "$out/$app" && npx ng build)
done

# The same build runs anywhere: where it finds its backend is decided by config.json.
echo '{ "apiUrl": "http://127.0.0.1:4310" }' > "$out/finance-entities-http/dist/config.json"
signed_in='"oidc": { "issuer": "http://127.0.0.1:4320", "clientId": "generated-app" }'
echo "{ \"apiUrl\": \"http://127.0.0.1:4311\", $signed_in }" > "$out/access-react/dist/config.json"
echo "{ \"apiUrl\": \"http://127.0.0.1:4312\", $signed_in }" > "$out/access-angular/dist/browser/config.json"
