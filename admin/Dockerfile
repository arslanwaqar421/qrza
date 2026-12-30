# The qrza-admin image (SAD section 8.1): the Next.js standalone server.
# Settings (QRZA_API_URL, QRZA_ADMIN_*) are read when the container starts, so
# the build needs none of them and one image serves every environment.
#
# With a read-only root filesystem, Next.js needs one writable path, its cache:
#   --tmpfs /app/.next/cache:uid=10001,gid=10001

FROM node:22-alpine AS builder

ENV NEXT_TELEMETRY_DISABLED=1

WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY . .
RUN npm run build


FROM node:22-alpine AS runtime

# HOSTNAME: Docker sets it to the container ID, which server.js would bind to.
ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    HOSTNAME=0.0.0.0 \
    PORT=3000

RUN addgroup -S -g 10001 qrza \
    && adduser -S -u 10001 -G qrza -H qrza

WORKDIR /app
COPY --from=builder /app/.next/standalone ./
COPY --from=builder /app/.next/static ./.next/static
COPY --from=builder /app/public ./public
RUN install -d -o qrza -g qrza .next/cache

USER 10001:10001
EXPOSE 3000

HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=3 \
    CMD node -e "fetch('http://127.0.0.1:3000/api/health',{signal:AbortSignal.timeout(2000)}).then((r)=>process.exit(r.ok?0:1),()=>process.exit(1))"

CMD ["node", "server.js"]
