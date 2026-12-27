#!/usr/bin/env python3
"""Asks the real S3 what a workload's credentials may do, with test objects (spec 019).

Run it inside the containers, where the AWS SDK takes their own credentials; it prints the
operation and the verdict, never a credential. In order:

  docker exec -i <api>       python - api                 < verify_live_permissions.py
  docker exec -i <ingestion> python - ingestion --key KEY < verify_live_permissions.py
  docker exec -i <api>       python - finish --key KEY    < verify_live_permissions.py

``api`` stores one small object under the deployment's prefix and prints its key, ``finish``
deletes it and, where a purge service runs, has every version removed. ``--backup-bucket NAME``
(repeatable) also asks that the backups cannot be listed. Exit 1 if any answer is not the
expected one.
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import uuid

DENIED = frozenset({"AccessDenied", "403", "AllAccessDisabled"})
FOLDER = "permission-check"


class Check:
    def __init__(self, out=print) -> None:
        self.failures = 0
        self._out = out

    def expect(self, name: str, allowed: bool, operation):
        """Run ``operation`` and compare: allowed to succeed, or refused for lack of rights."""
        try:
            result, code = operation(), ""
        except (
            Exception
        ) as error:  # botocore's ClientError and whatever breaks before it
            response = getattr(error, "response", None) or {}
            result = None
            code = str(response.get("Error", {}).get("Code") or type(error).__name__)
        if allowed and not code:
            self._out(f"ok {name}: allowed")
        elif not allowed and code in DENIED:
            self._out(f"ok {name}: denied")
        else:
            self.failures += 1
            was = "allowed" if not code else f"refused ({code})"
            self._out(
                f"FAIL {name}: {was}, expected {'allowed' if allowed else 'denied'}"
            )
        return result


def purge(path: str, bucket: str, key: str) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(120)
        client.connect(path)
        client.sendall(json.dumps({"bucket": bucket, "key": key}).encode() + b"\n")
        reply = b""
        while not reply.endswith(b"\n") and (chunk := client.recv(4096)):
            reply += chunk
    answer = json.loads(reply)
    if answer.get("ok") is not True:
        raise RuntimeError(str(answer.get("error")))


def run(args, client, environ, out=print) -> int:
    bucket = environ["STORAGE_S3_BUCKET"]
    prefix = environ.get("STORAGE_S3_PREFIX", "").strip().strip("/")
    under = f"{prefix}/" if prefix else ""
    check = Check(out)
    key = args.key or f"{under}{FOLDER}/{uuid.uuid4().hex}"
    at = {"Bucket": bucket, "Key": key}

    if args.step == "api":
        stored = check.expect(
            "write under the prefix",
            True,
            lambda: client.put_object(**at, Body=b"permission check"),
        )
        version = (stored or {}).get("VersionId")
        check.expect("read under the prefix", True, lambda: client.get_object(**at))
        check.expect(
            "list the prefix",
            True,
            lambda: client.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1),
        )
        check.expect(
            "list versions",
            False,
            lambda: client.list_object_versions(Bucket=bucket, Prefix=key, MaxKeys=1),
        )
        if version:
            check.expect(
                "read a version",
                False,
                lambda: client.get_object(**at, VersionId=version),
            )
            check.expect(
                "remove a version",
                False,
                lambda: client.delete_object(**at, VersionId=version),
            )
        else:
            check.failures += 1
            out("FAIL the bucket gave no version id: is versioning on?")
        if prefix:
            outside = f"{FOLDER}-outside/{uuid.uuid4().hex}"
            check.expect(
                "write outside the prefix",
                False,
                lambda: client.put_object(
                    Bucket=bucket, Key=outside, Body=b"permission check"
                ),
            )
            check.expect(
                "list outside the prefix",
                False,
                lambda: client.list_objects_v2(
                    Bucket=bucket, Prefix=f"{FOLDER}-outside/", MaxKeys=1
                ),
            )
        out(f"KEY {key}")
    elif args.step == "ingestion":
        check.expect("read an uploaded object", True, lambda: client.get_object(**at))
        check.expect(
            "overwrite it", False, lambda: client.put_object(**at, Body=b"changed")
        )
        check.expect("delete it", False, lambda: client.delete_object(**at))
        check.expect(
            "list the prefix",
            False,
            lambda: client.list_objects_v2(Bucket=bucket, Prefix=key, MaxKeys=1),
        )
    else:
        check.expect("delete (a marker)", True, lambda: client.delete_object(**at))
        socket_path = environ.get("STORAGE_PURGE_SOCKET", "").strip()
        if socket_path:
            check.expect(
                "remove every version through the purge service",
                True,
                lambda: purge(socket_path, bucket, key),
            )
        else:
            out(
                "no purge service here: the versions are the bucket's lifecycle to expire"
            )
    for name in args.backup_bucket:
        check.expect(
            "list a backup bucket",
            False,
            lambda name=name: client.list_objects_v2(Bucket=name, MaxKeys=1),
        )
    out(f"{check.failures} failed" if check.failures else "all as expected")
    return 1 if check.failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("step", choices=("api", "ingestion", "finish"))
    parser.add_argument("--key", help="the key that the api step printed")
    parser.add_argument("--backup-bucket", action="append", default=[])
    args = parser.parse_args(argv)
    if args.step != "api" and not args.key:
        parser.error("this step needs --key")
    import boto3

    region = os.environ.get("STORAGE_S3_REGION") or None
    endpoint = os.environ.get("STORAGE_S3_ENDPOINT_URL") or None
    return run(
        args, boto3.client("s3", region_name=region, endpoint_url=endpoint), os.environ
    )


if __name__ == "__main__":
    sys.exit(main())
