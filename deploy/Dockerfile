FROM oven/bun:1-alpine AS builder

WORKDIR /app
COPY frontend/package.json frontend/bun.lock ./
RUN --mount=type=cache,target=/root/.bun/install/cache bun install --frozen-lockfile

COPY frontend/ ./
RUN bun run build

# CI supplies the checked frontend export as the 'site' build context.
FROM scratch AS site
COPY --from=builder /app/out/ /

FROM nginx:1.27-alpine

COPY deploy/nginx.conf /etc/nginx/conf.d/default.conf
COPY --from=site / /usr/share/nginx/html/

EXPOSE 80 443
