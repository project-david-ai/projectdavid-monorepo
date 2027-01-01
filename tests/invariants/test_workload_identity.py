"""Workload identity context (specs/019-workload-identity): INV-WLD-01 to INV-WLD-07.

Proven over the production files of ``apps/core/deploy/workload-identity`` (the broker, the
preflight, the firewall rules, the units, the Compose overlays and the IAM policies) and over
Core's erasure code, with stand-ins for what a host provides: the Docker engine's records, STS,
the S3 API and the purge socket. Two things need the real thing and are not proven here: the
firewall and the units on a host (spec 019 records the lab run), and AWS's own reading of the
policies (``permission_matrix.py`` asks its policy simulator the same questions at the release
gate).
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import logging
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml
from invariant_support import every_compose_document

DEPLOY = "apps/core/deploy/workload-identity"
OVERLAY = "docker-compose.workload-identity.yml"
INTERIM_OVERLAY = "docker-compose.workload-identity-interim.yml"
PLATFORM_COMPOSE = "packages/platform/projectdavid_platform/docker-compose.yml"
CID, OTHER = "a" * 64, "b" * 64
PROJECT = "projectdavid-runtime"
SYSTEMD_CGROUP = f"0::/system.slice/docker-{CID}.scope\n"
CGROUPFS_CGROUP = f"12:memory:/docker/{CID}\n0::/docker/{CID}/init\n"


@pytest.fixture(scope="module")
def deploy(code_root):
    """The broker, the preflight and the permission matrix of the code under test."""
    directory = code_root / DEPLOY
    loaded = {}
    for name in ("workload_broker", "workload_preflight", "permission_matrix"):
        spec = importlib.util.spec_from_file_location(name, directory / f"{name}.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module  # the preflight imports the broker by this name
        spec.loader.exec_module(module)
        loaded[name] = module
    return types.SimpleNamespace(
        directory=directory,
        broker=loaded["workload_broker"],
        preflight=loaded["workload_preflight"],
        matrix=loaded["permission_matrix"],
    )


def _config(deploy, **changes):
    example = deploy.directory / "workload-identity.example.json"
    return deploy.broker.parse_config({**json.loads(example.read_text("utf-8")), **changes})


def _record(cid=CID, service="api", project=PROJECT, running=True, **host):
    """What the Docker engine says of a container."""
    return {
        "Id": cid,
        "Config": {
            "Labels": {
                "com.docker.compose.project": project,
                "com.docker.compose.service": service,
            }
        },
        "HostConfig": {
            "Privileged": False,
            "NetworkMode": "projectdavid_default",
            "PidMode": "",
            **host,
        },
        "State": {"Running": running},
    }


def _proc(cgroup: str) -> str:
    """A /proc in which the calling process has ``cgroup``."""
    root = Path(tempfile.mkdtemp(prefix="wld-proc-"))
    (root / str(os.getpid())).mkdir()
    (root / str(os.getpid()) / "cgroup").write_text(cgroup, encoding="ascii")
    return str(root)


def _ask(serve, workload, request: bytes = b"") -> dict:
    """What a caller on the other end of a real Unix socket is answered."""
    ours, theirs = socket.socketpair()
    with ours, theirs:
        if request:
            theirs.sendall(request)
        serve(ours, workload)
        ours.shutdown(socket.SHUT_WR)
        reply = b""
        while chunk := theirs.recv(65536):
            reply += chunk
    return json.loads(reply)


class _Sts:
    """Hands out sessions that say which call made them, or fails with a secret in its text."""

    def __init__(self, clock=None, lifetime=3600) -> None:
        self.calls: list[tuple[str, str, int]] = []
        self.clock = clock or (lambda: datetime.now(timezone.utc).timestamp())
        self.lifetime = lifetime
        self.failing = False

    def __call__(self, role_arn, session, seconds):
        self.calls.append((role_arn, session, seconds))
        if self.failing:
            raise RuntimeError("SECRET-IN-AN-ERROR")
        number = len(self.calls)
        expires = datetime.fromtimestamp(self.clock(), timezone.utc)
        return {
            "Credentials": {
                "AccessKeyId": f"AKIAEXAMPLE{number}",
                "SecretAccessKey": f"SECRET-{number}",
                "SessionToken": f"TOKEN-{number}",
                "Expiration": expires + timedelta(seconds=self.lifetime),
            }
        }


def _broker(deploy, config, record=None, cgroup=SYSTEMD_CGROUP, sts=None, **kwargs):
    proc = _proc(cgroup)
    return deploy.broker.Broker(
        config,
        assume_role=sts or _Sts(),
        inspect=lambda container_id: record if record is not None else _record(),
        identify=lambda connection: deploy.broker.peer_container(connection, proc=proc),
        **kwargs,
    )


# ------------------------------------------------------------------ INV-WLD-01: who is served


@pytest.mark.invariant("INV-WLD-01")
def test_the_broker_serves_only_the_running_container_of_the_workloads_own_service(deploy):
    config = _config(deploy)
    api = config.workload("core-api")
    nested = f"0::/system.slice/docker-{OTHER}.scope/system.slice/docker-{CID}.scope\n"
    cases = [
        (SYSTEMD_CGROUP, _record(), None),
        (CGROUPFS_CGROUP, _record(), None),
        ("0::/user.slice/user-0.slice/session-1.scope\n", _record(), "not-a-container"),
        (nested, _record(), "not-a-container"),
        (SYSTEMD_CGROUP, _record(service="ingestion-worker"), "another-workload"),
        (SYSTEMD_CGROUP, _record(service="sandbox"), "another-workload"),
        (SYSTEMD_CGROUP, _record(project="another-project"), "another-workload"),
        (SYSTEMD_CGROUP, _record(running=False), "unknown-container"),
        (SYSTEMD_CGROUP, _record(cid=OTHER), "unknown-container"),
        (SYSTEMD_CGROUP, {"Id": CID}, "unknown-container"),
        (SYSTEMD_CGROUP, _record(Privileged=True), "unsafe-container"),
        (SYSTEMD_CGROUP, _record(NetworkMode="host"), "unsafe-container"),
        (SYSTEMD_CGROUP, _record(NetworkMode=f"container:{OTHER}"), "unsafe-container"),
        (SYSTEMD_CGROUP, _record(PidMode="host"), "unsafe-container"),
        (SYSTEMD_CGROUP, _record(PidMode=f"container:{OTHER}"), "unsafe-container"),
    ]
    for cgroup, record, refusal in cases:
        sts = _Sts()
        reply = _ask(_broker(deploy, config, record, cgroup, sts).serve_credentials, api)
        if refusal:
            assert reply == {"error": refusal} and sts.calls == [], (cgroup, record)
        else:
            assert reply["AccessKeyId"] == "AKIAEXAMPLE1", record
            assert sts.calls == [(api.role_arn, "pd-core-api", 3600)]


@pytest.mark.invariant("INV-WLD-01")
def test_an_engine_that_does_not_answer_gives_nobody_credentials(deploy):
    config = _config(deploy)

    def unanswered(container_id):
        raise OSError("no socket")

    sts = _Sts()
    broker = _broker(deploy, config, sts=sts)
    broker._inspect = unanswered
    reply = _ask(broker.serve_credentials, config.workload("core-api"))
    assert reply == {"error": "docker-unavailable"} and sts.calls == []


@pytest.mark.invariant("INV-WLD-01")
def test_each_workload_has_a_socket_of_its_own_that_only_it_may_open(deploy, monkeypatch):
    root = tempfile.mkdtemp(prefix="wld-")
    config = _config(deploy, socket_root=root)
    calls: list[tuple[str, str, object]] = []
    real_chmod = os.chmod
    monkeypatch.setattr(os, "chown", lambda path, uid, gid: calls.append(("chown", path, (uid, gid))))

    def chmod(path, mode, *args, **kwargs):
        calls.append(("chmod", str(path), mode))
        real_chmod(path, mode, *args, **kwargs)

    monkeypatch.setattr(os, "chmod", chmod)
    inodes = []
    for _ in range(2):  # a restart binds again in the directories that containers mounted
        calls.clear()
        servers = deploy.broker.make_servers(deploy.broker.Broker(config, assume_role=_Sts()))
        inodes.append({w.name: os.stat(config.directory(w)).st_ino for w in config.workloads})
        for server in servers:
            server.server_close()
    assert inodes[0] == inodes[1]
    expected = {
        f"{root}/core-api/credentials.sock": (0, 0),
        f"{root}/core-api/purge.sock": (0, 0),
        f"{root}/ingestion/credentials.sock": (10001, 10001),
    }
    assert {path: owner for kind, path, owner in calls if kind == "chown"} == expected
    for path in expected:
        assert os.stat(path).st_mode & 0o777 == 0o600, path
        # the mode first: the unit does not grant CAP_FOWNER, so none can follow the owner
        kinds = [kind for kind, target, _ in calls if target == path]
        assert kinds == ["chmod", "chown"], path
    for workload in config.workloads:
        assert os.stat(config.directory(workload)).st_mode & 0o777 == 0o711


@pytest.mark.invariant("INV-WLD-01")
def test_a_session_is_short_renewed_in_time_and_never_logged(deploy, caplog):
    now = [1_000_000.0]
    sts = _Sts(clock=lambda: now[0])
    cache = deploy.broker.CredentialCache(sts, clock=lambda: now[0])
    role = "arn:aws:iam::123456789012:role/x"
    with caplog.at_level(logging.DEBUG):
        first = cache.get("core-api", role)
        now[0] += 1700  # 1,900 seconds left: the same session
        assert cache.get("core-api", role) == first
        now[0] += 200  # 1,700 left: a new one
        second = cache.get("core-api", role)
        assert second != first and sts.calls[-1][2] == 3600
        sts.failing = True
        now[0] += 2000  # 1,600 left and STS failing: the one held, while it has time
        assert cache.get("core-api", role) == second
        now[0] += 1400  # 200 left: nothing
        with pytest.raises(deploy.broker.Refused) as refused:
            cache.get("core-api", role)
    assert refused.value.code == "no-credentials"
    assert "SECRET" not in caplog.text and "TOKEN" not in caplog.text


@pytest.mark.invariant("INV-WLD-01")
def test_the_credential_client_prints_only_credentials_from_its_own_socket(capsys):
    from src.api.entities_api.workload_identity import credential_process

    good = {
        "Version": 1,
        "AccessKeyId": "AKIAEXAMPLE",
        "SecretAccessKey": "SECRET",
        "SessionToken": "TOKEN",
        "Expiration": "2030-01-01T00:00:00Z",
        "Extra": "not passed on",
    }
    replies = [
        (json.dumps(good).encode(), 0, ""),
        (b'{"error": "another-workload"}', 1, "refused (another-workload)"),
        (b'{"error": "SECRET in a strange form"}', 1, "no workload credentials"),
        (b'{"Version": 1, "AccessKeyId": "SECRET"}', 1, "no workload credentials"),
        (b"SECRET that is no JSON", 1, "no workload credentials"),
        (b"x" * 20000, 1, "no workload credentials"),
    ]
    for reply, status, told in replies:
        with _serving(reply) as path:
            assert credential_process.main(["credential_process", path]) == status
        out, err = capsys.readouterr()
        if status == 0:
            assert json.loads(out) == {k: v for k, v in good.items() if k != "Extra"}
        else:
            assert out == "" and told in err and "SECRET" not in err, reply
    assert credential_process.main(["credential_process", "/nowhere/credentials.sock"]) == 1
    config = Path(credential_process.__file__).with_name("aws.config").read_text("utf-8")
    assert [line for line in config.splitlines() if line and not line.startswith("#")] == [
        "[default]",
        "credential_process = /usr/local/bin/python -I "
        "/app/src/api/entities_api/workload_identity/credential_process.py "
        "/run/workload-credentials/credentials.sock",
    ]


@contextlib.contextmanager
def _serving(reply: bytes, requests: list | None = None, read_request: bool = False):
    """A Unix socket that answers every connection with ``reply``."""
    path = os.path.join(tempfile.mkdtemp(prefix="wld-"), "s.sock")
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(8)

    def serve():
        while True:
            try:
                connection, _ = server.accept()
            except OSError:
                return
            with connection, contextlib.suppress(OSError):
                if read_request:
                    data = b""
                    while not data.endswith(b"\n") and (chunk := connection.recv(4096)):
                        data += chunk
                    requests.append(data)
                connection.sendall(reply)

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    try:
        yield path
    finally:
        with contextlib.suppress(OSError):
            server.shutdown(socket.SHUT_RDWR)
        server.close()
        thread.join(timeout=5)


def _compose(base: dict, overlay: Path, values: dict, profiles: tuple = ()) -> dict:
    """A shipped compose document with an overlay, as ``docker compose config --format json``
    gives the parts that the preflight reads: services of the active profiles only, and
    ``values`` standing for the deployment's ``.env``."""

    def fill(text):
        return re.sub(
            r"\$\{(\w+)(?::?-([^}]*))?\}", lambda m: values.get(m[1], m[2] or ""), str(text)
        )

    def environment(service):
        listed = service.get("environment") or {}
        if isinstance(listed, list):
            listed = dict(item.partition("=")[::2] for item in listed)
        from_file = values if service.get("env_file") else {}
        return {**from_file, **{k: fill(v) for k, v in listed.items() if v is not None}}

    def volumes(service):
        found = []
        for mount in service.get("volumes") or []:
            if isinstance(mount, str):
                source, target, *mode = fill(mount).split(":")
                kind = "bind" if source.startswith(("/", ".", "~")) else "volume"
                mount = {"type": kind, "source": source, "target": target}
                mount["read_only"] = mode == ["ro"]
            found.append(mount)
        return found

    def networks(service):
        listed = service.get("networks") or {}
        return dict.fromkeys(listed) if isinstance(listed, list) else dict(listed)

    over = yaml.safe_load(overlay.read_text("utf-8"))
    services = {}
    for name, service in base["services"].items():
        if service.get("profiles") and not set(profiles) & set(service["profiles"]):
            continue
        extra = over["services"].get(name, {})
        services[name] = {
            **service,
            "environment": {**environment(service), **environment(extra)},
            "volumes": volumes(service) + volumes(extra),
            "networks": {**networks(service), **networks(extra)},
        }
    return {
        "services": services,
        "volumes": base.get("volumes") or {},
        "networks": {**(base.get("networks") or {}), **(over.get("networks") or {})},
    }


