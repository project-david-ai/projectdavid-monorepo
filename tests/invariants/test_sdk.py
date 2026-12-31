"""SDK and published-language consistency: run monitoring and the lifecycle vocabulary."""

from __future__ import annotations

import ast
import importlib
import json
import logging
import os
import subprocess
import sys
from contextlib import suppress
from types import SimpleNamespace

import httpx
import pytest
from conftest import CODE_ROOT, SOURCE_DIRS
from projectdavid.clients.runs import RunsClient
from projectdavid_common.schemas.runs_schema import RunStatus
from projectdavid_orm import Run
from projectdavid_orm.enums import StatusEnum
from src.api.entities_api.services import (
    account_erasure,
    execution_lifecycle_reconciler,
)
from src.api.entities_api.services.execution_ledger_service import (
    ExecutionLedgerService,
)
from src.api.entities_api.services.runs_service import TERMINAL_RUN_STATUSES

from test_run_execution import _Client

WIRE_TERMINAL = {"completed", "failed", "cancelled", "expired"}

# The published run statuses that end nothing and ask for nothing; a new status joins them.
NOT_FINAL = sorted(
    {status.value for status in RunStatus} - WIRE_TERMINAL - {"action_required"}
)
assert NOT_FINAL, "the proof of the statuses that are not final would be empty"

# One pending action as Core's GET /v1/actions/pending/{run_id} returns it.
PENDING_ACTIONS = [
    {
        "action_id": "act_1",
        "tool_call_id": "call_1",
        "action_status": "pending",
        "function_arguments": {"city": "Accra"},
        "tool_name": "get_weather",
        "run_id": "run_1",
        "run_status": "action_required",
    }
]


@pytest.mark.invariant("INV-ARC-02")
def test_the_run_lifecycle_vocabulary_is_one_language_across_contexts():
    # The wire value of "waiting for the client" is the same everywhere.
    assert (
        RunStatus.pending_action.value
        == StatusEnum.pending_action.value
        == "action_required"
    )
    # Every context that asks "is this run finished?" uses the same set.
    assert {status.value for status in TERMINAL_RUN_STATUSES} == WIRE_TERMINAL
    assert set(ExecutionLedgerService.TERMINAL_EPOCH_STATES) == WIRE_TERMINAL
    assert set(execution_lifecycle_reconciler.TERMINAL) == WIRE_TERMINAL
    assert set(account_erasure.TERMINAL) == WIRE_TERMINAL
    assert WIRE_TERMINAL <= {status.value for status in RunStatus}


class _RunsClient:
    """Serves a scripted status sequence, then stops the monitor."""

    def __init__(self, statuses, stop):
        self._statuses = list(statuses)
        self._stop = stop
        self.calls = 0

    def retrieve_run(self, run_id):
        self.calls += 1
        if not self._statuses or self.calls > 20:
            self._stop()
            raise RuntimeError("script exhausted: the monitor never stopped by itself")
        status = self._statuses.pop(0)
        return SimpleNamespace(
            status=status, dict=lambda: {"id": run_id, "status": status}
        )


def _published(status):
    """The string a status is published as, whether it is a string or an enum member."""
    return getattr(status, "value", status)


def _watch(monkeypatch, statuses, *, as_enum):
    """Run the SDK monitor over a scripted run and return what its callbacks saw."""
    module = importlib.import_module("projectdavid.utils.run_monitor")
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)
    if as_enum:
        statuses = [RunStatus(value) for value in statuses]

    seen = {"change": [], "complete": [], "action": [], "error": []}
    monitor = module.HttpRunMonitor(
        run_id="run_1",
        runs_client=None,
        actions_client=SimpleNamespace(
            get_pending_actions=lambda run_id: PENDING_ACTIONS
        ),
        on_status_change=lambda run_id, new, old, data: seen["change"].append(
            (_published(old), _published(new))
        ),
        on_complete=lambda run_id, status, data: seen["complete"].append(
            _published(status)
        ),
        on_error=lambda run_id, message: seen["error"].append(message),
        on_action_required=lambda run_id, data, actions: seen["action"].append(actions),
        check_interval=0,
        initial_delay=0,
    )
    monitor.runs_client = _RunsClient(statuses, monitor._stop_event.set)
    monitor._monitor_loop()
    return seen


