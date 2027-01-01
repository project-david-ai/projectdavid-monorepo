"""What Core's images contain of this repository's packages, and in which order a release gets
there (INV-ARC-16).

Every image is filled by ``apps/core/docker/siblings/image_packages.py``, which stays in it and
checks it. Here that program meets environments made of the metadata that pip leaves, one fault at
a time; what the images are really made of is read from their Dockerfiles. The lists themselves
are written by the release tools, whose own tests are in ``tools/tests``.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import subprocess
import sys
from importlib import metadata

import pytest
import yaml
from catalogue import load_module
from conftest import CODE_ROOT

DOCKER = CODE_ROOT / "apps/core/docker"
INSTALLER = "/opt/projectdavid/siblings/image_packages.py"
IMAGES = {
    name: spec["dockerfile"].split("/")[1]
    for name, spec in json.loads(
        (CODE_ROOT / "tools/ci/core_components.json").read_text(encoding="utf-8")
    )["components"].items()
    if spec.get("siblings")
}
LOCK = """\
# written by a tool
fastapi==1.0.0 \\
    --hash=sha256:00 \\
    --hash=sha256:01
    # via -r in.txt
uvicorn[standard]==2.0 --hash=sha256:02
"""
#: What the image is to contain, and what is installed in it when nothing is wrong.
PINS = "# a list\nprojectdavid==3.1.0\nprojectdavid-common==0.9.2 --hash=sha256:03\n"
GOOD = {"projectdavid": "3.1.0", "projectdavid_common": "0.9.2", "fastapi": "1.0.0"}


@pytest.fixture
def program(monkeypatch, tmp_path):
    module = load_module("image_packages", DOCKER / "siblings/image_packages.py")
    monkeypatch.setattr(module, "HERE", tmp_path / "siblings")
    monkeypatch.setattr(module, "LOCKED", tmp_path / "siblings/locked")
    (tmp_path / "siblings").mkdir()
    (tmp_path / "siblings/box.txt").write_text(PINS, encoding="utf-8")
    return module


@pytest.fixture
def pip(program, monkeypatch, tmp_path):
    """The pip calls of an installation, each with what its files say at that moment."""
    calls = []

    def run(command, check):
        assert check and command[:3] == [sys.executable, "-m", "pip"]
        words = command[3:]
        read = {}
        for flag, value in zip(words, words[1:]):
            if flag in ("-r", "-c"):
                with open(value, encoding="utf-8") as handle:
                    read[flag] = handle.read()
        calls.append((words, read))

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(
        program, "check", lambda image, base: calls.append(("check", image, base))
    )
    (tmp_path / "lock.txt").write_text(LOCK, encoding="utf-8")
    (tmp_path / "open.txt").write_text("torch==9.9\n", encoding="utf-8")

    def install(base=False, lock=True):
        calls.clear()
        lock_file = tmp_path / "lock.txt" if lock else None
        program.install("box", lock_file, tmp_path / "open.txt", base)
        return calls

    return install


@pytest.mark.invariant("INV-ARC-16")
def test_one_environment_is_filled_in_one_order(pip):
    others, ours, rest, consistent, checked = pip()
    # Other people's packages, by their hashes.
    assert others[0][:2] == ["install", "--require-hashes"]
    assert others[1] == {"-r": LOCK}
    # Then this repository's own, and nothing that they ask for.
    assert ours[0][0] == "install" and "--no-deps" in ours[0]
    assert "--only-binary=:all:" in ours[0]
    assert ours[1] == {"-r": PINS}
    # Then whatever is left, which moves none of the versions that are there.
    assert rest[0][0] == "install" and "--no-deps" not in rest[0]
    assert rest[1]["-r"] == "torch==9.9\n"
    assert rest[1]["-c"].split() == [
        "fastapi==1.0.0",
        "uvicorn[standard]==2.0",
        "projectdavid==3.1.0",
        "projectdavid-common==0.9.2",
    ]
    assert rest[0][-2:] == ["projectdavid", "projectdavid-common"]
    # One environment: no step names a place of its own.
    assert not {"--prefix", "--target", "--user", "--root"} & set(
        others[0] + ours[0] + rest[0]
    )
    assert consistent[0] == ["check"] and checked == ("check", "box", False)


@pytest.mark.invariant("INV-ARC-16")
def test_the_list_that_ci_or_a_release_wrote_comes_first(program, pip, tmp_path):
    locked = tmp_path / "siblings/locked"
    locked.mkdir()
    written = "projectdavid==3.2.0 --hash=sha256:04\n"
    (locked / "box.txt").write_text(written, encoding="utf-8")
    # A release: the files come from the index, by their hashes.
    assert program.listed("box") == {"projectdavid": "3.2.0"}
    words, read = pip()[1]
    assert read == {"-r": written} and "--no-index" not in words
    # CI: the wheels of the change lie beside the list, and no index is asked for them.
    (locked / "projectdavid-3.2.0-py3-none-any.whl").write_bytes(b"")
    words, _ = pip()[1]
    at = words.index("--no-index")
    assert words[at + 1 : at + 3] == ["--find-links", str(locked)]


@pytest.mark.invariant("INV-ARC-16")
def test_an_image_on_a_foreign_base_is_checked_for_ours_alone(pip):
    calls = pip(base=True, lock=False)
    assert [call[0] for call in calls[:-1]][1][:2] == ["install", "-c"]
    assert not any(call[0] == ["check"] for call in calls)
    assert calls[-1] == ("check", "box", True)


def installed(place, packages, files=None):
    """Distributions as pip leaves them: a module each, and the record of its files."""
    found = []
    for name, version in packages.items():
        body = f"NAME = {name!r}\n".encode()
        digest = base64.urlsafe_b64encode(hashlib.sha256(body).digest())
        (place / f"{name}.py").parent.mkdir(parents=True, exist_ok=True)
        (place / f"{name}.py").write_bytes(body)
        info = place / f"{name}-{version}.dist-info"
        info.mkdir(parents=True)
        record = [f"{name}.py,sha256={digest.rstrip(b'=').decode()},{len(body)}"]
        record += [f"{info.name}/{file},," for file in ("METADATA", "RECORD")]
        record += (files or {}).get(name, [])
        (info / "RECORD").write_text("\n".join(record) + "\n", encoding="utf-8")
        text = f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n"
        (info / "METADATA").write_text(text, encoding="utf-8")
        found.append(info)
    return found


def problems(program, *places, base=False):
    there = list(metadata.distributions(path=[str(place) for place in places]))
    return program.problems(program.listed("box"), there, base)


@pytest.mark.invariant("INV-ARC-16")
@pytest.mark.parametrize("base", [False, True])
def test_the_listed_versions_are_there_once_and_whole(program, tmp_path, base):
    installed(tmp_path / "good", GOOD)
    assert problems(program, tmp_path / "good", base=base) == []
    wrong = {
        "older": ({**GOOD, "projectdavid": "3.0.9"}, "projectdavid has to be 3.1.0"),
        "none": ({"projectdavid": "3.1.0"}, "projectdavid-common has to be 0.9.2"),
        "more": ({**GOOD, "projectdavid_orm": "1.0"}, "projectdavid-orm 1.0 is inst"),
    }
    for name, (packages, message) in wrong.items():
        installed(tmp_path / name, packages)
        (found,) = problems(program, tmp_path / name, base=base)
        assert found.startswith(message), found
    # A second place that Python looks in, such as the system's own packages.
    installed(tmp_path / "beside", {"projectdavid": "3.0.9"})
    both = problems(program, tmp_path / "good", tmp_path / "beside", base=base)
    assert both == ["projectdavid has to be 3.1.0, installed: 3.1.0, 3.0.9"]


@pytest.mark.invariant("INV-ARC-16")
@pytest.mark.parametrize("name", ["projectdavid_common", "fastapi"])
def test_a_second_copy_and_a_changed_file_are_found(program, tmp_path, name):
    """Two lists that are installed apart and merged leave exactly these two traces."""
    ours = name != "fastapi"
    twice = tmp_path / "twice"
    installed(twice, GOOD)
    installed(twice, {name: "0.1"})
    text = name.replace("_", "-")
    found = problems(program, twice)
    assert any(line.startswith(f"{text} is installed twice") for line in found), found
    # On a base of its own the image answers for this repository's packages alone.
    assert bool(problems(program, twice, base=True)) is ours

    changed = tmp_path / "changed"
    installed(changed, GOOD)
    (changed / f"{name}.py").write_text("NAME = 'another'\n", encoding="utf-8")
    assert problems(program, changed) == [f"{text}: {name}.py was changed"]
    assert bool(problems(program, changed, base=True)) is ours


@pytest.mark.invariant("INV-ARC-16")
def test_only_a_file_of_ours_has_to_be_there(program, tmp_path):
    """Python's image leaves out tests of its own tools, and pip compiles what it installs."""
    gone = "sha256=" + base64.urlsafe_b64encode(b"\0" * 32).rstrip(b"=").decode()
    others = {"fastapi": [f"fastapi/tests/x.py,{gone},1", f"fastapi/y.pyc,{gone},1"]}
    installed(tmp_path / "others", GOOD, others)
    (tmp_path / "others/fastapi").mkdir()
    (tmp_path / "others/fastapi/y.pyc").write_bytes(b"compiled here")
    assert problems(program, tmp_path / "others") == []
    installed(tmp_path / "ours", GOOD, {"projectdavid": [f"projectdavid/x.py,{gone},1"]})
    assert problems(program, tmp_path / "ours") == [
        "projectdavid: projectdavid/x.py is missing"
    ]


