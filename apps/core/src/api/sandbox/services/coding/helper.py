"""The guest helper of a coding session (spec 016, contracts/coding-tools.md).

This program runs INSIDE the session's gVisor sandbox as its first process; the sandbox
service never imports it into its own process. The service sends its source, with the
session's configuration, as the first message on the sandbox's standard input (see
``BOOTSTRAP``), so that an environment needs nothing but a Python interpreter (3.8 or later)
and the helper never has to be mounted into the guest.

It keeps one bash process on a terminal for the ``terminal`` tool, one more for each command
that runs in the background, and does every path operation of the ``file_editor`` tool itself,
inside the guest, so that the host never opens, lists or follows a path that the guest controls
(INV-COD-03). It speaks JSON lines: one
request per line on standard input, and for each request zero or more ``output`` messages
and then one ``result`` on standard output (one for each call, when calls run at the same
time). Everything it returns is data for the host to bound and check; nothing it says is
trusted.

Only the standard library, and nothing newer than Python 3.8.
"""

import base64
import codecs
import copy
import difflib
import errno
import fcntl
import functools
import itertools
import json
import os
import pty
import re
import select
import shutil
import signal
import socket
import struct
import subprocess  # nosec B404 - starts the check of the work, in the guest
import sys
import tempfile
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
TEXT_EMPTY_FILE = "[the file is empty]"
TEXT_EMPTY_FOLDER = "[no entries; hidden ones are not listed]"
TEXT_SILENT = "[still running after {} s without new output]"
TEXT_TIMEOUT = "[still running after the call's timeout of {} s]"
TEXT_LONGEST = "[still running after {} s, the longest timeout of a call]"
TEXT_NOT_RUN = (
    "[this command was not run: {} commands run in the background, which is the most; wait for "
    "one with its background_id and an empty command, or stop it with reset]"
)
TEXT_MEANWHILE = (
    "[an empty command waits for it and reads more output, C-c with is_input interrupts it; "
    "another command moves it to the background]"
)
TEXT_MEANWHILE_BESIDE = "[it goes on as background command {}]"
# How to deal with a command in the background, told where its number is: a model does not come
# back to the tool's description for it.
TEXT_HOW = (
    "; to wait for its end and read its new output: background_id {0} with an empty command and "
    "a timeout; to stop it: background_id {0} with reset{1}]"
)
TEXT_STARTED = "[background command {0} runs" + TEXT_HOW
TEXT_MOVED = (
    "[the command before this one still runs after {2} s and goes on as background command {0}"
    + TEXT_HOW
    + " [this is a new shell, with the directory and the variables from before that command]"
)
#: The answer to an approved command whose shell has been replaced since it was written
#: (INV-COD-27). Nothing is typed.
TEXT_KEPT_SHELL = (
    "This command was not run: the command before it kept its shell, so this one would run in "
    "a new one, with the directory and the variables from before that command. Make the call "
    "again if it still fits, from the folder that it needs."
)
TEXT_EXITED_SHELL = (
    "This command was not run: the shell that it was written for has exited. The new one "
    "stands in the workspace's top folder, without the variables that were set. Make the call "
    "again if it still fits, from the folder that it needs."
)
TEXT_BESIDE_ENDED = (
    "[background command {} ({}) has ended with exit code {} after {} s{}]"
)
TEXT_BESIDE_STOPPED = "[background command {} ({}) was stopped after {} s{}]"
TEXT_BESIDE_RUNNING = "[running in the background: {}]"
TEXT_BESIDE_UNKNOWN = "[there is no background command {}]"
TEXT_BESIDE_COMMAND = (
    "[this command was not run: with background_id the command is empty, also with reset, or "
    "input with is_input]"
)
TEXT_EARLIER = (
    "[the command before this one has ended with exit code {} after {} s; its last "
    "output:]"
)
TEXT_EARLIER_SILENT = (
    "[the command before this one has ended with exit code {} after {} s]"
)
TEXT_THIS = "[the output of this command:]"
TEXT_INPUT_LATE = "[the command had ended already; the input was not sent]"
TEXT_NOTHING_RUNNING = "[no command is running; the input was not sent]"
TEXT_NOTHING_TO_READ = "[no command is running]"
TEXT_NEW_SHELL = "[the shell exited; a new shell was started]"
TEXT_STOPPED = "[stopped {}: it ran beside other calls; send it alone to let it go on]"

CONTROL_KEYS = {"C-c": b"\x03", "C-d": b"\x04", "C-z": b"\x1a"}
# How long the call that starts a background command stays with it: one that fails at once, or
# says at once where it listens, is told in the same answer.
FIRST_SECONDS = 2.0
# How many background commands that have ended can still be asked for.
KEPT_ENDS = 16
# How much of its text names a background command in the answers of other calls.
NAME_CHARS = 72
# Where the shell reports the end of a command. Scripts take the low descriptors for
# themselves (``exec 3>&1``), and bash those from 10 on, in order.
MARKER_FD = 198
# How long the output of a command may take to come after its end was reported.
LATE_SECONDS = 0.05
# How long a command that is told to end may take before it is killed.
STOP_SECONDS = 1.0
EDIT_COMMANDS = ("create", "str_replace", "insert", "undo_edit")
# What a repository tells agents (INV-COD-48): the first of these that has a text.
GUIDE_FILES = ("AGENTS.md", "CLAUDE.md")
# The skills that a repository offers (INV-COD-52): each folder with a SKILL.md under one of
# these, at the top of the workspace or of the one folder that an archive was packed as.
SKILL_FOLDERS = (".claude/skills", ".agents/skills")
SKILL_FILE = "SKILL.md"
MOST_SKILLS = 50
# How much of a SKILL.md is read for its name and what it is for.
SKILL_HEAD_BYTES = 16 * 1024
SKILL_DESCRIPTION_CHARS = 1024
SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
# How many of a skill's other files are named with it.
SKILL_OTHER_FILES = 20
# Room in the answer for what Core says around a skill's text.
SKILL_FRAME_CHARS = 2000
TEXT_NO_SKILL = "There is no skill named {}. The skills of the workspace are: {}."
TEXT_NO_SKILLS = "The workspace has no skills."
# One ``name: value`` line of the block at the top of a SKILL.md.
SKILL_FIELD = re.compile(r"([A-Za-z][A-Za-z0-9_-]*):(?:[ \t]+(.*))?")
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


def omission_line(count, record=None):
    where = record.where() if record else ""
    return "\n[... {:,} characters omitted{} ...]\n".format(count, where)