def _shipped_compose(code_root) -> dict[str, dict]:
    """Every compose document of the code, its own generators' too, that runs both workloads."""
    return {
        name: document
        for name, document in every_compose_document(code_root).items()
        if not name.startswith(DEPLOY)
        and {"api", "ingestion-worker"} <= set(document.get("services") or {})
    }


def _values(config):
    return {"STORAGE_S3_BUCKET": config.purge.bucket, "STORAGE_S3_PREFIX": config.purge.prefix}


def _model_report(deploy, config, model) -> tuple[int, str]:
    lines: list[str] = []
    report = deploy.preflight.Report(lines.append)
    deploy.preflight.check_model(report, config, model)
    return report.failures, "\n".join(lines)


@pytest.mark.invariant("INV-WLD-01")
def test_the_shipped_overlays_give_the_two_workloads_their_identity_and_nothing_more(
    deploy, code_root
):
    found = _shipped_compose(code_root)
    assert PLATFORM_COMPOSE in found
    for relative, document in found.items():
        for mode, overlay in (("enforced", OVERLAY), ("interim", INTERIM_OVERLAY)):
            config = _config(deploy, mode=mode)
            model = _compose(document, deploy.directory / overlay, _values(config))
            failures, output = _model_report(deploy, config, model)
            assert failures == 0, (relative, mode, output)
            for name, service in model["services"].items():
                sockets = [
                    m
                    for m in service["volumes"]
                    if str(m.get("source", "")).startswith(config.socket_root)
                ]
                assert bool(sockets) == (mode == "enforced" and name in {"api", "ingestion-worker"})