@pytest.mark.invariant("INV-ARC-16")
def test_a_wrong_environment_ends_the_build(program, monkeypatch, tmp_path, capsys):
    place = tmp_path / "place"
    monkeypatch.setattr(
        program.metadata,
        "distributions",
        lambda: metadata.Distribution.discover(path=[str(place)]),
    )
    installed(place, {"projectdavid": "3.1.0"})
    with pytest.raises(SystemExit, match="projectdavid-common has to be 0.9.2"):
        program.check("box", False)
    installed(place, {"projectdavid_common": "0.9.2"})
    program.check("box", False)
    assert "projectdavid 3.1.0, projectdavid-common 0.9.2" in capsys.readouterr().out


@pytest.mark.invariant("INV-ARC-16")
def test_the_migrated_database_has_what_the_orm_names(program, tmp_path):
    from projectdavid_orm import Base
    from sqlalchemy import create_engine, text

    url = f"sqlite:///{tmp_path / 'migrated.sqlite'}"
    engine = create_engine(url)
    with pytest.raises(SystemExit, match="table api_keys"):
        program.check_database(url)
    Base.metadata.create_all(engine)
    program.check_database(url)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE api_keys RENAME COLUMN last_used_at TO x"))
    with pytest.raises(SystemExit, match=r"column api_keys\.last_used_at$"):
        program.check_database(url)


