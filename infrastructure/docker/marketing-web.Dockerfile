# syntax=docker/dockerfile:1.10
#
# connect-marketing-web: Public marketing site and website concierge.
# A static Vite build served by unprivileged nginx with a strict CSP and /version.json.
#
# Build from the repository root:
#   docker build -f infrastructure/docker/marketing-web.Dockerfile \
#     --build-arg GIT_SHA=$(git rev-parse HEAD) -t connect-marketing-web .
#
# The bundle is environment-neutral: it calls /bff and /api on its own origin (the ingress
# routes them), so the same image is promoted dev -> stage -> prod unchanged (22 §6.2).

ARG NODE_BASE=node:24-trixie-slim
ARG NGINX_BASE=nginxinc/nginx-unprivileged:1.29-alpine

FROM ${NODE_BASE} AS build
ENV COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    PNPM_HOME=/pnpm \
    CI=true
RUN corepack enable
WORKDIR /src
COPY package.json pnpm-workspace.yaml pnpm-lock.yaml ./
COPY ui ./ui
RUN --mount=type=cache,target=/pnpm/store \
    pnpm install --frozen-lockfile --store-dir /pnpm/store
# Builds the app and, first, every workspace package it depends on that has a build script.
RUN pnpm --filter "./ui/apps/marketing-web..." run --if-present build
ARG GIT_SHA=unknown
ARG BUILD_TIME=unknown
RUN printf '{"app":"%s","git_sha":"%s","built_at":"%s"}\n' \
      "marketing-web" "${GIT_SHA}" "${BUILD_TIME}" > ui/apps/marketing-web/dist/version.json

FROM ${NGINX_BASE} AS runtime
LABEL org.opencontainers.image.title="connect-marketing-web" \
      org.opencontainers.image.source="https://dev.azure.com/dpat1411/Connect%20Answer%20AI/_git/Connect%20Answer%20AI" \
      org.opencontainers.image.vendor="Connect Answer"
COPY infrastructure/docker/nginx/security-headers.conf /etc/nginx/snippets/security-headers.conf
COPY infrastructure/docker/nginx/marketing-web.conf /etc/nginx/conf.d/default.conf
COPY --from=build --chown=101:101 /src/ui/apps/marketing-web/dist /usr/share/nginx/html
# nginx-unprivileged runs as uid 101 and listens on 8080.
USER 101:101
EXPOSE 8080
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD ["wget", "-q", "-O", "/dev/null", "http://127.0.0.1:8080/healthz"]