class Record:
    """The whole output of one command, in a file that the agent can search (INV-COD-45)."""

    def __init__(self, path, limit):
        self.path, self.limit = path, limit
        self.size = 0
        self.cut = False
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        self.descriptor = os.open(path, flags, 0o600)

    @property
    def closed(self):
        return self.descriptor is None

    def write(self, text):
        if self.closed or self.cut or not text:
            return
        data = text.encode("utf-8", "replace")
        if len(data) > self.limit - self.size:
            self.cut = True
            # Whole characters only: the editor shows no file that ends within one.
            data = data[: self.limit - self.size].decode("utf-8", "ignore").encode()
        try:
            while data:
                written = os.write(self.descriptor, data)
                self.size += written
                data = data[written:]
        except OSError:  # no room is left in /tmp
            self.cut = True

    def close(self):
        if not self.closed:
            os.close(self.descriptor)
            self.descriptor = None

    def remove(self):
        try:
            os.unlink(self.path)
        except OSError:
            pass
        self.path = None

    def where(self):
        """What a line about the output adds: where all of it is, or as much as was kept."""
        if self.path is None:  # it made room for another
            return ""
        what = "the beginning of the output" if self.cut else "the whole output"
        return "; {} is in {}".format(what, self.path)


class Records:
    """The outputs that an answer cannot hold whole, in files of the session's own ``/tmp``:
    never in the workspace, whose files can reach a commit, and gone with the session. A file
    has its limit and so have all together, for which the oldest makes room."""

    def __init__(self, config):
        self.directory = os.path.join(config["tmp"], "pd-output")
        self.file_bytes = config["output_file_bytes"]
        self.all_bytes = config["output_files_bytes"]
        self.numbers = itertools.count(1)
        self.kept = []  # the oldest first

    def begin(self, text=""):
        """A new file that begins with ``text``; None when there is no room for one."""
        # A file that is still written to counts with all that it may become.
        while self.all_bytes - self.file_bytes < sum(
            record.size if record.closed else self.file_bytes for record in self.kept
        ):
            oldest = next((record for record in self.kept if record.closed), None)
            if oldest is None:
                return None
            self.kept.remove(oldest)
            oldest.remove()
        path = os.path.join(self.directory, "{}.txt".format(next(self.numbers)))
        try:
            os.makedirs(self.directory, mode=0o700, exist_ok=True)
            record = Record(path, self.file_bytes)
        except OSError:
            return None
        self.kept.append(record)
        record.write(text)
        return record


class Collector:
    """The output of one call as the model sees it: head and tail kept, the rest counted.

    ``take`` returns the part of a chunk that belongs to the head, which is streamed as it
    arrives; whatever comes after the head is kept in a bounded tail.
    """

    def __init__(self, limit, first="", cut=False, save=None):
        """``first`` is what the view begins with; it takes its part of the limit, and leaves at
        least half. ``cut`` says that something was left out of it already. ``save`` gets the
        whole output so far before the first character of it is left out, and returns the
        record that has it."""
        room = max(limit - len(first), limit // 2)
        self.head_limit = room // 2
        self.tail_limit = room - self.head_limit
        self.head = [first]
        self.head_size = 0
        self.tail = ""
        self.total = len(first)
        self.omitted = 0
        self.cut = cut
        self.save = save
        self.record = None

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
                if not self.omitted:
                    self.keep()
                cut = len(self.tail) - self.tail_limit
                self.omitted += cut
                self.tail = self.tail[cut:]
        return streamed

    def keep(self):
        """Save the output, all of which is still here."""
        if self.save is not None and self.record is None:
            self.record = self.save("".join(self.head[1:]) + self.tail)

    def view(self):
        head = "".join(self.head)
        if self.omitted:
            return head + omission_line(self.omitted, self.record) + self.tail
        return head + self.tail

    def shorter(self, limit):
        """The view with a smaller limit."""
        if self.total <= limit:
            return self.view()
        if not self.omitted:
            self.keep()
        kept, half = "".join(self.head) + self.tail, limit // 2
        omitted = omission_line(self.total - 2 * half, self.record)
        return kept[:half] + omitted + kept[-half:]

    def rest(self):
        """What the stream has not had yet: the omission line and the tail."""
        if self.omitted:
            return omission_line(self.omitted, self.record) + self.tail
        return self.tail


def cap_text(text, limit):
    """A text capped like the model's view of output (head and tail kept)."""
    collector = Collector(limit)
    collector.take(text)
    return collector.view(), collector.total, bool(collector.omitted)


#: The blanks before the share of the tests that pytest has run, which it puts at the right end of
#: a line of a wide terminal: most of what its progress lines take, and every later call pays for
#: them again. A match starts only where a run of blanks does, so that a long one is read once.
_PROGRESS_PADDING = re.compile(
    r"(?<![ \t])[ \t]{3,}(?=\[ *\d{1,3}%\][ \t]*(?:\n|\Z))"
)
#: What an end of a read may hold of such a share.
_SHARE_STARTED = re.compile(r"\[ *\d{0,3}(?:%(?:\][ \t]*)?)?\Z")


def progress_started(text):
    """Where the end of a read begins that may be the start of such a line: blanks, and so far of
    a share after them; the length of the text where it has no such end."""
    share = _SHARE_STARTED.search(text, max(0, len(text) - 16))
    end = share.start() if share else len(text)
    start = len(text[:end].rstrip(" \t"))
    return start if start < end else len(text)


class Cleaner:
    """Decodes terminal bytes to text without control sequences, across chunk boundaries, and
    without the padding of pytest's progress lines."""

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
        text = _ANSI.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
        if not final:  # read an end that may be padding with what comes next
            start = progress_started(text)
            self.pending, text = text[start:] + self.pending, text[:start]
        return _PROGRESS_PADDING.sub(" ", text)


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


def prepare_terminal(fd):
    """A terminal as the session's commands find it: its size, and no echo."""
    attributes = termios.tcgetattr(fd)
    attributes[3] &= ~(termios.ECHO | termios.ECHONL)
    termios.tcsetattr(fd, termios.TCSANOW, attributes)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 200, 0, 0))
    os.set_blocking(fd, False)


def processes():
    """Every living process by its number: its parent and its session."""
    found = {}
    for name in os.listdir("/proc"):
        if not name.isdigit():
            continue
        try:
            with open("/proc/{}/stat".format(name), "rb") as handle:
                fields = handle.read().rsplit(b")", 1)[1].split()
            if fields[0] != b"Z":
                found[int(name)] = int(fields[1]), int(fields[3])
        except (OSError, IndexError, ValueError):
            continue
    return found


def family(table, leader):
    """The processes of a shell: those of its session, and what descends from them."""
    own = {pid for pid, (_, session) in table.items() if leader and session == leader}
    while True:
        more = {pid for pid, (parent, _) in table.items() if parent in own} - own
        if not more:
            return own
        own |= more


