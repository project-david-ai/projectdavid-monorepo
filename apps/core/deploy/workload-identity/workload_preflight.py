#!/usr/bin/env python3
"""Refuses a deployment whose workload identities or metadata firewall are not what spec 019
requires, on the host, before and after containers are recreated.

    docker compose ... config --format json | sudo python3 workload_preflight.py
    sudo python3 workload_preflight.py --guard-only

It reads the merged Compose model from standard input, the running containers from the Docker
engine, and the firewall and services from the host. From inside each running container's
network it tries to open the metadata address, sending nothing. It prints the name of each
check with "ok" or "FAIL" and a reason that carries no value of any setting: never a
credential, a token, an account number or a signed URL.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess  # nosec B404
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import workload_broker as broker  # noqa: E402

LIB = Path(__file__).resolve().parent
TABLE, CHAIN = "pd_imds", "prerouting"
METADATA_V4 = "169.254.169.254"
METADATA_V6 = "fd00:ec2::254"
DROPPED = {
    "ip": {"169.254.169.254", "169.254.170.2", "169.254.170.23"},
    "ip6": {"fd00:ec2::254", "fd00:ec2::23"},
}
INTERIM_BRIDGE = "pd-imds0"
AWS_CONFIG = "/app/src/api/entities_api/workload_identity/aws.config"
# What a workload's image must hold for the overlay to mean anything: the client that the SDK
# runs, and for the purge workload the code that has versions removed by the purge service.
# Without the latter, an older image would keep old versions and report files as erased.
CLIENT_CODE = "/app/src/api/entities_api/workload_identity/credential_process.py"
ERASURE_CODE = "/app/src/api/entities_api/services/storage_erasure.py"
MOUNT_TARGET = "/run/workload-credentials"
PURGE_TARGET = f"{MOUNT_TARGET}/{broker.PURGE_SOCKET}"
# Variables that would give a container credentials that the broker did not.
FOREIGN_CREDENTIALS = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "AWS_PROFILE",
    "AWS_ROLE_ARN",
    "AWS_WEB_IDENTITY_TOKEN_FILE",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI",
    "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE",
)
DOCKER_SOCKETS = ("/run/docker.sock",)
UNITS = (
    "projectdavid-metadata-guard.service",
    "projectdavid-metadata-guard-verify.timer",
)
BROKER_UNIT = "projectdavid-workload-broker.service"
# Exit 0: the address answered. Exit 3: it did not, or the address family does not exist in
# that network at all. Any other exit means that nothing was learned. Nothing is sent.
PROBE = """
import errno, socket, sys
host = sys.argv[1]
try:
    s = socket.socket(socket.AF_INET6 if ':' in host else socket.AF_INET)
except OSError as error:
    sys.exit(3 if error.errno == errno.EAFNOSUPPORT else 1)
