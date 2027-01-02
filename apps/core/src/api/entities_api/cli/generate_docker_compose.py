from pathlib import Path


def generate_dev_docker_compose() -> None:

    # Use the current working directory (where the user runs the command)
    # This ensures it drops into the project root regardless of where the package is installed.
    output_path = Path.cwd() / "docker-compose.yml"

    if output_path.exists():
        print(f"⚠️  {output_path.name} already exists – generation skipped.")
        return

    compose_yaml = """\
# Docker keeps a container's log for good unless it is told how much: here each service keeps this many
# files of this size (CONTAINER_LOG_MAX_SIZE and CONTAINER_LOG_MAX_FILES in .env).
x-bounded-logs: &bounded-logs
  driver: json-file
  options:
    max-size: "${CONTAINER_LOG_MAX_SIZE:-50m}"
    max-file: "${CONTAINER_LOG_MAX_FILES:-3}"

# The most memory that a service may take is <ITS NAME>_MEMORY_LIMIT in .env, and 0 is no limit. Where
# the need follows your data, your models or another setting, there is none until you set one.
services:

  db:
    image: mysql:8.0
    container_name: my_mysql_cosmic_catalyst
    restart: always
    logging: *bounded-logs
    mem_limit: ${DB_MEMORY_LIMIT:-0}
    environment:
      MYSQL_ROOT_PASSWORD: ${MYSQL_ROOT_PASSWORD:?Set it in .env}
      MYSQL_DATABASE: entities_db
      MYSQL_USER: api_user
      MYSQL_PASSWORD: ${MYSQL_PASSWORD:?Set it in .env}
    volumes:
      - mysql_data:/var/lib/mysql
    # Every data store is published to this host only and asks for a credential of the
    # deployment. From another machine, reach it through an SSH tunnel or a private network.
    ports:
      - "127.0.0.1:3307:3306"
    healthcheck:
      test: ["CMD", "mysqladmin", "ping", "-h", "localhost"]
      interval: 10s
      timeout: 5s
      retries: 5
    networks:
      - my_custom_network

  qdrant:
    image: qdrant/qdrant:latest
    container_name: qdrant_server
    restart: always
    logging: *bounded-logs
    mem_limit: ${QDRANT_MEMORY_LIMIT:-0}
    ports:
      - "127.0.0.1:6333:6333"
      - "127.0.0.1:6334:6334"
    volumes:
      - qdrant_storage:/qdrant/storage
    environment:
      QDRANT__STORAGE__STORAGE_PATH: "/qdrant/storage"
      QDRANT__SERVICE__GRPC_PORT: "6334"
      QDRANT__LOG_LEVEL: "INFO"
      QDRANT__SERVICE__API_KEY: ${QDRANT_API_KEY:?Set it in .env}
    networks:
      - my_custom_network

  redis:
    image: redis:7
    container_name: redis
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${REDIS_MEMORY_LIMIT:-0}
    command: ["redis-server", "--requirepass", "${REDIS_PASSWORD:?Set it in .env}"]
    ports:
      - "127.0.0.1:6379:6379"
    volumes:
      - redis_data:/data
    networks:
      - my_custom_network

  browser:
    image: ghcr.io/browserless/chromium:latest
    container_name: browserless_chromium
    restart: always
    logging: *bounded-logs
    mem_limit: ${BROWSER_MEMORY_LIMIT:-3g}
    # No published port: the network below has no way out, and only the API drives the browser.
    environment:
      - MAX_CONCURRENT_SESSIONS=10
      - CONNECTION_TIMEOUT=60000
    # A network that only the API shares, with no way out (spec 017, INV-GWY-06): Core fetches
    # every request of a page itself (PI-06), so a request that escapes the page's settings
    # reaches nothing but the API.
    networks:
      - web_render_network

  searxng:
    image: searxng/searxng:latest
    container_name: searxng
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${SEARXNG_MEMORY_LIMIT:-1g}
    # No published port: the network below has no way out, and only the API queries SearxNG.
    volumes:
      - ./docker/searxng:/etc/searxng
    environment:
      - SEARXNG_BASE_URL=http://localhost:8080/
      # The deployment's generated key, under the name that SearxNG reads (spec 017).
      - SEARXNG_SECRET=${SEARXNG_SECRET_KEY:?Generate the SearxNG key (SEARXNG_SECRET_KEY)}
    # A network that only the API shares, with no way out (spec 017, INV-GWY-06). Every request
    # to an engine goes through the relay beside it (its settings' outgoing proxy) to the agent
    # egress plane, which lets through only the engines' hosts (INV-GWY-05). No Redis: it keeps
    # no state.
    networks:
      - search_network

  # SearxNG's way out (spec 017): it shares SearxNG's network namespace and nothing else, listens
  # on 127.0.0.1:3128 (SearxNG's outgoing proxy) and copies each connection to the agent egress
  # plane's search socket, which checks it. It runs Core's API image as an unprivileged user,
  # mounts only that socket's volume and decides nothing. Recreate it whenever SearxNG is
  # recreated: it lives in SearxNG's namespace.
  searxng-relay:
    build:
      context: .
      dockerfile: docker/api/Dockerfile
    container_name: searxng_relay
    restart: always
    logging: *bounded-logs
    mem_limit: ${SEARXNG_RELAY_MEMORY_LIMIT:-256m}
    network_mode: "service:searxng"
    user: "65534:65534"
    entrypoint: ["python", "-m", "src.api.entities_api.agentegress.relay"]
    command: []
    working_dir: /app
    cap_drop:
      - ALL
    security_opt:
      - no-new-privileges:true
    read_only: true
    volumes:
      - agent_egress_search:/run/agent-egress-search
    environment:
      - AGENT_EGRESS_SEARCH_DIR
    depends_on:
      - searxng
      - agent-egress

  jaeger:
    image: jaegertracing/all-in-one:latest
    container_name: jaeger_ui
    restart: always
    logging: *bounded-logs
    mem_limit: ${JAEGER_MEMORY_LIMIT:-2g}
    environment:
      - COLLECTOR_OTLP_ENABLED=true
      # A trace goes after three days. Its memory, the default, keeps every one until it restarts.
      - SPAN_STORAGE_TYPE=badger
      - BADGER_SPAN_STORE_TTL=72h
    ports:
      - "127.0.0.1:16686:16686"
      - "127.0.0.1:14250:14250"
    networks:
      - my_custom_network

  otel-collector:
    image: otel/opentelemetry-collector-contrib:latest
    container_name: otel_collector
    restart: always
    logging: *bounded-logs
    mem_limit: ${OTEL_COLLECTOR_MEMORY_LIMIT:-1g}
    command: ["--config=/etc/otel-config.yaml"]
    volumes:
      - ./docker/otel/otel-config.yaml:/etc/otel-config.yaml
    ports:
      - "127.0.0.1:4317:4317"
      - "127.0.0.1:4318:4318"
    depends_on:
      - jaeger
    networks:
      - my_custom_network

  # ---------------------------------------------------------------------------
  # ollama — Local Ollama inference (ai profile only)
  # ---------------------------------------------------------------------------
  ollama:
    image: ollama/ollama:latest
    container_name: ollama
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${OLLAMA_MEMORY_LIMIT:-0}
    profiles: ["ai"]
    ports:
      - "127.0.0.1:11434:11434"
    volumes:
      - ollama_data:/root/.ollama
    networks:
      - my_custom_network

  # ---------------------------------------------------------------------------
  # training-api — Fine-tuning REST API (no GPU required)
  # Opt-in: docker compose --profile training up
  # ---------------------------------------------------------------------------
  training-api:
    build:
      context: .
      dockerfile: docker/training/Dockerfile
    container_name: training_api
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${TRAINING_API_MEMORY_LIMIT:-2g}
    profiles: ["training"]
    environment:
      - DATABASE_URL=${DATABASE_URL}
      - REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0
      - SHARED_PATH=/mnt/training_data
      # The storage settings that this service reads, from .env where it sets them.
      - STORAGE_BACKEND
      - STORAGE_LOCAL_ROOT
      - STORAGE_S3_BUCKET
      - STORAGE_S3_REGION
      - STORAGE_S3_PREFIX
      - STORAGE_S3_ENDPOINT_URL
      - STORAGE_S3_ALLOW_INSECURE_ENDPOINT
      - STORAGE_S3_KMS_KEY_ID
      - STORAGE_S3_HARD_DELETE_VERSIONS
      - STORAGE_S3_MAX_ATTEMPTS
      - STORAGE_S3_CONNECT_TIMEOUT
      - STORAGE_S3_READ_TIMEOUT
      - SMBCLIENT_SERVER
      - SMBCLIENT_SHARE
      - SMBCLIENT_USERNAME
      - SMBCLIENT_PASSWORD
      - SMBCLIENT_PORT
      # Optional settings of job and deployment requests, from .env where it sets them.
      - DEFAULT_NODE_ID
      - INFERENCE_POLL_INTERVAL
      - SCRATCH_PATH
      - MIN_SAMBA_FREE_GB
      - MIN_SCRATCH_FREE_GB
      - PYTHONUNBUFFERED=1
    ports:
      - "9001:9001"
    volumes:
      - ${SHARED_PATH:-./shared_data}:/mnt/training_data
      - ./src:/app/src
    depends_on:
      - redis
      - training-worker
    networks:
      - my_custom_network

  # ---------------------------------------------------------------------------
  # training-worker — Ray WORKER node
  # Joins the Ray cluster via ray://inference_worker:10001
  # Opt-in: docker compose --profile training up
  # ---------------------------------------------------------------------------
  training-worker:
    build:
      context: .
      dockerfile: docker/training/Dockerfile
    container_name: training_worker
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${TRAINING_WORKER_MEMORY_LIMIT:-0}
    profiles: ["training"]
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: all
              capabilities: [gpu]
    environment:
      - REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0
      - SHARED_PATH=/mnt/training_data
      - HF_CACHE_PATH=/root/.cache/huggingface
      - DATABASE_URL=${DATABASE_URL}
      # The storage settings that this service reads, from .env where it sets them.
      - STORAGE_BACKEND
      - STORAGE_LOCAL_ROOT
      - STORAGE_S3_BUCKET
      - STORAGE_S3_REGION
      - STORAGE_S3_PREFIX
      - STORAGE_S3_ENDPOINT_URL
      - STORAGE_S3_ALLOW_INSECURE_ENDPOINT
      - STORAGE_S3_KMS_KEY_ID
      - STORAGE_S3_HARD_DELETE_VERSIONS
      - STORAGE_S3_MAX_ATTEMPTS
      - STORAGE_S3_CONNECT_TIMEOUT
      - STORAGE_S3_READ_TIMEOUT
      - SMBCLIENT_SERVER
      - SMBCLIENT_SHARE
      - SMBCLIENT_USERNAME
      - SMBCLIENT_PASSWORD
      - SMBCLIENT_PORT
      - NODE_ID=${NODE_ID:-}
      - PYTHONUNBUFFERED=1
      - NVIDIA_VISIBLE_DEVICES=all
      - NVIDIA_DRIVER_CAPABILITIES=compute,utility
      - HF_TOKEN=${HF_TOKEN:-}
      - HF_HUB_OFFLINE=0
    volumes:
      - ${SHARED_PATH:-./shared_data}:/mnt/training_data
      - ${HF_CACHE_PATH}:/root/.cache/huggingface
      - ./src/api/training:/app/src/api/training
    networks:
      - my_custom_network
    depends_on:
      - redis
    command: ["python", "src/api/training/worker.py"]

  # ---------------------------------------------------------------------------
  # inference-worker — Ray HEAD node
  # Owns the GPU, runs Ray Serve, hosts the InferenceReconciler.
  # All vLLM inference is managed here via Ray Serve deployments.
  # VLLM_BASE_URL on the main api points to this container.
  # Opt-in: docker compose --profile training up
  # ---------------------------------------------------------------------------
  inference-worker:
    build:
      context: .
      dockerfile: docker/inference/Dockerfile
    container_name: inference_worker
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${INFERENCE_WORKER_MEMORY_LIMIT:-0}
    profiles: ["training"]
    deploy:
      resources:
        reservations:
          devices:
            - driver: nvidia
              count: all
              capabilities: [gpu]
    environment:
      - RAY_DASHBOARD_PORT=${RAY_DASHBOARD_PORT:-8265}
      - RAY_CLIENT_SERVER_PORT=10001
      - SERVE_HTTP_PORT=8000
      - SHARED_PATH=/mnt/training_data
      - HF_CACHE_PATH=/root/.cache/huggingface
      - DATABASE_URL=${DATABASE_URL}
      - NODE_ID=${NODE_ID:-}
      - PYTHONUNBUFFERED=1
      - NVIDIA_VISIBLE_DEVICES=all
      - NVIDIA_DRIVER_CAPABILITIES=compute,utility
      - RAY_IGNORE_VERSION_MISMATCH=1
      - HF_TOKEN=${HF_TOKEN:-}
      - HF_HUB_OFFLINE=0
    ports:
      # Ray and Ray Serve ask their callers for no credential: this host only. To
      # reach the Ray client port over a private network, name that interface's
      # address in RAY_BIND_ADDRESS.
      - "127.0.0.1:8002:8000"
      - "127.0.0.1:8265:8265"
      - "${RAY_BIND_ADDRESS:-127.0.0.1}:10001:10001"
    volumes:
      - ${SHARED_PATH:-./shared_data}:/mnt/training_data
      - ${HF_CACHE_PATH}:/root/.cache/huggingface
      - ./src/api/training:/app/src/api/training
    networks:
      - my_custom_network
    depends_on:
      - redis

  api:
    build:
      context: .
      dockerfile: docker/api/Dockerfile
    container_name: fastapi_cosmic_catalyst
    restart: always
    logging: *bounded-logs
    mem_limit: ${API_MEMORY_LIMIT:-4g}
    env_file:
      - .env
    environment:
      - DATABASE_URL=${DATABASE_URL}
      - SANDBOX_SERVER_URL=http://sandbox:8000
      - QDRANT_URL=http://qdrant:6333
      - QDRANT_API_KEY=${QDRANT_API_KEY:?Set it in .env}
      - INGESTION_EMBEDDING_MODEL=microsoft/harrier-oss-v1-0.6b@f9b9dc8d367d443f2479d27aa5d8d2850c0774ee
      - INGESTION_QUERY_URL=http://ingestion-worker:9011
      - INGESTION_QUERY_TOKEN=${INGESTION_QUERY_TOKEN:?Generate the internal ingestion token}
      - REDIS_URL=redis://:${REDIS_PASSWORD}@redis:6379/0
      - BROWSER_WS_ENDPOINT=ws://browser:3000
      - DEFAULT_SECRET_KEY=${DEFAULT_SECRET_KEY}
      - SEARXNG_URL=http://searxng:8080
      - OTEL_SERVICE_NAME=api-api
      - OTEL_EXPORTER_OTLP_ENDPOINT=http://otel-collector:4317
      - OTEL_EXPORTER_OTLP_PROTOCOL=grpc
      - OTEL_TRACES_EXPORTER=otlp
      - OTEL_METRICS_EXPORTER=none
      - OTEL_LOGS_EXPORTER=none
      - OLLAMA_BASE_URL=http://ollama:11434/v1
      - VLLM_BASE_URL=http://inference_worker:8000
      - SHARED_PATH=/app/shared_data
      - ASSISTANTS_BASE_URL=http://api:9000
      - DOWNLOAD_BASE_URL=http://api:9000/v1/files/download
    # API entrypoint completes Alembic before Uvicorn binds this port.
    healthcheck:
      test: ["CMD", "python", "-c", "import socket; socket.create_connection(('127.0.0.1', 9000), 2).close()"]
      interval: 5s
      timeout: 3s
      start_period: 60s
      retries: 30
    ports:
      - "9000:9000"
    volumes:
      - ./src:/app/src
      - ${SHARED_PATH}:/app/shared_data
      # The git proxy's control socket (spec 016, phase 2c): the API opens each coding
      # session's git socket there with the session's grant, and only the API and the proxy
      # mount it. The app's private key and client secret are files that the API alone mounts
      # when an operator turns git on (CODING_GIT_GITHUB_PRIVATE_KEY_FILE, .env.example).
      - coding_git_control:/run/coding-git-control
      # The egress proxy's control socket for Core (spec 016, tasks T059): the API opens each
      # coding session's egress socket there, for the host list of the session's admission,
      # and only the API and the proxy mount it; the sandbox never does.
      - coding_egress_control:/run/coding-egress-control
      # The agent egress plane's socket for Core (spec 017): every connection whose destination
      # a tenant or a model chooses (MCP, web reads, favicons) is a tunnel of the plane, and
      # only the API and the plane mount it.
      - agent_egress:/run/agent-egress
      # What proves that nobody changed the execution ledger, kept outside the database for as
      # long as the ledger (docs/execution-ledger-anchors.md).
      - ledger_anchors:/app/ledger_anchors
    depends_on:
      db:
        condition: service_healthy
      sandbox:
        condition: service_started
      qdrant:
        condition: service_started
      redis:
        condition: service_started
      browser:
        condition: service_started
      searxng:
        condition: service_started
      agent-egress:
        condition: service_started
      otel-collector:
        condition: service_started
    networks:
      - my_custom_network
      - sandbox_network
      # The browser's and SearxNG's own networks, which only the API shares with them (spec 017).
      - web_render_network
      - search_network

  ingestion-worker:
    image: thanosprime/projectdavid-core-ingestion-worker:${INGESTION_IMAGE_TAG:?Set the published ingestion image tag}
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${INGESTION_WORKER_MEMORY_LIMIT:-8g}
    environment:
      - DATABASE_URL=${DATABASE_URL}
      - QDRANT_URL=http://qdrant:6333
      - QDRANT_API_KEY=${QDRANT_API_KEY:?Set it in .env}
      - SMBCLIENT_SERVER=${SMBCLIENT_SERVER:-samba}
      - SMBCLIENT_SHARE=${SMBCLIENT_SHARE:-cosmic_share}
      - SMBCLIENT_USERNAME=${SMBCLIENT_USERNAME:-samba_user}
      - SMBCLIENT_PASSWORD=${SMBCLIENT_PASSWORD}
      - INGESTION_EMBEDDING_MODEL=microsoft/harrier-oss-v1-0.6b@f9b9dc8d367d443f2479d27aa5d8d2850c0774ee
      - INGESTION_QUERY_TOKEN=${INGESTION_QUERY_TOKEN:?Generate the internal ingestion token}
      - INGESTION_CPU_THREADS=${INGESTION_CPU_THREADS:-4}
    depends_on:
      api:
        condition: service_healthy
      qdrant:
        condition: service_started
      samba:
        condition: service_started
    networks:
      - my_custom_network

  # ---------------------------------------------------------------------------
  # router — Rust request router (pd_router)
  # Sits between nginx and FastAPI. Owns the connection pool for the
  # /v1/completions SSE streaming hot path. Handles concurrent inference
  # requests without Python GIL contention.
  # Part of the base stack — starts by default with the platform.
  # ---------------------------------------------------------------------------
  router:
    build:
      context: .
      dockerfile: docker/router/Dockerfile
    container_name: pd_router
    restart: always
    logging: *bounded-logs
    mem_limit: ${ROUTER_MEMORY_LIMIT:-512m}
    environment:
      - UPSTREAM_URL=http://api:9000
      - LISTEN_PORT=9100
      - LOG_LEVEL=pd_router=info
    ports:
      - "9100:9100"
    depends_on:
      - api
    healthcheck:
      test: ["CMD", "curl", "-f", "http://localhost:9100/_router/health"]
      interval: 10s
      timeout: 3s
      start_period: 5s
      retries: 3
    networks:
      - my_custom_network

  sandbox:
    build:
      context: .
      dockerfile: docker/sandbox/Dockerfile
    container_name: sandbox_api
    restart: always
    logging: *bounded-logs
    # What the service's runs may take of this host together (spec 013 FR-023; INV-SBX-20). When
    # the host runs short, the sandbox yields first: half the CPU weight of another service, and
    # first in line for the kernel's out-of-memory killer. The process cap leaves room for about
    # 160 runs at once (about 50 tasks for a running execution). The memory and CPU caps are half
    # of the smallest machine that the platform supports (4 cores, 16 GB): set your own in .env,
    # no more CPUs than the machine has, or 0 for none. At the memory cap the kernel ends runs,
    # those first that hold the most of their own limit, and not the service.
    cpu_shares: 512
    oom_score_adj: 500
    pids_limit: ${SANDBOX_SERVICE_PIDS_LIMIT:-8192}
    mem_limit: ${SANDBOX_SERVICE_MEMORY_LIMIT:-8g}
    cpus: ${SANDBOX_SERVICE_CPUS:-2}
    # What gVisor, the default runtime, needs from the container and nothing more (measured,
    # specs/013-execution-sandbox; INV-SBX-09): Docker's seccomp and AppArmor profiles off, no
    # device, and of Docker's capabilities only the four that the image's supervisor, which
    # runs as root, uses to run the service as its unprivileged user.
    cap_drop:
      - ALL
    cap_add:
      - DAC_OVERRIDE
      - KILL
      - SETGID
      - SETUID
    security_opt:
      - seccomp:unconfined
      - apparmor:unconfined
    # No published port: only the API reaches the sandbox (INV-SBX-11).
    volumes:
      - ./src/api/sandbox:/app/sandbox
      - /tmp/sandbox_logs:/app/logs
      # The coding workspaces (spec 016) live on a volume of their own, so that they outlive the
      # container until their retention ends; only the sandbox mounts it.
      - coding_workspaces:/app/coding_workspaces
      # The egress proxy's sockets (phase 2b), read-only: a session whose Run has network gets
      # its own socket from here, which the API opened for the session's admission.
      - coding_egress:/run/coding-egress:ro
      # The git proxy's sockets (phase 2c), read-only: a session whose Run asks for git gets its
      # own socket from here, which the API opened with the session's grant.
      - coding_git:/run/coding-git:ro
    # Only the names that the sandbox service reads, never the whole .env (INV-SBX-11). A name
    # with no value takes it from .env or the shell, and stays unset when neither has it.
    # SANDBOX_SERVICE_KEY is the one credential: the API accepts it for its internal sandbox
    # routes and nothing else (INV-SBX-17). The setup tools write it into .env; a .env that
    # you keep by hand needs it (openssl rand -hex 32).
    environment:
      - SANDBOX_SERVICE_KEY
      - SANDBOX_API_BASE_URL
      - SANDBOX_RUNTIME
      - SANDBOX_UNSAFE_ALLOW_UNISOLATED_CODE
      - SANDBOX_GVISOR_PLATFORM
      - SANDBOX_GVISOR_RUNSC
      - SANDBOX_GVISOR_STATE_DIR
      - SANDBOX_GVISOR_CGROUPS
      - SANDBOX_GVISOR_RO_PATHS
      - SANDBOX_GVISOR_PYTHONPATH
      - SANDBOX_GVISOR_DEBUG_LOG
      - SANDBOX_LIMIT_WALL_SECONDS
      - SANDBOX_LIMIT_CPU_SECONDS
      - SANDBOX_LIMIT_MEMORY_MB
      - SANDBOX_LIMIT_PROCESSES
      - SANDBOX_LIMIT_FILE_SIZE_MB
      - SANDBOX_LIMIT_OPEN_FILES
      - SANDBOX_LIMIT_TMP_MB
      - SANDBOX_LIMIT_WORKSPACE_MB
      - SANDBOX_LIMIT_OUTPUT_MB
      # What one account may hold at a time (spec 013 FR-019): each has a default.
      - SANDBOX_EXECUTIONS_PER_OWNER
      - SANDBOX_SHELLS_PER_OWNER
      - SANDBOX_RUN_WORKSPACE_BYTES_PER_OWNER
      # Coding sessions (spec 016): every one has a bounded default.
      - CODING_ENVIRONMENTS
      - CODING_WORKSPACE_ROOT
      - CODING_WORKSPACE_BYTES
      - CODING_WORKSPACE_RETENTION_SECONDS
      - CODING_SESSIONS_PER_OWNER
      - CODING_SESSIONS_TOTAL
      - CODING_WORKSPACES_PER_OWNER
      - CODING_SESSION_IDLE_SECONDS
      - CODING_SESSION_LIFETIME_SECONDS
      - CODING_SESSION_MEMORY_BYTES
      - CODING_SESSION_PROCESSES
      - CODING_SESSION_TMP_BYTES
      - CODING_SESSION_CPUS
      - CODING_SESSION_CPU_SECONDS
      - CODING_CALL_TIMEOUT_SECONDS
      - CODING_CALL_MAX_TIMEOUT_SECONDS
      - CODING_NO_OUTPUT_SECONDS
      - CODING_MAX_OUTPUT_CHARS
      - CODING_MAX_EDIT_BYTES
      - CODING_UNDO_DEPTH
      - CODING_EGRESS_RUN_DIR
      - CODING_GIT_RUN_DIR
    # A network of its own that only the API shares, with no route out (INV-SBX-11).
    networks:
      - sandbox_network

  # The egress proxy of coding sessions (spec 016, phase 2b): a session whose Run declares an
  # allow-list reaches out through it and nothing else. It runs Core's API image with an entry
  # point of its own, on a network that no other service joins, and shares with the sandbox only
  # the volume of its sockets. It serves no session until CODING_EGRESS_ENABLED is true; then it
  # creates the deployment's egress CA, once, in a volume that only it mounts.
  coding-egress:
    build:
      context: .
      dockerfile: docker/api/Dockerfile
    container_name: coding_egress
    restart: always
    logging: *bounded-logs
    mem_limit: ${CODING_EGRESS_MEMORY_LIMIT:-0}
    # Root only to put its network rules in place (NET_ADMIN) and to give its sockets' volume to
    # the unprivileged user that it becomes before it serves anything (CHOWN, SETUID, SETGID);
    # by then it holds no capability at all (INV-COD-15).
    user: "0:0"
    entrypoint: ["python", "-m", "src.api.entities_api.egress"]
    command: []
    working_dir: /app
    cap_drop:
      - ALL
    cap_add:
      - NET_ADMIN
      - CHOWN
      - SETUID
      - SETGID
    security_opt:
      - no-new-privileges:true
    read_only: true
    tmpfs:
      - /tmp
    volumes:
      - coding_egress:/run/coding-egress
      - coding_egress_control:/run/coding-egress-control
      - coding_egress_ca:/var/lib/coding-egress-ca
    # Only the proxy's own settings, never the whole .env: it holds no credential.
    environment:
      - CODING_EGRESS_ENABLED
      - CODING_EGRESS_RUN_DIR
      - CODING_EGRESS_CONTROL_DIR
      - CODING_EGRESS_CA_CERT_FILE
      - CODING_EGRESS_CA_KEY_FILE
      - CODING_EGRESS_REQUESTS_PER_MINUTE
      - CODING_EGRESS_MAX_CONNECTIONS
      - CODING_EGRESS_BYTES_IN
      - CODING_EGRESS_BYTES_OUT
      - CODING_EGRESS_REQUEST_SECONDS
      # The size of the cache of anonymous downloads, in memory (T083); 0 is off.
      - CODING_EGRESS_CACHE_MB
      # The operator's private origins and its own CA for them (T058): an internal name that
      # public resolvers do not know comes from the operator's own override (extra_hosts),
      # and the CA file is mounted there too.
      - CODING_EGRESS_PRIVATE_ORIGINS
      - CODING_EGRESS_PRIVATE_CA_FILE
    # Public resolvers: its rules refuse the private addresses that a host's own resolver often
    # has, and a resolver inside a private network could answer a public name with an internal
    # address.
    dns:
      - 1.1.1.1
      - 8.8.8.8
    networks:
      - coding_egress_network

  # The git proxy of coding sessions (spec 016, phase 2c): a session whose Run asks for git
  # fetches and pushes its workspace's repository through it, and the token that it adds lives
  # here alone, in memory. It runs Core's API image with an entry point of its own, on a network
  # that no other service joins. The API opens each session's socket on its control socket, in a
  # volume that only the two mount; the sandbox reads the sessions' sockets from a second volume.
  # It serves nothing until CODING_GIT_ENABLED is true.
  coding-git:
    build:
      context: .
      dockerfile: docker/api/Dockerfile
    container_name: coding_git
    restart: always
    logging: *bounded-logs
    mem_limit: ${CODING_GIT_MEMORY_LIMIT:-512m}
    # Root only to put its network rules in place (NET_ADMIN) and to give its volumes to the
    # unprivileged user that it becomes before it serves anything (CHOWN, SETUID, SETGID); by
    # then it holds no capability at all (INV-COD-19).
    user: "0:0"
    entrypoint: ["python", "-m", "src.api.entities_api.gitproxy"]
    command: []
    working_dir: /app
    cap_drop:
      - ALL
    cap_add:
      - NET_ADMIN
      - CHOWN
      - SETUID
      - SETGID
    security_opt:
      - no-new-privileges:true
    read_only: true
    tmpfs:
      - /tmp
    volumes:
      - coding_git_control:/run/coding-git-control
      - coding_git:/run/coding-git
    # Only the proxy's own settings, never the whole .env: the app's key stays with the API.
    environment:
      - CODING_GIT_ENABLED
      - CODING_GIT_CONTROL_DIR
      - CODING_GIT_RUN_DIR
      - CODING_GIT_REQUESTS_PER_MINUTE
      - CODING_GIT_MAX_CONNECTIONS
      - CODING_GIT_BYTES_IN
      - CODING_GIT_PUSH_BYTES
      - CODING_GIT_PUSHES_PER_SESSION
      - CODING_GIT_REQUEST_SECONDS
      # The operator's git host (spec 016, tasks T072): github.com unless it names a GHE.com
      # subdomain or a GitHub Enterprise Server, with a server's private networks and CA file.
      - CODING_GIT_GITHUB_URL
      - CODING_GIT_GITHUB_NETWORKS
      - CODING_GIT_GITHUB_CA_FILE
    # Public resolvers, as for the egress proxy: its rules refuse private addresses.
    dns:
      - 1.1.1.1
      - 8.8.8.8
    networks:
      - coding_git_network

  # The agent egress plane (spec 017): every connection of Core whose destination a tenant or a
  # model chooses (MCP calls and discovery, web reads and every request of a page, favicons) and
  # every request of SearxNG to its engines leaves through it, and through nothing else. It runs
  # Core's API image with an entry point of its own, on a network that no other service joins:
  # it checks each tunnel's address again, bounds tunnels per owner, per Run and in all, keeps
  # one record line per tunnel, and holds no credential. Core reaches it on a socket in a volume
  # that only the two mount, SearxNG's relay on a socket in a second one. Without it those
  # connections fail; they never leave from Core directly.
  agent-egress:
    build:
      context: .
      dockerfile: docker/api/Dockerfile
    container_name: agent_egress
    restart: always
    logging: *bounded-logs
    mem_limit: ${AGENT_EGRESS_MEMORY_LIMIT:-512m}
    # Root only to put its network rules in place (NET_ADMIN) and to give its sockets' volumes
    # to the unprivileged user that it becomes before it serves anything (CHOWN, SETUID,
    # SETGID); by then it holds no capability at all (INV-GWY-03).
    user: "0:0"
    entrypoint: ["python", "-m", "src.api.entities_api.agentegress"]
    command: []
    working_dir: /app
    cap_drop:
      - ALL
    cap_add:
      - NET_ADMIN
      - CHOWN
      - SETUID
      - SETGID
    security_opt:
      - no-new-privileges:true
    read_only: true
    tmpfs:
      - /tmp
    volumes:
      - agent_egress:/run/agent-egress
      - agent_egress_search:/run/agent-egress-search
    # Only the plane's own settings, never the whole .env: it holds no credential. The
    # operator's private MCP origins are Core's own setting, which the plane reads at start.
    environment:
      - AGENT_EGRESS_RUN_DIR
      - AGENT_EGRESS_SEARCH_DIR
      - AGENT_EGRESS_SEARCH_HOSTS
      - AGENT_EGRESS_OWNER_TUNNELS
      - AGENT_EGRESS_OWNER_TUNNELS_PER_MINUTE
      - AGENT_EGRESS_RUN_TUNNELS
      - AGENT_EGRESS_TUNNELS
      - AGENT_EGRESS_SEARCH_TUNNELS
      - PROJECT_DAVID_MCP_PRIVATE_ORIGINS
    # Public resolvers for the engines' hosts, which the plane resolves itself; Core's tunnels
    # name an address, never a name.
    dns:
      - 1.1.1.1
      - 8.8.8.8
    networks:
      - agent_egress_network

  samba:
    image: dperson/samba
    container_name: samba_server
    restart: unless-stopped
    logging: *bounded-logs
    mem_limit: ${SAMBA_MEMORY_LIMIT:-512m}
    environment:
      - USERID=1000
      - GROUPID=1000
      - TZ=UTC
      - USER=samba_user;${SMBCLIENT_PASSWORD:?Set it in .env}
      - SHARE=cosmic_share;/samba/share;yes;no;no;samba_user
      - "GLOBAL=server min protocol = NT1"
    ports:
      - "127.0.0.1:1139:139"
      - "127.0.0.1:1445:445"
    volumes:
      - ${SHARED_PATH}:/samba/share
    networks:
      - my_custom_network

  nginx:
    image: nginx:alpine
    container_name: nginx_proxy
    restart: always
    logging: *bounded-logs
    mem_limit: ${NGINX_MEMORY_LIMIT:-512m}
    ports:
      - "80:80"
    volumes:
      - ./docker/nginx/nginx.conf:/etc/nginx/nginx.conf:ro
    depends_on:
      - api
      - router
    networks:
      - my_custom_network

volumes:
  mysql_data:
  qdrant_storage:
  redis_data:
  ollama_data:
  coding_workspaces:
  coding_egress:
  coding_egress_control:
  coding_egress_ca:
  coding_git_control:
  coding_git:
  agent_egress:
  agent_egress_search:
  ledger_anchors:

networks:
  my_custom_network:
    driver: bridge
  # The sandbox's network: only the sandbox and the API join it (INV-SBX-11). internal: true
  # gives it no route to another network or the internet, and the isolated gateway mode leaves
  # the bridge without a gateway address on the host, so the host's own services are out of
  # reach too (Docker Engine 28.0 or later).
  sandbox_network:
    driver: bridge
    internal: true
    driver_opts:
      com.docker.network.bridge.gateway_mode_ipv4: isolated
      com.docker.network.bridge.gateway_mode_ipv6: isolated

  # The egress proxy's network (spec 016, phase 2b): a way out to the internet and nothing else
  # of the stack; no other service joins it. Inside its own namespace the proxy also refuses
  # private, link-local and metadata addresses (INV-COD-15).
  coding_egress_network:
    driver: bridge

  # The git proxy's network (spec 016, phase 2c): a way out to the internet and nothing else
  # of the stack; no other service joins it. Inside its own namespace the proxy refuses
  # private, link-local and metadata addresses as the egress proxy does (INV-COD-19).
  coding_git_network:
    driver: bridge

  # The browser's network (spec 017): only the API and the browser join it, with no route to
  # another network or the internet, and no gateway address on the host (INV-GWY-06).
  web_render_network:
    driver: bridge
    internal: true
    driver_opts:
      com.docker.network.bridge.gateway_mode_ipv4: isolated
      com.docker.network.bridge.gateway_mode_ipv6: isolated

  # SearxNG's network (spec 017): only the API and SearxNG join it (its relay shares SearxNG's
  # namespace), with no route out (INV-GWY-06); its engines are reached through the relay and
  # the agent egress plane alone (INV-GWY-05).
  search_network:
    driver: bridge
    internal: true
    driver_opts:
      com.docker.network.bridge.gateway_mode_ipv4: isolated
      com.docker.network.bridge.gateway_mode_ipv6: isolated

  # The agent egress plane's network (spec 017): a way out to the internet and nothing else of
  # the stack; no other service joins it. Inside its own namespace the plane refuses private,
  # link-local and metadata addresses, but for the networks that the operator listed for
  # private MCP origins (INV-GWY-02).
  agent_egress_network:
    driver: bridge
"""

    output_path.write_text(compose_yaml, encoding="utf-8")
    print("✅  docker-compose.yml generated (ai and training are opt-in profiles).")


if __name__ == "__main__":
    generate_dev_docker_compose()
