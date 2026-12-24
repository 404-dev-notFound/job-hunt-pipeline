# App image (jhp-app): one image, three services with different commands:
#   init   python -m jhp.init_main      (one-shot, creates master.key + scanner.token)
#   api    uvicorn jhp.api.app:app      (published on 127.0.0.1:8765 by compose)
#   worker python -m jhp.worker.main
# The api image also carries the built UI (frontend/dist -> /app/jhp/static), served by the api itself.
# Base images pinned by digest (Dependabot docker ecosystem keeps it current).

# Stage 1: build the single-page app from the lockfile (no install scripts); `npm run build` also enforces the bundle budget.
FROM node:22-trixie-slim@sha256:45721e27b64d8e502e2f73c1662ecc4ec1e21da6c750402cbff7b508b4e42298 AS frontend
WORKDIR /src/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --ignore-scripts
COPY frontend/ ./
# The UI's mock fixtures are imported from ../backend/contracts (relative to /src/frontend/src/mocks).
COPY backend/contracts/ /src/backend/contracts/
RUN npm run build

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS build
ENV PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
COPY backend/requirements-lock.txt /tmp/requirements-lock.txt
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir --require-hashes --no-deps -r /tmp/requirements-lock.txt

FROM python:3.12-slim-trixie@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76 AS runtime
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app
# Mount points owned by the service user, so fresh named volumes inherit uid 10001.
RUN install -d -o 10001 -g 10001 -m 0700 /var/lib/jhp /run/jhp-secrets /var/spool/jhp \
    && install -d -o 10001 -g 10001 -m 0750 /workspace
COPY --from=build /opt/venv /opt/venv
# Only jhp/, contracts/ and the lock reach the context (.dockerignore). Fixed modes (root-owned,
# not writable by the service user) whatever the build host's file modes are, e.g. on Windows.
COPY --chmod=0755 backend/jhp/ /app/jhp/
COPY --chmod=0755 backend/contracts/ /app/contracts/
COPY --from=frontend --chmod=0755 /src/frontend/dist/ /app/jhp/static/
# The shipped source seed (jhp.sources.seeds reads /app/seeds/<region>/<version>/sources.json).
COPY --chmod=0755 seeds/ /app/seeds/
# Licence notices of the code in this image (the bundled npm packages are in static/.vite/license.md).
COPY --chmod=0755 LICENSE NOTICE /app/licenses/
COPY --chmod=0755 third_party/ /app/licenses/third_party/
WORKDIR /app
USER 10001:10001
EXPOSE 8765
CMD ["uvicorn", "jhp.api.app:app", "--host", "0.0.0.0", "--port", "8765", "--no-server-header"]
