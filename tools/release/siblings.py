#!/usr/bin/env python3
"""The versions of this repository's own packages in Core's images.

`siblings` in tools/ci/core_components.json names the packages that an image contains, and
.release-please-manifest.json their versions: the list that a person approves with a release.
Nobody writes such a version into an image by hand.

  siblings.py pins [--write]
      What apps/core/docker/siblings/<image>.txt has to say, one exact version for each package. A
      release candidate writes it; an image that somebody builds by hand installs it from PyPI.
  siblings.py lock --from checkout [IMAGE...]
      CI, or an image of a checkout: builds this checkout's packages, and writes them with lists of
      their hashes to locked/ beside those lists, which an image takes instead. Git ignores it.
  siblings.py lock --from pypi [--published DIR] [--record FILE] [IMAGE...]
      A release, once its packages are published: looks up each wheel, holds it against the source
      of this commit and against what the release built, and writes the same lists with its hash.
      pip then installs that wheel or none.
      Both also copy the files that an image carries for a deployment (`carries`) to locked/platform/.
  siblings.py wait PACKAGE
      Before an upload: until PyPI has the packages that PACKAGE asks for.
  siblings.py published PACKAGE --dist DIR --out DIR
      After an upload: until PyPI serves the wheel that was built, byte for byte.

Standard library only, but `lock --from checkout` builds with tools/ci/build_check.py (uv).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import re
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from email.parser import Parser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "ci"))
import registry as reg  # noqa: E402

MANIFEST = ".release-please-manifest.json"
RULES = "tools/ci/core_components.json"
REGISTRY = "tools/ci/packages.json"
PINS = "apps/core/docker/siblings"
LOCKED = f"{PINS}/locked"
#: The package of the platform, whose files an image carries, and where it finds them.
PLATFORM, CARRIED = "packages/platform", f"{LOCKED}/platform"
PYPI = "https://pypi.org/pypi"
STABLE = re.compile(r"(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
#: Seconds between two looks at PyPI, which shows an upload within moments: five minutes in all.
WAITS = (5, 10, 15, 30, 60, 60, 60, 60)
#: The same for a package that another job of the release uploads, once a person has approved it.
WAITS_FOR_A_SIBLING = (30,) * 60


class SiblingError(ValueError):
    """An image would not contain what was approved."""


def load(root: Path, name: str) -> dict:
    return json.loads((root / name).read_text(encoding="utf-8"))


# -- what an image contains -----------------------------------------------------------------------


def image_siblings(rules: dict, registry: dict) -> dict[str, list[str]]:
    """Image -> the packages of this repository in it, dependencies first. Every package that one
    of them needs has to be named as well: pip installs them without looking for more."""
    images = {}
    for image, spec in rules["components"].items():
        named = spec.get("siblings", [])
        if not named:
            continue
        ordered = reg.topological(registry, sorted(named))
        if missing := sorted(set(ordered) - set(named)):
            raise SiblingError(f"{RULES}: the {image} image needs {', '.join(missing)} as well")
        images[image] = ordered
    return images


def before_images(registry: dict, rules: dict) -> set[str]:
    """The packages that an image contains: a release publishes them before it builds an image, and
    every other library (the platform, which starts the images) after them."""
    return {key for keys in image_siblings(rules, registry).values() for key in keys}


def versions(root: Path) -> dict[str, str]:
    """Package key -> its version in the approved manifest."""
    manifest = load(root, MANIFEST)
    packages = load(root, REGISTRY)["packages"]
    found = {key: manifest[package["path"]] for key, package in packages.items()}
    for key, version in found.items():
        if not STABLE.fullmatch(version):
            raise SiblingError(f"{MANIFEST}: {key} has no stable version: {version!r}")
    return found


def pin_text(image: str, pins: list[tuple[str, str, str]]) -> str:
    """The list of one image; each pin is a distribution, its version and the wheel's hash or ''."""
    lines = [
        f"# This repository's own packages in the {image} image, at the versions of",
        "# .release-please-manifest.json. Written by tools/release/siblings.py; do not edit.",
    ]
    for dist, version, digest in sorted(pins):
        lines.append(f"{dist}=={version}" + (f" --hash=sha256:{digest}" if digest else ""))
    return "\n".join(lines) + "\n"