# ------------------------------------------------------------- INV-WLD-02: each role's own work


def _like(pattern: str, value: str) -> bool:
    expression = re.escape(pattern).replace(r"\*", ".*").replace(r"\?", ".")
    return re.fullmatch(expression, value) is not None


def _listed(value) -> list:
    return value if isinstance(value, list) else [value]


def _allows(policies: list[str], probe) -> bool:
    """IAM's decision for the statements these policies use; anything else is an error."""
    allowed = False
    for document in policies:
        for statement in json.loads(document)["Statement"]:
            assert set(statement) <= {"Sid", "Effect", "Action", "Resource", "Condition"}
            if not any(_like(a.lower(), probe.action.lower()) for a in _listed(statement["Action"])):
                continue
            if not any(_like(r, probe.resource) for r in _listed(statement["Resource"])):
                continue
            if condition := statement.get("Condition"):
                ((operator, keys),) = condition.items()
                ((key, wanted),) = keys.items()
                given = dict(probe.context).get(key)
                if operator == "Null":
                    met = (given is None) == (wanted == "true")
                else:
                    assert operator == "StringLike"
                    met = given is not None and any(_like(p, given) for p in _listed(wanted))
                if not met:
                    continue
            if statement["Effect"] == "Deny":
                return False
            assert statement["Effect"] == "Allow"
            allowed = True
    return allowed


@pytest.mark.invariant("INV-WLD-02")
def test_each_role_may_do_its_own_work_and_nothing_else(deploy):
    matrix = deploy.matrix
    policies = deploy.directory / "terraform" / "policies"
    deployments = (
        matrix.Deployment("example-objects", "objects", ("example-backups",)),
        matrix.Deployment("example-objects"),
    )
    for deployment in deployments:
        asked = list(matrix.questions(deployment, policies))
        wrong = [
            (role, probe, expected)
            for role, documents, probe, expected in asked
            if _allows(documents, probe) is not expected
        ]
        assert wrong == [], wrong[:5]
        assert len(asked) > 300 and 15 < sum(expected for *_, expected in asked) < 50

    # Pinned apart from the matrix's own table, so that neither can change unnoticed.
    scoped = deployments[0]
    mine = f"{scoped.objects}file-1"
    backup = "arn:aws:s3:::example-backups/dump.sql.gz"
    refused = {
        "core-api": [("s3:DeleteObjectVersion", mine), ("s3:GetObjectVersion", mine)],
        "core-api-for-owners": [("s3:DeleteObjectVersion", mine), ("s3:GetObjectVersion", mine)],
        "core-ingestion": [("s3:PutObject", mine), ("s3:DeleteObject", mine)],
        "storage-purger": [("s3:GetObject", mine), ("s3:PutObject", mine)],
        "core-host": [("s3:GetObject", mine), ("s3:DeleteObject", mine)],
        "other-host-1": [("s3:GetObject", mine), ("s3:PutObject", backup)],
        "other-host-2": [("s3:GetObject", mine), ("s3:PutObject", backup)],
    }
    for role in matrix.ROLES:
        documents = matrix.documents(role, scoped, policies)
        for action, resource in [*refused.get(role, []), ("s3:GetObject", backup)]:
            assert not _allows(documents, matrix.Probe(action, resource)), (role, action)
        for account, named, may in (
            ("210987654321", "user_a", role == "core-api-for-owners"),
            ("210987654321", None, False),
            (scoped.account, "user_a", False),
        ):
            probe = matrix.Probe(
                "sts:AssumeRole", f"arn:aws:iam::{account}:role/any", external_id=named
            )
            assert _allows(documents, probe) is may, (role, account, named)


@pytest.mark.invariant("INV-WLD-02")
def test_terraform_gives_each_role_the_policies_that_the_matrix_asks_about(deploy):
    text = (deploy.directory / "terraform" / "main.tf").read_text("utf-8")
    flat = " ".join(text.split())

    def block(kind: str, name: str) -> str:
        found = re.search(rf'{kind} "{name}" \{{(.*?)\n\}}', text, re.S)
        assert found, f"{kind} {name}"
        return " ".join(found[1].split())

    for key, file in (("core_api", "core-api"), ("ingestion", "ingestion"), ("purger", "storage-purger")):
        assert f'{key} = templatefile("${{path.module}}/policies/{file}.json", local.values)' in flat
    trust = block('data "aws_iam_policy_document"', "workload_trust")
    assert "identifiers = compact([aws_iam_role.core_host.arn, var.transition_role_arn])" in trust
    assert "ec2.amazonaws.com" not in trust
    # core_instance_arn limits whoever is trusted to that instance's credentials, and the role
    # of a cutover, which other hosts may hold, is not trusted without that limit.
    assert 'for_each = var.core_instance_arn != "" ? [var.core_instance_arn] : []' in trust
    assert 'variable = "ec2:SourceInstanceARN"' in trust
    workload = block('resource "aws_iam_role"', "workload")
    assert "max_session_duration = 3600" in workload
    assert 'condition = var.transition_role_arn == "" || var.core_instance_arn != ""' in workload
    # An account may only let roles be made under its own paths and permissions boundaries.
    for name, kind in (("workload", "each.key"), ("core_host", '"core_host"'), ("management_only", '"management_only"')):
        role = block('resource "aws_iam_role"', name)
        assert f'path = lookup(var.role_paths, {kind}, "/")' in role, name
        assert f"permissions_boundary = lookup(var.permissions_boundaries, {kind}, null)" in role, name
    for name in ("core_host", "management_only"):
        assert "path = var.instance_profile_path" in block('resource "aws_iam_instance_profile"', name), name
    host = block('resource "aws_iam_role_policy"', "core_host_no_data")
    assert "count = var.interim_mode ? 0 : 1" in host and "policies/no-data.json" in host
    interim = block('resource "aws_iam_role_policy"', "core_host_interim")
    assert "if var.interim_mode }" in interim
    assert "policies/core-host.json" in block('resource "aws_iam_role_policy"', "core_host_assume")
    assert "policies/no-data.json" in block('resource "aws_iam_role_policy"', "management_only")
    backups = block('resource "aws_iam_role_policy"', "never_the_backups")
    assert "policies/never-backups.json.tftpl" in backups and "local.all_roles" in backups
    every = " ".join(re.search(r"all_roles = concat\((.*?)\n  \)", text, re.S)[1].split())
    for role in ("aws_iam_role.core_host.id", "aws_iam_role.workload :", "aws_iam_role.management_only :"):
        assert role in every, role
    owners = block('resource "aws_iam_role_policy"', "owners_aws_accounts")
    assert "count = var.connect_owner_accounts ? 1 : 0" in owners
    assert 'role = aws_iam_role.workload["core_api"].id' in owners
    assert "policies/owners-aws-accounts.json" in owners
    assert "account_id = data.aws_caller_identity.current.account_id" in owners
    variables = (deploy.directory / "terraform" / "variables.tf").read_text("utf-8")
    switch = variables.split('variable "connect_owner_accounts"')[1].split("\n}")[0]
    assert re.search(r"default +\= false", switch)
    assert re.findall(r'resource "aws_iam_role" "(\w+)"', text) == [
        "workload",
        "core_host",
        "management_only",
    ]
    assert not re.search(r"Action|\"s3:", text.split("locals {")[1].split("kms_actions")[0])


