# syntax=docker/dockerfile:1.7

# Base image for building
ARG LITELLM_BUILD_IMAGE=cgr.dev/chainguard/wolfi-base@sha256:ae9575b121f5776e2f04e192064bc2c5665af9d1c425d620dc773aca31698712

# Runtime image
ARG LITELLM_RUNTIME_IMAGE=cgr.dev/chainguard/wolfi-base@sha256:ae9575b121f5776e2f04e192064bc2c5665af9d1c425d620dc773aca31698712
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.11.7@sha256:240fb85ab0f263ef12f492d8476aa3a2e4e1e333f7d67fbdd923d00a506a516a
# Pinned by digest like the other base images; bump explicitly on Node upgrades.
ARG UI_BUILD_IMAGE=node:24.19-alpine3.24@sha256:d32cdf619f63fe0471182d08996dd516c6275bb5fd31ae06e55a570bd9e1ad43
# Checksum from https://www.pgbouncer.org/downloads/ (the Wolfi repo only carries 1.24.x)
ARG PGBOUNCER_VERSION=1.26.0
ARG PGBOUNCER_SHA256=afd25dd61ee6775d37b40629b87ce08736b3e6955f3057bb212e410fbf21c71d

FROM $UV_IMAGE AS uvbin

FROM $LITELLM_BUILD_IMAGE AS pgbouncer-builder
ARG PGBOUNCER_VERSION
ARG PGBOUNCER_SHA256
USER root
RUN apk add --no-cache build-base pkgconf libevent-dev openssl-dev curl
WORKDIR /build
RUN curl -fsSL -o pgbouncer.tar.gz "https://www.pgbouncer.org/downloads/files/${PGBOUNCER_VERSION}/pgbouncer-${PGBOUNCER_VERSION}.tar.gz" && \
    echo "${PGBOUNCER_SHA256}  pgbouncer.tar.gz" | sha256sum -c - && \
    tar xzf pgbouncer.tar.gz --strip-components=1 && \
    ./configure --prefix=/usr/local --with-openssl=/usr && \
    make -j"$(nproc)" pgbouncer && \
    install -m 0755 pgbouncer /usr/local/bin/pgbouncer

# Admin UI builder. Pinned to the build platform so the architecture-independent
# Next.js static export compiles once natively even in a multi-arch build,
# instead of once per target arch under QEMU.
FROM --platform=$BUILDPLATFORM $UI_BUILD_IMAGE AS ui-builder

ENV NEXT_TELEMETRY_DISABLED=1 \
    npm_config_fund=false \
    npm_config_audit=false

WORKDIR /ui

COPY litellm/ui/litellm-dashboard/package.json litellm/ui/litellm-dashboard/package-lock.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --prefer-offline

COPY litellm/ui/litellm-dashboard/ ./
RUN npm run build

# Builder stage
FROM $LITELLM_BUILD_IMAGE AS builder

WORKDIR /app
USER root

COPY --from=uvbin /uv /usr/local/bin/uv
COPY --from=uvbin /uvx /usr/local/bin/uvx

RUN apk add --no-cache \
    bash \
    gcc \
    python-3.13 \
    python-3.13-dev \
    rust \
    openssl \
    libssl3 \
    openssl-dev \
    nodejs-26=26.15.1-r0 \
    npm \
    libsndfile

ENV UV_PROJECT_ENVIRONMENT=/app/.venv \
    CARGO_NET_RETRY=5 \
    CARGO_HTTP_MULTIPLEXING=false \
    SQLX_OFFLINE=true \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    PATH="/app/.venv/bin:${PATH}"

# Copy dependency metadata first for layer caching
COPY pyproject.toml uv.lock ./
COPY litellm/enterprise/pyproject.toml litellm/enterprise/
COPY litellm/proxy-extras/pyproject.toml litellm/proxy-extras/
COPY litellm/packaging/litellm-proxy/pyproject.toml litellm/packaging/litellm-proxy/