class Background:
    """A command in the background (INV-COD-46): its number and the shell that runs it, and
    nothing else."""

    def __init__(self, number, shell):
        self.number, self.shell = number, shell
        self.news = None  # the text that the next answer begins to tell of it with
        self.stopped = False
        self.told = False  # its end

    def seconds(self):
        if self.shell.running:
            return time.monotonic() - self.shell.typed_at
        return self.shell.finish[1]

    def _file(self):
        return self.shell.record.where() if self.shell.record else ""

    def name(self):
        """The beginning and the end of its command, on one line: the number alone says nothing
        to a model that has made many calls since."""
        text = "".join(c for c in " ".join(self.shell.text.split()) if c.isprintable())
        if len(text) <= NAME_CHARS:
            return text
        half = (NAME_CHARS - 5) // 2
        return "{} ... {}".format(text[:half], text[-half:])

    def start(self):
        text, self.news = self.news, None
        return text.format(self.number, self._file(), int(self.seconds()))

    def end(self):
        took = format_seconds(round(self.seconds(), 1)), self._file()
        if self.stopped:
            return TEXT_BESIDE_STOPPED.format(self.number, self.name(), *took)
        exit_code = self.shell.finish[0]
        return TEXT_BESIDE_ENDED.format(self.number, self.name(), exit_code, *took)

    def facts(self):
        """What the service is told of it; ``call`` is the call that started the command."""
        running = self.shell.running
        return {
            "id": self.number,
            "call": self.shell.call,
            "state": ("running" if running else "stopped" if self.stopped else "ended"),
            "exit_code": None if running or self.stopped else self.shell.finish[0],
            "duration_ms": int(self.seconds() * 1000),
        }

    def stop(self):
        """End it, with every process of it."""
        self.news = None
        if self.shell.running:
            self.stopped = True
            self.shell.finish = None, self.seconds()
        self.shell.kill_everything()


