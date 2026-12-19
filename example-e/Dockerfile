# syntax=docker/dockerfile:1
# example-e, the TypeScript example service. Context = the repository root, for the shared schemas in contracts/schemas/:
# the package carries its copies in example-e/schemas/, and the build stops when they differ from the originals.
#   docker build -f example-e/Dockerfile -t snodra-examples-example-e:dev .
# Debian (glibc) in both stages: the Kafka client is a native module built for glibc.
FROM node:24-bookworm AS build
WORKDIR /src/example-e
# The released packages from npm, exactly as package-lock.json pins them, before the sources: a change of the sources
# only rebuilds the last layers. The install scripts run (the Kafka client fetches or builds its native module).
COPY example-e/package.json example-e/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts=false
COPY contracts/schemas/ /src/contracts/schemas/
COPY example-e/ ./
RUN diff -r /src/contracts/schemas schemas
RUN npx tsc && npm prune --omit=dev

# The same Node as the build, no compiler and no sources: the compiled service, its schemas and its dependencies.
FROM node:24-bookworm-slim
WORKDIR /app
COPY --from=build /src/example-e/package.json ./
COPY --from=build /src/example-e/node_modules/ ./node_modules/
COPY --from=build /src/example-e/schemas/ ./schemas/
COPY --from=build /src/example-e/dist/ ./dist/
ENV NODE_ENV=production \
    SNODRA_SERVICE_NAME=example-e \
    SERVER_PORT=8080
USER node
EXPOSE 8080
ENTRYPOINT ["node", "dist/main.js"]
