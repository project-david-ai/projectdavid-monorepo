#!/usr/bin/env python3
"""The host's workload credential broker and storage purge service (spec 019).

Runs on the Docker host as a systemd service, never in a container. The host's own role may only
manage the host and assume the workloads' roles. Each workload gets a directory with a Unix
socket that only its container mounts. The broker takes the caller's process from the kernel,
its container from that process's control group and its Compose service from the Docker engine,
never from an address. A caller that is the container of the socket's workload is handed
short-lived credentials of that workload's role, in the form the AWS SDKs read from a
``credential_process``; anyone else is refused.

One workload (the API) also has a purge socket. There the broker removes every version of one
object that has already been deleted, with a role that can do only that, so that no container
holds the permission to delete versions.

Standard library only, plus the distribution's boto3 (python3-boto3).
"""

from __future__ import annotations

import argparse
import errno
import hashlib
import http.client
import json
import logging
import os
import re
import select
import signal
import socket
import socketserver
import stat
import struct
import sys
import threading
import time
from dataclasses import dataclass
from datetime import timezone
from pathlib import Path

CONFIG_PATH = Path("/etc/projectdavid/workload-identity.json")
SOCKET_ROOT = "/run/projectdavid/workload-credentials"
DOCKER_SOCKET = "/var/run/docker.sock"
CREDENTIALS_SOCKET = "credentials.sock"
PURGE_SOCKET = "purge.sock"
SESSION_SECONDS = 3600  # the most that a role assumed from a role may last
REFRESH_BELOW = 1800
SERVE_STALE_ABOVE = 300
MAX_REQUEST = 4096
CONNECTION_TIMEOUT = 10.0
MAX_CONNECTIONS = 32
DELETE_BATCH = 1000
SO_PEERPIDFD = 77  # Linux 6.5 and later; not named by every Python