# Install third-party dependencies (cached unless pyproject.toml/uv.lock change)
RUN uv sync --frozen --no-install-project --no-install-workspace --no-default-groups --no-editable \
    --extra proxy \
    --extra proxy-runtime \
    --group admin-mcp \
    --extra extra_proxy \
    --extra semantic-router \
    --extra saml \
    --extra bedrock-realtime \
    --python python3.13

# Copy full source tree
COPY . .

# Replace the committed UI bundle with the one built from this exact source.
# Clearing first drops the committed bundle's content-hashed chunks that COPY
# would otherwise leave behind alongside the fresh ones.
RUN rm -rf litellm/proxy/_experimental/out
COPY --from=ui-builder /ui/out/. litellm/proxy/_experimental/out/

# Build Admin UI before final sync (applies the enterprise color override when present)
RUN sed -i 's/\r$//' litellm/deploy/docker/build_admin_ui.sh && chmod +x litellm/deploy/docker/build_admin_ui.sh && ./litellm/deploy/docker/build_admin_ui.sh

# Install project and workspace packages (fast - deps already cached)
ARG MATURIN_PEP517_ARGS=""
RUN uv build --package litellm-proxy --wheel --out-dir /wheels
# Bound native bridge build memory while retaining release optimization.
RUN CARGO_BUILD_JOBS=2 CARGO_PROFILE_RELEASE_LTO=thin CARGO_PROFILE_RELEASE_CODEGEN_UNITS=16 \
    uv sync --frozen --no-install-package litellm-proxy --no-default-groups --no-editable \
    --extra proxy \
    --extra proxy-runtime \
    --group admin-mcp \
    --extra extra_proxy \
    --extra semantic-router \
    --extra saml \
    --extra bedrock-realtime \
    --python python3.13

RUN uv pip install --python /app/.venv/bin/python --no-deps /wheels/litellm_proxy-*.whl

