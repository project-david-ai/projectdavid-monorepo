"""The instance lists of the SWE-bench comparison (spec 016 phase 4, evaluation-protocol.md section 2).

The population is the 500 task ids of SWE-bench Verified (``instances/verified.txt``). A
development list of 50 ids and a disjoint held-out list of 100 are drawn from it once, stratified
by repository, with a recorded seed, and committed beside it. Only ids are stored, never dataset
content.

The draw needs no random generator whose output could change between Python releases: each
repository's ids are ordered by the SHA-256 of the seed and the id, and each list takes its share of
every repository from the front of that order, the development list first. A list's share of a
repository is proportional to the repository's share of the population, rounded by the largest
remainder (ties to the repository whose name sorts first).

    python tools/eval/swebench/instance_lists.py check   # exit 1 when a committed list differs
    python tools/eval/swebench/instance_lists.py write   # draw again and write the lists (once)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
INSTANCES = HERE / "instances"
POPULATION_FILE = INSTANCES / "verified.txt"
METADATA_FILE = INSTANCES / "lists.json"

#: The seed of the draw, recorded with the lists (lists.json).
SEED = "projectdavid-swebench-2026-12-19"
#: The lists and their sizes, in the order they take from each repository.
SIZES = (("development", 50), ("held_out", 100))
#: A SWE-bench task id: ``<owner>__<repository>-<pull request number>``.
INSTANCE_ID = re.compile(r"^([A-Za-z0-9_.-]+?)__([A-Za-z0-9_.-]+)-([0-9]+)$")


class ListError(ValueError):
    """A population or a list that is not valid."""


def repository(instance_id: str) -> str:
    """The repository of a task id, as ``owner/name``."""
    match = INSTANCE_ID.match(instance_id)
    if match is None:
        raise ListError(f"not a SWE-bench task id: {instance_id!r}")
    return f"{match.group(1)}/{match.group(2)}"


def read_ids(path: Path) -> list[str]:
    """One id a line; blank lines are ignored; duplicates and malformed ids are refused."""
    ids = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    ids = [instance_id for instance_id in ids if instance_id]
    for instance_id in ids:
        repository(instance_id)
    if len(set(ids)) != len(ids):
        raise ListError(f"{path.name} holds an id twice")
    return ids


def by_repository(ids: list[str]) -> dict[str, list[str]]:
    groups: dict[str, list[str]] = {}
    for instance_id in sorted(ids):
        groups.setdefault(repository(instance_id), []).append(instance_id)
    return dict(sorted(groups.items()))


def allocation(counts: dict[str, int], size: int) -> dict[str, int]:
    """A list's share of each repository: proportional, by the largest remainder."""
    total = sum(counts.values())
    if not 0 < size <= total:
        raise ListError(f"a list of {size} cannot be drawn from {total} ids")
    floors: dict[str, int] = {}
    remainders: list[tuple[int, str]] = []
    for name, count in sorted(counts.items()):
        quota, remainder = divmod(size * count, total)
        floors[name] = quota
        remainders.append((remainder, name))
    missing = size - sum(floors.values())
    # Largest remainder first; equal remainders go to the name that sorts first.
    for _, name in sorted(remainders, key=lambda item: (-item[0], item[1]))[:missing]:
        floors[name] += 1
    return floors


def order(seed: str, ids: list[str]) -> list[str]:
    """The seeded order of a repository's ids."""
    return sorted(
        ids,
        key=lambda instance_id: hashlib.sha256(
            f"{seed}\n{instance_id}".encode("utf-8")
        ).hexdigest(),
    )


def draw(
    population: list[str],
    seed: str = SEED,
    sizes: tuple[tuple[str, int], ...] = SIZES,
) -> dict[str, list[str]]:
    """Disjoint lists, each stratified by repository; each list sorted."""
    groups = by_repository(population)
    counts = {name: len(ids) for name, ids in groups.items()}
    shares = {name: allocation(counts, size) for name, size in sizes}
    lists: dict[str, list[str]] = {name: [] for name, _ in sizes}
    for name, ids in groups.items():
        ordered = order(seed, ids)
        start = 0
        for list_name, _ in sizes:
            take = shares[list_name][name]
            if start + take > len(ordered):
                raise ListError(f"{name} has too few ids for the lists")
            lists[list_name].extend(ordered[start : start + take])
            start += take
    return {name: sorted(ids) for name, ids in lists.items()}


def digest(ids: list[str]) -> str:
    return hashlib.sha256(("\n".join(sorted(ids)) + "\n").encode("utf-8")).hexdigest()


def metadata(population: list[str], lists: dict[str, list[str]], seed: str) -> dict:
    counts = {name: len(ids) for name, ids in by_repository(population).items()}
    return {
        "dataset": "SWE-bench Verified (test split)",
        "population": {
            "file": POPULATION_FILE.name,
            "count": len(population),
            "sha256": digest(population),
            "by_repository": counts,
        },
        "seed": seed,
        "method": (
            "each repository's ids ordered by sha256(seed + newline + id); each list takes its "
            "share of every repository from the front of that order, development first; shares "
            "proportional to the population by the largest remainder, ties to the name that "
            "sorts first"
        ),
        "lists": {
            name: {
                "file": f"{name}.txt",
                "count": len(ids),
                "sha256": digest(ids),
                "by_repository": {
                    repo: len(group) for repo, group in by_repository(ids).items()
                },
            }
            for name, ids in lists.items()
        },
    }


def write(directory: Path = INSTANCES, seed: str = SEED) -> dict[str, list[str]]:
    population = read_ids(directory / POPULATION_FILE.name)
    lists = draw(population, seed)
    for name, ids in lists.items():
        (directory / f"{name}.txt").write_text("\n".join(ids) + "\n", encoding="utf-8")
    (directory / METADATA_FILE.name).write_text(
        json.dumps(metadata(population, lists, seed), indent=2) + "\n", encoding="utf-8"
    )
    return lists


def check(directory: Path = INSTANCES) -> list[str]:
    """What differs between the committed lists and a new draw with the recorded seed."""
    problems: list[str] = []
    recorded = json.loads((directory / METADATA_FILE.name).read_text(encoding="utf-8"))
    seed = recorded.get("seed")
    if not isinstance(seed, str) or not seed:
        return ["lists.json has no seed"]
    population = read_ids(directory / POPULATION_FILE.name)
    expected = draw(population, seed)
    if metadata(population, expected, seed) != recorded:
        problems.append("lists.json does not match a new draw")
    for name, ids in expected.items():
        path = directory / f"{name}.txt"
        if not path.exists():
            problems.append(f"{path.name} is missing")
        elif read_ids(path) != ids:
            problems.append(f"{path.name} does not match a new draw")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("check", "write"))
    args = parser.parse_args(argv)
    if args.command == "write":
        for name, ids in write().items():
            print(f"{name}: {len(ids)} ids")
        return 0
    problems = check()
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("the instance lists match the recorded draw")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
