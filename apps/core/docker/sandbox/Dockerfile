# -------------------------
# MULTI-STAGE DOCKERFILE (SANDBOX)
# -------------------------

# === Coding environment `standard` (spec 016) ================================
# The root filesystem that coding sessions see, read-only: Python, bash and the toolset a coding
# agent expects (git, ripgrep, a C toolchain, diff and patch), and no network utilities. It is a
# root of its own, never the service's, so a session sees neither the service's code nor another
# thread's workspace. The sandbox service checks it when it starts (CODING_ENVIRONMENTS); the
# doctor command reports the result. /run/egress is the empty mount point of a session's egress
# socket and CA certificate (phase 2b), and /run/git of its git socket (phase 2c): the root is
# read-only, so the points must exist in it.
#
# The agent runs the tests near its change itself (INV-COD-43), so the root also holds what most
# projects' tests need to start: Node.js with npm, in the release line that this repository's own
# CI uses, and pytest. A project's own version comes first where it has one (a virtual
# environment, node_modules, or what `pip install` puts under the session's HOME).
FROM node:24-slim AS coding-node

FROM python:3.11-slim AS coding-standard
RUN apt-get update && apt-get install -y --no-install-recommends \
        git \
        ripgrep \
        build-essential \
        diffutils \
        patch \
        less \
        procps \
        file \
    && apt-get clean \
    && rm -rf /var/lib/apt/lists/* /tmp/* /var/tmp/* \
    && mkdir -p /workspace /run/egress /run/git
COPY --from=coding-node /usr/local/bin/node /usr/local/bin/node
COPY --from=coding-node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s ../lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
    && ln -s ../lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
    && ln -s ../lib/node_modules/corepack/dist/corepack.js /usr/local/bin/corepack \
    && python3 -m pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore \
        pytest==8.4.2 \
    && for tool in bash python3 git rg gcc make diff patch node npm npx pytest; do \
        command -v "$tool" >/dev/null || { echo "missing: $tool" >&2; exit 1; }; \
    done \
    && node --version && npm --version && python3 -m pytest --version \
    && rm -rf /root/.npm /tmp/* /var/tmp/*
# Nothing in this root runs with more rights than the session's user (INV-SBX-10): the base
# image's su, mount and passwd lose their setuid and setgid bits.
RUN find / -xdev -type f -perm /6000 -exec chmod a-s {} +

# === Runtime container =======================================================
FROM python:3.11-slim AS sandbox-runtime
WORKDIR /app

ENV PYTHONUNBUFFERED=1

# --- Install minimal OS dependencies ---
# No network tool: generated code and the computer shell have no network, and the service runs
# none (INV-SBX-10). Firejail is not installed by default either (INSTALL_FIREJAIL below).
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    libmagic1 \
    supervisor \
    curl \
    vim \
    nano \
    less \
    man-db \
    locales \
    htop \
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
        test -x /opt/gvisor/runsc; \
        runsc --version | grep -F "release-${GVISOR_RELEASE}"; \
        rm -rf /tmp/gvisor-download; \
    fi

# --- Coding sessions (spec 016): the environment `standard`, owned by root and read-only ------
COPY --from=coding-standard / /opt/coding-environments/standard/
# The stage leaves no /etc/hosts (the builder mounts its own there while it runs), and without one
# `localhost` has no address in a session, which has no resolver (INV-COD-02).
COPY src/api/sandbox/services/coding/hosts /opt/coding-environments/standard/etc/hosts
RUN chmod 0755 /opt/coding-environments /opt/coding-environments/standard && \
    chmod 0644 /opt/coding-environments/standard/etc/hosts && \
    test -x /opt/coding-environments/standard/usr/local/bin/python3 && \
    test -x /opt/coding-environments/standard/usr/bin/rg && \
    test -x /opt/coding-environments/standard/usr/local/bin/node && \
    test -d /opt/coding-environments/standard/workspace && \
    test -z "$(find /opt/coding-environments/standard -xdev -type s -print -quit)"

# --- Create a restricted sandbox user ---
# The service runs as this user and has no way to root: the image has no sudo, and the computer
# shell runs in the same isolation runtime as generated code (gVisor by default, INV-SBX-10).
RUN useradd -ms /bin/bash sandboxuser

# --- Prepare app directory ---
# The compose files mount a named volume at the coding workspaces' directory (spec 016). A new
# volume takes the owner and mode of the image's directory, so this one makes it the service
# user's and no one else's; without the directory, a new volume is root's and the service cannot
# write to it (measured on Docker Engine 29.9.3).
RUN mkdir -p /app /app/coding_workspaces /var/log/supervisor && \
    chown -R sandboxuser:sandboxuser /app /var/log/supervisor && \
    chmod 0700 /app/coding_workspaces

# Install into one Python environment, using the hashed lock as the authority
# for overlapping dependencies. Never merge independently resolved package trees.
COPY sandbox_reqs_hashed.txt sandbox_reqs_unhashed.txt /tmp/sandbox-dependencies/
RUN python -c "from pathlib import Path; p = Path('/tmp/sandbox-dependencies/sandbox_reqs_hashed.txt'); p.with_name('constraints.txt').write_text(chr(10).join(line.rstrip().removesuffix(chr(92)).rstrip() for line in p.read_text().splitlines() if line and not line[0].isspace() and not line.startswith('#')) + chr(10))" && \
    python -m pip install --require-hashes --no-cache-dir --default-timeout=600 --retries 10 \
        -r /tmp/sandbox-dependencies/sandbox_reqs_hashed.txt && \
    python -m pip install --no-cache-dir --default-timeout=1800 --retries 30 \
        -c /tmp/sandbox-dependencies/constraints.txt \
        -r /tmp/sandbox-dependencies/sandbox_reqs_unhashed.txt && \
    rm -rf /tmp/sandbox-dependencies

# Fail the build on dependency conflicts, broken scientific imports or JWT collisions.
RUN python -m pip check && \
    python -c "import numpy as np, pandas as pd, cv2, scipy, sklearn, matplotlib, seaborn, aiofiles, sqlalchemy; from importlib.metadata import version; assert np.__version__ == '1.26.4'; assert pd.__version__ == '2.3.3'; assert version('opencv-python-headless') == '4.11.0.86'; assert version('aiofiles') == '24.1.0'; a = np.arange(1, 1001, dtype=np.int64); df = pd.DataFrame({'number': a, 'square': a*a}); assert tuple(df.sum()) == (500500, 333833500); assert cv2.cvtColor(np.zeros((2,2,3), dtype=np.uint8), cv2.COLOR_BGR2GRAY).shape == (2,2)" && \
    python -c "import jwt; from importlib.metadata import packages_distributions; assert {name.lower() for name in packages_distributions().get('jwt', [])} == {'pyjwt'}; token = jwt.encode({'sub': 'build-smoke'}, 'build-only-test-key-not-a-secret-32', algorithm='HS256'); assert jwt.decode(token, 'build-only-test-key-not-a-secret-32', algorithms=['HS256'])['sub'] == 'build-smoke'"

# --- Copy sandbox app code ---
COPY src/api/sandbox /app/sandbox

# --- No program with more rights than its user ----------------------------------------------
# Nothing in the service or in a sandbox may gain rights through a program of the image: every
# setuid and setgid bit goes, the base image's too (INV-SBX-10). rootless runsc needs none.
RUN find / -xdev -type f -perm /6000 -exec chmod a-s {} +

# Firejail is an unsafe runtime for development (SANDBOX_RUNTIME=firejail with the
# acknowledgement). Its package installs it setuid root, which the step above does not undo, so
# the default image has none: build with --build-arg INSTALL_FIREJAIL=true only for that.
ARG INSTALL_FIREJAIL=false
RUN set -eu; \
    if [ "${INSTALL_FIREJAIL}" = "true" ]; then \
        apt-get update; \
        apt-get install -y --no-install-recommends firejail; \
        apt-get clean; \
        rm -rf /var/lib/apt/lists/*; \
    fi

# Exercise the real handler as the service user. The upload transport is mocked;
# persistence, subprocess execution, CSV bytes and artifact framing are real.
COPY docker/sandbox/smoke_legacy.py /tmp/smoke_legacy.py
RUN if [ "${INSTALL_GVISOR}" = "false" ]; then \
        test ! -e /opt/gvisor/runsc && ! command -v runsc; \
    fi && \
    su -s /bin/sh -c 'PYTHONPATH=/app python /tmp/smoke_legacy.py' sandboxuser && \
    rm /tmp/smoke_legacy.py

# --- Utilities ---
COPY docker/common/wait-for-it.sh     /app/wait-for-it.sh
COPY docker/sandbox/supervisord.conf  /etc/supervisor/conf.d/supervisord.conf
RUN chmod +x /app/wait-for-it.sh

# --- Expose sandbox FastAPI server port ---
EXPOSE 8000

# --- Default command ---
CMD ["/usr/bin/supervisord", "-n"]