class _Guarded:
    """A versioned bucket that answers each call as IAM would with these policies."""

    def __init__(self, deploy, documents, bucket) -> None:
        self.probe, self.documents, self.arn = deploy.matrix.Probe, documents, f"arn:aws:s3:::{bucket}"
        self.bucket, self.calls = bucket, []

    def _ask(self, action, bucket, key=None, prefix=None):
        arn = f"arn:aws:s3:::{bucket}" + (f"/{key}" if key else "")
        self.calls.append(action)
        if not _allows(self.documents, self.probe(action, arn, prefix)):
            error = RuntimeError("refused")
            error.response = {"Error": {"Code": "AccessDenied"}}
            raise error

    def put_object(self, Bucket, Key, Body):
        self._ask("s3:PutObject", Bucket, Key)
        return {"VersionId": "v1"}

    def get_object(self, Bucket, Key, VersionId=None):
        self._ask("s3:GetObjectVersion" if VersionId else "s3:GetObject", Bucket, Key)

    def delete_object(self, Bucket, Key, VersionId=None):
        self._ask("s3:DeleteObjectVersion" if VersionId else "s3:DeleteObject", Bucket, Key)

    def list_objects_v2(self, Bucket, Prefix=None, MaxKeys=None):
        self._ask("s3:ListBucket", Bucket, prefix=Prefix or "")

    def list_object_versions(self, Bucket, Prefix, MaxKeys=None):
        self._ask("s3:ListBucketVersions", Bucket, prefix=Prefix)


@pytest.mark.invariant("INV-WLD-02")
def test_the_live_permission_check_passes_each_role_and_fails_a_role_with_more(deploy):
    spec = importlib.util.spec_from_file_location(
        "verify_live_permissions", deploy.directory / "verify_live_permissions.py"
    )
    live = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(live)
    policies = deploy.directory / "terraform" / "policies"
    deployment = deploy.matrix.Deployment("example-bucket", "objects", ("example-backups",))
    environ = {"STORAGE_S3_BUCKET": "example-bucket", "STORAGE_S3_PREFIX": "objects"}

    def step(name, role, key=None, environ=environ):
        client = _Guarded(deploy, deploy.matrix.documents(role, deployment, policies), "example-bucket")
        args = types.SimpleNamespace(step=name, key=key, backup_bucket=["example-backups"])
        lines: list[str] = []
        status = live.run(args, client, environ, lines.append)
        return status, lines, client

    status, lines, client = step("api", "core-api")
    assert status == 0, lines
    key = next(line.removeprefix("KEY ") for line in lines if line.startswith("KEY "))
    assert key.startswith("objects/permission-check/") and "s3:DeleteObjectVersion" in client.calls
    status, lines, _ = step("ingestion", "core-ingestion", key)
    assert status == 0, lines
    with _serving(CONFIRMED, [], read_request=True) as socket_path:
        with_purger = {**environ, "STORAGE_PURGE_SOCKET": socket_path}
        status, lines, _ = step("finish", "core-api", key, with_purger)
    assert status == 0, lines
    assert any("through the purge service: allowed" in line for line in lines)
    # A role with the rights of all of them, as in the interim mode, is told apart.
    for name in ("api", "ingestion"):
        status, lines, _ = step(name, "core-host-interim", key)
        assert status == 1 and any(line.startswith("FAIL") for line in lines), name


# ------------------------------------------------------ INV-WLD-03: no container reaches IMDS


def _listing(rules: str) -> dict:
    """What ``nft -j list chain`` gives for a rules file of this shape."""
    assert "table inet pd_imds\ndelete table inet pd_imds\ntable inet pd_imds {" in rules
    body = re.search(r"chain prerouting \{(.*?)\n    \}", rules, re.S)[1]
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    head = re.fullmatch(
        r"type filter hook (\w+) priority (raw|mangle|filter)(?: - (\d+))?; policy accept;", lines[0]
    )
    priority = {"raw": -300, "mangle": -150, "filter": 0}[head[2]] - int(head[3] or 0)
    nftables: list[dict] = [{"chain": {"name": "prerouting", "hook": head[1], "prio": priority}}]
    for line in lines[1:]:
        found = re.fullmatch(
            r'(?:iifname "([^"]+)" )?(ip6?) daddr (\{[^}]*\}|\S+) counter (accept|drop)', line
        )
        assert found, f"a statement this reader does not know: {line}"
        interface, protocol, addresses, verdict = found.groups()
        right = (
            {"set": [a.strip() for a in addresses.strip("{}").split(",")]}
            if addresses.startswith("{")
            else addresses
        )
        expr = []
        if interface:
            expr.append({"match": {"op": "==", "left": {"meta": {"key": "iifname"}}, "right": interface}})
        left = {"payload": {"protocol": protocol, "field": "daddr"}}
        expr.append({"match": {"op": "==", "left": left, "right": right}})
        expr += [{"counter": {"packets": 0, "bytes": 0}}, {verdict: None}]
        nftables.append({"rule": {"expr": expr}})
    return {"nftables": nftables}


@pytest.mark.invariant("INV-WLD-03")
def test_the_guard_drops_every_forwarded_packet_to_a_metadata_service(deploy):
    problem = deploy.preflight.guard_problem
    enforced = _listing((deploy.directory / "metadata-guard.nft").read_text("utf-8"))
    interim = _listing((deploy.directory / "metadata-guard-interim.nft").read_text("utf-8"))
    assert problem(enforced, "enforced") == ""
    assert problem(interim, "interim") == ""
    assert problem(interim, "enforced") == "a rule lets metadata traffic through"
    dropped = {
        address
        for listing in (enforced,)
        for item in listing["nftables"]
        if "rule" in item
        for expr in item["rule"]["expr"]
        if "match" in expr
        for right in [expr["match"]["right"]]
        for address in (right["set"] if isinstance(right, dict) else [right])
    }
    assert dropped == {
        "169.254.169.254",
        "169.254.170.2",
        "169.254.170.23",
        "fd00:ec2::254",
        "fd00:ec2::23",
    }


