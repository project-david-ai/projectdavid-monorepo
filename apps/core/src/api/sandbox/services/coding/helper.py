"""The guest helper of a coding session (spec 016, contracts/coding-tools.md).

This program runs INSIDE the session's gVisor sandbox as its first process; the sandbox
service never imports it into its own process. The service sends its source, with the
session's configuration, as the first message on the sandbox's standard input (see
``BOOTSTRAP``), so that an environment needs nothing but a Python interpreter (3.8 or later)
and the helper never has to be mounted into the guest.

It keeps one bash process on a terminal for the ``terminal`` tool, and does every path
operation of the ``file_editor`` tool itself, inside the guest, so that the host never opens,
lists or follows a path that the guest controls (INV-COD-03). It speaks JSON lines: one
request per line on standard input, and for each request zero or more ``output`` messages
and then one ``result`` on standard output. Everything it returns is data for the host to
bound and check; nothing it says is trusted.

Only the standard library, and nothing newer than Python 3.8.
"""

import base64
import codecs
import difflib
import errno
import fcntl
import json
import os
import pty
import re
import select
import signal
import socket
import struct
import sys
import termios
import threading
import time

# The texts that reach the model; the placeholders are numbers only (coding-tools.md, 5).
TEXT_PATH = "The path must be absolute and inside the workspace."
TEXT_MISSING = "The path does not exist."
TEXT_EXISTS = "The file already exists; use str_replace or insert to change it."
TEXT_NOT_FOUND = "The text to replace was not found in the file."
TEXT_SEVERAL = (
    "The text to replace occurs {count} times (lines {lines}); include more context so "
    "that it occurs once."
)
TEXT_LINE = "The line number is outside the file (it has {count} lines)."
TEXT_BINARY = "The file is not text and cannot be shown or edited."
TEXT_TOO_LARGE = "The file is larger than the editing limit."
TEXT_PLAN = "This Run is in plan mode: the workspace is read-only."
TEXT_PARAMETER = "A parameter that this command needs is missing or not valid."
TEXT_NOT_FILE = "The path is not a regular file."
TEXT_FAILED = "The change could not be written."
TEXT_STILL_RUNNING = (
    "[a command is still running: send input with is_input, C-c to stop it, or an empty "
    "command to read more output]"
)
TEXT_NOTHING_RUNNING = "[no command is running; the input was not sent]"
TEXT_NOTHING_TO_READ = "[no command is running]"

CONTROL_KEYS = {"C-c": b"\x03", "C-d": b"\x04", "C-z": b"\x1a"}
EDIT_COMMANDS = ("create", "str_replace", "insert", "undo_edit")
DIRECTORY_ENTRIES = 1000
CONTEXT_LINES = 4

# Terminal control sequences: CSI, OSC (ended by BEL or ST), other ESC sequences, and the
# remaining C0 controls except tab and newline.
_ANSI = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?"
    r"|\x1b[@-Z\\-_]"
    r"|[\x00-\x08\x0b-\x1f\x7f]"
)
# A complete escape sequence, to tell one that a chunk cut in two from one that is whole.
_ESCAPE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]"
)


def omission_line(count):
    return "\n[... {:,} characters omitted ...]\n".format(count)


class Collector:
    """The output of one call as the model sees it: head and tail kept, the rest counted.

    ``take`` returns the part of a chunk that belongs to the head, which is streamed as it
    arrives; whatever comes after the head is kept in a bounded tail.
    """

    def __init__(self, limit):
        self.head_limit = limit // 2
        self.tail_limit = limit - self.head_limit
        self.head = []
        self.head_size = 0
        self.tail = ""
        self.total = 0
        self.omitted = 0

    def take(self, text):
        if not text:
            return ""
        self.total += len(text)
        room = self.head_limit - self.head_size
        streamed = ""
        if room > 0:
            streamed = text[:room]
            self.head.append(streamed)
            self.head_size += len(streamed)
            text = text[room:]
        if text:
            self.tail += text
            if len(self.tail) > self.tail_limit:
                cut = len(self.tail) - self.tail_limit
                self.omitted += cut
                self.tail = self.tail[cut:]
        return streamed

    def view(self):
        head = "".join(self.head)
        if self.omitted:
            return head + omission_line(self.omitted) + self.tail
        return head + self.tail

    def rest(self):
        """What the stream has not had yet: the omission line and the tail."""
        if self.omitted:
            return omission_line(self.omitted) + self.tail
        return self.tail