s.settimeout(2)
sys.exit(0 if s.connect_ex((host, 80)) == 0 else 3)
"""


class Report:
    def __init__(self, out=print) -> None:
        self.failures = 0
        self._out = out

    def add(self, name: str, ok: bool, reason: str = "") -> None:
        if ok:
            self._out(f"ok {name}")
        else:
            self.failures += 1
            self._out(f"FAIL {name}: {reason}")


def run(*args, input=None, timeout=60):
    """``(exit status, standard output)``; never the error output, which may hold values."""
    try:
        done = subprocess.run(  # nosec B603
            args,
            input=input,
            text=True,
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return 127, ""
    return done.returncode, done.stdout


# ------------------------------------------------------------------------------- firewall
def _addresses(value) -> set[str]:
    if isinstance(value, dict) and "set" in value:
        return {a for a in value["set"] if isinstance(a, str)}
    return {value} if isinstance(value, str) else set()


def guard_problem(listing: dict, mode: str) -> str:
    """Why the ruleset that ``nft -j list chain`` gave does not block containers, or ''."""
    chain, rules = None, []
    for item in listing.get("nftables", []):
        if "chain" in item and item["chain"].get("name") == CHAIN:
            chain = item["chain"]
        elif "rule" in item:
            rules.append(item["rule"].get("expr", []))
    if not chain:
        return "no chain"
    if chain.get("hook") != "prerouting" or chain.get("prio", 0) > -300:
        return "the chain does not run before connection tracking"
    dropped = {"ip": set(), "ip6": set()}
    for expr in rules:
        matches = [e["match"] for e in expr if "match" in e]
        verdict = next((k for e in expr for k in ("accept", "drop") if k in e), None)
        payload = [
            (m["left"]["payload"]["protocol"], _addresses(m["right"]))
            for m in matches
            if m.get("left", {}).get("payload", {}).get("field") == "daddr"
            and m.get("op") == "=="
        ]
        if verdict == "drop" and len(matches) == 1 and payload:
            protocol, addresses = payload[0]
            dropped.setdefault(protocol, set()).update(addresses)
        elif verdict == "accept":
            interfaces = [
                m["right"]
                for m in matches
                if m.get("left", {}).get("meta", {}).get("key") == "iifname"
            ]
            interim = (
                mode == "interim"
                and interfaces == [INTERIM_BRIDGE]
                and payload == [("ip", {METADATA_V4})]
                and len(matches) == 2
                and not any(dropped.values())  # before the drop, or it never applies
            )
            if not interim:
                return "a rule lets metadata traffic through"
        elif verdict == "drop":
            continue  # a narrower drop blocks more, never less
        else:
            return "an unexpected rule"
    for protocol, addresses in DROPPED.items():
        if addresses - dropped.get(protocol, set()):
            return f"{protocol} metadata addresses are not dropped"
    return ""


def check_guard(report: Report, mode: str, run=run) -> None:
    status, out = run("nft", "-j", "list", "chain", "inet", TABLE, CHAIN)
    if status:
        report.add("metadata-firewall", False, "the table is not loaded")
        return
    try:
        problem = guard_problem(json.loads(out), mode)
    except (ValueError, KeyError, TypeError, AttributeError):
        problem = "the ruleset cannot be read"
    report.add("metadata-firewall", not problem, problem)


def check_units(report: Report, mode: str, run=run, broker_unit: bool = True) -> None:
    units = UNITS + ((BROKER_UNIT,) if broker_unit and mode == "enforced" else ())
    for unit in units:
        active = run("systemctl", "is-active", "--quiet", unit)[0] == 0
        enabled = run("systemctl", "is-enabled", "--quiet", unit)[0] == 0
        report.add(f"unit {unit}", active and enabled, "not both active and enabled")


def check_sockets(report: Report, config: broker.Config, lstat=os.lstat) -> None:
    for workload in config.workloads:
        directory = config.directory(workload)
        names = [broker.CREDENTIALS_SOCKET]
        if config.purge.workload == workload.name:
            names.append(broker.PURGE_SOCKET)
        for name in names:
            try:
                folder = lstat(directory)
                info = lstat(os.path.join(directory, name))
                problem = ""
                if folder.st_uid != 0 or folder.st_mode & 0o022:
                    problem = "its directory is not root's alone to write"
                elif info.st_mode & 0o170000 != 0o140000:
                    problem = "not a socket"
                elif info.st_uid != workload.uid or info.st_mode & 0o777 != 0o600:
                    problem = "not the workload's alone"
            except OSError:
                problem = "missing"
            report.add(f"socket {workload.name}/{name}", not problem, problem)


# ------------------------------------------------------------------------------- compose
def _source(path: str) -> str:
    path = os.path.normpath(path)
    return path[4:] if path.startswith("/var/run") else path


def _covers(source: str, target: str) -> bool:
    """Whether mounting ``source`` shows ``target``."""
    source, target = _source(source), _source(target)
    return target == source or target.startswith(source.rstrip("/") + "/")


def _inside(source: str, root: str) -> bool:
    source, root = _source(source), _source(root)
    return source == root or source.startswith(root.rstrip("/") + "/")


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on"}


def _binds(model: dict, service: dict):
    """``(source, target, mount)`` of every host path that a service mounts, named volumes that
    are bound to a host path included."""
    volumes = model.get("volumes") or {}
    for mount in service.get("volumes") or []:
        if mount.get("type") == "bind":
            yield mount.get("source", ""), mount.get("target", ""), mount
        elif mount.get("type") == "volume":
            device = (
                (volumes.get(mount.get("source")) or {}).get("driver_opts") or {}
            ).get("device")
            if device and device.startswith("/"):
                yield device, mount.get("target", ""), mount


def _environment(service: dict) -> dict:
    return {
        k: v
        for k, v in (service.get("environment") or {}).items()
        if v not in (None, "")
    }


def check_model(report: Report, config: broker.Config, model: dict) -> None:
    services = model.get("services") or {}
    owners = {w.service: w for w in config.workloads}
    interim = config.mode == "interim"
    for name, service in sorted(services.items()):
        owner = owners.get(name)
        problems = []
        if _truthy(service.get("privileged")):
            problems.append("privileged")
        for namespace in ("network_mode", "pid"):
            if str(service.get(namespace) or "") == "host":
                problems.append(f"host {namespace.split('_')[0]} namespace")
        for target in owners:
            for namespace in ("network_mode", "pid", "ipc"):
                if str(service.get(namespace) or "") == f"service:{target}":
                    problems.append("shares a namespace with a workload")
        if any(
            str(v).split(":")[0] in owners for v in service.get("volumes_from") or []
        ):
            problems.append("takes a workload's volumes")
        environment = _environment(service)
        if any(k in environment for k in FOREIGN_CREDENTIALS):
            problems.append("carries AWS credentials of its own")
        for source, target, _ in _binds(model, service):
            if any(_covers(source, s) for s in DOCKER_SOCKETS):
                problems.append("mounts the Docker socket")
            mine = owner is not None and _source(source) == _source(
                config.directory(owner)
            )
            if not mine and (
                _covers(source, config.socket_root)
                or _inside(source, config.socket_root)
            ):
                problems.append("mounts another workload's sockets")
        if owner is not None:
            if (
                service.get("cap_add")
                or service.get("devices")
                or service.get("network_mode")
            ):
                problems.append("has added capabilities, devices or a shared network")
        report.add(f"compose {name}", not problems, "; ".join(sorted(set(problems))))
    for name, workload in sorted(owners.items()):
        if name not in services:
            report.add(
                f"identity {workload.name}", False, "its service is not in the model"
            )
            continue
        service = services[name]
        environment = _environment(service)
        if interim:
            # No broker runs in this mode: a service still set to one gets no credentials.
            if environment.get("AWS_CONFIG_FILE") == AWS_CONFIG or environment.get(
                "STORAGE_PURGE_SOCKET"
            ):
                report.add(
                    f"identity {workload.name}",
                    False,
                    "the enforced overlay is applied",
                )
            continue
        mounts = [
            mount
            for source, target, mount in _binds(model, service)
            if target == MOUNT_TARGET
            or _source(source) == _source(config.directory(workload))
        ]
        problems = []
        if not (
            len(mounts) == 1
            and mounts[0].get("type") == "bind"
            and _source(mounts[0].get("source", ""))
            == _source(config.directory(workload))
            and mounts[0].get("target") == MOUNT_TARGET
            and mounts[0].get("read_only") is True
            and not (mounts[0].get("bind") or {}).get("create_host_path", False)
        ):
            problems.append("its socket directory is not mounted as required")
        if (
            environment.get("AWS_CONFIG_FILE") != AWS_CONFIG
            or environment.get("AWS_SHARED_CREDENTIALS_FILE") != "/dev/null"
            or not _truthy(environment.get("AWS_EC2_METADATA_DISABLED"))
        ):
            problems.append("its SDK is not set to the broker")
        if _truthy(environment.get("STORAGE_S3_HARD_DELETE_VERSIONS")):
            problems.append("asks to delete versions, which its role may not")
        if config.purge.workload == workload.name:
            if environment.get("STORAGE_PURGE_SOCKET") != PURGE_TARGET:
                problems.append("does not use the purge service")
            prefix = str(environment.get("STORAGE_S3_PREFIX") or "").strip().strip("/")
            if (
                environment.get("STORAGE_S3_BUCKET") != config.purge.bucket
                or prefix != config.purge.prefix
            ):
                problems.append("its bucket or prefix differs from the purge service's")
        elif "STORAGE_PURGE_SOCKET" in environment:
            problems.append("has the purge service without being its workload")
        report.add(f"identity {workload.name}", not problems, "; ".join(problems))
    if interim:
        check_interim_network(report, config, model)
    elif _interim_networks(model):
        report.add("interim-network", False, "the interim overlay is applied")


def _interim_networks(model: dict) -> set[str]:
    """The model's networks on the one bridge that the interim firewall rules let through."""
    return {
        key
        for key, network in (model.get("networks") or {}).items()
        if ((network or {}).get("driver_opts") or {}).get(
            "com.docker.network.bridge.name"
        )
        == INTERIM_BRIDGE
    }