AS_STRING_OR_ENUM = pytest.mark.parametrize(
    "as_enum", [False, True], ids=["wire-strings", "enum-values"]
)


@pytest.mark.invariant("PI-11")
@AS_STRING_OR_ENUM
def test_the_sdk_monitor_observes_action_required_and_completion(monkeypatch, as_enum):
    script = ["queued", "in_progress", "action_required", "completed"]
    seen = _watch(monkeypatch, script, as_enum=as_enum)

    assert seen["action"] == [PENDING_ACTIONS], seen
    assert seen["complete"] == ["completed"], seen
    assert seen["error"] == [], seen
    # Every published status is reported once, in order, and only the last one ends it.
    assert [new for old, new in seen["change"]] == script, seen


@pytest.mark.invariant("PI-11")
@AS_STRING_OR_ENUM
@pytest.mark.parametrize("final", sorted(WIRE_TERMINAL))
def test_the_sdk_monitor_completes_on_every_terminal_status(
    monkeypatch, final, as_enum
):
    seen = _watch(monkeypatch, ["queued", "in_progress", final], as_enum=as_enum)

    assert seen["complete"] == [final], seen
    assert seen["action"] == [], seen
    assert seen["error"] == [], seen


@pytest.mark.invariant("PI-11")
@AS_STRING_OR_ENUM
@pytest.mark.parametrize("status", NOT_FINAL)
def test_the_sdk_monitor_keeps_watching_through_every_status_that_is_not_final(
    monkeypatch, status, as_enum
):
    seen = _watch(monkeypatch, [status, "completed"], as_enum=as_enum)

    assert seen["complete"] == ["completed"], seen
    assert seen["action"] == [], seen
    assert seen["error"] == [], seen


# --- INV-SDK-04: a call that the SDK runs has one answer ----------------------------------------


class _Line:
    """The SDK's connection to Core's own routes, on which things get lost.

    ``lost`` names what becomes of the answers that go down the line, one after the other: the
    ``answer`` is lost, or Core's ``reply`` to it, or the sender reads a status in place of a reply:
    something failed (5xx), it is too long (413), the key counts no longer (401) or too many come
    (429). Of a ``claim`` the reply is lost. Or the ``end`` of every call is lost. ``meanwhile``
    happens once Core has said which calls wait.
    """

    def __init__(self, http, lost="", meanwhile=None):
        self.http, self.lost, self.headers = http, lost.split(), {}
        self.meanwhile = [meanwhile] if meanwhile else []

    def _asks(self, method, path, **request):
        """Core's reply to a request, as the SDK's own HTTP client gives it."""
        reply = self.http.request(method, path, **request)
        asked = httpx.Request(method, f"https://core.example{path}")
        return httpx.Response(reply.status_code, content=reply.content, request=asked)

    def get(self, path, **request):
        reply = self._asks("GET", path, **request)
        if self.meanwhile and "/pending" in path:
            self.meanwhile.pop()()
        return reply

    def stream(self, method, path, timeout):
        return self.http.stream(method, path)

    def post(self, path, **request):
        lost = self.lost.pop(0) if self.lost and self.lost != ["end"] else None
        if lost == "answer":
            raise httpx.ConnectError("nobody is there")
        taken = lost not in ("401", "413", "429")
        reply = self._asks("POST", path, **request) if taken else None
        if lost == "reply":
            raise httpx.ReadTimeout("no reply came")
        if lost:
            asked = httpx.Request("POST", f"https://core.example{path}")
            return httpx.Response(int(lost), request=asked)
        return reply

    def put(self, path, *, json, **request):
        claims = json["status"] == "processing"
        if self.lost == ["end"] and not claims:
            raise httpx.ConnectError("nobody is there")
        reply = self._asks("PUT", path, json=json, **request)
        if claims and self.lost[:1] == ["claim"]:
            self.lost.pop(0)
            raise httpx.ReadTimeout("no reply came")
        return reply


def _parts(line, *names):
    """Clients of the SDK, by their classes' names, whose requests go down ``line``."""
    entity, parts = importlib.import_module("projectdavid.entity"), []
    for name in names:
        part = getattr(entity, name)(
            base_url="https://core.example", api_key="a-test-key"
        )
        part.client.close()
        part.client = line
        parts.append(part)
    return parts


