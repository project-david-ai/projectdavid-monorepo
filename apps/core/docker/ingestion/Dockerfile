FROM python:3.11-slim-bookworm

WORKDIR /app
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app:/app/src/api \
    HF_HOME=/opt/huggingface \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false \
    HOME=/home/ingestion

RUN apt-get update && apt-get install -y --no-install-recommends \
        ca-certificates libatomic1 libgomp1 libmagic1 supervisor \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --uid 10001 --user-group --create-home --shell /usr/sbin/nologin ingestion \
    && install -d -o ingestion -g ingestion /opt/huggingface

# One environment, filled in one order, and checked: docker/siblings/image_packages.py. The lock
# names everything that is not ours, so nothing without a hash is left to install after it.
COPY docker/siblings /opt/projectdavid/siblings
COPY ingestion_reqs_hashed.txt /tmp/ingestion_reqs_hashed.txt
RUN PIP_NO_CACHE_DIR=1 PIP_ONLY_BINARY=:all: \
    PIP_EXTRA_INDEX_URL=https://download.pytorch.org/whl/cpu \
    python /opt/projectdavid/siblings/image_packages.py install ingestion \
        --lock /tmp/ingestion_reqs_hashed.txt \
    && rm /tmp/ingestion_reqs_hashed.txt

COPY src /app/src
COPY docker/ingestion/supervisord.conf /etc/ingestion-supervisord.conf

USER ingestion

# Fail the build on a missing import dependency or CPU wheel.
# Dummy URL is used for engine construction only; no database connection.
RUN DATABASE_URL=mysql+pymysql://unused@localhost/unused \
    python -c "import boto3, torch; assert torch.version.cuda is None; from projectdavid_services.storage import validate_storage_configuration; from projectdavid_orm import IngestionActivity; from sqlalchemy.orm import configure_mappers; configure_mappers(); from src.api.entities_api.services.ingestion import worker, query_runtime; from projectdavid_services.utilities.samba_client import SambaClient; import pdfplumber, docx, pptx"

# Download only what the production encoder needs, at its committed revision.
# No mutable model tag, model credentials or network-dependent cold start.
RUN python -c "from src.api.entities_api.services.ingestion.embeddings import EmbeddingRuntime, MODEL_IDENTITY; r = EmbeddingRuntime(MODEL_IDENTITY); r.encode(['Document indexing smoke test.']); r.encode_query('Find the document.'); print('Harrier online smoke passed')"

ENV HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1

RUN python -c "from src.api.entities_api.services.ingestion.embeddings import EmbeddingRuntime, MODEL_IDENTITY; r = EmbeddingRuntime(MODEL_IDENTITY); r.encode(['Document indexing smoke test.']); r.encode_query('Find the document.'); print('Harrier offline smoke passed')"

# Metadata only: the deployment must not publish this port on the host.
EXPOSE 9011
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
    CMD ["/usr/bin/supervisorctl", "-c", "/etc/ingestion-supervisord.conf", "status"]

CMD ["/usr/bin/supervisord", "-c", "/etc/ingestion-supervisord.conf"]
