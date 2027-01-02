#!/usr/bin/env bash
# Installs gVisor (runsc) and registers it with Docker, as docs/operations/deploy.md describes for a
# build host. For Linux hosts with systemd, such as CI runners.
#
# Releases ship as one tarball (runsc, containerd-shim-runsc-v1 and the gvisor-bin/ sidecars that
# runsc needs beside it); the bare runsc download that older releases had now returns 404.
set -euo pipefail
arch="$(uname -m)"
base="https://storage.googleapis.com/gvisor/releases/release/latest/$arch"
if command -v zstd >/dev/null; then
  archive="gvisor.tar.zstd"
  untar=(tar --zstd -xf)
else
  archive="gvisor.tar.bz2"
  untar=(tar -xjf)
fi
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
cd "$work"
curl -fsSL --retry 3 -O "$base/$archive" -O "$base/$archive.sha512"
sha512sum --check "$archive.sha512"
sudo "${untar[@]}" "$archive" -C /usr/local/bin
sudo chmod 0755 /usr/local/bin/runsc
sudo /usr/local/bin/runsc install
sudo systemctl restart docker
runsc --version