def _program(client, action, helper, lost="", meanwhile=None):
    """A program of ``client`` that lets the SDK run its function; how often that ran."""
    ran: list = []
    line = _Line(client.http, lost, meanwhile)
    runs, actions, messages = _parts(
        line, "RunsClient", "ActionsClient", "MessagesClient"
    )
    of = dict(
        thread_id=client.thread.id,
        assistant_id=client.assistant.id,
        actions_client=actions,
        messages_client=messages,
    )
    call = dict(
        action_id=action.id, tool_name="lookup", tool_call_id=action.tool_call_id
    )

    def handles(function) -> bool:
        def lookup(name, args):
            ran.append((name, args))
            return function()

        of["tool_executor"] = lookup
        if helper == "poll_and_execute_action":
            return runs.poll_and_execute_action(
                action.run_id, timeout=5, interval=0.01, **of
            )
        if helper == "watch_run_events":
            runs.watch_run_events(action.run_id, **of)
            return True  # it says nothing of how that went
        if helper == "execute_delegated_action":
            return runs.execute_delegated_action(
                args=action.function_args, **call, **of
            )
        return runs.execute_pending_action(
            action.run_id, streamed_args=action.function_args, **call, **of
        )

    return handles, ran


HELPERS = [
    "execute_pending_action",
    "execute_delegated_action",
    "poll_and_execute_action",
    "watch_run_events",
]


@pytest.mark.invariant("INV-SDK-04")
@pytest.mark.parametrize("helper", HELPERS)
@pytest.mark.parametrize("lost", ["", "claim", "answer", "reply", "500", "504", "end"])
def test_a_call_that_the_sdk_runs_has_one_answer(db, make, helper, lost):
    """Where a reply of Core got lost the SDK answered again, with an error of its own."""
    client = _Client(make)
    action = client.call()
    handles, ran = _program(client, action, helper, lost)

    assert handles(lambda: {"degrees": 21}) is True
    assert ran == [("lookup", {"city": "Accra"})]
    (kept,) = client.stored(db)
    assert json.loads(kept.content) == {"degrees": 21}
    ends = lost != "end" and helper != "poll_and_execute_action"
    assert client.record(action)[0] == ("completed" if ends else "processing")


@pytest.mark.invariant("INV-SDK-04")
@pytest.mark.parametrize("helper", HELPERS)
@pytest.mark.parametrize(
    "lost", ["answer answer", "reply reply", "502 500", "401", "429"]
)
def test_where_an_answer_is_not_confirmed_the_program_is_told_and_not_the_model(
    db, make, helper, lost
):
    """The model was told that a function had failed which had done its work. And whoever tried
    again was refused where Core had the answer, and ran the function twice where it had none."""
    client = _Client(make)
    action = client.call()
    handles, ran = _program(client, action, helper, lost)

    twice = " " in lost
    with pytest.raises(
        httpx.TransportError if twice else httpx.HTTPStatusError,
        match=action.id if twice else lost,
    ):
        handles(lambda: "sunny")
    assert len(ran) == 1
    arrived = lost in ("reply reply", "502 500")
    assert [message.content for message in client.stored(db)] == ["sunny"] * arrived
    assert client.record(action)[0] == "processing"

    # The program tries again: the same answer is handed in, and the function does not run.
    assert handles(lambda: "rainy") is True
    assert len(ran) == 1
    assert [message.content for message in client.stored(db)] == ["sunny"]
    ends = helper != "poll_and_execute_action"
    assert client.record(action)[0] == ("completed" if ends else "processing")
    if helper in HELPERS[2:]:  # and the helper that looks for calls comes to the next one
        client.call("call_2", run_id=action.run_id)
        assert handles(lambda: "rainy") is True
        assert len(ran) == len(client.stored(db)) == 2


@pytest.mark.invariant("INV-SDK-04")
@pytest.mark.parametrize("helper", HELPERS)
def test_a_claim_that_is_not_confirmed_is_made_again_by_the_next_try(db, make, helper):
    """An error was handed in for a call that the function had never been run for. And Core names
    a claimed call to nobody: it was never run again, and its Run waited until its end."""
    client = _Client(make)
    action = client.call()
    handles, ran = _program(client, action, helper, "claim claim")

    with pytest.raises(httpx.TransportError, match=action.id):
        handles(lambda: "sunny")
    assert (ran, client.stored(db)) == ([], [])
    assert client.record(action)[0] == "processing"

    assert handles(lambda: "sunny") is True
    assert ran == [("lookup", {"city": "Accra"})]
    assert [message.content for message in client.stored(db)] == ["sunny"]


