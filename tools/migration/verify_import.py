#!/usr/bin/env python3
"""Check that this monorepo contains every legacy commit, tag and file it should.

It needs no trust in the import tool. For every source it takes the legacy repository
(read-only bare clone) and proves, from git objects alone:

  1. Tree equality   the directory imported from the legacy tip has the same git tree id
                     as the legacy repository root at that commit (so every file name,
                     mode and byte is identical).
  2. Completeness    every legacy commit reachable from that tip appears exactly once in the
                     monorepo history, found through its `Imported-From:` trailer, and the
                     monorepo holds no imported commit that the legacy repository lacks.
  3. Tags            every legacy tag exists as <name>-<tag>, on the commit that carries the
                     legacy commit id, with the same directory tree.
  4. Drift           (informational) which legacy branch the directory on the chosen branch
                     equals as imported (main, dev, or both), and whether legacy has newer
                     commits or tags.

Usage:
  python tools/migration/verify_import.py --workdir /tmp/verify            # fetches legacy repos
  python tools/migration/verify_import.py --workdir /tmp/verify --no-fetch --require-current

`--require-current` turns "legacy has newer commits/tags" into a failure; use it right before
cutover, after `import_history.py sync`.
Exit status is 1 when any check fails.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import import_history as ih  # noqa: E402

TRAILER_RE = re.compile(r"^(?P<repo>[^@\s]+)@(?P<sha>[0-9a-f]{40})$")


def lines(text: str) -> list[str]:
    return [line for line in text.splitlines() if line]


class Report:
    def __init__(self) -> None:
        self.failures: list[str] = []
        self.rows: list[tuple[str, str, str]] = []

    def check(self, source: str, label: str, ok: bool, detail: str = "") -> None:
        self.rows.append((source, label, ("ok   " if ok else "FAIL ") + detail))
        if not ok:
            self.failures.append(f"{source}: {label} {detail}")

    def info(self, source: str, label: str, detail: str) -> None:
        self.rows.append((source, label, "info " + detail))


def trailer_map(repo: Path, ref: str, legacy_repo: str) -> dict[str, str]:
    """legacy commit id -> monorepo commit id, for commits reachable from `ref`."""
    out = ih.git("log", "--format=%H%x1f%(trailers:key=Imported-From,valueonly,unfold)%x1e", ref, cwd=repo)
    mapping: dict[str, str] = {}
    for record in out.split("\x1e"):
        record = record.strip()
        if not record:
            continue
        mono, _, trailer = record.partition("\x1f")
        trailer = trailer.strip()
        match = TRAILER_RE.match(trailer)
        if not match or match.group("repo") != legacy_repo:
            continue
        sha = match.group("sha")
        if sha in mapping:
            mapping[sha] = "DUPLICATE"
        else:
            mapping[sha] = mono
    return mapping


def find_import_merge(repo: Path, branch: str, prefix: str) -> tuple[str, str] | None:
    """Return (merge commit, imported parent) for the import merge of `prefix` on `branch`."""
    out = ih.git("log", "--first-parent", "--format=%H%x1f%P%x1f%s", branch, cwd=repo)
    for line in lines(out):
        commit, parents, subject = line.split("\x1f", 2)
        if subject.startswith("chore(import): import ") and subject.endswith(f" into {prefix}"):
            parent_list = parents.split()
            if len(parent_list) == 2:
                return commit, parent_list[1]
    return None


def verify_source(repo: Path, workdir: Path, config: dict, source: dict, branch: str,
                  require_current: bool, report: Report) -> None:
    name, prefix, legacy_repo = source["name"], source["prefix"], source["repo"]
    mirror = ih.mirror_path(workdir, source)
    found = find_import_merge(repo, branch, prefix)
    if not found:
        report.check(name, "import merge", False, f"no 'import ... into {prefix}' merge on first-parent {branch}")
        return
    merge, imported_tip = found
    report.check(name, "import merge", True, f"{merge[:10]} brings in {imported_tip[:10]}")

    # 1. legacy tip id from the trailer of the imported tip, then tree equality.
    tip_trailer = ih.git("log", "-1", "--format=%(trailers:key=Imported-From,valueonly,unfold)", imported_tip, cwd=repo).strip()
    match = TRAILER_RE.match(tip_trailer)
    if not match or match.group("repo") != legacy_repo:
        report.check(name, "tip trailer", False, f"unexpected trailer {tip_trailer!r}")
        return
    legacy_tip = match.group("sha")
    if not ih.git("cat-file", "-t", legacy_tip, git_dir=mirror, check=False):
        report.check(name, "legacy tip present", False, f"{legacy_tip[:10]} is not in {mirror}")
        return
    legacy_tree = ih.git("rev-parse", f"{legacy_tip}^{{tree}}", git_dir=mirror)
    mono_tree = ih.git("rev-parse", f"{imported_tip}:{prefix}", cwd=repo)
    report.check(name, "tree equality", legacy_tree == mono_tree,
                 f"legacy {legacy_tip[:10]} tree {legacy_tree[:10]} == {prefix} tree {mono_tree[:10]}")

    # 2. completeness: same set of commits, one for one.
    legacy_commits = set(lines(ih.git("rev-list", legacy_tip, git_dir=mirror)))
    mapping = trailer_map(repo, imported_tip, legacy_repo)
    duplicates = [k for k, v in mapping.items() if v == "DUPLICATE"]
    missing = legacy_commits - set(mapping)
    extra = set(mapping) - legacy_commits
    total = len(lines(ih.git("rev-list", imported_tip, cwd=repo)))
    ok = not duplicates and not missing and not extra and total == len(legacy_commits)
    report.check(name, "commits", ok,
                 f"{len(legacy_commits)} legacy == {total} imported (missing {len(missing)}, extra {len(extra)}, duplicated {len(duplicates)})")

    # 3. tags. A missing tag is only acceptable when its commit arrived in legacy after the import.
    legacy_tags = lines(ih.git("for-each-ref", "--format=%(refname:strip=2)", "refs/tags", git_dir=mirror))
    branch_refs = [f"refs/heads/{b}" for b in config["branches"]
                   if ih.git("rev-parse", "--verify", "--quiet", f"refs/heads/{b}", git_dir=mirror, check=False)]
    newer_than_import = set(lines(ih.git("rev-list", *branch_refs, f"^{legacy_tip}", git_dir=mirror))) if branch_refs else set()
    bad: list[str] = []
    not_imported: list[str] = []
    for tag in legacy_tags:
        legacy_commit = ih.git("rev-parse", f"{tag}^{{commit}}", git_dir=mirror)
        mono_name = f"{name}-{tag}"
        mono_commit = ih.git("rev-parse", "--verify", "--quiet", f"refs/tags/{mono_name}^{{commit}}", cwd=repo, check=False)
        if not mono_commit:
            if legacy_commit in newer_than_import:
                not_imported.append(tag)
            else:
                bad.append(f"{mono_name} missing")
            continue
        if mapping.get(legacy_commit) != mono_commit:
            # The commit may be newer than the imported tip (synced later): look at its own trailer.
            own = ih.git("log", "-1", "--format=%(trailers:key=Imported-From,valueonly,unfold)", mono_commit, cwd=repo).strip()
            if own != f"{legacy_repo}@{legacy_commit}":
                bad.append(f"{mono_name} points at {mono_commit[:10]} not {legacy_commit[:10]}")
                continue
        if ih.git("rev-parse", f"{mono_commit}:{prefix}", cwd=repo) != ih.git("rev-parse", f"{tag}^{{tree}}", git_dir=mirror):
            bad.append(f"{mono_name} tree differs")
    report.check(name, "tags", not bad,
                 f"{len(legacy_tags) - len(not_imported)} of {len(legacy_tags)} legacy tags present and identical" +
                 (f"; problems: {bad[:5]}" if bad else ""))
    if not_imported:
        report.info(name, "newer tags", f"{len(not_imported)} legacy tag(s) newer than the import: {not_imported[:5]}")

    # 4. drift and freshness (informational unless --require-current).
    imported_anywhere = dict(mapping)
    for mono_branch in config["branches"]:
        if ih.git("rev-parse", "--verify", "--quiet", f"refs/heads/{mono_branch}", cwd=repo, check=False):
            imported_anywhere.update(trailer_map(repo, mono_branch, legacy_repo))
    tip_tree = ih.git("rev-parse", f"{branch}:{prefix}", cwd=repo, check=False)
    # Which legacy branch does the directory on this branch equal, as imported? Both branches here can
    # hold the legacy dev tips (main and dev were made identical on purpose), so name every match.
    equal_to: list[str] = []
    for legacy_branch in config["branches"]:
        legacy_head = ih.git("rev-parse", "--verify", "--quiet", f"refs/heads/{legacy_branch}", git_dir=mirror, check=False)
        mono_commit = imported_anywhere.get(legacy_head) if legacy_head else None
        if (mono_commit and mono_commit != "DUPLICATE" and tip_tree
                and ih.git("rev-parse", f"{mono_commit}:{prefix}", cwd=repo, check=False) == tip_tree):
            equal_to.append(legacy_branch)
    if equal_to:
        report.info(name, "drift", f"{prefix} on {branch} is byte-identical to legacy {' and '.join(equal_to)} as imported")
    elif tip_tree == mono_tree:
        report.info(name, "drift", f"{prefix} on {branch} is byte-identical to the import")
    elif tip_tree:
        changed = lines(ih.git("diff", "--name-only", mono_tree, tip_tree, cwd=repo))
        report.info(name, "drift", f"{len(changed)} file(s) under {prefix} changed since import on {branch}: {changed[:4]}")
    for legacy_branch in config["branches"]:
        ref = f"refs/heads/{legacy_branch}"
        if not ih.git("rev-parse", "--verify", "--quiet", ref, git_dir=mirror, check=False):
            continue
        newer = lines(ih.git("rev-list", ref, f"^{legacy_tip}", git_dir=mirror))
        newer = [c for c in newer if c not in imported_anywhere]
        if newer and require_current:
            report.check(name, f"current {legacy_branch}", False, f"{len(newer)} legacy commit(s) not imported yet")
        elif newer:
            report.info(name, f"newer {legacy_branch}", f"{len(newer)} legacy commit(s) arrived after the import (run sync before cutover)")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", default="tools/migration/sources.json")
    parser.add_argument("--workdir", default="/tmp/monorepo-verify")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--branch", default="main")
    parser.add_argument("--base-url", default=ih.DEFAULT_BASE_URL)
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--no-fetch", action="store_true", help="reuse mirrors already in --workdir")
    parser.add_argument("--require-current", action="store_true")
    args = parser.parse_args()

    config = ih.load_config(args.config)
    workdir = Path(args.workdir)
    repo = Path(args.repo)
    if not args.no_fetch:
        ih.cmd_fetch(argparse.Namespace(config=args.config, workdir=args.workdir, only=args.only,
                                        base_url=args.base_url))
    report = Report()
    for source in ih.pick_sources(config, args.only):
        verify_source(repo, workdir, config, source, args.branch, args.require_current, report)

    width = max(len(r[0]) for r in report.rows) if report.rows else 8
    for source, label, detail in report.rows:
        print(f"{source:<{width}}  {label:<18} {detail}")
    print()
    if report.failures:
        print(f"FAILED: {len(report.failures)} check(s)")
        sys.exit(1)
    print("PASSED: every legacy commit, tag and file is present and identical")


if __name__ == "__main__":
    main()