class Shell:
    """One bash process on a terminal; it reports the end of each command on its own pipe.

    The ``terminal`` tool has one such shell. A command that the next one must not wait for goes
    on in the background, with the shell that runs it (``aside``), and the tool has a new shell,
    which starts as that command found the old one (INV-COD-46)."""

    def __init__(self, config):
        self.config = config
        self.records = Records(config)
        self.serials = itertools.count()
        self.statuses = {}  # how each shell that has exited ended, by its process
        self.beside = {}  # the background commands by their number
        self.newest = 0  # of these numbers
        self.aside = False
        self.script = self.state = None
        self.pid = None
        self.fd = None
        self.marker = None
        self.marker_buffer = b""
        self.number = 0  # of the command that was typed last
        self.typed_at = 0.0
        self.text = ""  # that was typed
        self.call = None  # that typed it
        self.record = None  # the file of its whole output, once there is one
        self.finish = None  # its exit code and its seconds, once it has ended
        self.running = False
        self.started = False
        self.on_start = None
        self.spared = frozenset  # the processes that a shell leaves alone when it ends
        self.forget()

    def forget(self):
        """Nothing is left to tell: no output and no end that an answer has not named."""
        self.heard = Collector(self.config["max_output_chars"], save=self._save)
        self.cleaner = Cleaner()
        self.ended = None  # exit code, directory, seconds, notes
        self.last_output = time.monotonic()

    def _save(self, text):
        """The record of the command's output, begun with ``text`` when there is none yet."""
        if self.record is None:
            self.record = self.records.begin(text)
        return self.record

    def _hear(self, data, final=False):
        """Take in what the terminal said. What a client is streamed of it."""
        text = self.cleaner.feed(data, final)
        if self.record is not None:
            self.record.write(text)
        return self.heard.take(text)

    # The end of a command: its number, its status and its directory, on a descriptor of its
    # own, never on the terminal, so that no output can be mistaken for it by accident. The
    # shell reads the same terminal as its commands, so text that came too late for a command
    # would be a command of its own: what the command left unread is dropped, and a line
    # without a number reports nothing (INV-COD-40). Neither a prompt that a command set
    # (conda's, a virtual environment's) nor the trace of these lines under ``set -x`` is
    # output of a command.
    # Before it reports the end, the shell writes down how it is now: what the shell that takes
    # its place starts with when the next command goes on in the background.
    PROMPT = (
        '{{ __pd_status=$?; PS1=; if [ -n "$__pd_number" ]; then '
        "while read -t 0; do IFS= read -r -t 1 __pd_unread || :; done; "
        "{{ printf 'cd -- %q\\n' \"$PWD\"; umask -p; declare -p; declare -f; declare -Fx; "
        'alias -p; shopt -p; set +o; }} >|"$__pd_state"; '
        'printf \'%s %s %s\\n\' "$__pd_number" "$__pd_status" '
        "\"$(printf '%s' \"$PWD\" | base64 | tr -d '\\n')\" >&{}; "
        "__pd_number=; fi; }} 2>/dev/null"
    ).format(MARKER_FD)

    def start(self, state=None):
        """Start the shell, as the one that wrote ``state`` was then."""
        serial = next(self.serials)
        self.script = os.path.join(self.config["tmp"], ".pd-command-{}".format(serial))
        self.state = os.path.join(self.config["tmp"], ".pd-state-{}".format(serial))
        read_end, write_end = os.pipe()
        pid, fd = pty.fork()
        if pid == 0:  # the shell
            try:
                os.close(read_end)
                if write_end != MARKER_FD:
                    os.dup2(write_end, MARKER_FD)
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
        self.number = 0
        self.statuses[pid] = None
        prepare_terminal(fd)
        os.set_blocking(read_end, False)
        setup = (
            (". {} 2>/dev/null; ".format(shell_quote(state)) if state else "")
            + "PS1=''; PS2=''; PS0=''; set +o history; unset HISTFILE; "
            "__pd_script=" + shell_quote(self.script) + "; __pd_number=0; "
            "__pd_state=" + shell_quote(self.state) + "; "
            "PROMPT_COMMAND=" + shell_quote(self.PROMPT) + "\n"
        )
        self.running = True  # the setup is the command with the number 0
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
            if pid in self.statuses:
                self.statuses[pid] = status

    def alive(self):
        if self.pid is None:
            return False
        self.reap()
        return self.statuses[self.pid] is None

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

    def _type_command(self, command, call=None):
        """Type a command and give it the next number. The number is set inside the word that
        names the script: as a line of its own it would change the ``$?`` that the command
        starts with."""
        if self.record is not None:
            self.record.close()
        self.record = self.finish = None
        self.call = call
        self.text = command
        self.number += 1
        write_private(self.script, command.encode("utf-8") + b"\n")
        line = '. "${{__pd_script:$((__pd_number={},0))}}"\n'.format(self.number)
        self._type(line.encode("ascii"))
        self.running = True
        self.typed_at = time.monotonic()

    def _read_marker(self):
        """The status and the directory of the running command, once it has reported its end.
        Whatever else is written there is not the end that is waited for."""
        try:
            self.marker_buffer += os.read(self.marker, 65536)
        except OSError:  # nothing to read now
            pass
        while b"\n" in self.marker_buffer:
            line, _, self.marker_buffer = self.marker_buffer.partition(b"\n")
            fields = line.split(b" ")
            if (
                self.running
                and len(fields) == 3
                and fields[0] == str(self.number).encode("ascii")
                and fields[1].isdigit()
            ):
                try:
                    directory = base64.b64decode(fields[2]).decode("utf-8", "replace")
                except ValueError:
                    directory = ""
                return int(fields[1]), directory
        return None

    def _take(self, emit=None):
        """Take what is new on the terminal, and see whether the running command has ended: by
        the end that it reported, or with the shell, in whose place a new one is started. True
        when anything was new."""
        gone = not self.alive()
        data = self._read_terminal()
        finished = self._read_marker()
        if finished is not None:
            data += self._drain(0.05)
        elif gone and self.running:
            finished = decode_status(self.statuses[self.pid]), None
        if data:
            self.last_output = time.monotonic()
            text = self._hear(data)
            if emit is not None:
                emit(text)
        if finished is not None:
            self.ended = [*finished, time.monotonic() - self.typed_at, []]
            self.finish = self.ended[0], self.ended[2]
            self.running = False
        if gone and self.aside:
            self.kill_everything()
        elif gone:
            if self.ended is None:  # there is no command to tell of
                self.ended = [None, None, None, []]
            self.ended[1] = self.config["workspace"]  # where the new shell starts
            self.ended[3].append(TEXT_NEW_SHELL)
            self.kill_everything()
            self.start()
        return bool(data or finished or gone)

    def _attend(self, wait, emit=None, until=None, target=None, group=()):
        """Take what comes on the terminals, those of a ``group`` and of the background commands
        too, within ``wait`` seconds; ``emit`` hears ``target``, by default this shell. True when
        ``until`` can be read, before anything is taken."""
        shells = [self, *group] + [
            command.shell
            for command in self.beside.values()
            if command.shell.pid is not None
        ]
        watched = [shell.fd for shell in shells] + [shell.marker for shell in shells]
        ready, _, _ = select.select(
            watched + ([] if until is None else [until]), [], [], wait
        )
        if until in ready:
            return True
        target = target or self
        taken = [shell._take(emit if shell is target else None) for shell in shells]
        if ready and not any(taken):
            time.sleep(0.1)  # a terminal that was closed can be read without end
        return False

    def listen(self, until):
        """Between two calls: go on taking what the terminal says until ``until`` can be read.
        A program whose terminal nobody reads stops at its next line, and a command would never
        end; and its end is seen when it comes, not when the model asks again."""
        # A shell can end without a word, while a process that it left holds the terminal.
        while not self._attend(1.0 if self.any_running() else None, until=until):
            pass

    def any_running(self):
        return self.running or any(
            command.shell.running for command in self.beside.values()
        )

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

    def victims(self, reset=False):
        """The processes that end with this shell. In the guest, where this helper is the first
        process: every other one, so that nothing that the shell started outlives it, not even
        a process that left its session; but what belongs to a background command, or carries
        its connections, ends only with a ``reset`` of the terminal. For a background command's
        own shell, and anywhere else than in the guest (a test on a host): the shell's own.
        """
        table = processes()
        found = family(table, self.pid)
        beside = set()
        for command in self.beside.values():
            beside |= family(table, command.shell.pid)
        if os.getpid() == 1 and not self.aside:
            found = set(table) - {1} - (set() if reset else beside | set(self.spared()))
        elif reset:
            found |= beside
        return found

    def kill_everything(self, reset=False):
        """Every process of the shell; with ``reset`` the background commands' too."""
        for _attempt in range(5):
            victims = self.victims(reset)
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
        self.statuses.pop(self.pid, None)
        self.pid = self.fd = self.marker = None
        self.running = False
        self.started = False
        for path in (self.script, self.state):
            try:
                os.unlink(path)
            except (OSError, TypeError):  # it has none yet
                pass
        if self.record is not None:
            self.record.close()
        if reset:
            for command in self.beside.values():
                command.stop()

    def run(self, request, emit):
        """One ``terminal`` call. ``emit`` streams the head of the output as it arrives.

        What the commands said and how they ended is looked at before anything is typed or
        refused, so that a command that ended while no call was waiting for it neither blocks
        the terminal nor lends its end to another (INV-COD-40)."""
        began = time.monotonic()
        command, number = request.get("command"), request.get("background_id")
        is_input, reset = bool(request.get("is_input")), bool(request.get("reset"))
        operation = "reset" if reset else "input" if is_input else "command"
        if not isinstance(command, str):
            return refusal(TEXT_PARAMETER, operation, began)
        notes = []
        if reset and number is None:
            self.kill_everything(reset=True)
            self.forget()
            self.start()
            notes.append("[the shell was reset; the workspace is unchanged]")
            if not command.strip():
                return self.tell(self._answer(operation, began, notes))
        elif self.started:
            self._attend(0)
            self.tidy()
        else:
            self.start()

        shell, beside = self, None
        if number is not None:
            beside = self.beside.get(number)
            if beside is None:
                unknown = TEXT_BESIDE_UNKNOWN.format(number)
                return self.tell(refusal(unknown, operation, began))
            if command.strip() and not is_input:
                return self.tell(refusal(TEXT_BESIDE_COMMAND, operation, began))
            shell = beside.shell
        elif not command.strip() and not is_input and self.quiet():
            # There is nothing to wait for but a command in the background.
            beside = next((c for c in self.newest_first() if c.shell.running), None)
            shell = beside.shell if beside else self

        if beside or is_input or not command.strip():  # for a command that runs already
            emit("".join(shell.heard.head))
            typed = command.encode("utf-8") + b"\n" if is_input and command else b""
            if reset:
                beside.stop()
            if shell.running:
                shell._type(CONTROL_KEYS.get(command, typed) if typed else typed)
            elif shell.ended is None or shell.ended[0] is None:
                nothing = TEXT_NOTHING_RUNNING if is_input else TEXT_NOTHING_TO_READ
                notes.append(beside.end() if beside else nothing)
            elif typed and not reset:
                notes.append(TEXT_INPUT_LATE)
        else:
            background = bool(request.get("background"))
            if (background or self.running) and self.full():
                most = TEXT_NOT_RUN.format(self.config["background_commands"])
                return self.tell(refusal(most, operation, began))
            if request.get("approved"):  # for the shell that its owner knew
                refused = self._not_where_written(operation, began)
                if refused:
                    return refused
            if background:
                return self._start_beside(request, operation, began, emit)
            if self.running:
                self._set_aside()
            first, cut = self._earlier()
            self.forget()
            limit = self.config["max_output_chars"]
            self.heard = Collector(limit, first, cut, save=self._save)
            emit(first)
            self._type_command(command, request.get("call"))

        asked = request.get("timeout")
        timeout = clamp_timeout(asked, self.config)
        # A call that gives a time is given it: its command may be silent for so long.
        patience = self.config["no_output_seconds"] if asked is None else float("inf")
        shell.last_output = time.monotonic()
        meanwhile = TEXT_MEANWHILE
        if beside:
            meanwhile = TEXT_MEANWHILE_BESIDE.format(beside.number)
        while shell.running:
            now = time.monotonic()
            if now - began >= timeout:
                fact = TEXT_LONGEST if (asked or 0) > timeout else TEXT_TIMEOUT
                notes += [fact.format(format_seconds(timeout)), meanwhile]
                break
            if now - shell.last_output >= patience:
                notes += [TEXT_SILENT.format(format_seconds(patience)), meanwhile]
                break
            wait = min(
                timeout - (now - began), patience - (now - shell.last_output), 1.0
            )
            self._attend(max(0.0, wait), emit, target=shell)
        emit(shell._hear(b"", final=True))
        return self.tell(shell._answer(operation, began, notes), about=beside)

    # -- the background (INV-COD-46)

    def quiet(self):
        """Whether this shell has neither a command that runs nor anything to tell."""
        return not self.running and self.ended is None and not self.heard.total

    def newest_first(self):
        return [self.beside[number] for number in sorted(self.beside, reverse=True)]

    def full(self, more=0):
        running = [c for c in self.beside.values() if c.shell.running]
        return len(running) >= self.config["background_commands"] + more

    def _aside(self):
        """A copy of this shell for a command in the background: its account is its own."""
        shell = copy.copy(self)
        shell.aside, shell.beside, shell.on_start = True, {}, None
        return shell

    def _add(self, shell, text):
        """``shell`` runs a command in the background, which ``text`` tells."""
        self.newest += 1
        command = self.beside[self.newest] = Background(self.newest, shell)
        command.news = text
        return command

    def _not_where_written(self, operation, began):
        """The answer to an approved command that would not run where it was written to run
        (INV-COD-27), or None: a command still holds the shell and would have to make way, the
        check of the work has moved one aside, or the shell has exited, and no answer has said
        so. Nothing is typed, and the model is told how the shell stands now."""
        if self.running:
            self._set_aside()
        unsaid = [c for c in self.beside.values() if c.news == TEXT_MOVED]
        exited = self.ended is not None and TEXT_NEW_SHELL in self.ended[3]
        if not unsaid and not exited:
            return None
        why = TEXT_EXITED_SHELL if exited else TEXT_KEPT_SHELL
        if exited:
            answer = self._answer(operation, began, [])
        else:
            answer = refusal("", operation, began)
        text = "\n".join(filter(None, [why, answer["text"]]))
        answer = dict(answer, outcome="refused", exit_code=None, text=text, rest=why)
        answer = self.tell(dict(answer, new_shell=True))
        for command in unsaid:
            command.news = None  # said, though ``tell`` names only what still runs
        return answer

    def _set_aside(self):
        """The running command goes on in the background, with the shell that runs it. This one
        starts as that command found it: in its directory, with its variables."""
        shell = self._aside()
        shell.heard.save = shell._save
        self.record = None
        self.forget()
        self.start(shell.state)
        self._add(shell, TEXT_MOVED)

    def _start_beside(self, request, operation, began, emit):
        """Start a command in the background, in a shell like this one."""
        shell = self._aside()
        shell.record = None
        shell.forget()
        shell.start(self.state)
        shell._type_command(request["command"], request.get("call"))
        shell.record = self.records.begin()
        command = self._add(shell, TEXT_STARTED)
        while shell.running and time.monotonic() - shell.typed_at < FIRST_SECONDS:
            self._attend(0.1, emit, target=shell)
        emit(shell._hear(b"", final=True))
        about = None if shell.running else command
        return self.tell(shell._answer(operation, began, []), about=about)

    def tidy(self):
        """The shell of a background command ends with it, unless it left something running;
        the ends that were told long ago are forgotten."""
        ended = [c for c in self.beside.values() if not c.shell.running]
        table = processes() if any(c.shell.pid for c in ended) else {}
        for command in ended:
            shell = command.shell
            if shell.pid and family(table, shell.pid) <= {shell.pid}:
                shell.kill_everything()
        for command in [c for c in ended if c.told and not c.shell.pid][:-KEPT_ENDS]:
            del self.beside[command.number]

    def tell(self, answer, about=None, running=True, news=True):
        """The answer with what there is to tell of the background commands: one that is new, an
        end once, with its exit code, and, with ``running``, the ones that run. ``about`` is the
        command that the answer is about, whose own facts it has already. ``news`` is off for
        a call behind others of its group: the first of them tells what is new."""
        lines, going, facts, moved = [], [], [], False
        for command in self.beside.values():
            if command.told:
                continue
            facts.append(command.facts())
            if command.shell.running:
                if command.news and news:
                    moved = moved or command.news == TEXT_MOVED
                    lines.append(command.start())
                elif command is not about:
                    name, seconds = command.name(), int(command.seconds())
                    going.append(
                        "{} ({}), for {} s".format(command.number, name, seconds)
                    )
            else:
                command.told = True
                if command is not about:
                    lines.append(command.end())
        if going and running:
            lines.append(TEXT_BESIDE_RUNNING.format("; ".join(going)))
        text = answer["text"]
        if lines:
            text += ("\n" if text and not text.endswith("\n") else "") + "\n".join(
                lines
            )
        if moved:  # this answer is where the model reads that its shell is a new one
            answer = dict(answer, new_shell=True)
        return dict(answer, text=text, background=facts)

    def run_together(self, calls, emit, done):
        """``terminal`` calls that only read, at the same time (INV-COD-44), each a place and its
        request; ``emit`` and ``done`` hear the place first. A command that a call of its own
        would leave running is stopped: nobody could wait for it."""
        if self.started:
            self._attend(0)
            self.tidy()
        else:
            self.start()
        if self.running and not self.full():
            # As for one call: what still runs goes on in the background. The host gives a group
            # the time of its longest call, so they cannot run one after another.
            self._set_aside()
        if self.running or len(calls) < 2:
            for place, request in calls:
                done(place, self.run(request, functools.partial(emit, place)))
            return
        began = time.monotonic()
        folder = tempfile.mkdtemp(prefix=".pd-", dir=self.config["tmp"])
        members = {
            place: Member(self, os.path.join(folder, str(place)), request, emit, place)
            for place, request in calls
        }
        first, cut = self._earlier()
        self.forget()
        next(iter(members.values())).begin(first, cut)
        self._type_command(self._group(members.values()))
        while self.running or members:
            closing = any(not member.running for member in members.values())
            wait = LATE_SECONDS if closing else 0.5
            self._attend(wait, group=members.values())
            for place, member in list(members.items()):
                if member.running and self.running:
                    member.stop_when_due()
                elif member.running:
                    member.lost(self.ended)
                elif member.is_over():
                    first_one = place == calls[0][0]
                    done(place, self.tell(member.answer(began), news=first_one))
                    del members[place]
        shutil.rmtree(folder, ignore_errors=True)
        # The end of the group itself is nobody's, but a shell that was lost is told once more.
        notes = self.ended[3]
        self.ended = [None, None, None, notes] if notes else None

    def _group(self, members):
        """The shell's own command for a group. Every member starts where the leading ``cd`` of
        those before it leads. The shell waits for them all; then it is where they would have
        left it one after another, and has the status of the last."""
        lines, moves = ["{ ( set -m"], []
        for number, member in enumerate(members):
            lines += [member.script_line(), "__pd_{}=$!".format(number)]
            if member.directory:
                moves.append(
                    "cd {} >/dev/null || :".format(shell_quote(member.directory))
                )
                lines.append(moves[-1])
        ends = ['"$__pd_{}"'.format(number) for number in range(len(members))]
        lines += ["wait {} )".format(" ".join(ends)), "__pd_status=$?"]
        return "\n".join([*lines, *moves, 'return "$__pd_status"; } 2>/dev/null'])

    def environment(self):
        """The variables that the next command would get, for the project's own tests. What the
        next command finds and is told stays as it was."""
        if self.started:
            self._take()
        else:
            self.start()
        if self.running:  # no room in the background: a copy of this shell says them
            beside = self._aside()
            beside.record = None
            beside.forget()
            beside.start(self.state)
            try:
                return beside.environment()
            finally:
                beside.kill_everything()
        ended, path = self.ended, os.path.join(self.config["tmp"], ".pd-environment")
        write_private(path, b"")
        self._type_command(
            "__pd_last=$?; env -0 > {}; (exit $__pd_last)".format(shell_quote(path))
        )
        until = time.monotonic() + 20
        while self.running and time.monotonic() < until:
            self._attend(0.5)
        self.ended = ended
        with open(path, "rb") as handle:
            entries = handle.read().split(b"\0")
        os.unlink(path)
        pairs = [
            os.fsdecode(entry).partition("=") for entry in entries if b"=" in entry
        ]
        return {name: value for name, _, value in pairs if name != "__pd_last"}

    def _earlier(self):
        """What the answer to a new command begins with, at most half of it: the end of the
        command before, when no answer has told it yet, and what was written since the last.
        """
        limit = self.config["max_output_chars"] // 2
        self._hear(b"", final=True)
        output, cut = self.heard.shorter(limit), self.heard.total > limit
        if self.ended is None:  # a process in the background may have written it
            return output, cut
        exit_code, _directory, seconds, notes = self.ended
        output, lines = output.strip("\n"), []
        if exit_code is not None:
            fact = TEXT_EARLIER if output else TEXT_EARLIER_SILENT
            lines.append(fact.format(exit_code, format_seconds(round(seconds, 1))))
        lines += ([output] if output else []) + notes + [TEXT_THIS]
        return "\n".join(lines) + "\n", cut

    def _answer(self, operation, began, notes):
        """The answer to a call: the output, then one line of facts."""
        heard, still_running = self.heard, self.running
        exit_code, directory, seconds, more = self.ended or (None, None, None, [])
        if still_running and not heard.omitted:
            heard.keep()  # its file holds what it wrote from the beginning
        self.forget()
        facts = []
        if exit_code is not None:
            facts.append("[exit code: {}]".format(exit_code))
            if directory and not self.aside:
                facts.append("[working directory: {}]".format(directory))
        facts += notes + more
        if exit_code is not None:
            facts.append("[duration: {:.1f} s]".format(seconds))
        text, line = heard.view(), " ".join(facts)
        if line:
            text = (
                text + ("\n" if text and not text.endswith("\n") else "") + line
            ).lstrip("\n")
        return {
            **({"new_shell": True} if TEXT_NEW_SHELL in more else {}),
            "type": "result",
            "outcome": "ok",
            "operation": operation,
            "text": text,
            "rest": heard.rest(),
            "exit_code": exit_code,
            "still_running": still_running,
            "output_chars": heard.total,
            "truncated": heard.cut or bool(heard.omitted),
            "duration_ms": int((time.monotonic() - began) * 1000),
        }


