#!/usr/bin/env python3
"""Who may do what with durable files under spec 019, as one table that two checks share.

The invariant suite evaluates the policies of ``terraform/policies/`` against it on every
change. At the release gate this script asks AWS's IAM policy simulator the same questions.
The simulator only reads the documents it is given: it creates, changes and attaches nothing.

    python3 permission_matrix.py --bucket NAME [--prefix PREFIX] [--backup-bucket NAME ...]

It needs credentials that may call ``iam:SimulateCustomPolicy``, and prints every question
whose answer is not the intended one; it exits 0 only when there is none.
"""

from __future__ import annotations

import argparse
import json
import string
import sys
from dataclasses import dataclass
from pathlib import Path

POLICY_DIR = Path(__file__).resolve().parent / "terraform" / "policies"

# The policy files that terraform/main.tf gives each role. A role also gets never-backups
# when the deployment has backup buckets.
ROLES = {
    "core-api": ("core-api.json",),
    # Where owners may connect their own AWS accounts (connect_owner_accounts).
    "core-api-for-owners": ("core-api.json", "owners-aws-accounts.json"),
    "core-ingestion": ("ingestion.json",),
    "storage-purger": ("storage-purger.json",),
    "core-host": ("core-host.json", "no-data.json"),
    "core-host-interim": (
        "core-host.json",
        "core-api.json",
        "ingestion.json",
        "storage-purger.json",
    ),
    "other-host-1": ("no-data.json",),
    "other-host-2": ("no-data.json",),
}
NEVER_BACKUPS = "never-backups.json.tftpl"
# Roles whose own denials must hold even if someone attached an allow-everything policy.
HOSTS = ("core-host", "other-host-1", "other-host-2")
ALLOW_EVERYTHING = json.dumps(
    {
        "Version": "2012-10-17",
        "Statement": [{"Effect": "Allow", "Action": "*", "Resource": "*"}],
    }
)

OBJECT_ACTIONS = (
    "s3:GetObject",
    "s3:GetObjectVersion",
    "s3:PutObject",
    "s3:PutObjectAcl",
    "s3:PutObjectRetention",
    "s3:PutObjectLegalHold",
    "s3:RestoreObject",
    "s3:AbortMultipartUpload",
    "s3:DeleteObject",
    "s3:DeleteObjectVersion",
)
BUCKET_ACTIONS = (
    "s3:PutBucketPolicy",
    "s3:PutBucketVersioning",
    "s3:PutLifecycleConfiguration",
    "s3:DeleteBucket",
)
LIST_ACTIONS = ("s3:ListBucket", "s3:ListBucketVersions")
API_OBJECTS = {
    "s3:GetObject",
    "s3:PutObject",
    "s3:DeleteObject",
    "s3:AbortMultipartUpload",
}


@dataclass(frozen=True)
class Probe:
    action: str
    resource: str
    prefix: str | None = None  # the request's s3:prefix, where the request names one
    external_id: str | None = None  # and its sts:ExternalId

    @property
    def context(self) -> tuple[tuple[str, str], ...]:
        """What the conditions of a policy can read of the request."""
        keys = {"s3:prefix": self.prefix, "sts:ExternalId": self.external_id}
        return tuple((key, value) for key, value in keys.items() if value is not None)