@pytest.mark.invariant("INV-SDK-04")
@pytest.mark.parametrize("helper", HELPERS[2:])
def test_the_function_does_not_run_for_a_run_that_is_over(db, make, helper):
    """The next try comes when the Run has been cancelled: nobody reads an answer any more."""
    client = _Client(make)
    action = client.call()
    handles, ran = _program(client, action, helper, "claim claim")
    with pytest.raises(httpx.TransportError):
        handles(lambda: "sunny")

    run = db.get(Run, action.run_id)
    run.status = "cancelled"
    db.commit()
    assert handles(lambda: "sunny") is (helper == "watch_run_events")  # it says nothing
    assert (ran, client.stored(db)) == ([], [])


@pytest.mark.invariant("INV-SDK-04")
@pytest.mark.parametrize("helper", HELPERS[:2])
def test_a_call_that_is_not_claimed_is_neither_run_nor_answered(db, make, helper):
    """Core refuses the claim of a call whose client kept the result with the record."""
    client = _Client(make)
    action = client.call()
    handles, ran = _program(client, action, helper)
    assert client.writes(action, "completed", {"degrees": 21}).status_code == 200

    with pytest.raises(ValueError, match="409"):
        handles(lambda: "sunny")
    assert (ran, client.stored(db)) == ([], [])


@pytest.mark.invariant("INV-SDK-04")
@pytest.mark.parametrize("helper", HELPERS)
@pytest.mark.parametrize("lost", ["", "reply", "end"])
def test_a_function_that_failed_is_answered_with_its_error(db, make, helper, lost):
    """Also a function that uses the network itself: its failure is no lost reply of Core's."""
    client = _Client(make)
    action = client.call()
    handles, _ = _program(client, action, helper, lost)

    def fails():
        raise httpx.ConnectError("no such city")

    polls = helper == "poll_and_execute_action"
    assert handles(fails) is (not polls)
    (kept,) = client.stored(db)
    assert "no such city" in json.loads(kept.content)["error"]
    ends = lost != "end" and not polls
    assert client.record(action)[0] == ("failed" if ends else "processing")


@pytest.mark.invariant("INV-SDK-04")
@pytest.mark.parametrize(
    "lost, result, reason",
    [("413", "a very long page", "413"), ("", "half a letter: \ud83d", "surrogates")],
    ids=["by Core", "by the SDK"],
)
def test_an_answer_that_is_refused_is_followed_by_the_reason(
    db, make, lost, result, reason
):
    """The model learns why it reads no result, and the Run goes on."""
    client = _Client(make)
    action = client.call()
    handles, _ = _program(client, action, "execute_pending_action", lost)

    assert handles(lambda: result) is True
    (kept,) = client.stored(db)
    assert reason in json.loads(kept.content)["error"]
    assert client.record(action)[0] == "failed"


@pytest.mark.invariant("INV-SDK-04")
def test_an_answer_handed_in_by_the_program_itself_is_its_calls(db, make, monkeypatch):
    """The entity's shortcut failed on its first use, and later it took the Assistant's id for the
    answer."""
    client = _Client(make)
    action = client.call()
    (messages,) = _parts(_Line(client.http), "MessagesClient")
    entity = importlib.import_module("projectdavid.entity")
    monkeypatch.setattr(entity, "MessagesClient", lambda **_: messages)
    sdk = entity.Entity(base_url="https://core.example", api_key="a-test-key")

    thread, assistant = client.thread.id, client.assistant.id
    sdk.submit_function_call_output(thread, assistant, action.id, "sunny")
    (kept,) = client.stored(db)
    assert (kept.tool_id, kept.content) == (action.id, "sunny")


@pytest.mark.invariant("INV-SDK-04", "INV-RUN-23")
@pytest.mark.parametrize("helper", HELPERS[:2])
@pytest.mark.parametrize("first", ["the SDK", "an answer alone"])
def test_a_second_program_does_not_run_an_answered_call(db, make, helper, first):
    """A function may send a letter: it ran once more, and its program was told that all went
    well."""
    client = _Client(make)
    action = client.call()
    if first == "the SDK":
        assert _program(client, action, helper)[0](lambda: "sunny") is True
    else:
        assert client.answers("sunny", tool_id=action.id).status_code == 200
    second, ran = _program(client, action, helper)

    with pytest.raises(ValueError, match="409"):
        second(lambda: "rainy")
    assert ran == []
    assert [message.content for message in client.stored(db)] == ["sunny"]
    assert client.record(action)[0] == (
        "completed" if first == "the SDK" else "pending"
    )


