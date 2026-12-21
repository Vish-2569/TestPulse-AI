# syntax=docker/dockerfile:1
#
# One image for the API (default CMD), the worker (python -m app.worker) and migrations
# (alembic upgrade head). See docs/docker.md.

# --- builder: download/build wheels for the runtime requirements only ---------------------------
FROM python:3.12.16-slim-trixie AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore
WORKDIR /build
COPY requirements.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip wheel --wheel-dir /wheels -r requirements.txt

# --- runtime: no compilers, no tests, no dev dependencies, no pip ------------------------------
FROM python:3.12.16-slim-trixie AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore \
    # Settings come only from the container environment (compose env_file), never a file.
    TESTPULSE_ENV_FILE=none \
    # uvicorn trusts X-Forwarded-* only from these IPs. Compose sets the nginx container's IP;
    # the default trusts nobody but the container itself.
    FORWARDED_ALLOW_IPS=127.0.0.1

RUN groupadd --system --gid 10001 testpulse \
    && useradd --uid 10001 --gid testpulse --no-create-home --home-dir /nonexistent \
        --shell /usr/sbin/nologin testpulse

# Install from the builder's wheels without copying them into a layer. Then drop the
# dependencies' own test suites (about 70 MB, e.g. numpy/scipy */tests/, never imported at
# runtime) and pip itself: nothing installs packages at runtime.
RUN --mount=type=bind,from=builder,source=/wheels,target=/wheels \
    --mount=type=bind,source=requirements.txt,target=/tmp/requirements.txt \
    pip install --no-cache-dir --no-index --find-links /wheels -r /tmp/requirements.txt \
    && find /usr/local/lib/python3.12/site-packages -type d -name tests -prune \
        -exec rm -rf {} + \
    && pip uninstall --yes pip

WORKDIR /app
COPY alembic.ini ./
COPY alembic ./alembic
COPY app ./app
# The only script shipped: creates ADMIN_PASSWORD_HASH (docs/docker.md).
COPY scripts/hash_password.py ./scripts/hash_password.py
# Bytecode is compiled now, as root: the root filesystem is read-only at runtime.
RUN python -m compileall -q app alembic scripts

USER 10001:10001
EXPOSE 8000

# Liveness for the API container (the worker and migrate services disable it in compose).
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