NAME = re.compile(r"^[a-z][a-z0-9-]{0,31}$")
SERVICE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,62}$")
ROLE_ARN = re.compile(
    r"^arn:aws[a-z-]*:iam::[0-9]{12}:role/[A-Za-z0-9+=,.@_/-]{1,512}$"
)
REGION = re.compile(r"^[a-z]{2}(?:-[a-z]+)+-[0-9]{1,2}$")
BUCKET = re.compile(r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$")
# A container's id as dockerd names its control group: "docker-<id>.scope" (systemd) or
# "docker/<id>" (cgroupfs).
CONTAINER_CGROUP = re.compile(r"(?:/docker/|/docker-)([0-9a-f]{64})(?:\.scope)?(?=/|$)")
KEY_FORBIDDEN = frozenset('\\*?\x00:<>"')

log = logging.getLogger("workload-broker")


class ConfigError(ValueError):
    """The configuration is missing something, has something unknown, or is inconsistent."""


class Refused(Exception):
    """The caller or its request is not allowed; ``code`` is safe to send and to log."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Workload:
    name: str
    service: str
    role_arn: str
    uid: int
    gid: int


@dataclass(frozen=True)
class Purge:
    workload: str
    role_arn: str
    bucket: str
    prefix: str


@dataclass(frozen=True)
class Config:
    mode: str
    region: str
    compose_project: str
    socket_root: str
    workloads: tuple[Workload, ...]
    purge: Purge
    sts_endpoint: str
    s3_endpoint: str

    def workload(self, name: str) -> Workload:
        return next(w for w in self.workloads if w.name == name)

    def directory(self, workload: Workload) -> str:
        return os.path.join(self.socket_root, workload.name)


def _expect(value, kind, where):
    if not isinstance(value, kind) or isinstance(value, bool) and kind is int:
        raise ConfigError(f"{where}: expected {kind.__name__}")
    return value


def _keys(mapping, where, required, optional=()):
    _expect(mapping, dict, where)
    unknown = sorted(set(mapping) - set(required) - set(optional))
    missing = sorted(set(required) - set(mapping))
    if unknown or missing:
        raise ConfigError(f"{where}: unknown keys {unknown}, missing keys {missing}")


def _match(pattern, value, where):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise ConfigError(f"{where}: not a valid value")
    return value


def _endpoint(value, where, insecure):
    if value is None or value == "":
        return ""
    if not isinstance(value, str) or not value.startswith(("https://", "http://")):
        raise ConfigError(f"{where}: not a URL")
    if value.startswith("http://") and not insecure:
        raise ConfigError(f"{where}: must use https")
    return value.rstrip("/")


def valid_key(key) -> bool:
    """A relative object key with no traversal and no control characters, as Core writes them
    (projectdavid-services ``normalize_storage_key``)."""
    if not isinstance(key, str) or not key or key.startswith("/") or key.endswith("/"):
        return False
    if any(ord(c) < 32 or ord(c) == 127 for c in key) or KEY_FORBIDDEN & set(key):
        return False
    return all(part not in ("", ".", "..") for part in key.split("/"))


def parse_config(document) -> Config:
    _keys(
        document,
        "configuration",
        ("version", "mode", "region", "compose_project", "workloads", "purge"),
        ("socket_root", "endpoints"),
    )
    if document["version"] != 1:
        raise ConfigError("configuration: unknown version")
    if document["mode"] not in ("enforced", "interim"):
        raise ConfigError("mode: enforced or interim")
    workloads = []
    for name, entry in _expect(document["workloads"], dict, "workloads").items():
        where = f"workloads.{name}"
        _match(NAME, name, where)
        _keys(entry, where, ("service", "role_arn", "uid", "gid"))
        for owner in ("uid", "gid"):
            if not 0 <= _expect(entry[owner], int, f"{where}.{owner}") < 2**31:
                raise ConfigError(f"{where}.{owner}: not a user id")
        workloads.append(
            Workload(
                name,
                _match(SERVICE, entry["service"], f"{where}.service"),
                _match(ROLE_ARN, entry["role_arn"], f"{where}.role_arn"),
                entry["uid"],
                entry["gid"],
            )
        )
    if not workloads:
        raise ConfigError("workloads: at least one")
    services = [w.service for w in workloads]
    purge = document["purge"]
    _keys(purge, "purge", ("workload", "role_arn", "bucket", "prefix"))
    if purge["workload"] not in {w.name for w in workloads}:
        raise ConfigError("purge.workload: no such workload")
    prefix = _expect(purge["prefix"], str, "purge.prefix")
    if prefix and not valid_key(prefix):
        raise ConfigError("purge.prefix: not a relative key")
    _match(ROLE_ARN, purge["role_arn"], "purge.role_arn")
    roles = [w.role_arn for w in workloads] + [purge["role_arn"]]
    if len(set(services)) != len(services):
        raise ConfigError("workloads: one workload for each service")
    if len(set(roles)) != len(roles):
        raise ConfigError("workloads: each needs a role of its own")
    endpoints = document.get("endpoints", {})
    _keys(endpoints, "endpoints", (), ("sts", "s3", "allow_insecure"))
    insecure = endpoints.get("allow_insecure", False) is True
    socket_root = document.get("socket_root", SOCKET_ROOT)
    if not isinstance(socket_root, str) or not os.path.isabs(socket_root):
        raise ConfigError("socket_root: not an absolute path")
    region = _match(REGION, document["region"], "region")
    return Config(
        mode=document["mode"],
        region=region,
        compose_project=_match(SERVICE, document["compose_project"], "compose_project"),
        socket_root=os.path.normpath(socket_root),
        workloads=tuple(sorted(workloads, key=lambda w: w.name)),
        purge=Purge(
            purge["workload"],
            purge["role_arn"],
            _match(BUCKET, purge["bucket"], "purge.bucket"),
            prefix,
        ),
        sts_endpoint=_endpoint(endpoints.get("sts"), "endpoints.sts", insecure)
        or f"https://sts.{region}.amazonaws.com",
        s3_endpoint=_endpoint(endpoints.get("s3"), "endpoints.s3", insecure),
    )


def load_config(path: Path = CONFIG_PATH) -> Config:
    try:
        document = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ConfigError(f"cannot read {path}: {type(error).__name__}") from None
    return parse_config(document)


# ---------------------------------------------------------------------------- who is calling
class _UnixConnection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def docker_inspect(container_id: str, path: str = DOCKER_SOCKET) -> dict:
    connection = _UnixConnection(path, timeout=CONNECTION_TIMEOUT)
    try:
        connection.request("GET", f"/containers/{container_id}/json")
        response = connection.getresponse()
        body = response.read()
        if response.status != 200:
            raise Refused("unknown-container")
        return json.loads(body)
    finally:
        connection.close()


def peer_container(connection: socket.socket, proc: str = "/proc") -> str:
    """The id of the container of the process at the other end of ``connection``."""
    credentials = connection.getsockopt(
        socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
    )
    pid = struct.unpack("3i", credentials)[0]
    pidfd = None
    try:
        pidfd = connection.getsockopt(socket.SOL_SOCKET, SO_PEERPIDFD)
    except OSError as error:
        if error.errno != errno.ENOPROTOOPT:  # the caller has already ended
            raise Refused("caller-gone") from None
        # An older kernel: the process id is all there is.
    try:
        try:
            with open(f"{proc}/{pid}/cgroup", encoding="ascii") as handle:
                lines = handle.read().splitlines()
        except OSError:
            raise Refused("caller-gone") from None
        # Every id in every path: a process of a container nested inside another names both,
        # and is nobody's.
        found = {found for line in lines for found in CONTAINER_CGROUP.findall(line)}
        # A pidfd becomes readable when its process ends: if it has not, the pid was still
        # the caller's while its control group was read.
        if pidfd is not None and select.select([pidfd], [], [], 0)[0]:
            raise Refused("caller-gone")
        if len(found) != 1:
            raise Refused("not-a-container")
        return found.pop()
    finally:
        if pidfd is not None:
            os.close(pidfd)


def check_container(
    config: Config, workload: Workload, record: dict, container_id: str
) -> None:
    """Refuse a container that is not the running container of ``workload``'s service."""
    try:
        labels = record["Config"]["Labels"] or {}
        host = record["HostConfig"]
        running = record["State"]["Running"]
        identifier = record["Id"]
        privileged = host["Privileged"]
        network = host["NetworkMode"]
        pid_mode = host.get("PidMode", "")
    except (KeyError, TypeError):
        raise Refused("unknown-container") from None
    if identifier != container_id or running is not True:
        raise Refused("unknown-container")
    if (
        labels.get("com.docker.compose.project") != config.compose_project
        or labels.get("com.docker.compose.service") != workload.service
    ):
        raise Refused("another-workload")
    shared = ("host", "container:")
    if (
        privileged is not False
        or str(network).startswith(shared)
        or str(pid_mode).startswith(shared)
    ):
        raise Refused("unsafe-container")


# ------------------------------------------------------------------------------ credentials
class CredentialCache:
    """One role's session for each name, renewed while it still has time left."""

    def __init__(self, assume_role, clock=time.time) -> None:
        self._assume = assume_role
        self._clock = clock
        self._entries: dict[str, tuple[float, dict]] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()

    def get(self, name: str, role_arn: str) -> dict:
        with self._guard:
            lock = self._locks.setdefault(name, threading.Lock())
        with lock:
            expiry, document = self._entries.get(name, (0.0, None))
            if document is not None and expiry - self._clock() > REFRESH_BELOW:
                return document
            try:
                response = self._assume(role_arn, f"pd-{name}", SESSION_SECONDS)
                fresh = response["Credentials"]
                expires = fresh["Expiration"].astimezone(timezone.utc)
                document = {
                    "Version": 1,
                    "AccessKeyId": fresh["AccessKeyId"],
                    "SecretAccessKey": fresh["SecretAccessKey"],
                    "SessionToken": fresh["SessionToken"],
                    "Expiration": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
            except Exception as error:
                if document is not None and expiry - self._clock() > SERVE_STALE_ABOVE:
                    log.warning(
                        "assume-role failed for %s (%s); serving the session held",
                        name,
                        type(error).__name__,
                    )
                    return document
                log.error("assume-role failed for %s (%s)", name, type(error).__name__)
                raise Refused("no-credentials") from None
            self._entries[name] = (expires.timestamp(), document)
            return document


def sts_assume_role(config: Config):
    import boto3  # python3-boto3; the host's own credentials, from its instance profile

    client = boto3.client(
        "sts", region_name=config.region, endpoint_url=config.sts_endpoint
    )

    def assume(role_arn: str, session: str, seconds: int) -> dict:
        return client.assume_role(
            RoleArn=role_arn, RoleSessionName=session, DurationSeconds=seconds
        )

    return assume


def s3_client(config: Config, document: dict):
    import boto3
    from botocore.config import Config as BotocoreConfig

    kwargs = {
        "region_name": config.region,
        "aws_access_key_id": document["AccessKeyId"],
        "aws_secret_access_key": document["SecretAccessKey"],
        "aws_session_token": document["SessionToken"],
        "config": BotocoreConfig(
            connect_timeout=5, read_timeout=30, retries={"mode": "standard"}
        ),
    }
    if config.s3_endpoint:
        kwargs["endpoint_url"] = config.s3_endpoint
    return boto3.client("s3", **kwargs)


# ------------------------------------------------------------------------------------ purge
def _entries(client, bucket: str, key: str) -> list[tuple[str, bool, bool]]:
    """``(version id, latest, delete marker)`` of every entry of exactly ``key``."""
    found, markers = [], {}
    while True:
        page = client.list_object_versions(Bucket=bucket, Prefix=key, **markers)
        for field, is_marker in (("Versions", False), ("DeleteMarkers", True)):
            for entry in page.get(field) or []:
                if entry.get("Key") == key:
                    found.append(
                        (entry["VersionId"], bool(entry.get("IsLatest")), is_marker)
                    )
        if not page.get("IsTruncated"):
            return found
        next_key = page.get("NextKeyMarker")
        if not next_key or next_key > key:  # every entry of the key has been read
            return found
        markers = {
            "KeyMarker": next_key,
            "VersionIdMarker": page["NextVersionIdMarker"],
        }


def _delete(client, bucket: str, key: str, versions: list[str]) -> None:
    for start in range(0, len(versions), DELETE_BATCH):
        batch = versions[start : start + DELETE_BATCH]
        response = client.delete_objects(
            Bucket=bucket,
            Delete={
                "Objects": [{"Key": key, "VersionId": v} for v in batch],
                "Quiet": True,
            },
        )
        if response.get("Errors"):
            raise Refused("versions-remain")


def check_purge_request(config: Config, request) -> str:
    """The key that ``request`` may purge, or refuse it. A request names the bucket and the
    whole key, so that settings that differ between the API and the broker are refused rather
    than reported as an erasure of nothing."""
    if not isinstance(request, dict) or set(request) != {"bucket", "key"}:
        raise Refused("bad-request")
    bucket, key = request["bucket"], request["key"]
    if bucket != config.purge.bucket:
        raise Refused("another-bucket")
    if not valid_key(key) or len(key.encode("utf-8")) > 1024:
        raise Refused("bad-key")
    if config.purge.prefix and not key.startswith(config.purge.prefix + "/"):
        raise Refused("outside-the-prefix")
    return key


def purge_versions(client, bucket: str, key: str) -> int:
    """Remove every version of an object that is already deleted, and confirm none remains.

    The delete marker on top goes last: if anything fails before it, the object stays deleted
    and the next attempt finishes the work.
    """
    entries = _entries(client, bucket, key)
    if not entries:
        return 0
    latest = [e for e in entries if e[1]]
    if len(latest) != 1 or latest[0][2] is not True:
        raise Refused("object-is-live")
    _delete(client, bucket, key, [v for v, is_latest, _ in entries if not is_latest])
    _delete(client, bucket, key, [latest[0][0]])
    if _entries(client, bucket, key):
        raise Refused("versions-remain")
    return len(entries)


# ---------------------------------------------------------------------------------- serving
class Broker:
    def __init__(
        self,
        config: Config,
        *,
        assume_role,
        s3_factory=s3_client,
        inspect=docker_inspect,
        identify=peer_container,
    ) -> None:
        self.config = config
        self.credentials = CredentialCache(assume_role)
        self._s3_factory = s3_factory
        self._inspect = inspect
        self._identify = identify

    def authenticate(self, connection: socket.socket, workload: Workload) -> str:
        container_id = self._identify(connection)
        try:
            record = self._inspect(container_id)
        except (OSError, ValueError, http.client.HTTPException) as error:
            log.error("the Docker engine does not answer: %s", type(error).__name__)
            raise Refused("docker-unavailable") from None
        check_container(self.config, workload, record, container_id)
        return container_id

    def serve_credentials(self, connection: socket.socket, workload: Workload) -> None:
        try:
            container_id = self.authenticate(connection, workload)
            document = self.credentials.get(workload.name, workload.role_arn)
        except Refused as refused:
            log.warning("refused %s: %s", workload.name, refused.code)
            connection.sendall(json.dumps({"error": refused.code}).encode())
            return
        connection.sendall(json.dumps(document).encode())
        log.info("credentials for %s to container %s", workload.name, container_id[:12])

    def serve_purge(self, connection: socket.socket, workload: Workload) -> None:
        try:
            self.authenticate(connection, workload)
            request = b""
            while not request.endswith(b"\n"):
                if len(request) > MAX_REQUEST:
                    raise Refused("bad-request")
                chunk = connection.recv(MAX_REQUEST)
                if not chunk:
                    raise Refused("bad-request")
                request += chunk
            try:
                parsed = json.loads(request)
            except ValueError:
                raise Refused("bad-request") from None
            key = check_purge_request(self.config, parsed)
            purge = self.config.purge
            session = self.credentials.get("storage-purger", purge.role_arn)
            try:
                removed = purge_versions(
                    self._s3_factory(self.config, session), purge.bucket, key
                )
            except Refused:
                raise
            except Exception as error:
                log.error("purge failed: %s", type(error).__name__)
                raise Refused("storage-unavailable") from None
        except Refused as refused:
            log.warning("purge refused for %s: %s", workload.name, refused.code)
            connection.sendall(
                json.dumps({"ok": False, "error": refused.code}).encode() + b"\n"
            )
            return
        # The key itself may name an owner: log only what tells two apart.
        log.info(
            "purged %s: %d entries",
            hashlib.sha256(key.encode()).hexdigest()[:16],
            removed,
        )
        connection.sendall(
            json.dumps({"ok": True, "removed": removed}).encode() + b"\n"
        )


class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, path: str, handle, slots: threading.BoundedSemaphore) -> None:
        self._handle = handle
        self._slots = slots
        super().__init__(path, socketserver.BaseRequestHandler)

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        super().process_request(request, client_address)

    def finish_request(self, request, client_address) -> None:
        request.settimeout(CONNECTION_TIMEOUT)
        self._handle(request)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._slots.release()

    def handle_error(self, request, client_address) -> None:
        log.warning("connection failed: %s", sys.exc_info()[0].__name__)


def prepare_socket(directory: str, name: str) -> str:
    """The path at which to bind ``name`` in a workload's directory. The directory stays root's,
    so that only its socket is the workload's, and it is never removed or replaced: a running
    container keeps the one that it mounted."""
    os.makedirs(directory, mode=0o711, exist_ok=True)
    info = os.lstat(directory)
    if not stat.S_ISDIR(info.st_mode):
        raise ConfigError(f"{directory} is not a directory")
    # Others may pass through to the socket, and may neither list nor change anything.
    os.chmod(directory, 0o711)  # nosec B103
    path = os.path.join(directory, name)
    try:
        if not stat.S_ISSOCK(os.lstat(path).st_mode):
            raise ConfigError(f"{path} exists and is not a socket")
        os.unlink(path)
    except FileNotFoundError:
        pass
    return path


def make_servers(broker: Broker) -> list[_Server]:
    config = broker.config
    os.makedirs(config.socket_root, mode=0o700, exist_ok=True)
    slots = threading.BoundedSemaphore(MAX_CONNECTIONS)
    servers = []
    for workload in config.workloads:
        sockets = [(CREDENTIALS_SOCKET, broker.serve_credentials)]
        if config.purge.workload == workload.name:
            sockets.append((PURGE_SOCKET, broker.serve_purge))
        for name, serve in sockets:
            path = prepare_socket(config.directory(workload), name)
            previous = os.umask(0o177)
            try:
                server = _Server(path, lambda c, s=serve, w=workload: s(c, w), slots)
            finally:
                os.umask(previous)
            # The mode before the owner: once the socket is the workload's, changing its mode
            # would need CAP_FOWNER, which the unit does not grant.
            os.chmod(path, 0o600)
            os.chown(path, workload.uid, workload.gid)
            servers.append(server)
    return servers


def _notify_ready() -> None:
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
        client.sendto(b"READY=1", address)


def serve(config: Config) -> int:
    broker = Broker(config, assume_role=sts_assume_role(config))
    servers = make_servers(broker)
    stop = threading.Event()
    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, lambda *_: stop.set())
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    log.info("serving %d sockets (%s mode)", len(servers), config.mode)
    _notify_ready()
    stop.wait()
    for server in servers:
        server.shutdown()
        server.server_close()
    return 0


