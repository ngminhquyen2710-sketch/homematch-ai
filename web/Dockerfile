FROM node:24-bookworm-slim AS build
WORKDIR /app
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web .
# Next.js evaluates rewrite destinations while producing the standalone build.
# Railway supplies these build arguments from the web service's variables.
ARG HM_API_INTERNAL
ARG HM_SALE_AI_INTERNAL
ENV HM_API_INTERNAL=$HM_API_INTERNAL
ENV HM_SALE_AI_INTERNAL=$HM_SALE_AI_INTERNAL
ENV NEXT_TELEMETRY_DISABLED=1
RUN npm run build
FROM node:24-bookworm-slim
WORKDIR /app
ENV NODE_ENV=production
ENV NEXT_TELEMETRY_DISABLED=1
ENV HOSTNAME=0.0.0.0
COPY --from=build --chown=node:node /app/.next/standalone ./
COPY --from=build --chown=node:node /app/.next/static ./.next/static
COPY --from=build --chown=node:node /app/public ./public
USER node
EXPOSE 3000
CMD ["node","server.js"]
