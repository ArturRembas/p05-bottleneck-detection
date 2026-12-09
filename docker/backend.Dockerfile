# Experimental P05 backend image.
# Pending collective approval.
# Validated platform candidate: linux/amd64.

ARG PYTHON_IMAGE=python:3.14.4-slim@sha256:2ca02f32b4d9d893863367ce07ec1972819f476dd38d8612f2a9cb6a41cbb727

FROM ${PYTHON_IMAGE} AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /workspace

RUN apt-get update \
    && apt-get install -y --no-install-recommends graphviz \
    && rm -rf /var/lib/apt/lists/*

FROM base AS runtime

COPY requirements/backend.lock /tmp/backend.lock

RUN python -m pip install \
    --require-hashes \
    -r /tmp/backend.lock \
    && python -m pip check

FROM runtime AS dev

COPY requirements/dev.lock /tmp/dev.lock

RUN python -m pip install \
    --require-hashes \
    -r /tmp/dev.lock \
    && python -m pip check

# No application entrypoint until the backend is implemented.
