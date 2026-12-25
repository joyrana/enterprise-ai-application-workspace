# The web app as static files behind nginx, which also forwards /api to the API.
#   docker build -f deploy/docker/web.Dockerfile -t workspace-web .
FROM node:26.15.1-bookworm-slim@sha256:91800df00693b328158b9ed5ed77eb28d63afdba500fed37789eed57dc17e214 AS build
WORKDIR /src/apps/workspace-web
COPY apps/workspace-web/package.json apps/workspace-web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY deploy/docker/nginx.conf.template /src/deploy/docker/nginx.conf.template
COPY apps/workspace-web ./
# Type checks and tests run in CI, on the whole repository.
RUN npx vite build && find dist -name '*.map' -delete

FROM nginxinc/nginx-unprivileged:1.29-alpine-slim@sha256:59678856b05324b7f6371f26eb1520be7fcd8bdc8ab380fc4913db8503e5a842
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