def check_interim_network(report: Report, config: broker.Config, model: dict) -> None:
    owners = {w.service for w in config.workloads}
    bridged = _interim_networks(model)
    members = {
        name
        for name, service in (model.get("services") or {}).items()
        if bridged & set(service.get("networks") or {})
    }
    report.add(
        "interim-network",
        len(bridged) == 1 and members == owners,
        "it must join the workloads and nothing else",
    )


# ------------------------------------------------------------------------------- running
def check_running(report: Report, config: broker.Config, run=run) -> None:
    status, out = run("docker", "ps", "-q", "--no-trunc")
    if status:
        report.add("containers", False, "the Docker engine does not answer")
        return
    ids = out.split()
    records = []
    if ids:
        status, out = run("docker", "inspect", *ids)
        if status:
            report.add("containers", False, "the containers cannot be read")
            return
        records = json.loads(out)
    owners = {w.service: w for w in config.workloads}
    interim = config.mode == "interim"
    present = set()
    for record in records:
        host = record.get("HostConfig") or {}
        labels = (record.get("Config") or {}).get("Labels") or {}
        name = str(record.get("Name", "")).lstrip("/")
        owner = (
            owners.get(labels.get("com.docker.compose.service"))
            if labels.get("com.docker.compose.project") == config.compose_project
            else None
        )
        if owner is not None:
            present.add(owner.name)
        problems = []
        if host.get("Privileged"):
            problems.append("privileged")
        if host.get("NetworkMode") == "host" or host.get("PidMode") == "host":
            problems.append("host namespace")
        mounted = False
        for mount in record.get("Mounts") or []:
            if mount.get("Type") != "bind":
                continue
            source = mount.get("Source", "")
            if any(_covers(source, s) for s in DOCKER_SOCKETS):
                problems.append("mounts the Docker socket")
            mine = owner is not None and _source(source) == _source(
                config.directory(owner)
            )
            mounted = mounted or (mine and mount.get("Destination") == MOUNT_TARGET)
            if not mine and (
                _covers(source, config.socket_root)
                or _inside(source, config.socket_root)
            ):
                problems.append("mounts another workload's sockets")
        if owner is not None and not interim:
            if not mounted:
                problems.append("runs without its socket")
            needed = [CLIENT_CODE] + (
                [ERASURE_CODE] if config.purge.workload == owner.name else []
            )
            if any(
                run("docker", "exec", record["Id"], "test", "-f", path)[0]
                for path in needed
            ):
                problems.append(
                    "lacks the code of workload identities (an older image?)"
                )
        report.add(f"container {name}", not problems, "; ".join(sorted(set(problems))))
        pid = (record.get("State") or {}).get("Pid")
        for address in (METADATA_V4, METADATA_V6):
            allowed = interim and owner is not None and address == METADATA_V4
            status = (
                run(
                    "nsenter",
                    "-t",
                    str(pid),
                    "-n",
                    "--",
                    sys.executable,
                    "-I",
                    "-c",
                    PROBE,
                    address,
                )[0]
                if pid
                else 127
            )
            expected = 0 if allowed else 3
            reason = (
                "cannot probe"
                if status not in (0, 3)
                else (
                    "it reaches the metadata service"
                    if status == 0
                    else "it cannot reach the metadata service"
                )
            )
            report.add(
                f"probe {name} {'IPv4' if address == METADATA_V4 else 'IPv6'}",
                status == expected,
                reason,
            )
    for workload in config.workloads:
        report.add(
            f"running {workload.name}", workload.name in present, "no running container"
        )


