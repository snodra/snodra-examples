# syntax=docker/dockerfile:1
# example-c, the Go example service. Context = the repository root, for the shared schemas in contracts/schemas/:
# the binary embeds its copies in example-c/schemas/, and the build stops when they differ from the originals.
#   docker build -f example-c/Dockerfile -t snodra-examples-example-c:dev .
FROM golang:1.27.4-bookworm AS build
WORKDIR /src/example-c
COPY example-c/go.mod example-c/go.sum ./
RUN --mount=type=cache,target=/go/pkg/mod go mod download
COPY contracts/schemas/ /src/contracts/schemas/
COPY example-c/ ./
RUN diff -r /src/contracts/schemas schemas
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
    CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /example-c .

# No shell and no curl: the health check is the binary's own --health-check (GET /info).
FROM gcr.io/distroless/static-debian12:nonroot
COPY --from=build /example-c /app/example-c
ENV SNODRA_SERVICE_NAME=example-c \
    SERVER_PORT=8080
EXPOSE 8080
ENTRYPOINT ["/app/example-c"]