def cap_text(text, limit):
    """A text capped like the model's view of output (head and tail kept)."""
    collector = Collector(limit)
    collector.take(text)
    return collector.view(), collector.total, bool(collector.omitted)


class Cleaner:
    """Decodes terminal bytes to text without control sequences, across chunk boundaries."""

    def __init__(self):
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.pending = ""

    def feed(self, data, final=False):
        text = self.pending + self.decoder.decode(data, final)
        self.pending = ""
        if not final:
            # Keep a carriage return or an unfinished escape sequence for the next chunk.
            if text.endswith("\r"):
                self.pending, text = "\r", text[:-1]
            else:
                cut = text.rfind("\x1b")
                if 0 <= cut and len(text) - cut <= 64 and not _ESCAPE.match(text, cut):
                    self.pending, text = text[cut:], text[:cut]
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        return _ANSI.sub("", text)


def send(message):
    data = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
    view = memoryview(data)
    while view:
        written = os.write(1, view)
        view = view[written:]


# -- the terminal ---------------------------------------------------------------------------


def default_signals():
    """Every signal back to its default and none blocked, for the shell that is about to start.

    An ignored signal stays ignored across exec. This interpreter ignores a broken pipe itself,
    and it inherits whatever the process that started it ignored (a service started under
    nohup ignores the hang-up). Without this, every command of the session would ignore them:
    ``yes | head`` would report a write error, and a job would outlive the hang-up of its
    terminal when the session closes.
    """
    for number in signal.valid_signals():
        if number in (signal.SIGKILL, signal.SIGSTOP):
            continue
        try:
            signal.signal(number, signal.SIG_DFL)
        except (OSError, ValueError, RuntimeError):
            pass
    signal.pthread_sigmask(signal.SIG_SETMASK, ())