@dataclass(frozen=True)
class Deployment:
    bucket: str
    prefix: str = ""
    backups: tuple[str, ...] = ()
    partition: str = "aws"
    account: str = "123456789012"

    @property
    def bucket_arn(self) -> str:
        return f"arn:{self.partition}:s3:::{self.bucket}"

    @property
    def objects(self) -> str:
        """The ARN that every object of the deployment starts with."""
        inside = f"{self.prefix}/" if self.prefix else ""
        return f"{self.bucket_arn}/{inside}"

    def role_arn(self, name: str) -> str:
        return f"arn:{self.partition}:iam::{self.account}:role/{name}"

    @property
    def workload_roles(self) -> tuple[str, ...]:
        return tuple(
            self.role_arn(n) for n in ("core-api", "core-ingestion", "storage-purger")
        )

    def backup_arns(self) -> list[str]:
        return [
            arn
            for name in self.backups
            for arn in (
                f"arn:{self.partition}:s3:::{name}",
                f"arn:{self.partition}:s3:::{name}/*",
            )
        ]

    def values(self) -> dict[str, str]:
        """What terraform/main.tf passes to templatefile."""
        api, ingestion, purger = self.workload_roles
        return {
            "bucket_arn": self.bucket_arn,
            "object_arn": f"{self.objects}*",
            "list_prefix": f"{self.prefix}/*" if self.prefix else "*",
            "core_api_role_arn": api,
            "ingestion_role_arn": ingestion,
            "purger_role_arn": purger,
            "backup_resources": json.dumps(self.backup_arns()),
            "partition": self.partition,
            "account_id": self.account,
        }


def render(name: str, deployment: Deployment, directory: Path = POLICY_DIR) -> str:
    text = (directory / name).read_text(encoding="utf-8")
    return json.dumps(json.loads(string.Template(text).substitute(deployment.values())))


def documents(
    role: str, deployment: Deployment, directory: Path = POLICY_DIR
) -> list[str]:
    names = ROLES[role] + ((NEVER_BACKUPS,) if deployment.backups else ())
    return [render(name, deployment, directory) for name in names]


def probes(deployment: Deployment) -> list[Probe]:
    """Every question: each action on the deployment's objects, on what lies beside them, in
    another bucket and in the backups, each listing under each kind of prefix, and each role
    with and without an external ID."""
    inside = f"{deployment.prefix}/" if deployment.prefix else ""
    other = f"arn:{deployment.partition}:s3:::another-bucket"
    buckets = [deployment.bucket_arn, other]
    objects = [f"{deployment.objects}file-1", f"{other}/{inside}file-1"]
    listings = [f"{inside}file-1", "", "elsewhere/"]
    if deployment.prefix:
        objects += [
            f"{deployment.bucket_arn}/{deployment.prefix}-other/file-1",
            f"{deployment.bucket_arn}/elsewhere/file-1",
        ]
        listings += [f"{deployment.prefix}-other/", deployment.prefix]
    for name in deployment.backups:
        buckets.append(f"arn:{deployment.partition}:s3:::{name}")
        objects.append(f"arn:{deployment.partition}:s3:::{name}/dump.sql.gz")
    found = [Probe(a, r) for a in OBJECT_ACTIONS for r in objects]
    found += [Probe(a, b) for a in BUCKET_ACTIONS for b in buckets]
    found += [
        Probe(a, b, p) for a in LIST_ACTIONS for b in buckets for p in [*listings, None]
    ]
    assumable = [*deployment.workload_roles, deployment.role_arn("administrator")]
    assumable.append(f"arn:{deployment.partition}:iam::210987654321:role/an-owners")
    return found + [
        Probe("sts:AssumeRole", role, external_id=named)
        for role in assumable
        for named in (None, "user_a")
    ]


def intended(role: str, probe: Probe, deployment: Deployment) -> bool:
    """What spec 019 means each role to be able to do; everything else is refused."""
    action = probe.action
    own_object = probe.resource.startswith(deployment.objects)
    own_listing = (
        probe.resource == deployment.bucket_arn
        and probe.prefix is not None
        and (not deployment.prefix or probe.prefix.startswith(f"{deployment.prefix}/"))
    )
    if role == "core-api":
        return (own_object and action in API_OBJECTS) or (
            own_listing and action == "s3:ListBucket"
        )
    if role == "core-api-for-owners":
        elsewhere = f":{deployment.account}:" not in probe.resource
        return intended("core-api", probe, deployment) or (
            action == "sts:AssumeRole" and elsewhere and probe.external_id is not None
        )
    if role == "core-ingestion":
        return own_object and action == "s3:GetObject"
    if role == "storage-purger":
        return (own_object and action == "s3:DeleteObjectVersion") or (
            own_listing and action == "s3:ListBucketVersions"
        )
    if role == "core-host":
        return (
            action == "sts:AssumeRole" and probe.resource in deployment.workload_roles
        )
    if role == "core-host-interim":
        workloads = ("core-api", "core-ingestion", "storage-purger", "core-host")
        return any(intended(other, probe, deployment) for other in workloads)
    return False  # the Portal and Web hosts do nothing with files