def pin_files(
    registry: dict, rules: dict, found: dict[str, str], digests: dict[str, str] | None = None
) -> dict[str, str]:
    """Path -> text of every image's list, for the given version of each package. A list with
    hashes is generated and lies apart from the committed one."""
    folder, digests = (LOCKED if digests else PINS), digests or {}
    return {
        f"{folder}/{image}.txt": pin_text(
            image,
            [
                (reg.normalize(registry["packages"][key]["dist"]), found[key], digests.get(key, ""))
                for key in keys
            ],
        )
        for image, keys in image_siblings(rules, registry).items()
    }


def behind(root: Path) -> list[str]:
    """The lists that do not have the manifest's versions. A release and CI write the lists anew,
    so this concerns only an image that somebody builds by hand."""
    planned = pin_files(load(root, REGISTRY), load(root, RULES), versions(root))
    return sorted(
        name
        for name, text in planned.items()
        if not (root / name).exists() or (root / name).read_text(encoding="utf-8") != text
    )


def write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")


# -- a wheel, and the source that it was built from -----------------------------------------------


def canonical(requirement: str) -> str:
    """One spelling of a requirement: build tools sort the versions and change quotes and blanks."""
    text, _, marker = requirement.partition(";")
    text = re.sub(r"\s+", "", text)
    match = re.fullmatch(r"([A-Za-z0-9._-]+)(\[[^\]]*\])?\(?([^()]*)\)?", text)
    if match is None:
        return re.sub(r"\s+", "", requirement)
    name, extras, specifiers = match.groups()
    marker = re.sub(r"[\s()]", "", marker.replace("'", '"'))
    return "".join(
        [
            reg.normalize(name),
            (extras or "").lower(),
            ",".join(sorted(part for part in specifiers.split(",") if part)),
            f";{marker}" if marker else "",
        ]
    )


def declared(project: dict) -> set[str]:
    """What a pyproject.toml asks for, as a wheel's metadata says it."""
    found = {canonical(requirement) for requirement in project.get("dependencies", [])}
    for extra, requirements in project.get("optional-dependencies", {}).items():
        for requirement in requirements:
            text, _, marker = requirement.partition(";")
            condition = f'extra=="{extra}"' if not marker.strip() else f'{marker}and extra=="{extra}"'
            found.add(canonical(f"{text};{condition}"))
    return found


def differences(wheel: bytes, package_dir: Path) -> list[str]:
    """Where a wheel is not what this checkout's package would build: a module that differs, one
    that only one of the two has, and what the package asks for."""
    source = package_dir / "src"
    problems = []
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        members = {n for n in archive.namelist() if ".dist-info/" not in n and not n.endswith("/")}
        for name in sorted(members):
            file = source / name
            if not file.is_file():
                problems.append(f"{name} is only in the wheel")
            elif file.read_bytes() != archive.read(name):
                problems.append(f"{name} differs")
        for top in sorted({name.split("/")[0] for name in members}):
            for file in sorted((source / top).rglob("*.py")):
                name = file.relative_to(source).as_posix()
                if name not in members:
                    problems.append(f"{name} is not in the wheel")
        metadata = next(n for n in archive.namelist() if n.endswith(".dist-info/METADATA"))
        message = Parser().parsestr(archive.read(metadata).decode("utf-8"))
    asked = {canonical(value) for value in message.get_all("Requires-Dist", [])}
    wanted = declared(reg.read_pyproject(package_dir)["project"])
    if asked != wanted:
        problems.append(f"it asks for other packages: {', '.join(sorted(asked ^ wanted))}")
    return problems


# -- PyPI -----------------------------------------------------------------------------------------


def fetch(url: str) -> bytes | None:
    """What an address holds; None where there is nothing."""
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.read()
    except urllib.error.HTTPError as error:
        if error.code == 404:
            return None
        raise


def wheel_on_pypi(dist: str, version: str, get=fetch) -> dict | None:
    """The one wheel of a release: its name, its hash and its address. None without a release."""
    raw = get(f"{PYPI}/{dist}/{version}/json")
    if raw is None:
        return None
    files = [f for f in json.loads(raw)["urls"] if f["packagetype"] == "bdist_wheel"]
    if not files:
        return None
    if len(files) != 1 or files[0].get("yanked"):
        raise SiblingError(f"{dist} {version} has no one wheel on PyPI that may be installed")
    file = files[0]
    return {"wheel": file["filename"], "sha256": file["digests"]["sha256"], "url": file["url"]}