class Member(Shell):
    """One command of a group (INV-COD-44). It runs in a subshell of the session's shell, so with
    the shell's variables, functions and settings, in a process group and on a terminal of its
    own, and it is read like the shell itself."""

    SCRIPT = (
        "( __pd_at={path}\n"
        'trap \'__pd_status=$?; printf "1 %s %s\\n" "$__pd_status" '
        '"$(printf "%s" "$PWD" | base64 | tr -d "\\n")" >"$__pd_at.end"\' EXIT\n'
        'trap "exit {stopped}" TERM; echo "$BASHPID" >"$__pd_at.pid"\n'
        # A subshell forgets that its shell takes aliases.
        "shopt -s expand_aliases\n"
        '. "$__pd_at" <{terminal} >{terminal} 2>&1 {marker}>&- ) &'
    )

    def __init__(self, shell, path, request, emit, place):
        super().__init__(shell.config)
        self.records = shell.records
        self.emit = functools.partial(emit, place)
        self.path = path
        self.directory = request.get("directory")
        self.timeout = clamp_timeout(request.get("timeout"), self.config)
        self.patience = self.config["no_output_seconds"]
        if request.get("timeout") is not None:
            self.patience = float("inf")
        self.stopped = []
        write_private(path, request["command"].encode("utf-8") + b"\n")
        os.mkfifo(path + ".end", 0o600)
        # The helper holds both ends of the pipe and of the terminal, so that the command never
        # waits for a reader and nothing that it wrote last is lost.
        self.marker = os.open(path + ".end", os.O_RDWR | os.O_NONBLOCK)
        self.fd, self.far = os.openpty()
        prepare_terminal(self.fd)
        self.number, self.running, self.typed_at = 1, True, time.monotonic()

    def script_line(self):
        return self.SCRIPT.format(
            path=shell_quote(self.path),
            terminal=shell_quote(os.ttyname(self.far)),
            marker=MARKER_FD,
            stopped=128 + signal.SIGTERM,
        )

    def begin(self, first, cut):
        """Its answer begins with ``first``, which is of the time before the group."""
        limit = self.config["max_output_chars"]
        self.heard = Collector(limit, first, cut, save=self._save)
        self.emit(first)

    def alive(self):
        return True  # it is the shell that can be lost

    def _take(self, emit=None):
        return super()._take(self.emit)

    def _drain(self, grace):
        return b""  # the group reads on until ``is_over``

    def is_over(self):
        """It has ended, and what it wrote before has had the time to come."""
        return time.monotonic() - self.typed_at - self.ended[2] > LATE_SECONDS

    def stop_when_due(self):
        """Stop it when a call of its own would return without its end. It is told to end first,
        so that git takes its lock on the index away, and killed when it goes on."""
        now = time.monotonic()
        if now - self.typed_at >= self.timeout:
            when = "at the call's timeout of {} s".format(format_seconds(self.timeout))
        elif now - self.last_output >= self.patience:
            when = "after {} s without new output".format(format_seconds(self.patience))
        else:
            return
        try:
            with open(self.path + ".pid", encoding="ascii") as handle:
                os.killpg(
                    int(handle.read()),
                    signal.SIGKILL if self.stopped else signal.SIGTERM,
                )
        except (OSError, ValueError):  # it has just ended
            return
        self.stopped = self.stopped or [TEXT_STOPPED.format(when)]
        self.timeout = now - self.typed_at + STOP_SECONDS
        self.patience = float("inf")

    def lost(self, end):
        """It was killed before it could report its end: alone, or with the shell, whose ``end``
        is its own then."""
        status, directory, _seconds, notes = end
        if self.stopped or not notes:
            status, directory, notes = 128 + signal.SIGKILL, None, []
        self.ended = [status, directory, time.monotonic() - self.typed_at, notes]
        self.running = False

    def answer(self, began):
        """What there is to say of it; nothing of it stays open."""
        self.emit(self._hear(b"", final=True))
        for descriptor in (self.fd, self.far, self.marker):
            os.close(descriptor)
        if self.record is not None:
            self.record.close()
        return self._answer("command", began, self.stopped)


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