def refused_despite_everything(role: str, probe: Probe, deployment: Deployment) -> bool:
    """Whether the role's own denials must refuse ``probe`` although something allows all."""
    if not probe.action.startswith("s3:"):
        return False
    backups = tuple(
        f"arn:{deployment.partition}:s3:::{name}" for name in deployment.backups
    )
    if probe.resource.startswith(backups) if backups else False:
        return True
    return role in HOSTS and (
        probe.resource == deployment.bucket_arn
        or probe.resource.startswith(f"{deployment.bucket_arn}/")
    )


def questions(deployment: Deployment, directory: Path = POLICY_DIR):
    """``(role, documents, probe, intended answer)`` for every role and probe."""
    for role in ROLES:
        own = documents(role, deployment, directory)
        for probe in probes(deployment):
            yield role, own, probe, intended(role, probe, deployment)
            if refused_despite_everything(role, probe, deployment):
                yield f"{role} with an allow-all", [
                    *own,
                    ALLOW_EVERYTHING,
                ], probe, False


def batches(deployment: Deployment, directory: Path = POLICY_DIR):
    """The questions as the simulator takes them: one call for each role and context,
    ``(role, context, documents, {(action, resource): intended answer})``."""
    found: dict[tuple[str, tuple], tuple[list[str], dict]] = {}
    for role, policies, probe, expected in questions(deployment, directory):
        wanted = found.setdefault((role, probe.context), (policies, {}))[1]
        wanted[(probe.action, probe.resource)] = expected
    for (role, context), (policies, wanted) in found.items():
        yield role, context, policies, wanted


def simulate(
    iam, policies: list[str], context: tuple[tuple[str, str], ...], wanted
) -> dict[tuple[str, str], bool]:
    """Whether the simulator allows each ``(action, resource)`` of ``wanted``."""
    arguments = {
        "PolicyInputList": policies,
        "ActionNames": sorted({action for action, _ in wanted}),
        "ResourceArns": sorted({resource for _, resource in wanted}),
    }
    if context:
        arguments["ContextEntries"] = [
            {
                "ContextKeyName": key,
                "ContextKeyValues": [value],
                "ContextKeyType": "string",
            }
            for key, value in context
        ]
    found = {}
    while True:
        response = iam.simulate_custom_policy(**arguments)
        for result in response["EvaluationResults"]:
            action = result["EvalActionName"]
            for part in result.get("ResourceSpecificResults") or [result]:
                decision = part.get("EvalResourceDecision") or part["EvalDecision"]
                found[(action, part["EvalResourceName"])] = decision == "allowed"
        if not response.get("IsTruncated"):
            return {question: found[question] for question in wanted}
        arguments["Marker"] = response["Marker"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--bucket", required=True)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--backup-bucket", action="append", default=[])
    args = parser.parse_args(argv)
    deployment = Deployment(
        args.bucket, args.prefix.strip("/"), tuple(args.backup_bucket)
    )

    import boto3
    from botocore.config import Config

    iam = boto3.client(
        "iam", config=Config(retries={"mode": "adaptive", "max_attempts": 10})
    )
    wrong = asked = 0
    for role, context, policies, wanted in batches(deployment):
        for (action, resource), answer in simulate(
            iam, policies, context, wanted
        ).items():
            asked += 1
            if answer is not wanted[(action, resource)]:
                wrong += 1
                print(
                    f"WRONG {role}: {action} on {resource} (with {dict(context)}) "
                    f"is {'allowed' if answer else 'refused'}"
                )
    print(f"{asked} questions, {wrong} answered other than intended")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