class Shell:
    """One bash process on a terminal; it reports the end of each command on its own pipe."""

    def __init__(self, config):
        self.config = config
        self.pid = None
        self.fd = None
        self.marker = None
        self.marker_buffer = b""
        self.running = False
        self.started = False
        self.exit_status = None
        self.on_start = None

    # The end of every command: its status and its directory, on descriptor 3, never on the
    # terminal, so that no output can be mistaken for it by accident.
    PROMPT = (
        "__pd_status=$?; printf '%s %s\\n' \"$__pd_status\" "
        "\"$(printf '%s' \"$PWD\" | base64 | tr -d '\\n')\" >&3"
    )

    def start(self):
        read_end, write_end = os.pipe()
        pid, fd = pty.fork()
        if pid == 0:  # the shell
            try:
                os.close(read_end)
                if write_end != 3:
                    os.dup2(write_end, 3)
                    os.close(write_end)
                os.chdir(self.config["workspace"])
                default_signals()
                os.execve(  # nosec B606 - the guest's own bash, inside the sandbox
                    self.config["shell"],
                    [
                        self.config["shell"],
                        "--noprofile",
                        "--norc",
                        "--noediting",
                        "-i",
                    ],
                    self.config["env"],
                )
            finally:
                os._exit(127)
        os.close(write_end)
        self.pid, self.fd, self.marker = pid, fd, read_end
        self.marker_buffer = b""
        self.exit_status = None
        attributes = termios.tcgetattr(fd)
        attributes[3] &= ~(termios.ECHO | termios.ECHONL)
        termios.tcsetattr(fd, termios.TCSANOW, attributes)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
        for descriptor in (fd, read_end):
            flags = fcntl.fcntl(descriptor, fcntl.F_GETFL)
            fcntl.fcntl(descriptor, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        setup = (
            "PS1=''; PS2=''; PS0=''; set +o history; unset HISTFILE; "
            "PROMPT_COMMAND=" + shell_quote(self.PROMPT) + "\n"
        )
        self._type(setup.encode("utf-8"))
        # The first prompt ends the setup; nothing it printed is a command's output.
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if self._wait_marker(deadline - time.monotonic()) is not None:
                break
            if not self.alive():
                raise RuntimeError("shell")
        else:
            raise RuntimeError("shell")
        self._drain(0.05)
        self.running = False
        self.started = True
        if self.on_start is not None:
            self.on_start()

    def reap(self):
        """Collect every finished child: the helper is the guest's first process, so the
        orphans of the shell's commands become its children."""
        while True:
            try:
                pid, status = os.waitpid(-1, os.WNOHANG)
            except ChildProcessError:
                return
            if pid == 0:
                return
            if pid == self.pid:
                self.exit_status = status

    def alive(self):
        if self.pid is None:
            return False
        self.reap()
        return self.exit_status is None

    def _type(self, data):
        view = memoryview(data)
        deadline = time.monotonic() + 10
        while view and time.monotonic() < deadline:
            try:
                written = os.write(self.fd, view)
                view = view[written:]
            except BlockingIOError:
                select.select([], [self.fd], [], 0.1)

    def _read_terminal(self):
        chunks = []
        while True:
            try:
                data = os.read(self.fd, 65536)
            except BlockingIOError:
                break
            except OSError as error:  # EIO: the shell and everything on it are gone
                if error.errno == errno.EIO:
                    break
                raise
            if not data:
                break
            chunks.append(data)
            if sum(len(chunk) for chunk in chunks) > 1 << 20:
                break
        return b"".join(chunks)

    def _read_marker(self):
        try:
            data = os.read(self.marker, 4096)
        except BlockingIOError:
            return None
        except OSError:
            return None
        if not data:
            return None
        self.marker_buffer += data
        if b"\n" not in self.marker_buffer:
            return None
        line, _, self.marker_buffer = self.marker_buffer.partition(b"\n")
        try:
            status, _, encoded = line.decode("ascii").partition(" ")
            directory = base64.b64decode(encoded).decode("utf-8", "replace")
            return int(status), directory
        except (ValueError, UnicodeDecodeError):
            return 0, ""

    def _wait_marker(self, timeout):
        ready, _, _ = select.select([self.marker], [], [], max(0.0, timeout))
        if ready:
            return self._read_marker()
        return None

    def _drain(self, grace):
        """Output already on the terminal: what a finished command wrote before it ended."""
        data = self._read_terminal()
        end = time.monotonic() + grace
        while time.monotonic() < end:
            ready, _, _ = select.select(
                [self.fd], [], [], max(0.0, end - time.monotonic())
            )
            if not ready:
                break
            more = self._read_terminal()
            if not more:
                break
            data += more
        return data

    def victims(self):
        """In the guest, where this helper is the first process: every other process, so
        that nothing the shell started survives a reset, not even a process that left its
        session. Anywhere else (a test on a host): only the processes of the shell's session.
        """
        found = []
        for name in os.listdir("/proc"):
            if not name.isdigit() or int(name) in (1, os.getpid()):
                continue
            if os.getpid() != 1:
                try:
                    with open("/proc/{}/stat".format(name), "rb") as handle:
                        fields = handle.read().rsplit(b")", 1)[1].split()
                    if self.pid is None or int(fields[3]) != self.pid:
                        continue
                except (OSError, IndexError, ValueError):
                    continue
            found.append(int(name))
        return found

    def kill_everything(self):
        """Every process of the shell, and in the guest every process but this one."""
        for _attempt in range(5):
            victims = self.victims()
            if not victims:
                break
            for pid in victims:
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
            time.sleep(0.05)
            self.reap()
        if self.fd is not None:
            for descriptor in (self.fd, self.marker):
                try:
                    os.close(descriptor)
                except OSError:
                    pass
        self.pid = self.fd = self.marker = None
        self.running = False
        self.started = False

    def run(self, request, emit):
        """One ``terminal`` call. ``emit`` streams the head of the output as it arrives."""
        config = self.config
        began = time.monotonic()
        command = request.get("command")
        if not isinstance(command, str):
            return refusal(TEXT_PARAMETER, "command", began)
        is_input = bool(request.get("is_input"))
        timeout = clamp_timeout(request.get("timeout"), config)
        notes = []
        operation = "command"
        if request.get("reset"):
            operation = "reset"
            self.kill_everything()
            self.start()
            notes.append("[the shell was reset; the workspace is unchanged]")
            if not command.strip():
                return terminal_result(
                    "",
                    notes,
                    None,
                    self.config["workspace"],
                    began,
                    Collector(1),
                    operation,
                )
        elif not self.started or not self.alive():
            self.kill_everything()
            self.start()

        if is_input:
            operation = "input"
            if not self.running:
                return terminal_result(
                    "",
                    [TEXT_NOTHING_RUNNING],
                    None,
                    None,
                    began,
                    Collector(1),
                    operation,
                )
            if command in CONTROL_KEYS:
                self._type(CONTROL_KEYS[command])
            elif command:
                self._type(command.encode("utf-8") + b"\n")
        elif command.strip():
            if self.running:
                return terminal_result(
                    "", [TEXT_STILL_RUNNING], None, None, began, Collector(1), operation
                )
            script = os.path.join(config["tmp"], ".pd-command")
            write_private(script, command.encode("utf-8") + b"\n")
            self._type(b". " + script.encode("utf-8") + b"\n")
            self.running = True
        elif not self.running:
            return terminal_result(
                "", [TEXT_NOTHING_TO_READ], None, None, began, Collector(1), operation
            )

        collector = Collector(config["max_output_chars"])
        cleaner = Cleaner()
        no_output = config["no_output_seconds"]
        deadline = began + timeout
        last_output = time.monotonic()
        finished = None
        shell_gone = False
        while True:
            now = time.monotonic()
            if now >= deadline:
                notes.append(
                    "[still running after the call's timeout of {} s]".format(
                        format_seconds(timeout)
                    )
                )
                break
            if now - last_output >= no_output:
                notes.append(
                    "[still running after {} s without new output]".format(
                        format_seconds(no_output)
                    )
                )
                break
            wait = min(deadline - now, no_output - (now - last_output), 1.0)
            ready, _, _ = select.select([self.fd, self.marker], [], [], max(0.0, wait))
            if self.marker in ready:
                finished = self._read_marker()
                if finished is not None:
                    tail = self._drain(0.05)
                    emit(collector.take(cleaner.feed(tail)))
                    break
            if self.fd in ready:
                data = self._read_terminal()
                if data:
                    last_output = time.monotonic()
                    emit(collector.take(cleaner.feed(data)))
                elif not self.alive():
                    shell_gone = True
                    break
            if not ready and not self.alive():
                shell_gone = True
                break
        emit(collector.take(cleaner.feed(b"", final=True)))

        exit_code = None
        directory = None
        if shell_gone:
            self.alive()
            exit_code = decode_status(self.exit_status)
            self.kill_everything()
            self.start()
            directory = self.config["workspace"]
            notes.append("[the shell exited; a new shell was started]")
        elif finished is not None:
            self.running = False
            exit_code, directory = finished
        return terminal_result(
            collector.view(), notes, exit_code, directory, began, collector, operation
        )


def decode_status(status):
    if status is None:
        return None
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return None


def shell_quote(text):
    return "'" + text.replace("'", "'\"'\"'") + "'"


def clamp_timeout(value, config):
    default = config["call_timeout_seconds"]
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return float(default)
    return float(min(max(value, 1), config["max_call_timeout_seconds"]))


def format_seconds(value):
    value = float(value)
    return str(int(value)) if value == int(value) else "{:.1f}".format(value)


def terminal_result(view, notes, exit_code, directory, began, collector, operation):
    duration = time.monotonic() - began
    facts = list(notes)
    if exit_code is not None:
        facts.insert(0, "[exit code: {}]".format(exit_code))
        if directory:
            facts.insert(1, "[working directory: {}]".format(directory))
        facts.append("[duration: {:.1f} s]".format(duration))
    line = " ".join(facts)
    text = view
    if line:
        text = (
            view + ("\n" if view and not view.endswith("\n") else "") + line
        ).lstrip("\n")
    return {
        "type": "result",
        "outcome": "ok",
        "operation": operation,
        "text": text,
        "rest": collector.rest() if collector.total else "",
        "exit_code": exit_code,
        "still_running": exit_code is None and bool(notes) and "still running" in line,
        "output_chars": collector.total,
        "truncated": bool(collector.omitted),
        "duration_ms": int(duration * 1000),
    }


def refusal(text, operation, began):
    return {
        "type": "result",
        "outcome": "refused",
        "operation": operation,
        "text": text,
        "rest": "",
        "exit_code": None,
        "still_running": False,
        "output_chars": 0,
        "truncated": False,
        "duration_ms": int((time.monotonic() - began) * 1000),
    }


def write_private(path, data):
    descriptor = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)


