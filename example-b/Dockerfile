# syntax=docker/dockerfile:1
# example-b, the Rust example service. Context = the repository root, for the shared schemas in contracts/schemas/
# (src/messages.rs includes them at compile time):
#   docker build -f example-b/Dockerfile -t snodra-examples-example-b:dev .
FROM rust:1.99.1-bookworm AS build
# protoc for the library's hub protocol, cmake for librdkafka (the Kafka add-on builds it from source).
RUN apt-get update && apt-get install -y --no-install-recommends cmake protobuf-compiler \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY contracts/schemas/ contracts/schemas/
COPY example-b/ example-b/
WORKDIR /src/example-b
RUN --mount=type=cache,target=/usr/local/cargo/registry \
    --mount=type=cache,target=/src/example-b/target \
    cargo build --release --locked && cp target/release/example-b /example-b

FROM debian:bookworm-slim
# No OpenSSL: librdkafka is built without TLS, sqlx and reqwest use rustls. CA certificates for https endpoints.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /example-b /app/example-b
ENV SNODRA_SERVICE_NAME=example-b \
    SERVER_PORT=8080 \
    RUST_LOG=info
EXPOSE 8080
ENTRYPOINT ["/app/example-b"]
