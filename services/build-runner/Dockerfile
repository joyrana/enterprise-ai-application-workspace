# Build-runner image (ADR-0015): the locked toolchains of generated projects, installed once at
# image build time, so projects build with no network. Build from the repository root:
#   docker build -f services/build-runner/Dockerfile -t workspace-build-runner:local .
FROM node:22.24.0-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e

# Generated projects pin exactly the versions in these lockfiles (tested in the generators).
COPY toolchains/react/package.json toolchains/react/package-lock.json /toolchain/react/
COPY toolchains/angular/package.json toolchains/angular/package-lock.json /toolchain/angular/
RUN for name in react angular; do \
        (cd "/toolchain/$name" && npm ci --ignore-scripts --no-audit --no-fund) || exit 1; \
    done \
    && npm cache clean --force \
    && chmod -R a-w /toolchain

COPY services/build-runner/container/build.sh /opt/runner/build.sh
USER node
ENV HOME=/tmp NG_CLI_ANALYTICS=false NG_BUILD_MAX_WORKERS=1
WORKDIR /work
# The worker enforces the real deadline. This ceiling ends a build whose worker died.
ENTRYPOINT ["timeout", "-k", "10", "900", "/bin/sh", "/opt/runner/build.sh"]