def until(look, waits=WAITS, sleep=time.sleep):
    """The first answer of ``look``, asked again after each pause; None when all have passed."""
    for pause in (*waits, None):
        try:
            answer = look()
        except (OSError, ValueError) as error:
            if isinstance(error, SiblingError) or pause is None:
                raise
            answer = None
        if answer is not None or pause is None:
            return answer
        sleep(pause)
    return None


# -- the lists of a build -------------------------------------------------------------------------


def chosen(root: Path, images: list[str]) -> tuple[dict, dict, list[str]]:
    registry, rules = load(root, REGISTRY), load(root, RULES)
    known = image_siblings(rules, registry)
    if unknown := sorted(set(images) - set(rules["components"])):
        raise SiblingError(f"no such image: {', '.join(unknown)}")
    needed = {key for image in images or known for key in known.get(image, [])}
    return registry, rules, reg.topological(registry, sorted(needed))


def empty_lock(root: Path) -> Path:
    """The folder of the generated lists, without what an earlier build left in it."""
    shutil.rmtree(root / LOCKED, ignore_errors=True)
    (root / LOCKED).mkdir(parents=True)
    return root / LOCKED


def carry(root: Path, images: list[str], rules: dict) -> None:
    """Copy the files that the images bring along for the deployment of a release."""
    for image, spec in rules["components"].items():
        for name in spec.get("carries", []) if image in (images or [image]) else []:
            target = root / CARRIED / Path(name).relative_to(PLATFORM)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(root / name, target)


def lock_from_checkout(root: Path, images: list[str]) -> dict[str, dict]:
    """The wheels of this checkout, and the lists with their hashes."""
    import build_check

    registry, rules, keys = chosen(root, images)
    found = versions(root)
    locked = empty_lock(root)
    record = {}
    with tempfile.TemporaryDirectory(prefix="siblings-") as work:
        for key in keys:
            package = registry["packages"][key]
            outdir = Path(work) / key
            # No commit's time: the wheel of a package that a commit leaves alone stays the same, and
            # with it the layer of the image in the build cache.
            files = build_check.build(
                root / package["path"], outdir, Path(work) / "tools-venv", build_check.NO_COMMIT
            )
            wheel = next(file for file in files if file.suffix == ".whl")
            shutil.copy(wheel, locked / wheel.name)
            record[key] = {
                "version": found[key],
                "wheel": wheel.name,
                "sha256": hashlib.sha256(wheel.read_bytes()).hexdigest(),
                "from": "this checkout",
            }
            if f"-{found[key]}-" not in wheel.name:
                raise SiblingError(f"{wheel.name} is not {key} {found[key]}")
    write(root, only(images, pin_files_of(registry, rules, found, record)))
    carry(root, images, rules)
    return record


def lock_from_pypi(
    root: Path, images: list[str], published: Path | None = None, get=fetch, wait=until
) -> dict[str, dict]:
    """The published wheel of each package, which has to be the source of this commit."""
    registry, rules, keys = chosen(root, images)
    found = versions(root)
    built = {}
    for file in sorted(published.rglob("*.json")) if published else []:
        entry = json.loads(file.read_text(encoding="utf-8"))
        built[entry["package"]] = entry
    record = {}
    for key in keys:
        package = registry["packages"][key]
        dist, version = reg.normalize(package["dist"]), found[key]
        file = wait(lambda: wheel_on_pypi(dist, version, get))
        if file is None:
            raise SiblingError(f"{dist} {version} is not on PyPI")
        if key in built and (built[key]["version"], built[key]["sha256"]) != (version, file["sha256"]):
            raise SiblingError(f"{dist} {version} on PyPI is not the wheel that this release built")
        content = get(file["url"])
        if content is None or hashlib.sha256(content).hexdigest() != file["sha256"]:
            raise SiblingError(f"{file['wheel']} is not what PyPI says it is")
        if problems := differences(content, root / package["path"]):
            raise SiblingError(
                f"{dist} {version} on PyPI is not the source of this commit, so a change of it was "
                f"never released: {'; '.join(problems[:5])}"
            )
        record[key] = {
            "version": version,
            "wheel": file["wheel"],
            "sha256": file["sha256"],
            "from": "this release" if key in built else "an earlier release",
        }
    empty_lock(root)
    write(root, only(images, pin_files_of(registry, rules, found, record)))
    carry(root, images, rules)
    return record


def pin_files_of(registry: dict, rules: dict, found: dict, record: dict) -> dict[str, str]:
    return pin_files(registry, rules, found, {key: entry["sha256"] for key, entry in record.items()})