# ------------------------------------------------------------------------------- the host
def host_metadata_answers(opener=None) -> bool:
    import urllib.request

    request = urllib.request.Request(
        f"http://{METADATA_V4}/latest/api/token",
        method="PUT",
        headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
    )
    opener = opener or urllib.request.build_opener(urllib.request.ProxyHandler({})).open
    try:
        with opener(request, timeout=3) as response:
            return response.status == 200
    except OSError:
        return False


def host_bucket_status(config: broker.Config) -> int:
    """The HTTP status with which the host's own role is answered for the object bucket."""
    import boto3
    from botocore.exceptions import BotoCoreError, ClientError

    kwargs = {"region_name": config.region}
    if config.s3_endpoint:
        kwargs["endpoint_url"] = config.s3_endpoint
    try:
        boto3.client("s3", **kwargs).head_bucket(Bucket=config.purge.bucket)
    except ClientError as error:
        return int(error.response.get("ResponseMetadata", {}).get("HTTPStatusCode", 0))
    except BotoCoreError:
        return 0
    return 200


def check_host(
    report: Report,
    config: broker.Config,
    config_path: Path,
    *,
    run=run,
    metadata=host_metadata_answers,
    bucket=host_bucket_status,
) -> None:
    report.add(
        "host-metadata",
        metadata(),
        "the host itself cannot reach it, which management needs",
    )
    if config.mode != "enforced" or not config.workloads:
        return
    status = bucket(config)
    report.add(
        "host-identity",
        status == 403,
        (
            "the host's own role can read the bucket"
            if status == 200
            else f"cannot verify ({status})"
        ),
    )
    status, _ = run(
        sys.executable,
        "-I",
        str(LIB / "workload_broker.py"),
        "--config",
        str(config_path),
        "--check",
        timeout=90,
    )
    report.add(
        "broker-roles", status == 0, "a workload's role cannot be assumed as expected"
    )