@pytest.mark.invariant("INV-SDK-04", "INV-RUN-23")
@pytest.mark.parametrize(
    "helper, when",
    [(helper, "before") for helper in HELPERS[2:]]
    + [("poll_and_execute_action", "meanwhile")],
)
def test_an_answered_call_does_not_stand_before_the_next(db, make, helper, when):
    """Whoever hands in an answer and says no more leaves the call open. It was handed out again
    and again, each claim of it was refused, and the next call of the Run was never run."""
    client = _Client(make)
    first = client.call()
    city = {"city": "Lagos"}
    second = client.call("call_2", run_id=first.run_id, function_args=city)

    def answers():
        assert client.answers("sunny", tool_id=first.id).status_code == 200

    if when == "before":
        answers()
    handles, ran = _program(
        client, second, helper, meanwhile=answers if when == "meanwhile" else None
    )

    assert handles(lambda: "rainy") is True
    assert ran == [("lookup", city)]
    kept = [(message.tool_id, message.content) for message in client.stored(db)]
    assert kept == [(first.id, "sunny"), (second.id, "rainy")]


# --- INV-SDK-03: what a model writes is not a platform event ----------------------------------

# One frame of each kind that asks for something or announces something, as Core sends it.
CORE_FRAMES = {
    "a tool call": {"type": "tool_call_manifest", "tool": "send", "args": {"to": "x"}},
    "a shell's file": {
        "stream_type": "shell",
        "chunk": {"type": "computer_file", "filename": "a", "url": "https://a.example"},
    },
    "a program's file": {
        "stream_type": "code_execution",
        "chunk": {
            "type": "code_interpreter_file",
            "filename": "a",
            "file_id": "file_1",
        },
    },
    "a failed run": {"type": "error", "message": "it stopped"},
}


def _events(frames):
    """What an application gets from ``stream_events`` for these frames of the wire."""
    from projectdavid.clients.synchronous_inference_wrapper import (
        SynchronousInferenceStream,
    )

    class Inference:
        async def stream_inference_response(self, **kwargs):
            for frame in frames:
                yield json.loads(json.dumps(frame))

    stream = SynchronousInferenceStream(Inference())
    stream.setup(
        thread_id="thread_1", assistant_id=None, message_id="msg_1", run_id="run_1"
    )
    return list(stream.stream_events(model="any"))


@pytest.mark.invariant("INV-SDK-03")
@pytest.mark.parametrize("frame", CORE_FRAMES.values(), ids=CORE_FRAMES.keys())
def test_reply_text_that_looks_like_an_event_stays_text(frame):
    text = json.dumps(frame)

    (event,) = _events([{"type": "content", "content": text}])

    assert type(event).__name__ == "ContentEvent"
    assert event.content == text


@pytest.mark.invariant("INV-SDK-03")
@pytest.mark.parametrize("frame", CORE_FRAMES.values(), ids=CORE_FRAMES.keys())
def test_a_frame_of_cores_own_arrives_as_its_event(frame):
    from src.api.entities_api.routers.inference_router import _frame_chunk

    # Core's handlers write their frames as strings: the stream carries each as it is,
    # never as the text of a reply.
    sent = _frame_chunk(json.dumps(frame), "run_1")
    assert json.loads(sent.removeprefix("data: ")) == frame

    (event,) = _events([frame])

    assert type(event).__name__ != "ContentEvent"


# --- INV-SDK-05: the log of the SDK is the program's that uses it ------------------------------

#: A program that sets up no logging, and one of a release of the SDK that still asks the shared
#: package for its helper: what a failed call raises there, and which loggers set themselves up.
LOG_PROBE = """
import json, logging
from projectdavid import Entity
from projectdavid_common import LoggingUtility
raised, older = [], LoggingUtility()
sdk = Entity(base_url="http://127.0.0.1:9", api_key="a-test-key")
for fails in (lambda: sdk.users.retrieve_user("a%20b"), lambda: older.error("no user a%20b")):
    try:
        fails()
    except Exception as error:
        raised.append(type(error).__name__)
own = [
    name
    for name, one in logging.root.manager.loggerDict.items()
    if name.startswith("projectdavid") and (getattr(one, "handlers", 0) or getattr(one, "level", 0))
]
print(json.dumps([raised, own]))
"""

