"""No image that the repository builds accepts a login or a key that its operator did not
configure (INV-ARC-06), and the inference image is built from stated inputs (INV-ARC-08).

For the first, every Dockerfile is found by its name, together with what sits beside it, so that
an image added later is checked too.
"""

from __future__ import annotations

import re
import shlex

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


INFERENCE = "apps/core/docker/inference/Dockerfile"
#: What the inference image installs beside this repository's own packages (INV-ARC-16), and whose
#: versions that has to be: the API's, whose database the worker reads, and for Ray the training
#: image's, whose cluster it joins.
REQUIREMENTS = "apps/core/docker/inference/requirements.txt"
API_LOCKS = ("apps/core/api_unhashed_reqs.txt", "apps/core/api_reqs_hashed.txt")
RAY_LOCKS = ("apps/core/training_reqs_hashed.txt",)
REMOTE_SCRIPT = re.compile(
    r"\b(?:curl|wget)\b[^\n|]*\|\s*(?:sudo\s+)?(?:ba|da|z)?sh\b"
)
DIGEST = r"@sha256:[0-9a-f]{64}"


def normalised(name: str) -> str:
    return name.partition("[")[0].lower().replace("_", "-")


def locked(code_root, files) -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for relative in files:
        text = (code_root / relative).read_text("utf-8")
        for name, version in re.findall(
            r"^([\w.-]+)(?:\[[\w,-]+\])?==([\w.]+)", text, flags=re.M
        ):
            found.setdefault(normalised(name), set()).add(version)
    return found


@pytest.mark.invariant("INV-ARC-08")
def test_the_inference_image_is_built_from_stated_inputs(code_root):
    text = (code_root / INFERENCE).read_text("utf-8")
    code = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )
    joined = re.sub(r"\\\n\s*", " ", code)
    instructions = [line.split() for line in joined.splitlines() if line.strip()]
    stages = {words[3] for words in instructions if words[0] == "FROM" and words[3:]}
    images = [words[1] for words in instructions if words[0] == "FROM"]
    images += [
        word.partition("=")[2]
        for words in instructions
        if words[0] == "COPY"
        for word in words
        if word.startswith("--from=")
    ]
    images = [image for image in images if image not in stages]
    assert images and all(re.search(DIGEST + "$", image) for image in images), images
    assert any(
        re.fullmatch(r"tailscale/tailscale:v\d+\.\d+\.\d+" + DIGEST, image)
        for image in images
    ), "Tailscale comes from its official image, at a stated version"
    assert not REMOTE_SCRIPT.search(joined), "a script from the network is run"

    packages, by_pip = [], []
    for words in instructions:
        if words[0] != "RUN":
            continue
        for step in re.split(r"&&|\|\||;", " ".join(words[1:])):
            args = shlex.split(step)
            if "install" not in args:
                continue
            at = args.index("install")
            found = [word for word in args[at + 1 :] if not word.startswith("-")]
            (by_pip if {"pip", "pip3"} & set(args[:at]) else packages).extend(found)
    assert "tailscale" not in packages
    assert not by_pip, "the file names every package and its version"
    assert f"COPY {REQUIREMENTS.removeprefix('apps/core/')} " in joined
    lines = (code_root / REQUIREMENTS).read_text("utf-8").splitlines()
    requirements = [line for line in lines if line and not line.startswith("#")]
    unpinned = [
        r
        for r in requirements
        if not re.fullmatch(r"[\w.-]+(\[[\w,-]+\])?==[\w.]+", r)
    ]
    assert requirements and not unpinned, unpinned
    api, ray = locked(code_root, API_LOCKS), locked(code_root, RAY_LOCKS)
    for requirement in requirements:
        name, _, version = requirement.partition("==")
        source = ray if normalised(name) == "ray" else api
        assert source.get(normalised(name)) == {version}, requirement
