# -------------------------
# MULTI-STAGE DOCKERFILE (SANDBOX)
# -------------------------

# === Stage 0: base_workers layer (common bootstrap) ============================================
FROM python:3.11-slim AS base
WORKDIR /install

RUN pip install --upgrade pip setuptools wheel

# === Stage 1: install UNHASHED packages ===============================================
FROM base AS unhashed_builder

COPY sandbox_reqs_unhashed.txt .

# Add OpenCV headless so cv2 won't look for libGL.so.1
RUN echo "opencv-python-headless" >> sandbox_reqs_unhashed.txt

RUN pip install \
    --prefix=/install/packages \
    --default-timeout=1800 \
    --retries 30 \
    -r sandbox_reqs_unhashed.txt

# === Stage 2: install HASHED stable packages ==========================================
FROM base AS hashed_builder

COPY sandbox_reqs_hashed.txt .

RUN pip install \
    --prefix=/install/packages \
    --require-hashes \
    --default-timeout=600 \
    --retries 10 \
    -r sandbox_reqs_hashed.txt

# === Stage 3: runtime container =======================================================
FROM python:3.11-slim AS sandbox-runtime
WORKDIR /app

ENV PYTHONUNBUFFERED=1

# --- Install minimal OS dependencies ---
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    firejail \
    libmagic1 \
    supervisor \
    sudo \
    curl \
    wget \
    vim \
    nano \
    less \
    net-tools \
    iproute2 \
    man-db \
    locales \
    htop \
    iputils-ping \
    nmap \
    netcat-openbsd \
    dnsutils \
    tcpdump \
    whois \
    traceroute \
    procps \
    git \
    build-essential \
    libjpeg-dev \
    libpng-dev \
    libfreetype6-dev \
    libopenblas-dev \
    liblapack-dev \
    libxml2-dev \
    libxslt1-dev \
    libffi-dev \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/*


COPY docker/sandbox/computer_shell_netfilter.conf /app/computer_shell_netfilter.conf

# --- gVisor (runsc): the runtime that generated code runs in ----------------------------------
# gVisor is the default runtime of the Code Interpreter (SANDBOX_RUNTIME unset means gvisor), so
# the image installs the pinned release below. A host that cannot run it refuses every execution
# and says why in the log; `python -m sandbox.cli.doctor` in the container reports the same.
# Build with --build-arg INSTALL_GVISOR=false only for an image that will run with
# SANDBOX_RUNTIME=none or firejail and the acknowledgement of an unsafe runtime (local development).
# The container needs what rootless runsc uses, measured in this image on an Ubuntu 24.04 runner:
# seccomp:unconfined and apparmor:unconfined (Docker's default profile denies runsc's mounts),
# which the platform compose files set, and, on a host that restricts user namespaces, the
# profile in apparmor/sandbox-runsc installed on the host. AppArmor attaches that profile by the
# real path below (/opt/gvisor/runsc), not by the link in the PATH.
# The digests are the ones the vendor publishes next to each bundle
# (storage.googleapis.com/gvisor/releases/release/<release>/<arch>/gvisor.tar.bz2.sha512).
# Only the x86_64 bundle has been run by the authors; aarch64 is untested.
ARG INSTALL_GVISOR=true
ARG GVISOR_RELEASE=20261207.4
ARG GVISOR_SHA512_X86_64=acef18193eb7922ce0b3eb04c8b958779a34eec4f198ad00e16774930c80ce9ddd999fa3e2f34bbe8323c51c9688a98ba063baa835b75e95ec56e7f6302332c9
ARG GVISOR_SHA512_AARCH64=388797ad67ba4960fec2a233d491232b7296b52eb9d1e8f4c6e79e78cd9382ac6728e97b16af4328187ab64b9637a35687e9f7e2eaa401ad1b98565e0ce21e42
RUN set -eu; \
    if [ "${INSTALL_GVISOR}" = "true" ]; then \
        arch="$(uname -m)"; \
        case "${arch}" in \
            x86_64)  digest="${GVISOR_SHA512_X86_64}" ;; \
            aarch64) digest="${GVISOR_SHA512_AARCH64}" ;; \
            *) echo "gVisor has no release for ${arch}" >&2; exit 1 ;; \
        esac; \
        mkdir -p /opt/gvisor /tmp/gvisor-download; \
        curl -fsSL --retry 5 --retry-connrefused \
            -o /tmp/gvisor-download/gvisor.tar.bz2 \
            "https://storage.googleapis.com/gvisor/releases/release/${GVISOR_RELEASE}/${arch}/gvisor.tar.bz2"; \
        echo "${digest}  /tmp/gvisor-download/gvisor.tar.bz2" | sha512sum -c -; \
        tar -xjf /tmp/gvisor-download/gvisor.tar.bz2 -C /opt/gvisor; \
        rm -f /opt/gvisor/containerd-shim-runsc-v1; \
        ln -s /opt/gvisor/runsc /usr/local/bin/runsc; \
        runsc --version; \
        rm -rf /tmp/gvisor-download; \
    fi

# --- Create a restricted sandbox user ---
RUN useradd -ms /bin/bash sandboxuser && \
    echo 'sandboxuser ALL=(ALL) NOPASSWD: /usr/bin/firejail /bin/bash, /usr/bin/firejail /usr/bin/apt-get *, /usr/bin/firejail /usr/bin/pip' \
      > /etc/sudoers.d/sandboxuser && \
    chmod 440 /etc/sudoers.d/sandboxuser

# --- Prepare app directory ---
RUN mkdir -p /app /var/log/supervisor && \
    chown -R sandboxuser:sandboxuser /app /var/log/supervisor

# --- Copy installed packages from both build stages ---
# NOTE: these two layers are merged into /usr/local sequentially.
# If both stages resolve different versions of the same package, the compiled
# C extensions (.so files) and pure-Python files can end up mismatched.
# The force-reinstall step below fixes any such collisions.
COPY --from=unhashed_builder /install/packages /usr/local
COPY --from=hashed_builder   /install/packages /usr/local

# --- Resolve package version conflicts introduced by the two-stage merge ---
# charset-normalizer is the known offender: the unhashed and hashed stages can
# resolve different versions whose compiled C extensions (.so) and pure-Python
# files end up mismatched after the sequential COPY. Force a clean reinstall
# to get a single coherent wheel.
RUN pip install --force-reinstall --no-cache-dir charset-normalizer

# --- Copy sandbox app code ---
COPY src/api/sandbox /app/sandbox

# --- Utilities ---
COPY docker/common/wait-for-it.sh     /app/wait-for-it.sh
COPY docker/sandbox/supervisord.conf  /etc/supervisor/conf.d/supervisord.conf
RUN chmod +x /app/wait-for-it.sh

# --- Expose sandbox FastAPI server port ---
EXPOSE 8000

# --- Default command ---
CMD ["/usr/bin/supervisord", "-n"]
