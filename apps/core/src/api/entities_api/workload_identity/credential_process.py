"""Fetches this container's own AWS credentials from the host's broker, for the AWS SDKs.

The SDKs run it as their ``credential_process`` (``aws.config`` beside it). It reads one JSON
document from the Unix socket that only this container mounts and writes it to standard
output. The broker knows the caller by its process and container, so there is nothing to send,
no secret to keep and nothing that another container could replay. Standard library only.
"""

from __future__ import annotations

import json
import re
import socket
import sys

FIELDS = ("AccessKeyId", "SecretAccessKey", "SessionToken", "Expiration")
REFUSAL = re.compile(r"[a-z][a-z-]{0,63}")  # the broker's codes, which hold no secret
MAX_REPLY = 16 * 1024
TIMEOUT_SECONDS = 20.0


class Refused(Exception):
    """The broker refused this container; its code says why."""


def fetch(path: str) -> dict:
    """The credentials that the broker's socket at ``path`` gives this container."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(TIMEOUT_SECONDS)
        client.connect(path)
        reply = b""
        while len(reply) <= MAX_REPLY:
            chunk = client.recv(4096)
            if not chunk:
                break
            reply += chunk
    if len(reply) > MAX_REPLY:
        raise ValueError("The reply is too long.")
    document = json.loads(reply)
    if isinstance(document, dict) and REFUSAL.fullmatch(str(document.get("error", ""))):
        raise Refused(document["error"])
    if not isinstance(document, dict) or document.get("Version") != 1:
        raise ValueError("The broker gave no credentials.")
    if not all(
        isinstance(document.get(name), str) and document[name] for name in FIELDS
    ):
        raise ValueError("The broker gave no credentials.")
    return {"Version": 1, **{name: document[name] for name in FIELDS}}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: credential_process.py SOCKET", file=sys.stderr)
        return 2
    try:
        credentials = fetch(argv[1])
    except Refused as refused:
        print(f"no workload credentials: refused ({refused})", file=sys.stderr)
        return 1
    except (OSError, ValueError) as error:
        # Never the reply or the exception's text: either may hold a credential.
        print(f"no workload credentials ({type(error).__name__})", file=sys.stderr)
        return 1
    sys.stdout.write(json.dumps(credentials))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
