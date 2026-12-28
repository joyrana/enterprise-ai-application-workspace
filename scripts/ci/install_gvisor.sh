#!/usr/bin/env bash
# Installs gVisor (runsc) and registers it with Docker, as docs/operations/deploy.md describes for a
# build host. For Linux hosts with systemd, such as CI runners.
set -euo pipefail
arch="$(uname -m)"
base="https://storage.googleapis.com/gvisor/releases/release/latest/$arch"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fsSL --retry 3 -O "$base/runsc" -O "$base/runsc.sha512"
sha512sum --check runsc.sha512
sudo install -m 0755 runsc /usr/local/bin/runsc
sudo /usr/local/bin/runsc install
sudo systemctl restart docker
runsc --version
