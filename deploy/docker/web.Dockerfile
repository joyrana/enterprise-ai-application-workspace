# The web app as static files behind nginx, which also forwards /api to the API.
#   docker build -f deploy/docker/web.Dockerfile -t workspace-web .
FROM node:22.24.0-bookworm-slim@sha256:c88745c2d38bc82ba20d2bdfdb18423b1d2b8968dbcfc6dbae140044ed14b31e AS build
WORKDIR /src/apps/workspace-web
COPY apps/workspace-web/package.json apps/workspace-web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY deploy/docker/nginx.conf.template /src/deploy/docker/nginx.conf.template
COPY apps/workspace-web ./
# Type checks and tests run in CI, on the whole repository.
RUN npx vite build && find dist -name '*.map' -delete

FROM nginxinc/nginx-unprivileged:1.31-alpine-slim@sha256:a8cb0f33d51fa107c96fd2bd3a71aaf564ec131e9d2bdf8700944f0ed8b170d7
# Security fixes that are newer than the base image.
USER root
RUN apk upgrade --no-cache
USER 101
COPY deploy/docker/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /src/apps/workspace-web/dist /usr/share/nginx/html
# API_UPSTREAM: where the API listens. CSP_IDENTITY: the identity provider's origin(s), which the
# page must be allowed to contact for sign-in. NGINX_ENVSUBST_FILTER keeps nginx's own $variables.
ENV API_UPSTREAM=http://api:8000 CSP_IDENTITY="" NGINX_ENVSUBST_FILTER="^(API_UPSTREAM|CSP_IDENTITY)$"
EXPOSE 8080