#: The command-line client as it starts, and two lines of the SDK.
COMMAND_LOG_PROBE = """
import logging, sys
from projectdavid.cli import code
code._show_log(verbose=sys.argv[1] == "verbose")
log = logging.getLogger("projectdavid.clients.runs")
log.debug("an ordinary line")
log.warning("a warning")
"""

#: What the customer writes, the model says or a page holds.
WORDS = "words of the customer"


def _started(tmp_path, *arguments):
    """A program of its own, which has not set up any logging."""
    roots = [str(CODE_ROOT / place) for place in SOURCE_DIRS if "packages" in place]
    done = subprocess.run(
        [sys.executable, "-c", *arguments],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(roots)},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    return done


@pytest.mark.invariant("INV-SDK-05")
def test_the_sdk_leaves_the_log_to_the_program_that_uses_it(tmp_path):
    """Every line went to standard error, and each error to standard output too. That one formatted
    the text once more: a percent sign in it raised a TypeError in place of the error.
    """
    done = _started(tmp_path, LOG_PROBE)

    (line,) = done.stdout.splitlines()  # the program's own line, and no other
    raised, own = json.loads(line)
    assert raised == ["RuntimeError"], "the call's own error, and none from logging it"
    assert own == []
    # Python shows a program's warnings and errors where it set up nothing, and no more.
    assert "while retrieving user a%20b" in done.stderr
    assert "Entity initialized" not in done.stderr


@pytest.mark.invariant("INV-SDK-05")
@pytest.mark.parametrize("asked", ["", "verbose"])
def test_the_command_shows_the_sdks_warnings_and_all_of_its_log_when_asked(
    tmp_path, asked
):
    done = _started(tmp_path, COMMAND_LOG_PROBE, asked)

    assert "a warning" in done.stderr
    assert ("an ordinary line" in done.stderr) == bool(asked)
    assert done.stdout == ""


def _a_conversation(client):
    (messages,) = _parts(client.http, "MessagesClient")
    thread = client.thread.id
    kept = messages.create_message(thread, WORDS, client.assistant.id)
    messages.retrieve_message(kept.id)
    messages.list_messages(thread)
    messages.get_messages_without_system_message(thread)
    system, _ = messages.get_formatted_messages(thread, system_message=WORDS)
    assert system["content"] == WORDS
    return f"thread_id: {thread}"


def _a_call(client):
    action = client.call(function_args={"city": WORDS})
    handles, _ = _program(client, action, "poll_and_execute_action")
    assert handles(lambda: WORDS)
    return f"Monitoring run {action.run_id}"


def _a_watched_run(client):
    from projectdavid.utils.monitor_launcher import MonitorLauncher

    action = client.call(function_args={"city": WORDS})
    runs, actions = _parts(client.http, "RunsClient", "ActionsClient")
    told = MonitorLauncher(
        SimpleNamespace(runs=runs),
        actions,
        action.run_id,
        events=SimpleNamespace(HttpRunMonitor=lambda **handlers: handlers),
    ).monitor
    (pending,) = actions.get_pending_actions(action.run_id)
    assert WORDS in json.dumps(pending)
    told["on_action_required"](action.run_id, {}, [pending])
    return f"ID: {action.id}, Tool: lookup"


def _the_web(client):
    answers = httpx.MockTransport(
        lambda _: httpx.Response(200, json={"content": WORDS})
    )
    line = httpx.Client(base_url="https://core.example", transport=answers)
    (tools,) = _parts(line, "ToolsClient")
    page = f"https://page.example/{WORDS}"
    assert tools.web_read(page) == WORDS
    assert tools.web_scroll(page, 2) == WORDS
    assert tools.web_search(page, WORDS) == WORDS
    assert tools.web_serp(WORDS) == WORDS
    return "Tools: SERP search"


def _a_new_user(_client):
    who = {"id": "user_1", "name": WORDS, "created_at": 1, "updated_at": 1}
    replies = httpx.MockTransport(lambda _: httpx.Response(200, json=who))
    line = httpx.Client(base_url="https://core.example", transport=replies)
    (threads,) = _parts(line, "ThreadsClient")
    assert threads.create_user(WORDS).id == "user_1"
    return "Creating a user"