# -- the relays: network (phase 2b) and git (phase 2c) ----------------------------------------


def pump(source, target):
    """Bytes one way until the source ends; then the target hears the end."""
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
    """One connection of a program in the guest, carried to the session's own socket."""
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


def relay_main(port, path):
    """Listen on the guest's loopback only, where HTTPS_PROXY (or git's ``insteadOf``)
    points, and pass every connection to the socket that the sandbox service mounted for this
    session. It adds nothing and decides nothing: the proxy behind that socket does."""
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind(("127.0.0.1", port))
    server.listen(64)
    while True:
        client, _address = server.accept()
        worker = threading.Thread(target=bridge, args=(client, path))
        worker.daemon = True
        worker.start()


class Relay:
    """A relay process of a session with network or git, to the session's own socket.
    Killing it only loses that way out until the next call, which starts it again (and so
    does ``reset``)."""

    def __init__(self, config):
        self.port = config["port"]
        self.path = config["socket"]
        self.pid = None

    def alive(self):
        if self.pid is None:
            return False
        try:
            pid, _status = os.waitpid(self.pid, os.WNOHANG)
        except ChildProcessError:  # the helper's own reaping collected it
            self.pid = None
            return False
        if pid == self.pid:
            self.pid = None
            return False
        return True

    def ensure(self):
        if self.alive():
            return
        pid = os.fork()
        if pid == 0:  # the relay
            try:
                os.setsid()
                null = os.open(os.devnull, os.O_RDWR)
                for descriptor in (0, 1, 2):
                    os.dup2(null, descriptor)
                os.closerange(3, 65536)
                # A peer that went away is an error to handle, never a signal that kills.
                signal.signal(signal.SIGPIPE, signal.SIG_IGN)
                relay_main(self.port, self.path)
            finally:
                os._exit(0)
        self.pid = pid