def only(images: list[str], files: dict[str, str]) -> dict[str, str]:
    return {name: text for name, text in files.items() if not images or Path(name).stem in images}


# -- one package of a release ---------------------------------------------------------------------


def asked_siblings(root: Path, key: str) -> dict[str, str]:
    """The packages of this repository that PACKAGE asks for, at the lowest version it allows."""
    registry = load(root, REGISTRY)
    internal = reg.internal_dists(registry)
    project = reg.read_pyproject(root / registry["packages"][key]["path"])["project"]
    found = {}
    for requirement in project.get("dependencies", []):
        shared = internal.get(reg.requirement_name(requirement) or "")
        floor = re.search(r">=\s*([0-9.]+)", requirement)
        if shared is not None and floor:
            found[reg.normalize(registry["packages"][shared]["dist"])] = floor[1]
    return found


def wait_for_siblings(root: Path, key: str, get=fetch, waits=WAITS_FOR_A_SIBLING) -> None:
    for dist, version in asked_siblings(root, key).items():
        if until(lambda: wheel_on_pypi(dist, version, get), waits) is None:
            raise SiblingError(f"{key} asks for {dist} {version}, which is not on PyPI")
        print(f"{dist} {version} is on PyPI")


def confirm(root: Path, key: str, dist_dir: Path, get=fetch, wait=until) -> dict:
    """That PyPI serves what was built here: the wheel by its hash, the source archive by name."""
    package = load(root, REGISTRY)["packages"][key]
    dist, version = reg.normalize(package["dist"]), versions(root)[key]
    wheels, archives = list(dist_dir.glob("*.whl")), list(dist_dir.glob("*.tar.gz"))
    if len(wheels) != 1 or len(archives) != 1:
        raise SiblingError(f"{dist_dir} does not hold one wheel and one source archive")
    digest = hashlib.sha256(wheels[0].read_bytes()).hexdigest()

    def look() -> dict | None:
        raw = get(f"{PYPI}/{dist}/{version}/json")
        files = {f["filename"]: f for f in json.loads(raw)["urls"]} if raw else {}
        return files if {wheels[0].name, archives[0].name} <= set(files) else None

    files = wait(look)
    if files is None:
        raise SiblingError(f"PyPI does not have both files of {dist} {version}")
    served = files[wheels[0].name]
    if served.get("yanked") or served["digests"]["sha256"] != digest:
        raise SiblingError(f"PyPI serves another {wheels[0].name} than the one built here")
    return {"package": key, "dist": dist, "version": version, "wheel": wheels[0].name, "sha256": digest}


# -- the command ----------------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="command", required=True)
    pins = sub.add_parser("pins")
    pins.add_argument("--write", action="store_true")
    lock = sub.add_parser("lock")
    lock.add_argument("--from", dest="source", choices=("checkout", "pypi"), required=True)
    lock.add_argument("--published", type=Path, help="what this release built (`published --out`)")
    lock.add_argument("--record", type=Path, help="write what was chosen, and why, to this file")
    lock.add_argument("images", nargs="*")
    wait = sub.add_parser("wait")
    wait.add_argument("package")
    done = sub.add_parser("published")
    done.add_argument("package")
    done.add_argument("--dist", type=Path, required=True)
    done.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    try:
        if args.command == "pins":
            late = behind(ROOT)
            if args.write:
                write(ROOT, pin_files(load(ROOT, REGISTRY), load(ROOT, RULES), versions(ROOT)))
            print("\n".join(late) or "every list has the manifest's versions")
        elif args.command == "lock":
            if args.source == "checkout":
                record = lock_from_checkout(ROOT, args.images)
            else:
                record = lock_from_pypi(ROOT, args.images, args.published)
            text = json.dumps({"siblings": record}, indent=2) + "\n"
            if args.record:
                args.record.write_text(text, encoding="utf-8")
            print(text, end="")
        elif args.command == "wait":
            wait_for_siblings(ROOT, args.package)
        else:
            entry = confirm(ROOT, args.package, args.dist)
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / f"{args.package}.json").write_text(json.dumps(entry) + "\n", encoding="utf-8")
            print(f"PyPI serves {entry['wheel']} as it was built ({entry['sha256']})")
    except (SiblingError, KeyError, OSError, ValueError) as error:
        sys.exit(f"siblings: {error}")


if __name__ == "__main__":
    main()