@pytest.mark.invariant("INV-SDK-05")
@pytest.mark.parametrize(
    "work", [_a_conversation, _a_call, _a_watched_run, _the_web, _a_new_user]
)
def test_an_ordinary_line_of_the_sdk_quotes_nobody(make, caplog, work):
    """A program that keeps INFO lines had whole conversations in its log."""
    client = _Client(make)
    with caplog.at_level(logging.INFO, logger="projectdavid"):
        done = work(client)

    lines = [one for one in caplog.records if one.name.startswith("projectdavid.")]
    assert any(done in one.getMessage() for one in lines), "the log says what was done"
    assert WORDS not in caplog.text


def _a_message_without_its_call(line):
    (messages,) = _parts(line, "MessagesClient")
    messages.get_formatted_messages("thread_1")


def _arguments_that_are_no_json(_line):
    call = {"type": "tool_call_manifest", "action_id": "act_1", "tool": "lookup"}
    _events([{**call, "args": f"{{city: {WORDS}}}"}])


def _a_message_with_a_wrong_part(line):
    (messages,) = _parts(line, "MessagesClient")
    messages.create_message("thread_1", "hello", "asst_1", meta_data=WORDS)


def _a_result_that_is_text(line):
    (actions,) = _parts(line, "ActionsClient")
    actions.update_action("act_1", "completed", result=WORDS)


def _arguments_that_are_text(line):
    (actions,) = _parts(line, "ActionsClient")
    actions.create_action(tool_name="lookup", run_id="run_1", function_args=WORDS)


def _a_page_in_place_of_json(line):
    (tools,) = _parts(line, "ToolsClient")
    tools.web_read("https://page.example")


@pytest.mark.invariant("INV-SDK-05")
@pytest.mark.parametrize(
    "work, said",
    [
        (_a_message_without_its_call, "it has only ['content', 'role']"),
        (_arguments_that_are_no_json, "The arguments of call act_1 are no JSON"),
        (_a_message_with_a_wrong_part, "meta_data"),
        (_a_result_that_is_text, "Not an update of action act_1"),
        (_arguments_that_are_text, "Not an action of run run_1"),
        (_a_page_in_place_of_json, "characters that are no JSON"),
    ],
    ids=[
        "a message without its call",
        "arguments that are no JSON",
        "a message with a wrong part",
        "a result that is text",
        "arguments that are text",
        "a page in place of JSON",
    ],
)
def test_a_line_about_an_error_does_not_quote_the_value(caplog, work, said):
    """A program that shows warnings alone, as Python does by default, had them on its screen."""
    odd = json.dumps([{"role": "tool", "content": WORDS}])
    replies = httpx.MockTransport(
        lambda asked: httpx.Response(
            200, text=odd if "formatted" in asked.url.path else f"<p>{WORDS}"
        )
    )
    line = httpx.Client(base_url="https://core.example", transport=replies)
    with caplog.at_level(logging.WARNING, logger="projectdavid"):
        with suppress(Exception):  # what the program is told is not in the log's hands
            work(line)

    assert said in caplog.text
    assert WORDS not in caplog.text


#: A reply of which nothing is what the SDK expects, as where Core is of another release.
UNLIKE = {
    "id": 1,
    "deleted": False,
    **dict.fromkeys(("content", "filename", "instructions", "name"), [WORDS]),
    **dict.fromkeys(("function_args", "meta_data", "result", "status", "tools"), WORDS),
}


def _a_watched_run_that_does_not_fit(line):
    from projectdavid.utils import run_monitor
    from projectdavid.utils.monitor_launcher import MonitorLauncher

    runs, actions = _parts(line, "RunsClient", "ActionsClient")
    client = SimpleNamespace(runs=runs)
    monitor = MonitorLauncher(client, actions, "run_1", events=run_monitor).monitor
    monitor.initial_delay = 0
    monitor._monitor_loop()


def _an_assistant_whose_tools_are_asked_for(line):
    from projectdavid.clients.synchronous_inference_wrapper import (
        SynchronousInferenceStream,
    )

    stream = SynchronousInferenceStream(None)
    (stream.assistants_client,) = _parts(line, "AssistantsClient")
    stream.assistant_id = "asst_1"
    list(stream.stream_events(model="any"))


