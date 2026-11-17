# syntax=docker/dockerfile:1
# Build context is the repo root, so the build can read docs/brand/tokens.css.
FROM oven/bun:1.4.4-alpine AS build
WORKDIR /repo/frontend
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY docs/brand /repo/docs/brand
COPY frontend ./
RUN bun run build

FROM nginxinc/nginx-unprivileged:1.31-alpine
COPY frontend/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=build /repo/frontend/dist /usr/share/nginx/html
EXPOSE 8080