def without_workloads() -> broker.Config:
    """A host that runs no workload: every container on it is kept from the metadata service."""
    return broker.Config(
        mode="enforced",
        region="",
        compose_project="",
        socket_root=broker.SOCKET_ROOT,
        workloads=(),
        purge=None,
        sts_endpoint="",
        s3_endpoint="",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--config", type=Path, default=broker.CONFIG_PATH)
    only = parser.add_mutually_exclusive_group()
    only.add_argument(
        "--guard-only", action="store_true", help="check the firewall alone"
    )
    only.add_argument(
        "--runtime-only", action="store_true", help="skip the Compose model"
    )
    only.add_argument(
        "--no-workloads", action="store_true", help="a host that runs none"
    )
    args = parser.parse_args(argv)
    report = Report()
    # A host without workloads has no configuration; the timer checks its firewall all the same.
    if args.no_workloads or (args.guard_only and not args.config.exists()):
        config = without_workloads()
    else:
        try:
            config = broker.load_config(args.config)
        except broker.ConfigError as error:
            report.add("configuration", False, str(error))
            return 1
        report.add("configuration", True)
    check_guard(report, config.mode)
    if args.guard_only:
        return 1 if report.failures else 0
    check_units(report, config.mode, broker_unit=bool(config.workloads))
    if config.mode == "enforced":
        check_sockets(report, config)
    if config.workloads and not args.runtime_only:
        try:
            model = json.load(sys.stdin)
        except ValueError:
            report.add("compose-model", False, "no Compose model on standard input")
        else:
            check_model(report, config, model)
    check_running(report, config)
    check_host(report, config, args.config)
    print(f"{report.failures} failed" if report.failures else "all checks passed")
    return 1 if report.failures else 0


if __name__ == "__main__":
    sys.exit(main())