# -- the check of a Run's work ------------------------------------------------------------------

#: The program of the check reads its source and then its configuration on its standard input.
CHECK_BOOTSTRAP = (
    "import json, sys; source = json.loads(sys.stdin.buffer.readline()); "
    "exec(compile(source, 'pd_coding_check', 'exec'), {'__name__': 'pd_coding_check'})"
)


def run_check(config, shell, request, emit):
    """Core asks for the check of a Run's work (INV-COD-41): a program of its own runs the
    project's tests with the variables of the model's shell, beside the shell. A command that
    still runs there goes on in the background, as it would for the model's next command; when
    one more than the limit runs there already it stays where it is.
    """
    began = time.monotonic()
    if shell.started:
        shell._attend(0)
        if shell.running and not shell.full(more=1):  # one more at most (INV-COD-46)
            shell._set_aside()
    environment = shell.environment()
    work = dict(
        request,
        workspace=config["workspace"],
        scratch=os.path.join(config["tmp"], ".pd-check"),
        shell=config["shell"],  # nosec B604 - the path of bash, no shell is run here
        env=environment,
    )
    child = subprocess.Popen(  # nosec B603 - this interpreter, with the service's own program
        [sys.executable, "-I", "-c", CHECK_BOOTSTRAP],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        env=config["env"],
        cwd="/",
        start_new_session=True,
    )
    result, pending, until = None, b"", began + request["seconds"]
    try:
        with child.stdin as pipe:
            pipe.write(json.dumps(config["check"]).encode("ascii") + b"\n")
            pipe.write(json.dumps(work).encode("ascii"))
        while time.monotonic() < until:
            # What the session's other programs say on the terminal is taken meanwhile.
            if not shell._attend(1.0, until=child.stdout.fileno()):
                continue
            data = os.read(child.stdout.fileno(), 1 << 16)
            if not data:
                break
            *lines, pending = (pending + data).split(b"\n")
            for line in lines:
                message = json.loads(line.decode("ascii"))
                if message.get("type") == "output":
                    emit(message.get("data"))
                else:
                    result = message
    except (OSError, ValueError):
        pass
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except OSError:
            pass
        child.stdout.close()
        child.wait()
    answer = refusal("", "check", began)
    answer.update(
        outcome="ok" if result else "failed", check=(result or {}).get("check")
    )
    return answer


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
        self.tmp = os.path.realpath(config["tmp"])

    def resolve(self, path, must_exist=True, view=False):
        """The real path inside the workspace, resolved here in the guest, or a refusal. A
        ``view`` may also look into the session's own ``/tmp``, where long outputs are kept.
        """
        if not isinstance(path, str) or not path.startswith("/") or "\x00" in path:
            raise EditRefused(TEXT_PATH)
        real = os.path.realpath(path)
        roots = (self.root, self.tmp) if view else (self.root,)
        if not any(real == root or real.startswith(root + os.sep) for root in roots):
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
        real = self.resolve(path, view=True)
        if os.path.isdir(real):
            return self.shown(self.listing(real, path) or TEXT_EMPTY_FOLDER)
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
        text = "".join(numbered) if count else TEXT_EMPTY_FILE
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


