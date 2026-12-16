# P05 experimental Streamlit frontend.
# Validated platform candidate: linux/amd64.

ARG PYTHON_IMAGE=python:3.14.4-slim@sha256:2ca02f32b4d9d893863367ce07ec1972819f476dd38d8612f2a9cb6a41cbb727

FROM ${PYTHON_IMAGE} AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /workspace

COPY requirements/frontend.lock /tmp/frontend.lock

RUN python -m pip install \
    --require-hashes \
    -r /tmp/frontend.lock \
    && python -m pip check

COPY industrial_workspace.py \
     industrial_views.py \
     industrial_presentation.py \
     dashboard_views.py \
     /workspace/

EXPOSE 8501

CMD ["python", "-m", "streamlit", "run", "industrial_workspace.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