def _a_picture_that_is_handed_in(line):
    messages, messages._file_client = _parts(line, "MessagesClient", "FileClient")
    picture = {"url": "data:image/png;base64,AAAA"}
    messages.prepare_multimodal_payload([{"type": "image_url", "image_url": picture}])


#: What a program does with the clients of these names, and what the line about it says.
UNLIKE_REPLIES = {
    "a call": (
        lambda line: _parts(line, "ActionsClient")[0].get_action("act_1"),
        "validation failed for action act_1",
    ),
    "the end of a call": (
        lambda line: RunsClient._record_end(
            _parts(line, "ActionsClient")[0], "act_1", "completed"
        ),
        "Call act_1 is answered, but not recorded as completed",
    ),
    "the last piece of a message": (
        lambda line: _parts(line, "MessagesClient")[0].save_assistant_message_chunk(
            "thread_1", "assistant", "hello", "asst_1", "user_1", is_last_chunk=True
        ),
        "saving assistant message chunk",
    ),
    "a server": (
        lambda line: _parts(line, "McpClient")[0].retrieve_server("mcp_1"),
        "retrieving MCP server mcp_1",
    ),
    "a deleted file": (
        lambda line: _parts(line, "FileClient")[0].delete_file("file_1"),
        "did not confirm deletion for file ID file_1",
    ),
    "a watched Run": (_a_watched_run_that_does_not_fit, "[MONITOR ERROR] run_1"),
    "an Assistant": (_an_assistant_whose_tools_are_asked_for, "Assistant tool schemas"),
    "a picture": (_a_picture_that_is_handed_in, "Batch image upload failed"),
}


@pytest.mark.invariant("INV-SDK-05")
@pytest.mark.parametrize(
    "work, said", UNLIKE_REPLIES.values(), ids=UNLIKE_REPLIES.keys()
)
def test_a_line_about_a_reply_that_does_not_fit_does_not_quote_it(caplog, work, said):
    """The error of a value that does not fit its schema quotes the value, and so did the line."""
    replies = httpx.MockTransport(lambda _: httpx.Response(200, json=UNLIKE))
    line = httpx.Client(base_url="https://core.example", transport=replies)
    with caplog.at_level(logging.WARNING, logger="projectdavid"):
        with suppress(Exception):
            work(line)

    assert said in caplog.text
    assert WORDS not in caplog.text


def _written_as_it_is(call: ast.Call, name: str) -> bool:
    """Whether a line of the log writes the error ``name`` in the error's own words, or where it
    comes from, which quotes them too."""
    if call.func.attr == "exception" or any(k.arg == "exc_info" for k in call.keywords):
        return True
    fine = (f"loggable({name})", f"type({name})", f"{name}.__class__")
    fine += (f"{name}.json(include_input=False",)
    covered = {
        id(part)
        for one in ast.walk(call)
        if ast.unparse(one).startswith(fine)
        for part in ast.walk(one)
    }
    return any(
        isinstance(one, ast.Name) and one.id == name and id(one) not in covered
        for one in ast.walk(call)
    )


@pytest.mark.invariant("INV-SDK-05")
def test_no_line_of_the_sdk_writes_an_unknown_error_as_it_is():
    """Whoever writes ``str(error)`` where an error of any kind may come quotes, one day, the
    message of a customer. Behind a handler that takes the errors of values, none comes any more."""
    seen, as_it_is = 0, []
    for path in sorted((CODE_ROOT / "packages/sdk/src/projectdavid").rglob("*.py")):
        blocks = ast.walk(ast.parse(path.read_bytes()))
        for block in (node for node in blocks if isinstance(node, ast.Try)):
            for handler in block.handlers:
                takes = ast.unparse(handler.type) if handler.type else ""
                if takes and all(one.startswith("httpx.") for one in takes.split(", ")):
                    continue
                for call in ast.walk(handler):
                    if not isinstance(call, ast.Call) or ast.unparse(
                        call.func
                    ).split(".")[0] not in ("logging_utility", "LOG"):
                        continue
                    seen += 1
                    if _written_as_it_is(call, handler.name or ""):
                        as_it_is.append(f"{path.name}:{call.lineno}")
                if "ValidationError" in takes:
                    break
    assert seen > 50, "the lines are not found any more"
    assert as_it_is == []
