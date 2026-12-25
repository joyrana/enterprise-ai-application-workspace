# Build-runner image (ADR-0015): the workspace's locked web toolchain, installed once at image
# build time, so generated projects build with no network. Build from the repository root:
#   docker build -f services/build-runner/Dockerfile -t workspace-build-runner:local .
FROM node:22.12.0-bookworm-slim@sha256:35531c52ce27b6575d69755c73e65d4468dba93a25644eed56dc12879cae9213

WORKDIR /toolchain
# Generated projects pin exactly the versions in this lockfile (tested in codegen-react).
COPY apps/workspace-web/package.json apps/workspace-web/package-lock.json ./
RUN npm ci --ignore-scripts --no-audit --no-fund \
    && npm cache clean --force \
    && chmod -R a-w /toolchain

COPY services/build-runner/container/build.sh /opt/runner/build.sh
USER node
WORKDIR /work
# The worker enforces the real deadline. This ceiling ends a build whose worker died.
ENTRYPOINT ["timeout", "-k", "10", "900", "/bin/sh", "/opt/runner/build.sh"]
