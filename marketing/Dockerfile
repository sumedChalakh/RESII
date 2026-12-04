FROM node:20-alpine

WORKDIR /app

ARG NEXT_PUBLIC_APP_URL
ENV NEXT_PUBLIC_APP_URL=${NEXT_PUBLIC_APP_URL} \
    PORT=3000 \
    NODE_ENV=production

COPY package*.json ./
RUN npm ci --no-audit --no-fund || npm install

COPY . .
RUN npm run build && chown -R node:node /app

USER node

EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD wget -qO- "http://127.0.0.1:${PORT:-3000}/" >/dev/null || exit 1

CMD ["sh", "-c", "npx next start -p ${PORT:-3000}"]
