# syntax=docker/dockerfile:1.7
# CortexBI web app (Next.js standalone server). Build from the repository root:
#   docker build -f infra/docker/web.Dockerfile --build-arg CORTEXBI_API_URL=http://api:8000 -t cortexbi-web .
# The browser reaches the API through this server (/api/v1/* is proxied), so cookies stay
# first-party. next.config is read at build time: CORTEXBI_API_URL is fixed when the image is built.

FROM node:24-slim AS build
RUN corepack enable
WORKDIR /web
COPY apps/web/package.json apps/web/pnpm-lock.yaml apps/web/pnpm-workspace.yaml ./
RUN --mount=type=cache,target=/root/.local/share/pnpm/store pnpm install --frozen-lockfile
COPY apps/web ./
ARG CORTEXBI_API_URL=http://api:8000
# The hero video and poster on a CDN (public/media is not in the image); empty = /media/... .
ARG NEXT_PUBLIC_HERO_VIDEO_URL=""
ARG NEXT_PUBLIC_HERO_POSTER_URL=""
ENV CORTEXBI_API_URL=$CORTEXBI_API_URL NEXT_OUTPUT=standalone NEXT_TELEMETRY_DISABLED=1 \
    NEXT_PUBLIC_HERO_VIDEO_URL=$NEXT_PUBLIC_HERO_VIDEO_URL NEXT_PUBLIC_HERO_POSTER_URL=$NEXT_PUBLIC_HERO_POSTER_URL
RUN pnpm build

FROM node:24-slim
WORKDIR /app
ENV NODE_ENV=production NEXT_TELEMETRY_DISABLED=1 PORT=3000 HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /web/.next/standalone ./
COPY --from=build --chown=node:node /web/.next/static ./.next/static
COPY --from=build --chown=node:node /web/public ./public
USER node
EXPOSE 3000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
    CMD node -e "fetch('http://127.0.0.1:3000/').then(r => process.exit(r.ok ? 0 : 1)).catch(() => process.exit(1))"
CMD ["node", "server.js"]