@pytest.mark.invariant("INV-WLD-03")
def test_a_guard_that_lets_something_through_or_runs_late_is_refused(deploy):
    problem = deploy.preflight.guard_problem
    enforced = _listing((deploy.directory / "metadata-guard.nft").read_text("utf-8"))
    interim = _listing((deploy.directory / "metadata-guard-interim.nft").read_text("utf-8"))
    chain, *rules = enforced["nftables"]
    accept = interim["nftables"][1]

    def listing(*items):
        return {"nftables": list(items)}

    assert problem(listing(chain, accept, *rules), "enforced")
    assert problem(listing(chain, *rules, accept), "interim")  # after the drop it never applies
    for index in range(len(rules)):
        assert problem(listing(chain, *rules[:index], *rules[index + 1 :]), "enforced")
    for changed in ({"hook": "forward"}, {"prio": 0}, {"prio": -300 + 1}):
        assert problem(listing({"chain": {**chain["chain"], **changed}}, *rules), "enforced")
    assert problem(listing(chain, *rules, {"rule": {"expr": [{"jump": "x"}]}}), "enforced")
    assert problem(listing(), "enforced") == "no chain"


@pytest.mark.invariant("INV-WLD-03")
def test_the_guard_is_in_place_before_docker_starts_and_is_put_back(deploy):
    units = deploy.directory / "systemd"

    def lines(name):
        return (units / name).read_text("utf-8").splitlines()

    guard = lines("projectdavid-metadata-guard.service")
    for line in (
        "Before=docker.service",
        "RequiredBy=docker.service",
        "RefuseManualStop=yes",
        "ExecStart=/usr/sbin/nft -f /etc/projectdavid/metadata-guard.nft",
        "ExecReload=/usr/sbin/nft -f /etc/projectdavid/metadata-guard.nft",
    ):
        assert line in guard, line
    verify = "\n".join(lines("projectdavid-metadata-guard-verify.service"))
    assert "workload_preflight.py --guard-only" in verify
    assert "/usr/sbin/nft -f /etc/projectdavid/metadata-guard.nft" in verify
    assert "OnUnitActiveSec=60s" in lines("projectdavid-metadata-guard-verify.timer")
    installer = (deploy.directory / "install.sh").read_text("utf-8")
    assert "systemctl reload-or-restart projectdavid-metadata-guard.service" in installer
    assert not re.search(r"systemctl (restart|stop) projectdavid-metadata-guard", installer)
    broker = lines("projectdavid-workload-broker.service")
    assert "Before=docker.service" in broker and "Type=notify" in broker


# A stand-in for iptables and ip6tables: a file of chains and their rules. It does what the script
# asks as they do: -D by number or by the whole rule, -X only of an empty chain nothing jumps into.
FAKE_IPTABLES = """import json, os, sys

table = os.path.join(os.environ["TABLES"], os.path.basename(sys.argv[0]))
with open(table) as file:
    chains = json.load(file)
action, chain, *words = [word for word in sys.argv[1:] if word != "-n"]
rule, rules = " ".join(words), chains.get(chain)
if rules is None:
    sys.exit(1)
if action == "-S":
    print(f"-N {chain}", *[f"-A {chain} {line}" for line in rules], sep="\\n")
elif action == "-C":
    sys.exit(0 if rule in rules else 1)
elif action == "-D" and rule.isdigit() and 0 < int(rule) <= len(rules):
    del rules[int(rule) - 1]
elif action == "-D" and rule in rules:
    rules.remove(rule)
elif action == "-F":
    rules.clear()
elif action == "-X":
    jumps = [["-j", chain], ["-g", chain]]
    if rules or any(line.split()[-2:] in jumps for other in chains.values() for line in other):
        sys.exit(4)
    del chains[chain]
elif action != "-L":
    sys.exit(1)
with open(table, "w") as file:
    json.dump(chains, file)
"""


@pytest.mark.invariant("INV-WLD-03")
def test_a_temporary_block_is_removed_whole_and_only_while_the_guard_passes(deploy, tmp_path):
    check = "/usr/bin/python3 -I /usr/local/lib/projectdavid/workload_preflight.py --guard-only"
    script = (deploy.directory / "retire-temporary-rules.sh").read_text("utf-8")
    assert script.count(check) == 1, "the guard is checked before anything is removed"
    (tmp_path / "retire.sh").write_text(script.replace(check, "guard-check"), "utf-8")
    stand_ins = tmp_path / "bin"
    stand_ins.mkdir()
    for name, body in {
        "iptables": f"#!{sys.executable}\n{FAKE_IPTABLES}",
        "ip6tables": f"#!{sys.executable}\n{FAKE_IPTABLES}",
        "guard-check": '#!/bin/sh\nexit "$GUARD"\n',
        "systemctl": "#!/bin/sh\nexit 0\n",
        "id": "#!/bin/sh\necho 0\n",
    }.items():
        (stand_ins / name).write_text(body, "utf-8")
        (stand_ins / name).chmod(0o755)
    before = {
        "iptables": {
            "DOCKER-USER": [
                "-i docker0 -j ACCEPT",
                "-d 169.254.169.254/32 -j TEMPORARY",
                '-d 169.254.170.2/32 -m comment --comment "a second" -j TEMPORARY',
                "-j RETURN",
            ],
            "TEMPORARY": ["-j REJECT"],
        },
        "ip6tables": {"DOCKER-USER": ["-j TEMPORARY"], "TEMPORARY": ["-j REJECT"]},
    }

    def retire(guard: int):
        for tool, chains in before.items():
            (tmp_path / tool).write_text(json.dumps(chains), "utf-8")
        path = f"{stand_ins}{os.pathsep}{os.environ['PATH']}"
        done = subprocess.run(
            ["bash", str(tmp_path / "retire.sh"), "TEMPORARY"],
            env={**os.environ, "PATH": path, "TABLES": str(tmp_path), "GUARD": str(guard)},
            capture_output=True,
            text=True,
            timeout=60,
        )
        return done, {tool: json.loads((tmp_path / tool).read_text("utf-8")) for tool in before}

    done, after = retire(guard=1)
    assert done.returncode != 0 and after == before, done.stderr
    done, after = retire(guard=0)
    assert done.returncode == 0, done.stderr
    assert after == {
        "iptables": {"DOCKER-USER": ["-i docker0 -j ACCEPT", "-j RETURN"]},
        "ip6tables": {"DOCKER-USER": []},
    }


# ------------------------------------------------ INV-WLD-04: who removes versions, and of what


class _Versioned:
    """A versioned bucket: each key's entries newest first, listed two at a time."""

    def __init__(self, entries, refuses=()) -> None:
        self.entries = {key: list(value) for key, value in entries.items()}
        self.removed: list[str] = []
        self.refuses = set(refuses)

    def list_object_versions(self, Bucket, Prefix, KeyMarker=None, VersionIdMarker=None):
        flat = [
            (key, version, index == 0, marker)
            for key in sorted(self.entries)
            if key.startswith(Prefix)
            for index, (version, marker) in enumerate(self.entries[key])
        ]
        start = 0
        if KeyMarker is not None:
            start = 1 + [(k, v) for k, v, *_ in flat].index((KeyMarker, VersionIdMarker))
        page, rest = flat[start : start + 2], flat[start + 2 :]
        response = {"IsTruncated": bool(rest), "Versions": [], "DeleteMarkers": []}
        for key, version, latest, marker in page:
            response["DeleteMarkers" if marker else "Versions"].append(
                {"Key": key, "VersionId": version, "IsLatest": latest}
            )
        if rest:
            response["NextKeyMarker"], response["NextVersionIdMarker"] = page[-1][:2]
        return response

    def delete_objects(self, Bucket, Delete):
        errors = []
        for item in Delete["Objects"]:
            if item["VersionId"] in self.refuses:
                errors.append({"Key": item["Key"], "Code": "AccessDenied"})
                continue
            self.removed.append(item["VersionId"])
            self.entries[item["Key"]] = [
                e for e in self.entries[item["Key"]] if e[0] != item["VersionId"]
            ]
        return {"Errors": errors} if errors else {}