# Keep the SDK's compatible cryptography release while replacing its bundled
# OpenSSL with the reviewed system library. Do this after the native SDK build.
RUN --mount=type=bind,from=security-wheels,source=/wheels,target=/security-wheels \
    apk add --no-cache openssl-4.0-libcrypto=4.0.4-r0 openssl-4.0-libssl=4.0.4-r0 && \
    uv --no-config pip install --python /app/.venv/bin/python --reinstall --no-deps --no-index /security-wheels/root/*.whl

RUN cp -r litellm/enterprise litellm/runtime "$(.venv/bin/python -c 'import sysconfig; print(sysconfig.get_path("purelib"))')/litellm/"

RUN HOME=/opt/prisma XDG_CACHE_HOME=/opt/prisma/.cache PRISMA_BINARY_CACHE_DIR=/opt/prisma/binaries \
    npm_config_cache=/root/.npm \
    prisma generate --schema=litellm/schema.prisma

RUN sed -i 's/\r$//' litellm/deploy/docker/docker-entrypoint.sh && chmod +x litellm/deploy/docker/docker-entrypoint.sh

RUN mkdir -p /var/lib/litellm/ui /var/lib/litellm/assets && \
    cp -r litellm/proxy/_experimental/out/. /var/lib/litellm/ui/ && \
    cp litellm/proxy/logo.png /var/lib/litellm/assets/logo.png && \
    touch /var/lib/litellm/ui/.litellm_ui_ready

FROM builder AS liteadmin-builder
ADD --checksum=sha256:4fb1847e28e2be30ba76dac94f02c4903291326516a0f4ba772f6ffb8b25d05c \
    https://github.com/BerriAI/litellm-admin-agent/archive/5661c805ce479a0cf11b842ea133cf8d22cd7e34.tar.gz /tmp/liteadmin.tar.gz
RUN mkdir /tmp/liteadmin && tar xzf /tmp/liteadmin.tar.gz --strip-components=1 -C /tmp/liteadmin && \
    uv venv /opt/liteadmin --python python3.13 && \
    uv --no-config pip install --python /opt/liteadmin/bin/python --require-hashes -r /tmp/liteadmin/requirements.txt && \
    uv --no-config pip install --python /opt/liteadmin/bin/python --no-deps /tmp/liteadmin
# liteadmin has an independent environment; align these security fixes with
# uv.lock without changing its remaining hashed dependency set.
RUN --mount=type=bind,from=security-wheels,source=/wheels,target=/security-wheels \
    uv --no-config pip install --python /opt/liteadmin/bin/python --reinstall --no-deps --no-index /security-wheels/admin/*.whl && \
    uv --no-config pip check --python /opt/liteadmin/bin/python

FROM $LITELLM_BUILD_IMAGE AS security-wheels
USER root
COPY --from=uvbin /uv /usr/local/bin/uv
RUN echo "https://packages.wolfi.dev/os" >> /etc/apk/repositories && \
    apk add --no-cache gcc rust python-3.13 python-3.13-dev pkgconf \
      openssl-4.0-dev=4.0.4-r0 openssl-4.0-libcrypto=4.0.4-r0 openssl-4.0-libssl=4.0.4-r0 && \
    test "$(pkg-config --modversion openssl)" = 4.0.4
ADD --checksum=sha256:eeac2acb5a20ed25e0ad6d1df9891a520b78b404266b6d11778f25d5d691a6c9 \
    https://files.pythonhosted.org/packages/de/41/6cbdcf9142d00fe82836fbb51e503e58088575cf7a0fe1dbff6695bf0840/cryptography-50.0.0.tar.gz /tmp/cryptography-50.0.0.tar.gz
ADD --checksum=sha256:5dd9bda1c12b4162f6ff568eeb5e0ff956c28d14406e875cfe8a63a2d414ff20 \
    https://files.pythonhosted.org/packages/bb/ad/5d6702db60b1e40b41ef513b6967ff5848f307d50f8449baf1634f5908f1/cryptography-50.0.1.tar.gz /tmp/cryptography-50.0.1.tar.gz
RUN CARGO_BUILD_JOBS=2 OPENSSL_NO_VENDOR=1 OPENSSL_STATIC=0 OPENSSL_LIB_DIR=/usr/lib OPENSSL_INCLUDE_DIR=/usr/include \
    uv --no-config build --wheel --python python3.13 --out-dir /wheels/root /tmp/cryptography-50.0.0.tar.gz && \
    CARGO_BUILD_JOBS=2 OPENSSL_NO_VENDOR=1 OPENSSL_STATIC=0 OPENSSL_LIB_DIR=/usr/lib OPENSSL_INCLUDE_DIR=/usr/include \
    uv --no-config build --wheel --python python3.13 --out-dir /wheels/admin /tmp/cryptography-50.0.1.tar.gz
ADD --checksum=sha256:2cbd737377e710ee740d261c94e93fa0f08e6d037c18f17513cc0a2d94479a34 \
    https://files.pythonhosted.org/packages/a9/2d/610db864d7513158cebb8f36cc88e67e73bd6c7aa1905ef18d89e1281c81/opentelemetry_api-1.45.2-py3-none-any.whl /wheels/admin/opentelemetry_api-1.45.2-py3-none-any.whl
ADD --checksum=sha256:7a3742debf6b879e912dbb9819ceec1594be812452b78c5f2e2dfc56564954f8 \
    https://files.pythonhosted.org/packages/e8/55/40e45bf052ee8ee12a4dfd785519660f8effa7b065442b91646ec6828619/pyjwt-2.15.0-py3-none-any.whl /wheels/admin/pyjwt-2.15.0-py3-none-any.whl

ADD --checksum=sha256:3d0612c1d1e7fd52371329f466b0de4a84ffb57fc082b546b9d90657ce77b835 \
    https://files.pythonhosted.org/packages/6c/9b/62a54478970a9a56b08cef0fb95d8fd1ae22f4859565bcb3fea0395ed92d/semver-3.1.3-py3-none-any.whl /wheels/root/semver-3.1.3-py3-none-any.whl

ADD --checksum=sha256:f933f39f7e01249a4a49b9abab30edc6d4b874624c3de5dd0b0d137aa8adb979 \
    https://files.pythonhosted.org/packages/68/66/870b527908a06c7ec0e91239bd2c4d0bb22921efd4f915428b4e47d461a6/filelock-4.3.0-py3-none-any.whl /wheels/root/filelock-4.3.0-py3-none-any.whl

FROM ghcr.io/berriai/litellm@sha256:7e26f198655a9c3f5e920a3de3f99cb6a12d8e9ace2fa6259a95909f1f208dcd AS runtime-prebuilt
ARG LITELLM_RELEASE_TAG=""
ENV LITELLM_RELEASE_TAG=${LITELLM_RELEASE_TAG}
USER root
RUN --mount=type=bind,from=uvbin,source=/uv,target=/tmp/uv \
    --mount=type=bind,from=security-wheels,source=/wheels,target=/security-wheels \
    apk add --no-cache glibc-2.44=2.44-r31 glibc-2.44-locale-posix=2.44-r31 ld-linux-2.44=2.44-r31 libcrypt1-2.44=2.44-r31 sqlite-libs=3.55.0-r0 \
      nodejs-26=26.15.1-r0 openssl-4.0=4.0.4-r0 openssl-4.0-libcrypto=4.0.4-r0 openssl-4.0-libssl=4.0.4-r0 && \
    /tmp/uv --no-config pip install --python /app/.venv/bin/python --reinstall --no-deps --no-index /security-wheels/root/*.whl && \
    /tmp/uv --no-config pip install --python /opt/liteadmin/bin/python --reinstall --no-deps --no-index /security-wheels/admin/*.whl && \
    /tmp/uv --no-config pip check --python /opt/liteadmin/bin/python
COPY --chown=65532:65532 litellm/litellm_core_utils/tool_fields.py /app/.venv/lib/python3.13/site-packages/litellm/litellm_core_utils/tool_fields.py
COPY --chown=65532:65532 litellm/proxy/common_request_processing.py /app/.venv/lib/python3.13/site-packages/litellm/proxy/common_request_processing.py
COPY --chown=65532:65532 litellm/router_rust/invoke/streaming.py /app/.venv/lib/python3.13/site-packages/litellm/router_rust/invoke/streaming.py
RUN /app/.venv/bin/python - <<'PYRECORD'
import base64
import csv
import hashlib
from importlib.metadata import distribution
from pathlib import Path

dist = distribution("litellm")
record = next(Path(dist.locate_file(p)) for p in dist.files if str(p).endswith(".dist-info/RECORD"))
rows = list(csv.reader(record.open(newline="")))
for row in rows:
    if row[0] in ("litellm/litellm_core_utils/tool_fields.py", "litellm/proxy/common_request_processing.py",
                   "litellm/router_rust/invoke/streaming.py"):
        content = Path(dist.locate_file(row[0])).read_bytes()
        row[1] = "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(content).digest()).rstrip(b"=").decode()
        row[2] = str(len(content))
with record.open("w", newline="") as output:
    csv.writer(output).writerows(rows)
PYRECORD
USER 65532:65532

# Runtime stage
FROM $LITELLM_RUNTIME_IMAGE AS runtime
ARG LITELLM_RELEASE_TAG=""
ENV LITELLM_RELEASE_TAG=${LITELLM_RELEASE_TAG}

USER root

# The base image only configures Chainguard's authenticated apk repo, which
# requires an enterprise subscription. Add the public Wolfi repo so `apk add`
# also works for anyone installing extra packages into a running container.
# https://github.com/BerriAI/litellm/issues/33518
RUN echo "https://packages.wolfi.dev/os" >> /etc/apk/repositories

RUN for i in 1 2 3; do \
      apk add --no-cache glibc-2.44=2.44-r31 glibc-2.44-locale-posix=2.44-r31 ld-linux-2.44=2.44-r31 libcrypt1-2.44=2.44-r31 sqlite-libs=3.55.0-r0 \
        bash libssl3 openssl-4.0=4.0.4-r0 openssl-4.0-libcrypto=4.0.4-r0 openssl-4.0-libssl=4.0.4-r0 tzdata nodejs-26=26.15.1-r0 python-3.13 libsndfile libatomic libevent nginx && break; \
      [ "$i" = 3 ] && { echo "apk add failed after 3 retries" >&2; exit 1; }; \
      sleep 5; \
    done
COPY --from=pgbouncer-builder /usr/local/bin/pgbouncer /usr/local/bin/pgbouncer

WORKDIR /app

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONPATH="/app" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/app \
    LITELLM_NON_ROOT=true \
    PRISMA_BINARY_CACHE_DIR=/opt/prisma/binaries \
    PRISMA_CLI_PATH=/opt/prisma/binaries/node_modules/.bin/prisma \
    PRISMA_CLI_QUERY_ENGINE_TYPE=binary \
    PRISMA_SKIP_POSTINSTALL_GENERATE=1 \
    PRISMA_HIDE_UPDATE_MESSAGE=1 \
    CHECKPOINT_DISABLE=1 \
    PRISMA_ENGINES_CHECKSUM_IGNORE_MISSING=1 \
    PRISMA_OFFLINE_MODE=true

# Copy only what runtime needs. The application is installed inside the venv;
# the rest of the builder's /app is source and build metadata that must not
# ship (manifest-scanning tools attribute everything in it to this image).
COPY --from=builder /app/.venv /app/.venv
COPY --from=liteadmin-builder /opt/liteadmin /opt/liteadmin
COPY --from=builder /app/litellm/deploy/docker/docker-entrypoint.sh /app/docker-entrypoint.sh
COPY --from=builder /app/litellm/schema.prisma /app/litellm/schema.prisma
COPY --from=builder /app/litellm/schema.prisma /app/schema.prisma
COPY --from=builder /app/litellm/runtime/gateway /app/gateway
COPY --from=builder /app/litellm/proxy/prisma_migration.py /app/litellm/proxy/prisma_migration.py
# enterprise/ is imported by source path at runtime (proxy_cli puts the
# working directory on sys.path; litellm/proxy/hooks resolves
# litellm.enterprise.enterprise_hooks from it)
COPY --from=builder /opt/prisma /opt/prisma
COPY --from=builder /var/lib/litellm /var/lib/litellm
COPY litellm/ui/nginx.conf /etc/nginx/nginx.conf
COPY litellm/ui/docker-entrypoint.d/40-litellm-runtime-config.sh /app/ui/docker-entrypoint.d/40-litellm-runtime-config.sh

RUN find /app/.venv -depth -type d -path "*/tornado/test" -exec rm -rf {} + && \
    mkdir -p /app/.cache /var/run/litellm && \
    chown -R 65532:0 /app /var/lib/litellm /var/run/litellm && \
    chmod -R g=u,g+w /app/.cache /var/lib/litellm /var/run/litellm && \
    PRISMA_PATH="$(python -c 'import os, prisma; print(os.path.dirname(prisma.__file__))')" && \
    PROXY_EXTRAS_PATH="$(python -c 'import os, litellm_proxy_extras; print(os.path.dirname(litellm_proxy_extras.__file__))')" && \
    chmod -R g=u,g+w "$PRISMA_PATH" "$PROXY_EXTRAS_PATH" && \
    chmod -R a+rX /opt/prisma && \
    test -x /opt/prisma/binaries/node_modules/.bin/prisma && \
    test -f /opt/prisma/binaries/node_modules/prisma/build/index.js && \
    ls /opt/prisma/binaries/node_modules/@prisma/engines/query-engine-* >/dev/null && \
    python -c "from prisma.client import BINARY_PATHS; paths = list(BINARY_PATHS.query_engine.values()); assert paths and all(p.startswith('/opt/prisma/') for p in paths), paths" && \
    python -c "from litellm.rust_bridge import _native" && \
    python -c "import gateway.launch, litellm.runtime.backend.main"

USER 65532:65532

RUN nginx -t

EXPOSE 4000/tcp 4001/tcp 3000/tcp

ENTRYPOINT ["/app/docker-entrypoint.sh"]
