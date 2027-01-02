# -------------------------
# MULTI-STAGE DOCKERFILE
# -------------------------

# ⭐ GLOBAL DEFAULT → CPU TORCH
ARG TORCH_CHANNEL=cpu


# === Stage R: build Rust extensions ====================================================
FROM python:3.11-slim-bookworm AS rust_builder

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        curl \
        gcc \
        libc6-dev \
        pkg-config \
        libssl-dev \
        && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

RUN curl https://sh.rustup.rs -sSf | sh -s -- -y \
        --default-toolchain stable \
        --profile minimal \
        --no-modify-path

ENV PATH="/root/.cargo/bin:${PATH}"

RUN pip install --no-cache-dir "maturin[patchelf]"

COPY rust/delta_normalizer /build/delta_normalizer
COPY rust/request_router   /build/request_router
COPY rust/fc_parser        /build/fc_parser

WORKDIR /build/delta_normalizer
RUN maturin build --release --strip

WORKDIR /build/request_router
RUN maturin build --release --strip

WORKDIR /build/fc_parser
RUN maturin build --release --strip


# === Stage 3: runtime container ========================================================
FROM python:3.11-slim-bookworm AS runtime
WORKDIR /app

RUN rm -f /etc/apt/sources.list.d/*.sources && \
    printf "deb http://deb.debian.org/debian bookworm main contrib non-free non-free-firmware\n\
deb http://deb.debian.org/debian bookworm-updates main contrib non-free non-free-firmware\n\
deb http://security.debian.org/debian-security bookworm-security main contrib non-free non-free-firmware\n" \
    > /etc/apt/sources.list && \
    apt-get update && \
    apt-get install -y --no-install-recommends \
        libatomic1 \
        libgl1 \
        libglib2.0-0 \
        libmagic1 \
        firejail \
        supervisor \
        wget \
        vim \
        nano \
        git \
        dos2unix \
        ca-certificates \
        curl && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*


# One environment, filled in one order, and checked: docker/siblings/image_packages.py.
ARG TORCH_CHANNEL
COPY docker/siblings /opt/projectdavid/siblings
COPY api_reqs_hashed.txt api_unhashed_reqs.txt /tmp/api-dependencies/
RUN PIP_EXTRA_INDEX_URL=https://download.pytorch.org/whl/${TORCH_CHANNEL} \
    PIP_NO_CACHE_DIR=1 PIP_DEFAULT_TIMEOUT=100 PIP_RETRIES=10 \
    python /opt/projectdavid/siblings/image_packages.py install api \
        --lock /tmp/api-dependencies/api_reqs_hashed.txt \
        --open /tmp/api-dependencies/api_unhashed_reqs.txt

# html2text and playwright are already installed by api_unhashed_reqs.txt.
RUN playwright install --with-deps chromium

# Install all Rust-compiled extensions
COPY --from=rust_builder /build/delta_normalizer/target/wheels/ /tmp/rs_wheels/
COPY --from=rust_builder /build/request_router/target/wheels/   /tmp/rs_wheels/
COPY --from=rust_builder /build/fc_parser/target/wheels/        /tmp/rs_wheels/
RUN python -m pip install --no-cache-dir --no-deps /tmp/rs_wheels/*.whl && \
    rm -rf /tmp/rs_wheels /tmp/api-dependencies

# The installed packages, not the checked-out source: ours at the versions of the list, one of each,
# one package behind `import jwt`, and what the API starts with.
RUN python /opt/projectdavid/siblings/image_packages.py check api && \
    python -c "import jwt; from importlib.metadata import packages_distributions; assert {name.lower() for name in packages_distributions().get('jwt', [])} == {'pyjwt'}; token = jwt.encode({'sub': 'build-smoke'}, 'build-only-test-key-not-a-secret-32', algorithm='HS256'); assert jwt.decode(token, 'build-only-test-key-not-a-secret-32', algorithms=['HS256'])['sub'] == 'build-smoke'" && \
    python -c "import boto3; from fastapi import FastAPI; from projectdavid_services.storage import validate_storage_configuration; FastAPI()"

COPY src /app/src
COPY docker/api/init_and_run_api.sh /app/init_and_run_api.sh
COPY docker/api/supervisord.conf    /etc/supervisor/conf.d/supervisord.conf

# Copy migration assets through a fresh layer and verify them during build.
COPY alembic.ini /tmp/alembic.ini
COPY migrations /app/migrations

RUN cp /tmp/alembic.ini /app/alembic.ini \
    && grep -q '^\[alembic\]' /app/alembic.ini \
    && test -s /app/alembic.ini \
    && rm /tmp/alembic.ini

RUN dos2unix /app/init_and_run_api.sh && chmod +x /app/init_and_run_api.sh

# What a deployment takes from this release for the host's other services (siblings.py, `carries`).
# An image that somebody builds by hand brings nothing along.
RUN carried=/opt/projectdavid/siblings/locked/platform; \
    test ! -d "$carried" || PYTHONPATH="$carried" python -c "import projectdavid_platform.runtime_deployment"

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app:/app/src/api

EXPOSE 9000

ENTRYPOINT ["/app/init_and_run_api.sh"]
CMD ["/usr/bin/supervisord", "-n"]