DELETED = [("marker", True), ("v3", False), ("v2", False), ("v1", False)]


@pytest.mark.invariant("INV-WLD-04")
def test_every_version_of_a_deleted_key_is_removed_and_of_no_other_key(deploy):
    bucket = _Versioned({"objects/a": DELETED, "objects/a-too": [("other", False)]})
    assert deploy.broker.purge_versions(bucket, "b", "objects/a") == 4
    assert bucket.entries == {"objects/a": [], "objects/a-too": [("other", False)]}
    assert bucket.removed[-1] == "marker"  # it goes last: until then the object stays deleted
    assert deploy.broker.purge_versions(bucket, "b", "objects/a") == 0


@pytest.mark.invariant("INV-WLD-04")
def test_a_live_object_loses_nothing_and_a_partial_purge_leaves_the_key_deleted(deploy):
    live = _Versioned({"objects/a": [("v2", False), ("old-marker", True), ("v1", False)]})
    with pytest.raises(deploy.broker.Refused) as refused:
        deploy.broker.purge_versions(live, "b", "objects/a")
    assert refused.value.code == "object-is-live" and live.removed == []
    stuck = _Versioned({"objects/a": DELETED}, refuses={"v2"})
    with pytest.raises(deploy.broker.Refused) as refused:
        deploy.broker.purge_versions(stuck, "b", "objects/a")
    assert refused.value.code == "versions-remain"
    assert ("marker", True) == stuck.entries["objects/a"][0]


@pytest.mark.invariant("INV-WLD-04")
def test_the_purge_socket_takes_only_the_apis_keys_in_the_deployments_bucket_and_prefix(deploy):
    config = _config(deploy)
    api = config.workload("core-api")
    bucket = config.purge.bucket
    s3 = _Versioned({"objects/a": DELETED})
    broker = _broker(deploy, config, s3_factory=lambda c, session: s3)

    def purge(document, serve=broker.serve_purge):
        return _ask(serve, api, json.dumps(document).encode() + b"\n")

    for document, refusal in (
        ({"bucket": "another-bucket", "key": "objects/a"}, "another-bucket"),
        ({"bucket": bucket, "key": "elsewhere/a"}, "outside-the-prefix"),
        ({"bucket": bucket, "key": "objects-other/a"}, "outside-the-prefix"),
        ({"bucket": bucket, "key": "objects/../secrets"}, "bad-key"),
        ({"bucket": bucket, "key": "/objects/a"}, "bad-key"),
        ({"bucket": bucket, "key": "objects/a\n"}, "bad-key"),
        ({"bucket": bucket, "key": "objects/a", "prefix": ""}, "bad-request"),
        (["objects/a"], "bad-request"),
    ):
        assert purge(document) == {"ok": False, "error": refusal}, document
    ingestion = _broker(deploy, config, _record(service="ingestion-worker"), s3_factory=lambda *_: s3)
    refused = purge({"bucket": bucket, "key": "objects/a"}, ingestion.serve_purge)
    assert refused == {"ok": False, "error": "another-workload"}
    assert s3.removed == []
    assert purge({"bucket": bucket, "key": "objects/a"}) == {"ok": True, "removed": 4}


# ----------------------------------------------- INV-WLD-05: erased only when nothing remains


class _Objects:
    """The S3 backend as Core uses it: it records what it is asked, and a HEAD of a missing key
    is refused, as it can be to a role scoped to a prefix."""

    backend_name = "s3"

    def __init__(self, *keys, failing_upload=False) -> None:
        self.keys = set(keys)
        self.deletes: list[tuple[str, object]] = []
        self.failing_upload = failing_upload

    def exists(self, key):
        raise RuntimeError("403 on HEAD")

    def list_keys(self, prefix=""):
        return sorted(k for k in self.keys if k.startswith(prefix))

    def delete(self, key, *, missing_ok=False, purge_versions=None):
        self.deletes.append((key, purge_versions))
        self.keys.discard(key)

    def put_file(self, local_path, key, **kwargs):
        self.keys.add(key)
        if self.failing_upload:
            raise RuntimeError("the upload broke off")

    def close(self):
        return None


CONFIRMED = b'{"ok": true, "removed": 2}\n'


@contextlib.contextmanager
def _purger(monkeypatch, reply: bytes):
    """A purge socket that answers ``reply``, with Core set to use it."""
    requests: list[bytes] = []
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("STORAGE_S3_BUCKET", "example-bucket")
    monkeypatch.setenv("STORAGE_S3_REGION", "us-east-1")
    monkeypatch.setenv("STORAGE_S3_PREFIX", "objects")
    with _serving(reply, requests, read_request=True) as path:
        monkeypatch.setenv("STORAGE_PURGE_SOCKET", path)
        yield requests


@pytest.mark.invariant("INV-WLD-05")
def test_an_object_is_erased_only_when_the_purge_service_confirms_it(monkeypatch):
    from src.api.entities_api.services import storage_erasure

    for reply in (
        CONFIRMED,
        b'{"ok": false, "error": "versions-remain"}\n',
        b'{"ok": "yes"}\n',
        b"[true]\n",
        b"no JSON\n",
        b"",
    ):
        backend = _Objects("file_1_a.txt")
        with _purger(monkeypatch, reply) as requests:
            if reply == CONFIRMED:
                assert storage_erasure.purge_through_service(backend, "file_1_a.txt") is True
            else:
                with pytest.raises(storage_erasure.StoragePurgeError):
                    storage_erasure.purge_through_service(backend, "file_1_a.txt")
        assert backend.deletes == [("file_1_a.txt", False)]  # deleted first, without versions
        assert [json.loads(r) for r in requests] == [
            {"bucket": "example-bucket", "key": "objects/file_1_a.txt"}
        ]
    monkeypatch.setenv("STORAGE_PURGE_SOCKET", "/nowhere/purge.sock")
    with pytest.raises(storage_erasure.StoragePurgeError):
        storage_erasure.purge_through_service(_Objects(), "file_1_a.txt")


@pytest.mark.invariant("INV-WLD-05")
def test_deleting_a_file_fails_while_a_version_may_remain(monkeypatch):
    from src.api.entities_api.services.ingestion.source_deletion import (
        SourceDeletionError,
        remove_storage_replicas,
    )

    for reply, confirmed in ((CONFIRMED, True), (b'{"ok": false}\n', False)):
        backend = _Objects("file_1_a.txt")
        with _purger(monkeypatch, reply) as requests:

            def delete(backend=backend):
                remove_storage_replicas(
                    [("s3", "file_1_a.txt")], backend_factory=lambda system: backend
                )

            if confirmed:
                delete()
            else:
                with pytest.raises(SourceDeletionError):
                    delete()
        assert len(requests) == 1
    # Without a purge service the object is asked for by listing, deleted and asked for again.
    monkeypatch.delenv("STORAGE_PURGE_SOCKET")
    backend = _Objects("file_1_a.txt", "file_1_a.txt.kept")
    remove_storage_replicas([("s3", "file_1_a.txt")], backend_factory=lambda system: backend)
    assert backend.keys == {"file_1_a.txt.kept"} and backend.deletes == [("file_1_a.txt", None)]


