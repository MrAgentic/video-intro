FROM node:22-slim AS build
WORKDIR /app
ARG BACKEND_URL=http://127.0.0.1:8008
ARG SSO_URL=
ARG INTRO_UNLOCK_BEFORE_END_S=10
ENV BACKEND_URL=$BACKEND_URL SSO_URL=$SSO_URL INTRO_UNLOCK_BEFORE_END_S=$INTRO_UNLOCK_BEFORE_END_S
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund --maxsockets=4 --fetch-retries=5
COPY . .
RUN npx next build

FROM node:22-slim
WORKDIR /app
ENV NODE_ENV=production
COPY --from=build /app/.next/standalone ./
COPY --from=build /app/.next/static ./.next/static
CMD ["node", "server.js"]