# -- the file editor -----------------------------------------------------------------------


class EditRefused(Exception):
    """A refusal of the file editor. Raised only with this module's fixed texts (whose
    placeholders take numbers), so its text is what the model is meant to read."""


class Editor:
    def __init__(self, config):
        self.config = config
        self.root = os.path.realpath(config["workspace"])

    def resolve(self, path, must_exist=True):
        """The real path inside the workspace, resolved here in the guest, or a refusal."""
        if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
            raise EditRefused(TEXT_PATH)
        real = os.path.realpath(path)
        if real != self.root and not real.startswith(self.root + os.sep):
            raise EditRefused(TEXT_PATH)
        if must_exist and not os.path.lexists(real):
            raise EditRefused(TEXT_MISSING)
        return real

    def read_text(self, real, limit=None):
        if not os.path.isfile(real):
            raise EditRefused(TEXT_NOT_FILE)
        size = os.path.getsize(real)
        if limit is not None and size > limit:
            raise EditRefused(TEXT_TOO_LARGE)
        with open(real, "rb") as handle:
            data = handle.read() if limit is None else handle.read(limit + 1)
        if b"\x00" in data[:8192]:
            raise EditRefused(TEXT_BINARY)
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise EditRefused(TEXT_BINARY)

    def write_atomic(self, real, text):
        """The file is its old content or its new content, whatever happens (INV-COD-07)."""
        data = text.encode("utf-8")
        if len(data) > self.config["max_edit_bytes"]:
            raise EditRefused(TEXT_TOO_LARGE)
        directory, name = os.path.split(real)
        mode = None
        try:
            mode = os.stat(real).st_mode & 0o7777
        except FileNotFoundError:
            pass
        temporary = os.path.join(
            directory, ".{}.pd-edit-{}".format(name[:64], os.urandom(4).hex())
        )
        descriptor = os.open(
            temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644
        )
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            if mode is not None:
                os.chmod(temporary, mode)
            os.replace(temporary, real)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def run(self, request):
        began = time.monotonic()
        command = request.get("command")
        operation = command if isinstance(command, str) else "view"
        try:
            if command not in ("view",) + EDIT_COMMANDS and command != "restore":
                raise EditRefused(TEXT_PARAMETER)
            if command != "view" and self.config["mode"] != "build":
                raise EditRefused(TEXT_PLAN)
            handler = getattr(self, "do_" + command)
            result = handler(request)
        except EditRefused as refused:
            return refusal(str(refused), operation, began)
        except OSError as error:
            text = TEXT_PLAN if error.errno == errno.EROFS else TEXT_FAILED
            return refusal(text, operation, began)
        result.setdefault("type", "result")
        result.setdefault("outcome", "ok")
        result["operation"] = "undo_edit" if command == "restore" else command
        result.setdefault("rest", "")
        result.setdefault("exit_code", None)
        result.setdefault("still_running", False)
        result["duration_ms"] = int((time.monotonic() - began) * 1000)
        return result

    def shown(self, text):
        view, total, truncated = cap_text(text, self.config["max_output_chars"])
        return {"text": view, "output_chars": total, "truncated": truncated}

    def edited(self, path, before, after, text):
        diff = "".join(
            difflib.unified_diff(
                (before or "").splitlines(True),
                (after or "").splitlines(True),
                fromfile="a" + path,
                tofile="b" + path,
            )
        )
        diff, _total, _truncated = cap_text(diff, self.config["max_output_chars"])
        result = self.shown(text)
        result["edit"] = {"path": path, "diff": diff}
        return result

    # view -------------------------------------------------------------------------------

    def do_view(self, request):
        path = request.get("path")
        real = self.resolve(path)
        if os.path.isdir(real):
            return self.shown(self.listing(real, path))
        if not os.path.isfile(real):
            raise EditRefused(TEXT_NOT_FILE)
        start, end = 1, None
        view_range = request.get("view_range")
        if view_range is not None:
            if (
                not isinstance(view_range, list)
                or len(view_range) != 2
                or not all(
                    isinstance(item, int) and not isinstance(item, bool)
                    for item in view_range
                )
            ):
                raise EditRefused(TEXT_PARAMETER)
            start, end = view_range
            if end == -1:
                end = None
        limit = self.config["max_output_chars"]
        numbered, size, count, cut = [], 0, 0, None
        decoder = codecs.getincrementaldecoder("utf-8")("strict")
        # Line by line, so that a file of any size is counted without being held whole.
        with open(real, "rb") as handle:
            if b"\x00" in handle.read(8192):
                raise EditRefused(TEXT_BINARY)
            handle.seek(0)
            try:
                for raw in handle:
                    line = decoder.decode(raw)
                    count += 1
                    if count < start or (end is not None and count > end) or cut:
                        continue
                    if line.endswith("\n"):
                        line = line[:-1]
                    if line.endswith("\r"):
                        line = line[:-1]
                    entry = "{:6}\t{}\n".format(count, line)
                    if size + len(entry) > limit:
                        cut = count
                        continue
                    numbered.append(entry)
                    size += len(entry)
                decoder.decode(b"", True)
            except UnicodeDecodeError:
                raise EditRefused(TEXT_BINARY)
        if (
            start < 1
            or start > max(count, 1)
            or (end is not None and (end < start or end > count))
        ):
            raise EditRefused(TEXT_LINE.format(count=count))
        text = "".join(numbered)
        if cut:
            text += (
                "[the file has {:,} lines; the view stopped before line {:,}: use "
                "view_range to see the rest]\n".format(count, cut)
            )
        return {"text": text, "output_chars": size, "truncated": bool(cut)}

    def listing(self, real, shown):
        entries = []
        base = shown.rstrip("/") or "/"
        for depth_one in sorted(os.listdir(real)):
            if depth_one.startswith("."):
                continue
            first = os.path.join(real, depth_one)
            directory = os.path.isdir(first) and not os.path.islink(first)
            entries.append(
                base.rstrip("/") + "/" + depth_one + ("/" if directory else "")
            )
            if directory:
                try:
                    children = sorted(os.listdir(first))
                except OSError:
                    children = []
                for depth_two in children:
                    if depth_two.startswith("."):
                        continue
                    second = os.path.join(first, depth_two)
                    entries.append(
                        base.rstrip("/")
                        + "/"
                        + depth_one
                        + "/"
                        + depth_two
                        + (
                            "/"
                            if os.path.isdir(second) and not os.path.islink(second)
                            else ""
                        )
                    )
            if len(entries) >= DIRECTORY_ENTRIES:
                entries = entries[:DIRECTORY_ENTRIES]
                entries.append(
                    "[the listing stopped at {:,} entries]".format(DIRECTORY_ENTRIES)
                )
                break
        return "\n".join(entries) + ("\n" if entries else "")

    # changes ----------------------------------------------------------------------------

    def snippet(self, text, first, last):
        lines = text.split("\n")
        if len(lines) > 1 and lines[-1] == "":
            lines.pop()
        low = max(1, first - CONTEXT_LINES)
        high = min(len(lines), last + CONTEXT_LINES)
        return "".join(
            "{:6}\t{}\n".format(number, lines[number - 1])
            for number in range(low, high + 1)
        )

    def do_create(self, request):
        path = request.get("path")
        file_text = request.get("file_text")
        if not isinstance(file_text, str):
            raise EditRefused(TEXT_PARAMETER)
        real = self.resolve(path, must_exist=False)
        if os.path.lexists(real):
            raise EditRefused(TEXT_EXISTS)
        if len(file_text.encode("utf-8")) > self.config["max_edit_bytes"]:
            raise EditRefused(TEXT_TOO_LARGE)
        parent = os.path.dirname(real)
        os.makedirs(parent, exist_ok=True)
        if (
            self.resolve(parent) != parent
        ):  # a parent made through a link that leads out
            raise EditRefused(TEXT_PATH)
        self.write_atomic(real, file_text)
        result = self.edited(
            path, None, file_text, "The file {} was created.\n".format(path)
        )
        result["previous"] = {"absent": True}
        return result

    def do_str_replace(self, request):
        path = request.get("path")
        old, new = request.get("old_str"), request.get("new_str", "")
        if not isinstance(old, str) or not isinstance(new, str):
            raise EditRefused(TEXT_PARAMETER)
        real = self.resolve(path)
        text = self.read_text(real, self.config["max_edit_bytes"])
        count = text.count(old) if old else 0
        if count == 0:
            raise EditRefused(TEXT_NOT_FOUND)
        if count > 1:
            lines, index = [], text.find(old)
            while index >= 0 and len(lines) < 20:
                lines.append(text.count("\n", 0, index) + 1)
                index = text.find(old, index + 1)
            raise EditRefused(
                TEXT_SEVERAL.format(count=count, lines=", ".join(str(n) for n in lines))
            )
        index = text.find(old)
        updated = text[:index] + new + text[index + len(old) :]
        self.write_atomic(real, updated)
        first = text.count("\n", 0, index) + 1
        last = first + new.count("\n")
        result = self.edited(path, text, updated, self.snippet(updated, first, last))
        result["previous"] = {"absent": False, "data": encode(text)}
        return result

    def do_insert(self, request):
        path = request.get("path")
        new, line = request.get("new_str"), request.get("insert_line")
        if (
            not isinstance(new, str)
            or not isinstance(line, int)
            or isinstance(line, bool)
        ):
            raise EditRefused(TEXT_PARAMETER)
        real = self.resolve(path)
        text = self.read_text(real, self.config["max_edit_bytes"])
        lines = text.split("\n")
        trailing = bool(lines) and lines[-1] == ""
        if trailing:
            lines.pop()
        if line < 0 or line > len(lines):
            raise EditRefused(TEXT_LINE.format(count=len(lines)))
        added = new.split("\n")
        if added and added[-1] == "" and new:
            added.pop()
        updated_lines = lines[:line] + added + lines[line:]
        updated = "\n".join(updated_lines) + ("\n" if trailing or not lines else "")
        self.write_atomic(real, updated)
        result = self.edited(
            path,
            text,
            updated,
            self.snippet(updated, line + 1, line + max(len(added), 1)),
        )
        result["previous"] = {"absent": False, "data": encode(text)}
        return result

    def do_undo_edit(self, request):
        # The history lives with the host; it sends the content back as ``restore``.
        raise EditRefused(TEXT_PARAMETER)

    def do_restore(self, request):
        path = request.get("path")
        previous = request.get("previous")
        if not isinstance(previous, dict):
            raise EditRefused(TEXT_PARAMETER)
        real = self.resolve(path, must_exist=False)
        before = None
        if os.path.lexists(real):
            if not os.path.isfile(real):
                raise EditRefused(TEXT_NOT_FILE)
            try:
                before = self.read_text(real, self.config["max_edit_bytes"])
            except EditRefused:
                before = None
        if previous.get("absent"):
            if os.path.lexists(real):
                os.unlink(real)
            after = None
            text = "The creation of {} was undone: the file no longer exists.\n".format(
                path
            )
        else:
            after = decode(previous.get("data"))
            parent = os.path.dirname(real)
            os.makedirs(parent, exist_ok=True)
            self.write_atomic(real, after)
            text = "The last edit of {} was undone.\n".format(path)
        return self.edited(path, before, after, text)