def workspace_folders(root):
    """The top of the workspace, and the one folder that an archive was packed as."""
    names = [name for name in os.listdir(root) if not name.startswith(".")]
    return [root] + ([os.path.join(root, names[0])] if len(names) == 1 else [])


def read_guide(config):
    """What the repository tells whoever works in it: the first of ``GUIDE_FILES`` with a text,
    at the top of the workspace, or of the one folder that an archive was packed as. No more than
    ``guide_bytes`` of it are read, and only from a regular file inside the workspace.
    """
    root = os.path.realpath(config["workspace"])
    limit = config.get("guide_bytes") or 0
    try:
        folders = workspace_folders(root)
    except OSError:
        return None
    for path in (os.path.join(f, name) for f in folders for name in GUIDE_FILES):
        real = os.path.realpath(path)
        if not real.startswith(root + os.sep) or not os.path.isfile(real):
            continue
        try:
            with open(real, "rb") as handle:
                data = handle.read(limit + 1)
        except OSError:
            continue
        text = data[:limit].decode("utf-8", "ignore")
        if text.strip():
            name = os.path.basename(path)
            return {"file": name, "text": text, "cut": len(data) > limit}
    return None


def inside(path, root):
    """Whether a real path is the workspace or lies in it."""
    return path == root or path.startswith(root + os.sep)


def read_bytes(path, limit):
    """At most ``limit`` bytes of a file, or None when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            return handle.read(limit)
    except OSError:
        return None


def scalar(value):
    """A field's value as YAML writes one on a line: in quotes, or with a comment after it."""
    if len(value) > 1 and value[0] == value[-1] == '"':
        return value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    if len(value) > 1 and value[0] == value[-1] == "'":
        return value[1:-1].replace("''", "'")
    return "" if value.startswith("#") else value.split(" #")[0].rstrip()


