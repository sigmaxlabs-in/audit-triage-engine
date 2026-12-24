# syntax=docker/dockerfile:1
FROM python:3.12.8-slim-bookworm@sha256:2199a62885a12290dc9c5be3ca0681d367576ab7bf037da120e564723292a2f0 AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build
COPY requirements.txt .
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install -r requirements.txt

FROM python:3.12.8-slim-bookworm@sha256:2199a62885a12290dc9c5be3ca0681d367576ab7bf037da120e564723292a2f0 AS runtime

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/home/app

RUN groupadd --system app \
    && useradd --system --gid app --create-home --home-dir /home/app app \
    && mkdir -p /app /tmp/fastembed_cache /var/lib/audit-worm /var/lib/audit-anchor \
    && chown -R app:app /app /tmp/fastembed_cache /var/lib/audit-worm /var/lib/audit-anchor

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app . .
# .dockerignore excludes docs/evals/tests from the root context; pull them from
# named build contexts so the image is self-contained without host bind mounts.
COPY --from=docs --chown=app:app / /app/docs
COPY --from=evals --chown=app:app / /app/evals
COPY --from=tests --chown=app:app / /app/tests

USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
