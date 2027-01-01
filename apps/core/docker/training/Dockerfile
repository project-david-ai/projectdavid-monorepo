# -------------------------
# MULTI-STAGE DOCKERFILE (ProjectDavid Training Stack)
# -------------------------
#
# This image is shared by training-api and training-worker.
# training-worker runs unsloth fine-tuning jobs as direct subprocesses.
# Ray is NOT used here — inference_worker owns the Ray cluster.
# -------------------------

FROM python:3.12-slim AS runtime

WORKDIR /app

# gcc/g++ MUST be present at runtime — Triton compiles CUDA kernels
# on first inference, not at build time.
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    gcc \
    g++ \
    build-essential \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*

# One environment, filled in one order, and checked: docker/siblings/image_packages.py. The heavy
# ML packages (torch, unsloth, xformers, bitsandbytes) carry no hash; training_reqs_unhashed.txt
# names them and the index of their CUDA builds, and the lock's versions bind them.
COPY docker/siblings /opt/projectdavid/siblings
COPY training_reqs_hashed.txt training_reqs_unhashed.txt /tmp/training-dependencies/
RUN PIP_NO_CACHE_DIR=1 PIP_DEFAULT_TIMEOUT=6000 PIP_RETRIES=30 \
    python /opt/projectdavid/siblings/image_packages.py install training \
        --lock /tmp/training-dependencies/training_reqs_hashed.txt \
        --open /tmp/training-dependencies/training_reqs_unhashed.txt \
    && rm -rf /tmp/training-dependencies

ENV PATH="/usr/local/bin:$PATH" \
    PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

# training-api and training-worker both use this image.
#
# Copy through a fresh staging location rather than directly into /app.
# The explicit integrity checks prevent a corrupt Docker build/cache layer
# from silently publishing an empty training application or worker entrypoint.
COPY src/api/training /tmp/projectdavid-training-src

RUN test -s /tmp/projectdavid-training-src/app.py \
    && test -s /tmp/projectdavid-training-src/worker.py \
    && mkdir -p /app/src/api/training \
    && cp -R /tmp/projectdavid-training-src/. /app/src/api/training/ \
    && test -s /app/src/api/training/app.py \
    && test -s /app/src/api/training/worker.py \
    && rm -rf /tmp/projectdavid-training-src

# training-worker overrides CMD via docker-compose command:
#   command: ["python", "src/api/training/worker.py"]

# training-api port
EXPOSE 9001

# Default: training-api
CMD ["python", "-m", "uvicorn", "src.api.training.app:app", "--host", "0.0.0.0", "--port", "9001"]
