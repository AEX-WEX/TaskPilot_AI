# TaskPilot AI frontend image (Next.js standalone output)
# Three stages, so the final image holds only what is needed to run.
#
# 1. Install the packages. This layer is reused until the package files change.
FROM node:22-alpine AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci

# 2. Build the app.
FROM node:22-alpine AS builder
WORKDIR /app
# Next.js saves the proxy address (rewrites in next.config.ts) in the build, so it must be known here.
ARG BACKEND_URL=http://backend:8000
ENV BACKEND_URL=$BACKEND_URL \
    NEXT_TELEMETRY_DISABLED=1
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN mkdir -p public && npm run build

# 3. Run the small standalone server as a normal user, not root.
FROM node:22-alpine AS runner
WORKDIR /app
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0
RUN addgroup -S -g 10001 nodejs && adduser -S -u 10001 -G nodejs nextjs
# The standalone output does not include public files and static assets, so copy them next to it.
COPY --from=builder --chown=nextjs:nodejs /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
USER nextjs
EXPOSE 3000
CMD ["node", "server.js"]
