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


# Install both requirement sets into one Python environment. The hashed lock
# owns overlapping dependencies; pip resolves the remainder against those pins.
# Never merge independently populated site-packages directories.
ARG TORCH_CHANNEL
COPY api_reqs_hashed.txt api_unhashed_reqs.txt /tmp/api-dependencies/
RUN python -c "from pathlib import Path; p = Path('/tmp/api-dependencies/api_reqs_hashed.txt'); p.with_name('constraints.txt').write_text(chr(10).join(line.rstrip().removesuffix(chr(92)).rstrip() for line in p.read_text().splitlines() if line and not line[0].isspace() and not line.startswith('#')) + chr(10))" && \
    export PIP_EXTRA_INDEX_URL=https://download.pytorch.org/whl/${TORCH_CHANNEL} && \
    python -m pip install --require-hashes --no-cache-dir --default-timeout=100 --retries 10 \
        -r /tmp/api-dependencies/api_reqs_hashed.txt && \
    python -m pip install --no-cache-dir --default-timeout=100 --retries 10 \
        -c /tmp/api-dependencies/constraints.txt \
        -r /tmp/api-dependencies/api_unhashed_reqs.txt opencv-python-headless

# html2text and playwright are already installed by api_unhashed_reqs.txt.
RUN playwright install --with-deps chromium

# Install all Rust-compiled extensions
COPY --from=rust_builder /build/delta_normalizer/target/wheels/ /tmp/rs_wheels/
COPY --from=rust_builder /build/request_router/target/wheels/   /tmp/rs_wheels/
COPY --from=rust_builder /build/fc_parser/target/wheels/        /tmp/rs_wheels/
RUN python -m pip install --no-cache-dir -c /tmp/api-dependencies/constraints.txt /tmp/rs_wheels/*.whl && \
    rm -rf /tmp/rs_wheels /tmp/api-dependencies

# Validate the installed distributions, not just the checked-out source.
RUN python -m pip check && \
    python -c "from importlib.metadata import version; from projectdavid_orm.projectdavid_orm import models; assert version('projectdavid-orm') == '1.27.0'; assert {'pd_native_bytes', 'pd_native_events', 'pd_raw_bytes', 'pd_raw_receipts', 'pd_inventory_pauses', 'pd_vector_erasure_cutoffs', 'pd_storage_billing_owners', 'pd_storage_billing_intents', 'coding_git_links', 'coding_workspace_repositories'} <= set(models.Base.metadata.tables); assert 'reasoning_effort' in models.Assistant.__table__.columns; assert 'reasoning_effort' in models.Run.__table__.columns" && \
    python -c "import jwt; from importlib.metadata import packages_distributions; assert {name.lower() for name in packages_distributions().get('jwt', [])} == {'pyjwt'}; token = jwt.encode({'sub': 'build-smoke'}, 'build-only-test-key-not-a-secret-32', algorithm='HS256'); assert jwt.decode(token, 'build-only-test-key-not-a-secret-32', algorithms=['HS256'])['sub'] == 'build-smoke'" && \
    python -c "from importlib.metadata import version; from fastapi import FastAPI; from fastapi.routing import APIRoute; from projectdavid_common.schemas.enums import ReasoningEffort; assert version('fastapi') == '0.115.5'; assert version('starlette') == '0.41.2'; assert version('projectdavid-common') == '0.85.0'; assert ReasoningEffort.high.value == 'high'; FastAPI()" && \
    python -c "import boto3; from importlib.metadata import version; from packaging.version import Version; from projectdavid_services.storage import validate_storage_configuration; assert Version(version('projectdavid-services')) >= Version('1.5.0')" && \
    python -c "from projectdavid_common.schemas.usage_schema import UsageAttempt; field = UsageAttempt.model_fields['cache_write_input_tokens']; assert field.default is None and not field.is_required(); assert UsageAttempt.model_construct().cache_write_input_tokens is None; assert UsageAttempt.model_construct(cache_write_input_tokens=0).model_dump(include={'cache_write_input_tokens'}) == {'cache_write_input_tokens': 0}" && \
    python -c "from projectdavid_common.constants.ai_model_map import translate_model_id; models = ('global.amazon.ergo-1.0', 'openai.gpt-oss-120b-1:0', 'openai.gpt-oss-20b-1:0', 'global.moonshotai.kimi-k3.1', 'global.moonshotai.kimi-k3', 'qwen.qwen3-next-80b-a3b', 'qwen.qwen3-coder-next', 'qwen.qwen3-vl-235b-a22b'); assert all(translate_model_id('bedrock/' + model) == model for model in models)"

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

# Pre-bake the fast Rust gpt2 tokenizer for offline input_token_bound estimation.
ENV HF_HOME=/opt/hf-cache
RUN mkdir -p /opt/hf-cache && \
    python -c "from transformers import AutoTokenizer; tok = AutoTokenizer.from_pretrained('gpt2', use_fast=True, cache_dir='/opt/hf-cache/hub'); assert tok.backend_tokenizer is not None" && \
    python -c "from transformers import AutoTokenizer; tok = AutoTokenizer.from_pretrained('gpt2', use_fast=True, local_files_only=True, cache_dir='/opt/hf-cache/hub'); assert len(tok.backend_tokenizer.encode('hello world', add_special_tokens=False).ids) > 0"

ENV PYTHONUNBUFFERED=1
ENV PYTHONPATH=/app:/app/src/api

EXPOSE 9000

ENTRYPOINT ["/app/init_and_run_api.sh"]
CMD ["/usr/bin/supervisord", "-n"]
