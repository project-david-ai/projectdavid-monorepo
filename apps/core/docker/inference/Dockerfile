# =============================================================================
# docker/inference/Dockerfile
#
# Sovereign Forge — Inference Worker
# =============================================================================

# Every input is stated (INV-ARC-08): the base is named by the digest of its tag, so a rebuild
# gets the same vLLM, CUDA and Python packages, huggingface_hub among them. Move the tag and the
# digest together.
FROM vllm/vllm-openai:kimi-k3@sha256:e90e2603b2781936651ba019804137714367c69e10a7b25a2e57b46995225616

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# Tailscale: the static binaries of its official image, at a stated version and digest.
COPY --from=tailscale/tailscale:v1.106.6@sha256:b6f00ab1c0a8423591e587847c58ac21f64c043fc644a161a7f85791dbd94f45 \
    /usr/local/bin/tailscale /usr/local/bin/tailscaled /usr/local/bin/

RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    iptables \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/*

# Exact versions: requirements.txt beside this file, and this repository's own packages as every
# image gets them (docker/siblings/image_packages.py). The base brings packages of its own, which
# nothing here checks; huggingface_hub is one of them, so its version is the base's digest's.
COPY docker/siblings /opt/projectdavid/siblings
COPY docker/inference/requirements.txt /tmp/requirements.txt
RUN python3 /opt/projectdavid/siblings/image_packages.py install inference --base \
        --open /tmp/requirements.txt \
    && rm /tmp/requirements.txt \
    && python3 -c "import huggingface_hub"

COPY src/api/training/inference_worker.py /app/inference_worker.py
COPY src/api/training/runtime_capabilities.py /app/src/api/training/runtime_capabilities.py
COPY src/api/training/models /app/src/api/training/models
COPY src/api/training/db /app/src/api/training/db
COPY src/api/training/services /app/src/api/training/services

# Fail the image build if the inference worker import surface is incomplete.
RUN test -s /app/src/api/training/services/registry_service.py \
    && python3 -c "from src.api.training.services.registry_service import is_model_hub_runtime_endpoint"

COPY docker/inference/entrypoint.sh /app/entrypoint.sh

RUN chmod +x /app/entrypoint.sh

ENV PYTHONPATH=/app

EXPOSE 8265
EXPOSE 10001
EXPOSE 8000

ENTRYPOINT ["/app/entrypoint.sh"]
