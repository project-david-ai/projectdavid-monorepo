#!/usr/bin/env python3
"""Import legacy repositories into this monorepo, keeping history, tags and provenance.

The import is *deterministic*: running it twice over the same legacy commits gives the
same monorepo commit ids, because every legacy commit is rewritten by `git filter-repo`
with the same options. That is what makes a catch-up import at cutover a normal merge,
and what lets an open legacy branch be ported with its ancestry intact.

Every rewritten commit gets one extra trailer, appended to its message:

    Imported-From: <owner>/<legacy-repo>@<original commit id>

Tags are prefixed with the source name (v1.2.3 becomes orm-v1.2.3) because the same tag
name exists in several legacy repositories.

Subcommands
  fetch   clone or update bare mirrors of the legacy repositories
  filter  rewrite each mirror into its monorepo subdirectory
  build   create a brand-new monorepo from the filtered repositories (first import only)
  sync    merge newer legacy commits into a branch of an existing monorepo (cutover catch-up)
  tags    recreate the prefixed legacy tags in a clone and (--push) publish them
  port    bring open legacy branches into one new monorepo branch

Requires git >= 2.34 and git-filter-repo (`pip install git-filter-repo`).
Nothing here ever writes to a legacy repository: sources are only cloned and fetched.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

DEFAULT_BASE_URL = "https://github.com"
TRAILER_KEY = "Imported-From"
BOT_NAME = os.environ.get("IMPORT_GIT_NAME", "Project David Migration")
BOT_EMAIL = os.environ.get("IMPORT_GIT_EMAIL", "noreply@anthropic.com")

# Body of the --commit-callback. `commit.original_id` is the legacy commit id (hex bytes).
CALLBACK_TEMPLATE = (
    "commit.message = commit.message.rstrip(b'\\n') + b'\\n\\n{key}: {repo}@' "
    "+ commit.original_id + b'\\n'\n"
)


def fail(message: str) -> "None":
    print(f"error: {message}", file=sys.stderr)
    sys.exit(1)


def git(*args: str, cwd: Path | str | None = None, git_dir: Path | str | None = None,
        check: bool = True, capture: bool = True, env: dict | None = None) -> str:
    cmd = ["git"]
    if git_dir is not None:
        cmd += ["--git-dir", str(git_dir)]
    cmd += list(args)
    merged_env = dict(os.environ)
    merged_env.update({
        "GIT_AUTHOR_NAME": BOT_NAME, "GIT_AUTHOR_EMAIL": BOT_EMAIL,
        "GIT_COMMITTER_NAME": BOT_NAME, "GIT_COMMITTER_EMAIL": BOT_EMAIL,
        "GIT_TERMINAL_PROMPT": "0",
    })
    if env:
        merged_env.update(env)
    result = subprocess.run(
        cmd, cwd=str(cwd) if cwd else None, env=merged_env, check=False,
        stdout=subprocess.PIPE if capture else None, stderr=subprocess.PIPE if capture else None,
        text=True,
    )
    if check and result.returncode != 0:
        fail(f"{' '.join(cmd)}\n{result.stderr or ''}")
    return (result.stdout or "").strip()


def load_config(path: str) -> dict:
    with open(path, encoding="utf-8") as handle:
        config = json.load(handle)
    names = [s["name"] for s in config["sources"]]
    if len(set(names)) != len(names):
        fail("duplicate source names in config")
    prefixes = [s["prefix"] for s in config["sources"]]
    if len(set(prefixes)) != len(prefixes):
        fail("duplicate prefixes in config")
    return config


def pick_sources(config: dict, only: list[str] | None) -> list[dict]:
    """All configured sources, or the named ones (deferred sources can only be named explicitly)."""
    if not only:
        return list(config["sources"])
    pool = list(config["sources"]) + list(config.get("deferred", []))
    chosen = [s for s in pool if s["name"] in only]
    missing = set(only) - {s["name"] for s in chosen}
    if missing:
        fail(f"unknown source(s): {', '.join(sorted(missing))}")
    return chosen


def mirror_path(workdir: Path, source: dict) -> Path:
    return workdir / "src" / f"{source['name']}.git"


def filtered_path(workdir: Path, source: dict, label: str = "") -> Path:
    return workdir / "filtered" / f"{source['name']}{label}.git"


# --------------------------------------------------------------------------- fetch
def cmd_fetch(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    workdir = Path(args.workdir)
    for source in pick_sources(config, args.only):
        dest = mirror_path(workdir, source)
        url = f"{args.base_url.rstrip('/')}/{source['repo']}.git"
        if dest.exists():
            print(f"fetch   {source['name']:9} updating {dest}")
            git("fetch", "--prune", "--force", "origin",
                "+refs/heads/*:refs/heads/*", "+refs/tags/*:refs/tags/*", git_dir=dest)
        else:
            print(f"fetch   {source['name']:9} cloning {url}")
            dest.parent.mkdir(parents=True, exist_ok=True)
            git("clone", "--bare", "--quiet", url, str(dest))
        print(f"        {git('rev-list', '--all', '--count', git_dir=dest)} commits, "
              f"{len(git('for-each-ref', 'refs/tags', git_dir=dest).splitlines())} tags")


# -------------------------------------------------------------------------- filter
def refs_to_export(mirror: Path, branches: list[str], extra_branches: list[str] | None = None,
                   tags: bool = True) -> list[str]:
    wanted = []
    for branch in list(branches) + list(extra_branches or []):
        ref = f"refs/heads/{branch}"
        if git("rev-parse", "--verify", "--quiet", ref, git_dir=mirror, check=False):
            wanted.append(ref)
        else:
            print(f"warning: {mirror.name} has no branch {branch}; skipped", file=sys.stderr)
    if tags:
        wanted += git("for-each-ref", "--format=%(refname)", "refs/tags", git_dir=mirror).splitlines()
    return wanted


def run_filter(workdir: Path, source: dict, branches: list[str], extra_branches: list[str] | None = None,
               tags: bool = True, label: str = "") -> Path:
    mirror = mirror_path(workdir, source)
    if not mirror.exists():
        fail(f"{mirror} is missing; run `fetch` first")
    target = filtered_path(workdir, source, label)
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    git("init", "--quiet", "--bare", str(target))
    callback = workdir / "filtered" / f"{source['name']}{label}.callback.py"
    callback.write_text(CALLBACK_TEMPLATE.format(key=TRAILER_KEY, repo=source["repo"]), encoding="utf-8")
    refs = refs_to_export(mirror, branches, extra_branches, tags)
    if not refs:
        fail(f"nothing to export from {mirror}")
    cmd = [
        "git-filter-repo", "--quiet", "--source", str(mirror), "--target", str(target),
        "--refs", *refs,
        "--to-subdirectory-filter", source["prefix"],
        "--tag-rename", f":{source['name']}-",
        "--commit-callback", str(callback),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        fail(f"git-filter-repo failed for {source['name']}:\n{result.stderr}")
    version = subprocess.run(["git-filter-repo", "--version"], capture_output=True, text=True).stdout.strip()
    (workdir / "filtered" / f"{source['name']}{label}.filter-repo-version").write_text(version + "\n")
    return target


def cmd_filter(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    workdir = Path(args.workdir)
    for source in pick_sources(config, args.only):
        target = run_filter(workdir, source, config["branches"])
        heads = {b: git("rev-list", "--count", f"refs/heads/{b}", git_dir=target, check=False)
                 for b in config["branches"]}
        print(f"filter  {source['name']:9} -> {source['prefix']:18} commits {heads} "
              f"tags {len(git('for-each-ref', 'refs/tags', git_dir=target).splitlines())}")


# --------------------------------------------------------------------------- merge
def import_ref(name: str, branch: str) -> str:
    return f"refs/import/{name}/{branch}"


def fetch_filtered(repo: Path, workdir: Path, source: dict, branches: list[str]) -> None:
    target = filtered_path(workdir, source)
    refspecs = [f"+refs/heads/{b}:{import_ref(source['name'], b)}" for b in branches
                if git("rev-parse", "--verify", "--quiet", f"refs/heads/{b}", git_dir=target, check=False)]
    # No `+` on the tag refspec: a legacy tag that was moved after the first import is refused
    # (git reports "would clobber existing tag") instead of silently pointing somewhere new.
    refspecs.append("refs/tags/*:refs/tags/*")
    git("fetch", "--quiet", "--no-tags", str(target), *refspecs, cwd=repo)


def is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    result = subprocess.run(["git", "merge-base", "--is-ancestor", ancestor, descendant],
                            cwd=str(repo), capture_output=True)
    return result.returncode == 0


def merge_import(repo: Path, source: dict, ref: str, message: str, unrelated: bool) -> bool:
    """Merge `ref` into the checked-out branch unless it is already contained. Returns True if merged."""
    if is_ancestor(repo, ref, "HEAD"):
        return False
    args = ["merge", "--no-ff", "--quiet", "-m", message]
    if unrelated:
        args.append("--allow-unrelated-histories")
    git(*args, ref, cwd=repo)
    return True


def describe_tip(repo: Path, name: str, branch: str) -> str:
    ref = import_ref(name, branch)
    tip = git("rev-parse", "--short=10", ref, cwd=repo)
    count = git("rev-list", "--count", ref, cwd=repo)
    return f"{tip} ({count} commits)"


def cmd_build(args: argparse.Namespace) -> None:
    config = load_config(args.config)
    workdir = Path(args.workdir)
    repo = Path(args.target)
    if repo.exists() and any(repo.iterdir()):
        fail(f"{repo} exists and is not empty")
    sources = pick_sources(config, None)
    for source in sources:
        if not filtered_path(workdir, source).exists():
            fail(f"{filtered_path(workdir, source)} missing; run `filter` first")
    repo.mkdir(parents=True, exist_ok=True)
    git("init", "--quiet", "--initial-branch=main", cwd=repo)
    git("config", "user.name", BOT_NAME, cwd=repo)
    git("config", "user.email", BOT_EMAIL, cwd=repo)
    git("commit", "--quiet", "--allow-empty", "-m",
        "chore: start the Project David monorepo\n\n"
        "Root commit. Each legacy repository is merged in below as one import merge,\n"
        "with its full history under its own directory (see MIGRATION.md).", cwd=repo)
    branches = config["branches"]
    for source in sources:
        fetch_filtered(repo, workdir, source, branches)
        message = (
            f"chore(import): import {source['repo'].split('/')[1]} into {source['prefix']}\n\n"
            f"Full history of {source['repo']} (branch main, {describe_tip(repo, source['name'], 'main')}).\n"
            f"Tags are prefixed: v1.2.3 is now {source['name']}-v1.2.3. Every commit carries an\n"
            f"{TRAILER_KEY}: trailer with its original id."
        )
        merge_import(repo, source, import_ref(source["name"], "main"), message, unrelated=True)
        print(f"build   main <- {source['name']:9} {describe_tip(repo, source['name'], 'main')}")
    # dev contains main, then picks up whatever legacy dev has that legacy main does not.
    git("checkout", "--quiet", "-b", "dev", "main", cwd=repo)
    for source in sources:
        ref = import_ref(source["name"], "dev")
        if not git("rev-parse", "--verify", "--quiet", ref, cwd=repo, check=False):
            continue
        message = (
            f"chore(import): bring unreleased {source['name']} commits from legacy dev\n\n"
            f"Legacy {source['repo']} dev was ahead of main at import time."
        )
        if merge_import(repo, source, ref, message, unrelated=False):
            print(f"build   dev  <- {source['name']:9} {describe_tip(repo, source['name'], 'dev')}")
    git("checkout", "--quiet", "main", cwd=repo)
    print(f"build   done: {git('rev-list', '--count', 'main', cwd=repo)} commits on main, "
          f"{git('rev-list', '--count', 'dev', cwd=repo)} on dev, "
          f"{len(git('for-each-ref', 'refs/tags', cwd=repo).splitlines())} tags")


def cmd_sync(args: argparse.Namespace) -> None:
    """Catch-up import: merge legacy commits that arrived after the last import."""
    config = load_config(args.config)
    workdir = Path(args.workdir)
    repo = Path(args.repo)
    branch = git("rev-parse", "--abbrev-ref", "HEAD", cwd=repo)
    legacy_branch = args.legacy_branch or ("dev" if branch.endswith("dev") else "main")
    if git("status", "--porcelain", cwd=repo):
        fail("working tree is not clean")
    sources = pick_sources(config, args.only)
    if not args.skip_fetch:
        cmd_fetch(argparse.Namespace(config=args.config, workdir=args.workdir, only=args.only,
                                     base_url=args.base_url))
    for source in sources:
        run_filter(workdir, source, config["branches"])
        fetch_filtered(repo, workdir, source, config["branches"])
        ref = import_ref(source["name"], legacy_branch)
        if not git("rev-parse", "--verify", "--quiet", ref, cwd=repo, check=False):
            print(f"sync    {source['name']:9} has no legacy {legacy_branch}; skipped")
            continue
        new = git("rev-list", "--count", f"HEAD..{ref}", cwd=repo)
        message = (
            f"chore(import): sync {source['name']} from legacy {legacy_branch}\n\n"
            f"{new} new commit(s) from {source['repo']} up to {git('rev-parse', '--short=10', ref, cwd=repo)}."
        )
        merged = merge_import(repo, source, ref, message, unrelated=False)
        print(f"sync    {source['name']:9} {legacy_branch}: {'merged ' + new + ' commit(s)' if merged else 'already up to date'}")
    print("sync    done. Next: python tools/release/sync_manifest.py, then tools/migration/verify_import.py")


def cmd_tags(args: argparse.Namespace) -> None:
    """Bring the prefixed legacy tags into this repository and, with --push, publish them.

    Tags are not part of a branch, so a clone made from the remote has none. The import is
    deterministic, so filtering the legacy repositories again gives tags on the very same commits;
    this command does that and then pushes only the tags the remote does not have yet.
    """
    config = load_config(args.config)
    workdir = Path(args.workdir)
    repo = Path(args.repo)
    sources = pick_sources(config, args.only)
    if not args.skip_fetch:
        cmd_fetch(argparse.Namespace(config=args.config, workdir=args.workdir, only=args.only,
                                     base_url=args.base_url))
    for source in sources:
        run_filter(workdir, source, config["branches"])
        fetch_filtered(repo, workdir, source, config["branches"])
    prefixes = tuple(f"{s['name']}-" for s in sources)
    local = [t for t in git("for-each-ref", "--format=%(refname:strip=2)", "refs/tags", cwd=repo).splitlines()
             if t.startswith(prefixes)]
    remote_out = git("ls-remote", "--tags", "--refs", args.remote, cwd=repo)
    remote = {line.split("refs/tags/", 1)[1] for line in remote_out.splitlines() if "refs/tags/" in line}
    missing = sorted(set(local) - remote)
    print(f"tags    {len(local)} imported tags here, {len(remote)} tags on {args.remote}, {len(missing)} to push")
    if not args.push:
        print("tags    dry run; add --push to publish them (needs a token that may create tags)")
        return
    for start in range(0, len(missing), 50):
        batch = missing[start:start + 50]
        git("push", args.remote, *[f"refs/tags/{t}:refs/tags/{t}" for t in batch], cwd=repo)
        print(f"tags    pushed {start + len(batch)}/{len(missing)}")


def cmd_port(args: argparse.Namespace) -> None:
    """Port open legacy branches (one per source) into one new monorepo branch."""
    config = load_config(args.config)
    workdir = Path(args.workdir)
    repo = Path(args.repo)
    wanted: dict[str, str] = {}
    for item in args.branch:
        name, _, legacy = item.partition(":")
        if not legacy:
            fail("--branch expects SOURCE:BRANCH, for example core:feat/token-accounting")
        wanted[name] = legacy
    sources = pick_sources(config, list(wanted))
    if git("status", "--porcelain", cwd=repo):
        fail("working tree is not clean")
    cmd_fetch(argparse.Namespace(config=args.config, workdir=args.workdir, only=list(wanted),
                                 base_url=args.base_url))
    into = args.into
    if git("rev-parse", "--verify", "--quiet", f"refs/heads/{into}", cwd=repo, check=False):
        fail(f"branch {into} already exists")
    git("checkout", "--quiet", "-b", into, args.base, cwd=repo)
    for source in sources:
        legacy = wanted[source["name"]]
        run_filter(workdir, source, [], extra_branches=[legacy], tags=False, label=".port")
        target = filtered_path(workdir, source, ".port")
        ref = f"refs/import/{source['name']}/ported/{legacy}"
        git("fetch", "--quiet", "--no-tags", str(target), f"+refs/heads/{legacy}:{ref}", cwd=repo)
        ahead = git("rev-list", "--count", f"{args.base}..{ref}", cwd=repo)
        message = f"chore(import): port {source['repo']} branch {legacy}\n\n{ahead} commit(s) ahead of {args.base}."
        merged = merge_import(repo, source, ref, message, unrelated=False)
        print(f"port    {source['name']:9} {legacy}: {'merged ' + ahead + ' commit(s)' if merged else 'nothing new'}")
    print(f"port    branch {into} is ready; review `git diff {args.base}...{into}` and open a PR")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    def common(p: argparse.ArgumentParser) -> None:
        p.add_argument("--config", default="tools/migration/sources.json")
        p.add_argument("--workdir", default=os.environ.get("IMPORT_WORKDIR", "/tmp/monorepo-import"))
        p.add_argument("--base-url", default=DEFAULT_BASE_URL, help="where legacy repositories are cloned from")
        p.add_argument("--only", nargs="*", help="limit to these source names")

    for name, func, text in (("fetch", cmd_fetch, "clone or update bare mirrors"),
                             ("filter", cmd_filter, "rewrite mirrors into their subdirectories")):
        p = sub.add_parser(name, help=text)
        common(p)
        p.set_defaults(func=func)

    p = sub.add_parser("build", help="create a brand-new monorepo (first import only)")
    common(p)
    p.add_argument("--target", required=True, help="empty directory for the new repository")
    p.set_defaults(func=cmd_build)

    p = sub.add_parser("sync", help="merge newer legacy commits into the checked-out branch")
    common(p)
    p.add_argument("--repo", default=".")
    p.add_argument("--legacy-branch", help="legacy branch to merge (default: dev on dev, main otherwise)")
    p.add_argument("--skip-fetch", action="store_true")
    p.set_defaults(func=cmd_sync)

    p = sub.add_parser("tags", help="bring the prefixed legacy tags here and optionally push them")
    common(p)
    p.add_argument("--repo", default=".")
    p.add_argument("--remote", default="origin")
    p.add_argument("--push", action="store_true", help="push the tags the remote lacks")
    p.add_argument("--skip-fetch", action="store_true")
    p.set_defaults(func=cmd_tags)

    p = sub.add_parser("port", help="port open legacy branches into one new branch")
    common(p)
    p.add_argument("--repo", default=".")
    p.add_argument("--branch", nargs="+", required=True, metavar="SOURCE:BRANCH")
    p.add_argument("--into", required=True, help="name of the new monorepo branch")
    p.add_argument("--base", default="dev", help="monorepo branch to start from")
    p.set_defaults(func=cmd_port)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