def fields_of(lines):
    """The ``name: value`` fields of a SKILL.md's block: a value on its line, or in the indented
    lines below it."""
    fields, at = {}, 0
    while at < len(lines):
        found = SKILL_FIELD.fullmatch(lines[at].rstrip())
        at += 1
        if found is None:
            continue
        name, value = found.group(1), (found.group(2) or "").strip()
        below = []
        while at < len(lines) and (not lines[at].strip() or lines[at][0] in " \t"):
            below.append(lines[at].strip())
            at += 1
        if value[:1] in ("|", ">"):
            value = " ".join(below)
        else:
            value = scalar(" ".join([value] + below).strip())
        fields[name] = value
    return fields


def front_matter(text):
    """A SKILL.md's leading block of fields between ``---`` lines, and what follows it. A block
    that never ends holds nothing."""
    lines = text.lstrip("\ufeff").replace("\r\n", "\n").split("\n")
    if lines[0].rstrip() != "---":
        return {}, "\n".join(lines)
    for end in range(1, len(lines)):
        if lines[end].rstrip() in ("---", "..."):
            return fields_of(lines[1:end]), "\n".join(lines[end + 1 :])
    return {}, ""


def first_line(body):
    """The first line of a text that says something: a heading is a title, not a description."""
    for line in body.split("\n"):
        if line.strip() and not line.lstrip().startswith("#"):
            return line.strip()
    return ""


def find_skills(root):
    """The skills of the workspace as it is now: each with its name, what it is for, the folder
    that it is in and its SKILL.md. Only a regular file inside the workspace, in a folder that is
    inside it too, counts, however each is linked there; a skill that says
    ``disable-model-invocation: true`` is not the model's.
    """
    tops = [
        os.path.join(base, *folder.split("/"))
        for base in workspace_folders(root)
        for folder in SKILL_FOLDERS
    ]
    skills, names, files = [], set(), set()
    for top in tops:
        if not inside(os.path.realpath(top), root):
            continue
        try:
            entries = sorted(os.listdir(top))
        except OSError:
            continue
        for entry in entries:
            if len(skills) >= MOST_SKILLS:
                return skills
            folder = os.path.join(top, entry)
            path = os.path.realpath(os.path.join(folder, SKILL_FILE))
            if (
                path in files
                or not inside(os.path.realpath(folder), root)
                or not inside(path, root)
                or not os.path.isfile(path)
            ):
                continue
            head = read_bytes(path, SKILL_HEAD_BYTES)
            if head is None:
                continue
            fields, body = front_matter(head.decode("utf-8", "replace"))
            name = fields.get("name", "")
            if not SKILL_NAME.fullmatch(name):
                name = entry
            if not SKILL_NAME.fullmatch(name) or name in names:
                continue
            names.add(name)
            files.add(path)
            if fields.get("disable-model-invocation", "").lower() == "true":
                continue
            said = [fields.get("description"), fields.get("when_to_use")]
            description = " ".join(filter(None, said)) or first_line(body)
            skills.append(
                {
                    "name": name,
                    "description": " ".join(description.split())[
                        :SKILL_DESCRIPTION_CHARS
                    ],
                    "folder": folder,
                    "file": path,
                }
            )
    return skills


def list_skills(config):
    """What the session tells its host of the workspace's skills: names and descriptions."""
    try:
        skills = find_skills(os.path.realpath(config["workspace"]))
    except OSError:
        return []
    return [
        {"name": skill["name"], "description": skill["description"]} for skill in skills
    ]


def other_files(folder):
    """The names of the other files of a skill's folder, a few of them."""
    found = []
    for base, folders, names in os.walk(folder):
        folders[:] = sorted(
            f for f in folders if not f.startswith(".") and f != "__pycache__"
        )
        for name in sorted(names):
            relative = os.path.relpath(os.path.join(base, name), folder)
            if name.startswith(".") or relative == SKILL_FILE:
                continue
            if len(found) >= SKILL_OTHER_FILES:
                return found
            found.append(relative)
    return found


def use_skill(config, request):
    """The instructions of one skill, as the workspace has them now (INV-COD-52)."""
    began = time.monotonic()
    wanted = request.get("name")
    try:
        skills = find_skills(os.path.realpath(config["workspace"]))
        skill = next((s for s in skills if s["name"] == wanted), None)
        if skill is None:
            names = ", ".join(s["name"] for s in skills)
            text = TEXT_NO_SKILL.format(wanted, names) if names else TEXT_NO_SKILLS
            return refusal(text, "skill", began)
        limit = max(config["max_output_chars"] - SKILL_FRAME_CHARS, 1000)
        data = read_bytes(skill["file"], 4 * limit + 1)
        if data is None:
            return refusal(TEXT_MISSING, "skill", began)
        if b"\x00" in data[:8192]:
            return refusal(TEXT_BINARY, "skill", began)
        _fields, body = front_matter(data.decode("utf-8", "replace"))
        body = body.strip()
        cut = len(body) > limit or len(data) > 4 * limit
        files = other_files(skill["folder"])
    except OSError:
        return refusal(TEXT_MISSING, "skill", began)
    return {
        "type": "result",
        "outcome": "ok",
        "operation": "skill",
        "text": body[:limit],
        "rest": "",
        "exit_code": None,
        "still_running": False,
        "output_chars": len(body),
        "truncated": cut,
        "duration_ms": int((time.monotonic() - began) * 1000),
        "skill": {
            "name": skill["name"],
            "folder": skill["folder"],
            "files": files,
            "cut": cut,
        },
    }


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


def run_together(shell, editor, request):
    """The calls of one reply that only read (INV-COD-44): the views one after another, the
    commands at the same time. Each message names its call by its place."""
    ident, commands = request.get("id"), []

    def emit(place, text):
        if text:
            send({"type": "output", "id": ident, "call": place, "data": text})

    def done(place, result):
        send(dict(result, id=ident, call=place))

    for place, call in enumerate(request["calls"]):
        if call["op"] == "file_editor":
            done(place, shell.tell(editor.run(call), running=False))
        else:
            commands.append((place, call))
    if commands:
        shell.run_together(commands, emit, done)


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
        shell.spared = lambda: [relay.pid for relay in relays if relay.pid]
    shell.start()
    skills = list_skills(config) if config.get("skills") else []
    send({"type": "ready", "guide": read_guide(config), "skills": skills})
    buffer = b""
    while True:
        shell.listen(0)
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
                result = shell.tell(editor.run(request), running=False)
            elif op == "skill":
                result = use_skill(config, request)
            elif op == "check":
                ensure_relays()
                result = run_check(config, shell, request, emit)
            elif op == "together":
                run_together(shell, editor, request)
                shell.reap()
                continue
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
