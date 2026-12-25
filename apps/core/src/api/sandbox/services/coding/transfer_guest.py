"""The import and the export of a workspace, run in a sandbox of their own (spec 016).

Like ``helper.py``, this program runs INSIDE a gVisor sandbox, started by the session launch
kind with the workspace's environment as its root: the service sends its source and the
configuration on standard input. It never runs in the service's own process, so that the host
never unpacks an archive or reads a tree that a tenant controls (INV-COD-03).

- ``import``: ``/import/archive`` (the tenant's archive) is unpacked into ``/import/tree`` and
  copied to ``/import/baseline``. An archive with an absolute member, a member that climbs out
  with ``..``, a device or another special file, a link that leads outside the tree, or more
  unpacked bytes than the workspace limit, is refused as a whole: one JSON line with a code.
- ``export``: the workspace is mounted read-only at ``/export``; the export's bytes go to
  standard output: a ``git diff --no-index --binary`` between the baseline and the tree, with
  paths relative to the workspace root, or a ``.tar.gz`` of the tree. The diff leaves out the
  new files that the workspace's ``.gitignore`` files leave out of a repository. More bytes than
  the limit end the export with exit status 3.
- ``clone`` (phase 2c): the workspace's repository is cloned into ``tree`` through the clone's
  own git socket, the only way out of this sandbox (a relay on the guest's loopback carries
  git's requests to it); the whole history, then the session's branch checked out when the
  host has it, or made from the start branch, with its upstream set so that a plain
  ``git push`` pushes it; ``origin`` is the repository's address, which the session's
  configuration sends through its own git socket. The baseline is the checkout without
  ``.git``. More bytes than the limit, or more time than allowed, refuse the clone.

Only the standard library (and ``git`` for a diff), nothing newer than Python 3.8.
"""

import errno
import json
import os
import shutil
import socket
import stat
import subprocess  # nosec B404 - runs git inside the export's own sandbox
import sys
import tarfile
import tempfile
import threading
import time
import zipfile

EXIT_TOO_LARGE = 3
EXIT_NO_GIT = 4
CHUNK = 1 << 16
#: What the system answers when the tree cannot hold what an archive unpacks to.
NO_ROOM = (errno.ENOSPC, errno.EDQUOT, errno.EFBIG)


class Refusal(Exception):
    def __init__(self, code):
        Exception.__init__(self, code)
        self.code = code


def report(message):
    sys.stdout.write(json.dumps(message) + "\n")
    sys.stdout.flush()


# -- import --------------------------------------------------------------------------------


