# syntax=docker/dockerfile:1
#
# Two stages. The first has uv and builds the virtualenv; the second is plain python-slim with only
# the virtualenv, src/ and rules/ copied in: no uv, no dev dependencies, no tests, no schema copy.
#
# The worker is a CLI run by a CronJob: no port, no EXPOSE, no probes. The pod runs it as
# uid 10001 with a read-only root filesystem; only /tmp is writable (tmpDirs: [/tmp]).
#
# Both stages use the same Python image, pinned by version and digest, because the virtualenv's
# interpreter is a symlink to /usr/local/bin/python3.15 in that image.
ARG PYTHON_IMAGE=python:3.15.2-slim-trixie@sha256:08a4c22c92b79ec821a7ad49768480039ee5b7accac3955228e75366e30abc8e
# Astral's uv image on Docker Hub (the same image as ghcr.io/astral-sh/uv), so the build needs
# only Docker Hub, like the Python image.
ARG UV_IMAGE=astral/uv:0.13

FROM ${UV_IMAGE} AS uv

# ----------------------------------------------------------------------------------------- build
FROM ${PYTHON_IMAGE} AS build

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /app

# Dependencies first, from the lockfile alone: this layer is rebuilt only when they change.
# --locked fails the build if pyproject.toml and uv.lock disagree; --no-dev leaves out pytest,
# mypy, ruff and testcontainers.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=.python-version,target=.python-version \
    uv sync --locked --no-dev

COPY src ./src
# The versioned rule files the 002 jobs read (RULES_DIR defaults to /app/rules).
COPY rules ./rules
# The root filesystem is read-only at runtime, so bytecode is compiled now rather than on every
# start. unchecked-hash: valid whatever the files' timestamps end up as in the final stage.
RUN python -m compileall -q -j 0 --invalidation-mode unchecked-hash src

# --------------------------------------------------------------------------------------- runtime
FROM ${PYTHON_IMAGE}

# A fixed, unprivileged identity, so a Kubernetes `runAsNonRoot` check can verify it.
RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app

# Owned by root and not writable by the app: nothing at runtime should modify its own code.
COPY --from=build /app /app

ENV PATH=/app/.venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

USER 10001:10001
WORKDIR /app/src

# Python is PID 1, so SIGTERM reaches the worker directly: it records the run as FAILED
# ("Stopped by the platform") and exits 143. The CronJob passes the arguments: `run heartbeat`.
ENTRYPOINT ["python", "-m", "main"]