@pytest.mark.invariant("INV-WLD-05")
def test_account_erasure_stops_while_a_version_may_remain(db, make, monkeypatch):
    import projectdavid_services.storage as storage
    from fastapi import HTTPException
    from projectdavid_orm import FileStorage
    from src.api.entities_api.services.user_service import UserService

    owner = make.user()
    file = make.file(owner)
    db.add(FileStorage(file_id=file.id, storage_system="s3", storage_path="file_1_a.txt"))
    db.commit()
    backend = _Objects("file_1_a.txt")
    monkeypatch.setattr(storage, "get_storage_backend", lambda *args, **kwargs: backend)
    with _purger(monkeypatch, b'{"ok": false}\n'), pytest.raises(HTTPException) as refused:
        UserService()._erase_physical_files(db, owner.id)
    assert refused.value.status_code == 503
    with _purger(monkeypatch, CONFIRMED) as requests:
        UserService()._erase_physical_files(db, owner.id)
    assert len(requests) == 1


@pytest.mark.invariant("INV-WLD-05")
def test_the_bytes_of_a_failed_upload_are_removed_with_their_versions(db, make, monkeypatch):
    from fastapi import HTTPException
    from projectdavid_services.services import file_service as shared
    from src.api.entities_api.services.file_service import FileService

    owner = make.user()
    backend = _Objects(failing_upload=True)
    monkeypatch.setattr(shared, "get_storage_backend", lambda *args, **kwargs: backend)
    upload = types.SimpleNamespace(filename="notes.txt", content_type="text/plain", file=None)
    upload.file = tempfile.SpooledTemporaryFile()
    upload.file.write(b"private notes")
    request = types.SimpleNamespace(purpose="assistants", user_id=owner.id)
    with _purger(monkeypatch, CONFIRMED) as requests, pytest.raises(HTTPException):
        FileService(db).upload_file(upload, request)
    assert len(requests) == 1 and backend.keys == set()
    assert json.loads(requests[0])["key"].startswith("objects/pd-up-")
    # and deleting by id goes the same way
    with _purger(monkeypatch, CONFIRMED) as requests:
        FileService(db)._backend_for("s3").delete("file_2_b.txt", missing_ok=True)
    assert len(requests) == 1


# ------------------------------------------- INV-WLD-06: what does not hold is not promoted


def _commands(records, probes=None, missing=()):
    """What the Docker engine and nsenter answer the preflight."""

    def run(*args, **kwargs):
        if args[:2] == ("docker", "ps"):
            return 0, " ".join(r["Id"] for r in records)
        if args[:2] == ("docker", "inspect"):
            return 0, json.dumps(records)
        if args[:2] == ("docker", "exec"):
            return (1 if args[-1] in missing else 0), ""
        assert args[0] == "nsenter"
        return (probes or {}).get((int(args[2]), args[-1]), 3), ""

    return run


def _running(deploy, config, pid, service, *binds, **changes):
    cid = f"{pid:x}".rjust(64, "0")
    mounts = [{"Type": "bind", "Source": s, "Destination": d} for s, d in binds]
    if service in {w.service for w in config.workloads} and not binds:
        workload = next(w for w in config.workloads if w.service == service)
        mounts = [
            {
                "Type": "bind",
                "Source": config.directory(workload),
                "Destination": "/run/workload-credentials",
            }
        ]
    record = _record(cid=cid, service=service, **changes)
    return {**record, "Name": f"/{PROJECT}-{service}-1", "Mounts": mounts, "State": {"Pid": pid}}


def _running_report(deploy, config, run) -> str:
    lines: list[str] = []
    deploy.preflight.check_running(deploy.preflight.Report(lines.append), config, run=run)
    return "\n".join(line for line in lines if line.startswith("FAIL"))


@pytest.mark.invariant("INV-WLD-06")
def test_a_running_container_that_breaks_the_rules_is_refused(deploy):
    config = _config(deploy)
    good = [
        _running(deploy, config, 1, "api"),
        _running(deploy, config, 2, "ingestion-worker"),
        _running(deploy, config, 3, "sandbox"),
    ]
    assert _running_report(deploy, config, _commands(good)) == ""
    sockets = config.socket_root
    bad = {
        "privileged": [_running(deploy, config, 4, "x", Privileged=True)],
        "host namespace": [_running(deploy, config, 4, "x", NetworkMode="host")],
        "mounts the Docker socket": [
            _running(deploy, config, 4, "x", ("/var/run/docker.sock", "/var/run/docker.sock"))
        ],
        "mounts another workload's sockets": [
            _running(deploy, config, 4, "x", (f"{sockets}/core-api", "/creds")),
            _running(deploy, config, 4, "x", ("/run", "/host-run")),
        ],
        "runs without its socket": [_running(deploy, config, 4, "api", ("/data", "/data"))],
    }
    for reason, records in bad.items():
        for record in records:
            assert reason in _running_report(deploy, config, _commands([*good, record])), reason
    for missing in (deploy.preflight.CLIENT_CODE, deploy.preflight.ERASURE_CODE):
        output = _running_report(deploy, config, _commands(good, missing={missing}))
        assert "pdavid" not in output and "older image" in output, missing
    for address, status, reason in (
        ("169.254.169.254", 0, "it reaches the metadata service"),
        ("fd00:ec2::254", 0, "it reaches the metadata service"),
        ("169.254.169.254", 1, "cannot probe"),
    ):
        output = _running_report(deploy, config, _commands(good, {(3, address): status}))
        assert reason in output, (address, status)
    absent = _running_report(deploy, config, _commands(good[1:]))
    assert "running core-api: no running container" in absent
    assert "engine does not answer" in _running_report(deploy, config, lambda *a, **k: (1, ""))


@pytest.mark.invariant("INV-WLD-06")
def test_a_compose_model_that_breaks_the_rules_is_refused_without_printing_a_value(
    deploy, code_root
):
    config = _config(deploy)
    shipped = _shipped_compose(code_root)[PLATFORM_COMPOSE]
    good = _compose(shipped, deploy.directory / OVERLAY, _values(config))
    assert _model_report(deploy, config, good)[0] == 0
    api = good["services"]["api"]
    own_mount = next(m for m in api["volumes"] if m["target"] == "/run/workload-credentials")

    def changed(service, **changes):
        services = {**good["services"], service: {**good["services"][service], **changes}}
        return {**good, "services": services}

    def environment(**values):
        return {**api["environment"], **values}

    def volumes(*mounts):
        return [m for m in api["volumes"] if m is not own_mount] + list(mounts)

    # A service that holds the Docker socket could ask any socket. The shipped training
    # worker holds none, and a host file that gives it one is refused.
    training = _compose(shipped, deploy.directory / OVERLAY, _values(config), ("training",))
    assert _model_report(deploy, config, training)[0] == 0
    worker = training["services"]["training-worker"]
    socket = {"type": "bind", "source": "/var/run/docker.sock", "target": "/run/docker.sock"}
    holding = {**worker, "volumes": [*worker["volumes"], socket]}
    held = {**training, "services": {**training["services"], "training-worker": holding}}
    failures, output = _model_report(deploy, config, held)
    assert failures == 1 and "compose training-worker: mounts the Docker socket" in output

    bad = [
        changed("api", privileged=True),
        changed("api", cap_add=["NET_ADMIN"]),
        changed("api", network_mode="host"),
        changed("sandbox", network_mode="host"),
        changed("sandbox", pid="service:api"),
        changed("sandbox", volumes_from=["api"]),
        changed("sandbox", environment={"AWS_SECRET_ACCESS_KEY": "SECRET-VALUE"}),
        changed("sandbox", volumes=[{"type": "bind", "source": "/var/run", "target": "/x"}]),
        changed("sandbox", volumes=[own_mount]),
        changed("api", volumes=volumes()),
        changed("api", volumes=volumes({**own_mount, "read_only": False})),
        changed("api", volumes=volumes({**own_mount, "bind": {"create_host_path": True}})),
        changed("api", environment=environment(AWS_EC2_METADATA_DISABLED="false")),
        changed("api", environment=environment(AWS_CONFIG_FILE="/tmp/SECRET-VALUE")),
        changed("api", environment=environment(STORAGE_S3_HARD_DELETE_VERSIONS="true")),
        changed("api", environment=environment(STORAGE_PURGE_SOCKET="")),
        changed("api", environment=environment(STORAGE_S3_PREFIX="SECRET-VALUE")),
        changed(
            "ingestion-worker",
            environment={
                **good["services"]["ingestion-worker"]["environment"],
                "STORAGE_PURGE_SOCKET": "/run/workload-credentials/purge.sock",
            },
        ),
    ]
    for model in bad:
        failures, output = _model_report(deploy, config, model)
        assert failures, model
        assert "SECRET-VALUE" not in output

    # One arrangement at a time: each mode refuses what belongs to the other.
    for mode, overlay in (("enforced", INTERIM_OVERLAY), ("interim", OVERLAY)):
        other = _config(deploy, mode=mode)
        model = _compose(shipped, deploy.directory / overlay, _values(other))
        failures, output = _model_report(deploy, other, model)
        assert failures and "overlay is applied" in output, mode