def clean_name(name):
    if not name or name.startswith("/") or "\x00" in name or "\\" in name:
        raise Refusal("member_outside")
    parts = [part for part in name.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise Refusal("member_outside")
    return "/".join(parts)


def check_link(name, target):
    if not target or target.startswith("/") or "\x00" in target:
        raise Refusal("link_outside")
    resolved = os.path.normpath(os.path.join(os.path.dirname(name), target))
    if resolved == ".." or resolved.startswith("../") or resolved.startswith("/"):
        raise Refusal("link_outside")


def sniff(path):
    with open(path, "rb") as handle:
        head = handle.read(512)
    if head[:4] == b"PK\x03\x04" or head[:4] == b"PK\x05\x06":
        return "zip"
    if head[:2] == b"\x1f\x8b":
        return "tar"
    if len(head) >= 262 and head[257:262] == b"ustar":
        return "tar"
    return None


def import_tar(archive, tree, limit):
    try:
        bundle = tarfile.open(archive, mode="r:*")
    except (tarfile.TarError, OSError, EOFError):
        raise Refusal("not_an_archive")
    with bundle:
        members, total, files = [], 0, 0
        try:
            for member in bundle:
                name = clean_name(member.name)
                if not name:
                    continue
                if not (
                    member.isfile()
                    or member.isdir()
                    or member.issym()
                    or member.islnk()
                ):
                    raise Refusal("special_member")
                if member.issym():
                    check_link(name, member.linkname)
                if member.islnk():
                    try:
                        clean_name(member.linkname)
                    except Refusal:
                        raise Refusal("link_outside")
                if member.isfile():
                    files += 1
                    total += member.size
                    if total > limit:
                        raise Refusal("too_large")
                member.name = name
                members.append(member)
        except (tarfile.TarError, EOFError, OSError, ValueError):
            raise Refusal("not_an_archive")
        try:
            if hasattr(tarfile, "data_filter"):
                bundle.extractall(  # nosec B202 - members checked above
                    tree, members=members, filter="data"
                )
            else:  # pragma: no cover - Python before 3.8.17 / 3.11.4
                bundle.extractall(tree, members=members)  # nosec B202 - checked above
        except tarfile.TarError as error:
            name = type(error).__name__
            if "Link" in name:
                raise Refusal("link_outside")
            if "Special" in name:
                raise Refusal("special_member")
            raise Refusal("member_outside")
    return files


def import_zip(archive, tree, limit):
    try:
        bundle = zipfile.ZipFile(archive)
    except (zipfile.BadZipFile, OSError, ValueError):
        raise Refusal("not_an_archive")
    with bundle:
        infos, declared, files = [], 0, 0
        for info in bundle.infolist():
            name = clean_name(info.filename)
            if not name:
                continue
            mode = (info.external_attr >> 16) & 0o170000
            if mode and mode not in (stat.S_IFREG, stat.S_IFDIR, stat.S_IFLNK):
                raise Refusal("special_member")
            if not info.is_dir():
                files += 1
                declared += info.file_size
                if declared > limit:
                    raise Refusal("too_large")
            infos.append((name, info))
        written = 0
        for name, info in infos:
            target = os.path.join(tree, name)
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            # A link member is written as a file holding its target, never as a link.
            try:
                with bundle.open(info) as source, open(target, "wb") as sink:
                    while True:
                        chunk = source.read(CHUNK)
                        if not chunk:
                            break
                        written += len(chunk)
                        if written > limit:  # the header lied about the size
                            raise Refusal("too_large")
                        sink.write(chunk)
            except (zipfile.BadZipFile, EOFError, ValueError, NotImplementedError):
                raise Refusal("not_an_archive")
    return files


def do_import(config):
    base = config["base"]
    archive = os.path.join(base, "archive")
    tree = os.path.join(base, "tree")
    baseline = os.path.join(base, "baseline")
    limit = int(config["limit_bytes"])
    try:
        kind = sniff(archive)
        if kind is None:
            raise Refusal("not_an_archive")
        try:
            if kind == "zip":
                files = import_zip(archive, tree, limit)
            else:
                files = import_tar(archive, tree, limit)
        except OSError as error:
            # A path that one member makes a file and another a directory, a name that the
            # system cannot hold, a tree that does not fit: whatever the system refuses to
            # write, the archive cannot be unpacked, and the answer is a code, never its words.
            raise Refusal("too_large" if error.errno in NO_ROOM else "not_an_archive")
        shutil.copytree(tree, baseline, symlinks=True, dirs_exist_ok=True)
    except Refusal as refusal:
        report({"outcome": "refused", "code": refusal.code})
        return
    report({"outcome": "ok", "files": files})


# -- export --------------------------------------------------------------------------------


class Limited(object):
    """Standard output with a bound on the bytes written."""

    def __init__(self, limit):
        self.limit = limit
        self.written = 0
        self.stream = os.fdopen(1, "wb", closefd=False)

    def write(self, data):
        self.written += len(data)
        if self.written > self.limit:
            self.stream.flush()
            os._exit(EXIT_TOO_LARGE)
        self.stream.write(data)
        return len(data)

    def flush(self):
        self.stream.flush()


def entries(root):
    """Files and links below ``root``, relative to it, with every ``.git`` left out."""
    found = {}
    for directory, subdirectories, names in os.walk(root, followlinks=False):
        subdirectories[:] = sorted(
            name
            for name in subdirectories
            if name != ".git" and not os.path.islink(os.path.join(directory, name))
        )
        relative = os.path.relpath(directory, root)
        for name in names + [
            name
            for name in os.listdir(directory)
            if os.path.islink(os.path.join(directory, name))
            and os.path.isdir(os.path.join(directory, name))
        ]:
            path = os.path.join(directory, name)
            key = name if relative == "." else relative + "/" + name
            found[key] = path
    return found


def same(left, right):
    a, b = os.lstat(left), os.lstat(right)
    if stat.S_IFMT(a.st_mode) != stat.S_IFMT(b.st_mode):
        return False
    if stat.S_ISLNK(a.st_mode):
        return os.readlink(left) == os.readlink(right)
    if a.st_size != b.st_size or (a.st_mode & 0o111) != (b.st_mode & 0o111):
        return False
    with open(left, "rb") as one, open(right, "rb") as two:
        while True:
            x, y = one.read(CHUNK), two.read(CHUNK)
            if x != y:
                return False
            if not x:
                return True


_ESCAPES = {
    7: "\\a",
    8: "\\b",
    9: "\\t",
    10: "\\n",
    11: "\\v",
    12: "\\f",
    13: "\\r",
    34: '\\"',
    92: "\\\\",
}


def git_name(prefix, path):
    """A path as git writes it in a header: quoted C-style when it has to be."""
    raw = (prefix + path).encode("utf-8", "surrogateescape")
    if not any(byte < 32 or byte in (34, 92, 127) for byte in raw):
        return prefix + path
    out = []
    for byte in raw:
        if byte in _ESCAPES:
            out.append(_ESCAPES[byte])
        elif byte < 32 or byte == 127:
            out.append("\\%03o" % byte)
        else:
            out.append(chr(byte) if byte < 128 else "\\%03o" % byte)
    return '"' + "".join(out) + '"'


def header_line(line, relative, old_exists, new_exists):
    """git's header lines name the export's own folders; give the workspace's paths."""
    if line.startswith("diff --git "):
        return "diff --git {} {}".format(
            git_name("a/", relative), git_name("b/", relative)
        )
    if line.startswith("--- "):
        return "--- " + (git_name("a/", relative) if old_exists else "/dev/null")
    if line.startswith("+++ "):
        return "+++ " + (git_name("b/", relative) if new_exists else "/dev/null")
    return line


def link_diff(relative, old_target, new_target):
    lines = [
        "diff --git {} {}".format(git_name("a/", relative), git_name("b/", relative))
    ]
    if old_target is None:
        lines.append("new file mode 120000")
    elif new_target is None:
        lines.append("deleted file mode 120000")
    lines.append(
        "--- " + (git_name("a/", relative) if old_target is not None else "/dev/null")
    )
    lines.append(
        "+++ " + (git_name("b/", relative) if new_target is not None else "/dev/null")
    )
    old_count = 0 if old_target is None else 1
    new_count = 0 if new_target is None else 1
    lines.append(
        "@@ -{} +{} @@".format(
            "0,0" if old_count == 0 else "1", "0,0" if new_count == 0 else "1"
        )
    )
    if old_target is not None:
        lines.extend(["-" + old_target, "\\ No newline at end of file"])
    if new_target is not None:
        lines.extend(["+" + new_target, "\\ No newline at end of file"])
    return ("\n".join(lines) + "\n").encode("utf-8", "surrogateescape")


def folders(paths):
    """The folders that hold ``paths``, the workspace's own (the empty name) among them."""
    found = {""}
    for path in paths:
        while "/" in path:
            path = path.rsplit("/", 1)[0]
            found.add(path)
    return found


def ignored(tree, paths):
    """Of ``paths``, relative to ``tree``, those that the tree's ``.gitignore`` files leave out of a
    repository. None where git does not say: what is not known to be left out is shown.
    """
    if not paths:
        return set()
    env = {
        "PATH": os.environ.get("PATH", os.defpath),
        "HOME": "/",
        "GIT_CONFIG_NOSYSTEM": "1",
    }
    repository = tempfile.mkdtemp()  # in the sandbox's own /tmp, and of nothing
    ask = ["git", "--git-dir=" + repository, "--work-tree=.", "check-ignore"]
    try:
        subprocess.run(  # nosec B603 B607 - fixed program and arguments
            ["git", "init", "-q", "--bare", repository], env=env, check=True
        )
        done = subprocess.run(  # nosec B603 - the paths go in as data
            ask + ["-z", "--stdin"],
            cwd=tree,
            env=env,
            # "./" keeps a name that starts with ":" a name; git would read it as a pattern.
            input=b"".join(b"./" + os.fsencode(path) + b"\0" for path in paths),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return set()
    finally:
        shutil.rmtree(repository, ignore_errors=True)
    if done.returncode not in (0, 1):
        return set()
    return {os.fsdecode(name[2:]) for name in done.stdout.split(b"\0") if name}


def do_diff(base, out):
    if shutil.which("git") is None:
        os._exit(EXIT_NO_GIT)
    old = entries(os.path.join(base, "baseline"))
    new = entries(os.path.join(base, "tree"))
    # A new file that git would not add to a repository is no part of the change: installed
    # packages, caches. What the workspace began with is compared whatever is ignored, and a
    # .gitignore in a folder of it is shown whatever it says: it says why something is missing.
    began = folders(old)
    left_out = {
        path
        for path in ignored(os.path.join(base, "tree"), sorted(set(new) - set(old)))
        if os.path.basename(path) != ".gitignore" or os.path.dirname(path) not in began
    }
    for relative in sorted((set(old) | set(new)) - left_out):
        left, right = old.get(relative), new.get(relative)
        if left and right and same(left, right):
            continue
        links = [p for p in (left, right) if p and os.path.islink(p)]
        if links:
            if left and right and not (os.path.islink(left) and os.path.islink(right)):
                # A file that became a link, or the reverse: a deletion and a creation.
                for one, two in ((left, None), (None, right)):
                    out.write(single_diff(base, relative, one, two))
                continue
            out.write(
                link_diff(
                    relative,
                    os.readlink(left) if left else None,
                    os.readlink(right) if right else None,
                )
            )
            continue
        out.write(single_diff(base, relative, left, right))
    out.flush()


def single_diff(base, relative, left, right):
    if left is not None and os.path.islink(left):
        return link_diff(relative, os.readlink(left), None)
    if right is not None and os.path.islink(right):
        return link_diff(relative, None, os.readlink(right))
    command = [
        "git",
        "-c",
        "core.quotepath=off",
        "diff",
        "--no-index",
        "--binary",
        "--full-index",
        "--no-color",
        "--no-ext-diff",
        "--",
        os.path.relpath(left, base) if left else "/dev/null",
        os.path.relpath(right, base) if right else "/dev/null",
    ]
    result = (
        subprocess.run(  # nosec B603 - fixed program, paths from the export's own walk
            command, cwd=base, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    )
    if result.returncode not in (0, 1):
        os._exit(EXIT_NO_GIT)
    lines = result.stdout.split(b"\n")
    rewritten = []
    in_header = True
    for raw in lines:
        if in_header and (
            raw.startswith(b"@@")
            or raw.startswith(b"GIT binary patch")
            or raw.startswith(b"Binary files")
        ):
            in_header = False
        if in_header:
            line = raw.decode("utf-8", "surrogateescape")
            raw = header_line(
                line, relative, left is not None, right is not None
            ).encode("utf-8", "surrogateescape")
        rewritten.append(raw)
    return b"\n".join(rewritten)


def do_archive(base, out):
    tree = os.path.join(base, "tree")
    with tarfile.open(fileobj=out, mode="w|gz") as bundle:
        for directory, subdirectories, names in os.walk(tree, followlinks=False):
            subdirectories.sort()
            for name in sorted(subdirectories) + sorted(names):
                path = os.path.join(directory, name)
                arcname = os.path.relpath(path, tree)
                bundle.add(path, arcname=arcname, recursive=False)
    out.flush()


def do_export(config):
    out = Limited(int(config["limit_bytes"]))
    if config["format"] == "archive":
        do_archive(config["base"], out)
    else:
        do_diff(config["base"], out)


# -- clone (phase 2c) ----------------------------------------------------------------------


def pump(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        try:
            target.shutdown(socket.SHUT_WR)
        except OSError:
            pass


def bridge(client, path):
    upstream = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        upstream.connect(path)
    except OSError:
        client.close()
        upstream.close()
        return
    back = threading.Thread(target=pump, args=(upstream, client))
    back.daemon = True
    back.start()
    pump(client, upstream)
    back.join()
    client.close()
    upstream.close()


def start_relay(port, path):
    """The guest's loopback to the clone's git socket: it passes bytes and decides nothing."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(16)

    def serve():
        while True:
            client, _address = server.accept()
            worker = threading.Thread(target=bridge, args=(client, path))
            worker.daemon = True
            worker.start()

    thread = threading.Thread(target=serve)
    thread.daemon = True
    thread.start()


def tree_bytes(root):
    total = 0
    for directory, subdirectories, names in os.walk(root, followlinks=False):
        for name in names + subdirectories:
            try:
                total += os.lstat(os.path.join(directory, name)).st_size
            except OSError:
                pass
    return total


def git(arguments, cwd, env, deadline, limit=None, tree=None):
    """One git command, killed past the deadline or when ``tree`` passes ``limit`` bytes."""
    process = (
        subprocess.Popen(  # nosec B603 - fixed git arguments, in this sandbox only
            ["git"] + arguments,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    )
    output = []

    def read():
        output.append(process.stdout.read())

    reader = threading.Thread(target=read)
    reader.daemon = True
    reader.start()
    while process.poll() is None:
        if time.monotonic() > deadline:
            process.kill()
            process.wait()
            raise Refusal("timeout")
        if limit is not None and tree_bytes(tree) > limit:
            process.kill()
            process.wait()
            raise Refusal("too_large")
        time.sleep(0.5)
    reader.join(5)
    return process.returncode, (output[0] if output else b"").decode("utf-8", "replace")


def do_clone(config):
    base = config["base"]
    tree = os.path.join(base, "tree")
    baseline = os.path.join(base, "baseline")
    limit = int(config["limit_bytes"])
    deadline = time.monotonic() + float(config["seconds"])
    repository, branch, start = config["repository"], config["branch"], config["start"]
    host = config.get("host") or "github.com"
    start_relay(int(config["relay_port"]), config["socket"])
    relayed = "http://127.0.0.1:%d/%s/%s" % (
        int(config["relay_port"]),
        host,
        repository,
    )
    env = dict(os.environ)
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_LFS_SKIP_SMUDGE": "1",
            "GIT_AUTHOR_NAME": "clone",
            "GIT_AUTHOR_EMAIL": "clone@localhost",
            "GIT_COMMITTER_NAME": "clone",
            "GIT_COMMITTER_EMAIL": "clone@localhost",
        }
    )
    try:
        status, _out = git(
            ["clone", "--no-checkout", "--quiet", relayed, tree],
            base,
            env,
            deadline,
            limit,
            tree,
        )
        if status != 0:
            raise Refusal("clone_failed")
        # The session's own configuration sends this address through its git socket.
        git(
            ["remote", "set-url", "origin", "https://%s/%s" % (host, repository)],
            tree,
            env,
            deadline,
        )
        exists, _out = git(
            ["rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + branch],
            tree,
            env,
            deadline,
        )
        if exists == 0:
            status, _out = git(
                ["checkout", "--quiet", "-b", branch, "--track", "origin/" + branch],
                tree,
                env,
                deadline,
                limit,
                tree,
            )
        else:
            found, _out = git(
                ["rev-parse", "--verify", "--quiet", "refs/remotes/origin/" + start],
                tree,
                env,
                deadline,
            )
            if found != 0:
                raise Refusal("base_missing")
            status, _out = git(
                ["checkout", "--quiet", "--no-track", "-b", branch, "origin/" + start],
                tree,
                env,
                deadline,
                limit,
                tree,
            )
            for key, value in (
                ("branch.%s.remote" % branch, "origin"),
                ("branch.%s.merge" % branch, "refs/heads/" + branch),
            ):
                if status == 0:
                    status, _out = git(["config", key, value], tree, env, deadline)
        if status != 0:
            raise Refusal("clone_failed")
        status, head = git(["rev-parse", "HEAD"], tree, env, deadline)
        head = head.strip()
        if status != 0 or len(head) != 40:
            raise Refusal("clone_failed")
        if tree_bytes(tree) > limit:
            raise Refusal("too_large")
        shutil.copytree(
            tree,
            baseline,
            symlinks=True,
            dirs_exist_ok=True,
            ignore=shutil.ignore_patterns(".git"),
        )
        files = len(entries(tree))
    except Refusal as refusal:
        report({"outcome": "refused", "code": refusal.code})
        return
    except OSError:
        report({"outcome": "refused", "code": "clone_failed"})
        return
    report({"outcome": "ok", "files": files, "base_commit": head})


def main(config):
    if config.get("action") == "import":
        do_import(config)
    elif config.get("action") == "export":
        do_export(config)
    elif config.get("action") == "clone":
        do_clone(config)
    sys.stdout.flush()