def check(config: Config, assume_role, caller) -> int:
    """Assume every role once and print which answered, by role name only."""
    failed = 0
    roles = [(w.name, w.role_arn) for w in config.workloads]
    roles.append(("storage-purger", config.purge.role_arn))
    for name, role_arn in roles:
        try:
            session = assume_role(role_arn, f"pd-check-{name}", 900)["Credentials"]
            identity = caller(config, session)["Arn"]
            role_name = role_arn.rsplit("/", 1)[1]
            if f":assumed-role/{role_name}/" not in identity:
                raise Refused("another-identity")
            print(f"ok {name}: {role_name}")
        except Exception as error:  # print what failed, never the error's text
            failed += 1
            print(f"FAIL {name}: {type(error).__name__}")
    return 1 if failed else 0


def sts_caller(config: Config, session: dict) -> dict:
    import boto3

    return boto3.client(
        "sts",
        region_name=config.region,
        endpoint_url=config.sts_endpoint,
        aws_access_key_id=session["AccessKeyId"],
        aws_secret_access_key=session["SecretAccessKey"],
        aws_session_token=session["SessionToken"],
    ).get_caller_identity()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=CONFIG_PATH)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--check-config", action="store_true", help="validate the file and exit"
    )
    mode.add_argument(
        "--check", action="store_true", help="assume every role once and exit"
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    logging.getLogger("botocore").setLevel(logging.WARNING)
    try:
        config = load_config(args.config)
    except ConfigError as error:
        print(f"configuration: {error}", file=sys.stderr)
        return 2
    if args.check_config:
        print(f"ok: {len(config.workloads)} workloads, {config.mode} mode")
        return 0
    if args.check:
        return check(config, sts_assume_role(config), sts_caller)
    return serve(config)


if __name__ == "__main__":
    sys.exit(main())