def encode(text):
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def decode(data):
    if not isinstance(data, str):
        raise EditRefused(TEXT_PARAMETER)
    try:
        return base64.b64decode(data.encode("ascii"), validate=True).decode("utf-8")
    except (ValueError, UnicodeDecodeError):
        raise EditRefused(TEXT_PARAMETER)


# -- the loop ------------------------------------------------------------------------------


def read_requests(buffer):
    """Complete lines from standard input; the host never sends more than one at a time."""
    try:
        data = os.read(0, 1 << 20)
    except InterruptedError:
        return buffer, []
    if not data:
        raise SystemExit(0)
    buffer += data
    lines = buffer.split(b"\n")
    return lines[-1], [line for line in lines[:-1] if line.strip()]


def main(config):
    # Nothing in the guest may write to the service's side of standard error.
    null = os.open(os.devnull, os.O_WRONLY)
    os.dup2(null, 2)
    os.close(null)
    os.umask(0o022)
    for directory in (config["tmp"], config["env"].get("HOME", config["tmp"])):
        try:
            os.makedirs(directory, mode=0o700, exist_ok=True)
        except OSError:
            pass
    signal.signal(signal.SIGCHLD, signal.SIG_DFL)
    shell = Shell(config)
    editor = Editor(config)
    # The egress relay (phase 2b) and the git relay (phase 2c), each to its own socket.
    relays = [
        Relay(config[name]) for name in ("relay", "git_relay") if config.get(name)
    ]

    def ensure_relays():
        for relay in relays:
            relay.ensure()

    if relays:
        # A reset kills every process but this one: the relays come back with the new shell.
        shell.on_start = ensure_relays
    shell.start()
    send({"type": "ready"})
    buffer = b""
    while True:
        buffer, lines = read_requests(buffer)
        for line in lines:
            try:
                request = json.loads(line.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                continue
            if not isinstance(request, dict):
                continue
            ident = request.get("id")

            def emit(text, ident=ident):
                if text:
                    send({"type": "output", "id": ident, "data": text})

            op = request.get("op")
            if op == "terminal":
                ensure_relays()
                result = shell.run(request, emit)
            elif op == "file_editor":
                result = editor.run(request)
            else:
                result = refusal(TEXT_PARAMETER, "command", time.monotonic())
            result["id"] = ident
            send(result)
            shell.reap()


# The program that the sandbox starts: it reads this module's source and the configuration,
# as one length-prefixed JSON message, from standard input, and runs it.
BOOTSTRAP = """
import json, os
size = b''
while not size.endswith(b'\\n'):
    byte = os.read(0, 1)
    if not byte:
        raise SystemExit(70)
    size += byte
size = int(size)
data = b''
while len(data) < size:
    chunk = os.read(0, size - len(data))
    if not chunk:
        raise SystemExit(70)
    data += chunk
message = json.loads(data.decode('utf-8'))
namespace = {'__name__': 'pd_coding_helper'}
exec(compile(message['source'], 'pd_coding_helper', 'exec'), namespace)
namespace['main'](message['config'])
"""


def bootstrap_message(source, config):
    """The first bytes the host writes to the sandbox's standard input."""
    data = json.dumps({"source": source, "config": config}).encode("utf-8")
    return str(len(data)).encode("ascii") + b"\n" + data


if __name__ == "__main__" and len(sys.argv) > 1:  # pragma: no cover - manual runs only
    main(json.loads(sys.argv[1]))
