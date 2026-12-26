"""No image that the repository builds accepts a login or a key that its operator did not
configure (INV-ARC-06).

Every Dockerfile is found by its name, together with what sits beside it, so that an image added
later is checked too.
"""

from __future__ import annotations

import re

import pytest

#: A server that accepts logins, a key or password written into an image, or a root login.
LOGIN = re.compile(
    r"openssh-server|\bdropbear\b|\bsshd\b|\bservice\s+ssh\b|authorized_keys"
    r"|PermitRootLogin\s+(?!no\b)\S+|\b(?:ssh-(?:ed25519|rsa|dss)|ecdsa-sha2-[\w-]+)\s+AAAA"
    r"|PRIVATE KEY-----|\bchpasswd\b|\buseradd\b[^\n]*\s(?:-p|--password)\s"
)


def image_files(code_root):
    dockerfiles = [
        path
        for path in code_root.rglob("*Dockerfile*")
        if path.is_file()
        and not {"tests", "node_modules"} & set(path.relative_to(code_root).parts)
    ]
    assert code_root / "apps/core/docker/inference/Dockerfile" in dockerfiles
    roots = {
        path.parent.parent if path.parent.parent.name == "docker" else path.parent
        for path in dockerfiles
    }
    return sorted({p for root in roots for p in root.rglob("*") if p.is_file()})


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("apt-get install -y openssh-server", True),
        ("service ssh start", True),
        ('echo "PermitRootLogin yes" >> /etc/ssh/sshd_config', True),
        ("PermitRootLogin prohibit-password", True),
        ('echo "ssh-ed25519 AAAAC3Nz key" >> k', True),
        ("RUN echo root:secret | chpasswd", True),
        ("useradd -p '$6$x' app", True),
        ("useradd --uid 10001 --shell /usr/sbin/nologin app", False),
        ("PermitRootLogin no", False),
        ("git clone ssh://example", False),
    ],
)
@pytest.mark.invariant("INV-ARC-06")
def test_the_check_tells_a_login_from_anything_else(line, found):
    assert bool(LOGIN.search(line)) is found


@pytest.mark.invariant("INV-ARC-06")
def test_no_image_that_the_repository_builds_accepts_a_login(code_root):
    found = [
        f"{path.relative_to(code_root)}: {match.group(0)}"
        for path in image_files(code_root)
        for match in LOGIN.finditer(path.read_text("utf-8", errors="replace"))
    ]
    assert not found, "\n".join(found)
