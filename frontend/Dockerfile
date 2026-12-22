# syntax=docker/dockerfile:1
#
# The dashboard: built with Node, served by unprivileged nginx on 8080, which also proxies /api/
# to the api service. See docs/docker.md and nginx.conf.

# --- build ---------------------------------------------------------------------------------------
FROM node:26.15.1-alpine3.25 AS build

WORKDIR /src
COPY package.json package-lock.json ./
# --ignore-scripts: no dependency install scripts run in the build.
RUN --mount=type=cache,target=/root/.npm \
    npm ci --ignore-scripts --no-audit --no-fund
COPY . .
RUN npm run build

# --- runtime -------------------------------------------------------------------------------------
# nginx-unprivileged from the project's own registry: its Docker Hub mirror (nginxinc/...) stopped
# at 1.30.6, which has CRITICAL CVEs fixed in 1.30.7. Same image, same publisher (NGINX).
FROM ghcr.io/nginx/nginx-unprivileged:1.31.11-alpine3.24

# Runs as the image's non-root nginx user (uid 101); pid and temp files live in /tmp.
COPY nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /src/dist /usr/share/nginx/html

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/index.html"]
