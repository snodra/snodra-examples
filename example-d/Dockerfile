# syntax=docker/dockerfile:1
# example-d, the Python example service. Context = the repository root, for the shared schemas in contracts/schemas/:
# the package carries its copies in example-d/src/example_d/schemas/, and the build stops when they differ from the
# originals.
#   docker build -f example-d/Dockerfile -t snodra-examples-example-d:dev .
FROM python:3.13.14-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.2 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON=/usr/local/bin/python3.13
WORKDIR /src/example-d
# The released packages from PyPI, exactly as uv.lock pins them, before the sources: a change of the sources only
# rebuilds the last layers.
COPY example-d/pyproject.toml example-d/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY contracts/schemas/ /src/contracts/schemas/
COPY example-d/ ./
RUN diff -r /src/contracts/schemas src/example_d/schemas
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-editable

# The same Python as the build (the environment's interpreter is a link to it), no uv and no sources: the service is
# installed in the environment.
FROM python:3.13.14-slim-bookworm
COPY --from=build /src/example-d/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    SNODRA_SERVICE_NAME=example-d \
    SERVER_PORT=8080
USER nobody
EXPOSE 8080
ENTRYPOINT ["python", "-m", "example_d"]