def final_stage(image):
    """The instructions that make the image itself, one line each."""
    text = (DOCKER / IMAGES[image] / "Dockerfile").read_text(encoding="utf-8")
    lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    joined = re.sub(r"\\\n\s*", " ", "\n".join(lines))
    return re.split(r"(?m)^(?=FROM )", joined)[-1].splitlines()


@pytest.mark.invariant("INV-ARC-16")
@pytest.mark.parametrize("image", sorted(IMAGES))
def test_nothing_else_installs_python_packages_into_an_image(image):
    lines = final_stage(image)
    steps = [step.strip() for line in lines for step in re.split(r"&&|;", line)]
    installs = [step for step in steps if f"{INSTALLER} install" in step]
    assert len(installs) == 1, installs
    assert re.search(rf"{re.escape(INSTALLER)} install {image}\b", installs[0])
    pips = [s for s in steps if re.search(r"\b(?:pip3?|uv)\b.*\binstall\b", s)]
    # Core's own Rust modules bring no other package.
    pips = [step for step in pips if "--no-deps /tmp/rs_wheels/*.whl" not in step]
    assert not pips, pips
    # No environment that was filled elsewhere is copied over this one.
    copied = [line for line in lines if "site-packages" in line or "/usr/local/lib" in line]
    assert not copied, copied
    listed = [line for line in lines if line.startswith("COPY docker/siblings ")]
    assert listed == ["COPY docker/siblings /opt/projectdavid/siblings"]


@pytest.mark.invariant("INV-ARC-16")
def test_a_release_gives_an_image_its_version_after_it_has_started():
    workflow = yaml.safe_load(
        (CODE_ROOT / ".github/workflows/release.yml").read_text(encoding="utf-8")
    )
    jobs = workflow["jobs"]

    def text(job):
        return json.dumps(jobs[job]["steps"])

    order = {
        "core-packages": ("publish-libraries", "siblings.py lock --from pypi"),
        "core-images": ("core-packages", "core-packages"),
        "core-started": ("core-images", "tools/release/start_image.py"),
        "core-retag": ("core-started", '--tag \\"$1:$VERSION\\"'),
        "core-verified": ("core-started", "core-deploy-manifest.json"),
        "publish-platform": ("core-verified", "siblings.py published"),
    }
    for job, (needed, does) in order.items():
        assert needed in jobs[job]["needs"], job
        assert f"needs.{needed}.result == 'success'" in jobs[job]["if"], job
        assert does in text(job), job
    assert "VERSION" not in text("core-images") and "latest" not in text("core-images")
    # What started is what gets the version, and what is deployed: by its digest.
    assert 'start_image.py \\"$COMPONENT\\" \\"$repo@$digest\\"' in text("core-started")
    assert '"$repo@$(jq -r' in text("core-retag").replace('\\"', '"')
    assert "[[ \"$(jq -c 'keys' <<<\"$started\")\" == \"$changed\" ]]" in text(
        "core-verified"
    ).replace('\\"', '"')
