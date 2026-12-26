#!/usr/bin/env bash
# Runs a real Keycloak on 127.0.0.1:8180 with the test realm (needs Java 21, no Docker).
set -euo pipefail
version=26.8.4
sha256=2668ac3b86df262d3ee1356ab90610606d2648ef7f0cce7b718d62be52e9f9cd
here="$(cd "$(dirname "$0")" && pwd)"
cache="${KEYCLOAK_CACHE:-${XDG_CACHE_HOME:-$HOME/.cache}/workspace-keycloak}"
home="$cache/keycloak-$version"
if [[ ! -x "$home/bin/kc.sh" ]]; then
  mkdir -p "$cache"
  curl -fsSL --retry 3 -o "$cache/keycloak.tar.gz" \
    "https://github.com/keycloak/keycloak/releases/download/$version/keycloak-$version.tar.gz"
  echo "$sha256  $cache/keycloak.tar.gz" | sha256sum --check --quiet
  tar -xzf "$cache/keycloak.tar.gz" -C "$cache"
  rm "$cache/keycloak.tar.gz"
fi
# Every run starts from the realm file.
rm -rf "$home/data"
mkdir -p "$home/data/import"
cp "$here/realm.json" "$home/data/import/"
exec "$home/bin/kc.sh" start-dev --import-realm --http-host 127.0.0.1 --http-port 8180
