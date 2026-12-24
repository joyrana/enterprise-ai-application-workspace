# The web app as static files behind nginx, which also forwards /api to the API.
#   docker build -f deploy/docker/web.Dockerfile -t workspace-web .
FROM node:22.12.0-bookworm-slim AS build
WORKDIR /src/apps/workspace-web
COPY apps/workspace-web/package.json apps/workspace-web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY deploy/docker/nginx.conf.template /src/deploy/docker/nginx.conf.template
COPY apps/workspace-web ./
RUN npm run build && find dist -name '*.map' -delete

FROM nginxinc/nginx-unprivileged:1.29-alpine-slim
COPY deploy/docker/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY --from=build /src/apps/workspace-web/dist /usr/share/nginx/html
# API_UPSTREAM: where the API listens. CSP_IDENTITY: the identity provider's origin(s), which the
# page must be allowed to contact for sign-in. NGINX_ENVSUBST_FILTER keeps nginx's own $variables.
ENV API_UPSTREAM=http://api:8000 CSP_IDENTITY="" NGINX_ENVSUBST_FILTER="^(API_UPSTREAM|CSP_IDENTITY)$"
EXPOSE 8080