@pytest.mark.invariant("INV-WLD-06")
def test_the_host_the_units_and_the_sockets_are_checked(deploy):
    config = _config(deploy)
    preflight = deploy.preflight

    def failures(check, *args, **kwargs) -> str:
        lines: list[str] = []
        check(preflight.Report(lines.append), *args, **kwargs)
        return "\n".join(line for line in lines if line.startswith("FAIL"))

    listing = json.dumps(_listing((deploy.directory / "metadata-guard.nft").read_text("utf-8")))
    assert failures(preflight.check_guard, "enforced", run=lambda *a, **k: (0, listing)) == ""
    assert "not loaded" in failures(preflight.check_guard, "enforced", run=lambda *a, **k: (1, ""))
    assert "cannot be read" in failures(preflight.check_guard, "enforced", run=lambda *a, **k: (0, "[1]"))

    def systemctl(inactive):
        return lambda *args, **kwargs: (1 if inactive in args[-1] and args[1] == "is-active" else 0, "")

    assert failures(preflight.check_units, "enforced", run=systemctl("nothing")) == ""
    for unit in ("metadata-guard.service", "verify.timer", "workload-broker"):
        assert unit in failures(preflight.check_units, "enforced", run=systemctl(unit))

    def sockets(directory_mode=0o40711, socket_mode=0o140600, uid=None, missing=False):
        def lstat(path):
            if missing:
                raise FileNotFoundError(path)
            workload = next(w for w in config.workloads if config.directory(w) in path)
            if path == config.directory(workload):
                return types.SimpleNamespace(st_uid=0, st_mode=directory_mode)
            owner = workload.uid if uid is None else uid
            return types.SimpleNamespace(st_uid=owner, st_mode=socket_mode)

        return failures(preflight.check_sockets, config, lstat=lstat)

    assert sockets() == ""
    for wrong in (
        {"directory_mode": 0o40733},
        {"socket_mode": 0o140660},
        {"socket_mode": 0o100600},
        {"uid": 12345},
        {"missing": True},
    ):
        assert sockets(**wrong), wrong

    def host(bucket=403, metadata=True, check=0, checked=config):
        return failures(
            preflight.check_host,
            checked,
            Path("/etc/x.json"),
            run=lambda *args, **kwargs: (check, ""),
            metadata=lambda: metadata,
            bucket=lambda c: bucket,
        )

    assert host() == ""
    assert "can read the bucket" in host(bucket=200)
    assert "cannot verify" in host(bucket=0)
    assert "host-metadata" in host(metadata=False)
    assert "broker-roles" in host(check=1)
    assert host(bucket=200, check=1, checked=_config(deploy, mode="interim")) == ""


@pytest.mark.invariant("INV-WLD-06")
def test_a_host_that_runs_no_workload_keeps_every_container_from_the_metadata_service(
    deploy, monkeypatch
):
    preflight = deploy.preflight
    config = preflight.without_workloads()
    web = _running(deploy, config, 3, "web")
    assert _running_report(deploy, config, _commands([web])) == ""
    reached = _running_report(deploy, config, _commands([web], {(3, "169.254.169.254"): 0}))
    assert "it reaches the metadata service" in reached
    host: list[str] = []
    preflight.check_host(preflight.Report(host.append), config, Path("/x"), metadata=lambda: True)
    assert host == ["ok host-metadata"]

    seen: dict = {}
    monkeypatch.setattr(preflight, "check_guard", lambda report, mode: seen.update(mode=mode))
    monkeypatch.setattr(
        preflight, "check_units", lambda report, mode, broker_unit: seen.update(broker=broker_unit)
    )
    monkeypatch.setattr(
        preflight, "check_running", lambda report, c: seen.update(workloads=c.workloads)
    )
    monkeypatch.setattr(preflight, "check_host", lambda report, c, path: None)
    assert preflight.main(["--no-workloads"]) == 0
    assert seen == {"mode": "enforced", "broker": False, "workloads": ()}
    # the timer's check needs no configuration there; every other run without one fails
    seen.clear()
    assert preflight.main(["--config", "/nowhere/x.json", "--guard-only"]) == 0
    assert seen == {"mode": "enforced"}
    assert preflight.main(["--config", "/nowhere/x.json"]) == 1
    # A workload host's timer checks the rules of its own mode.
    seen.clear()
    example = deploy.directory / "workload-identity.example.json"
    interim = Path(tempfile.mkdtemp(prefix="wld-")) / "interim.json"
    interim.write_text(json.dumps({**json.loads(example.read_text("utf-8")), "mode": "interim"}))
    assert preflight.main(["--config", str(interim), "--guard-only"]) == 0
    assert seen == {"mode": "interim"}


# ------------------------------------------------- INV-WLD-07: nothing changes without them


@pytest.mark.invariant("INV-WLD-07")
def test_without_the_overlays_no_deployment_uses_the_broker_or_needs_aws(
    deploy, code_root, monkeypatch
):
    from src.api.entities_api.services import storage_erasure

    overlays = {f"{DEPLOY}/{OVERLAY}", f"{DEPLOY}/{INTERIM_OVERLAY}"}
    documents = every_compose_document(code_root)
    assert overlays <= set(documents)
    for name, document in documents.items():
        if name in overlays:
            continue
        text = json.dumps(document, default=str)
        for setting in ("AWS_CONFIG_FILE", "STORAGE_PURGE_SOCKET", "workload-credentials"):
            assert setting not in text, (name, setting)
    monkeypatch.delenv("STORAGE_PURGE_SOCKET", raising=False)
    remote = _Objects("file_1_a.txt")
    assert storage_erasure.erasing(remote) is remote
    assert storage_erasure.purge_through_service(remote, "file_1_a.txt") is False
    assert remote.deletes == []
    local = types.SimpleNamespace(backend_name="local", exists=lambda path: path == "here")
    monkeypatch.setenv("STORAGE_PURGE_SOCKET", "/nowhere/purge.sock")
    assert storage_erasure.erasing(local) is local
    assert storage_erasure.purge_through_service(local, "here") is False
    assert storage_erasure.object_present(local, "here") is True
    assert storage_erasure.object_present(local, "gone") is False
