"""Coding Runs that keep running when their stream closes (spec 016 T080), as the SDK reads them.

A stream started with ``keep_running`` is followed again (``GET /v1/runs/{id}/stream``) after the
last frame read when its connection is lost, or at once when the platform lets a slow reader go;
``follow_run_stream`` follows such a Run from any process. Core is played by ``httpx``'s mock
transport, so each lost connection, refusal and frame is the test's.
"""

import asyncio
import json
from typing import Any, Callable, Iterable, List, Optional, Union

import httpx
import pytest

from projectdavid import CodingStreamEvent, ContentEvent
from projectdavid.clients import inference_client as inference_module
from projectdavid.clients.inference_client import InferenceClient
from projectdavid.clients.synchronous_inference_wrapper import (
    SynchronousInferenceStream,
)

RUN = "run_kept"
REQUEST = {
    "model": "bedrock/coder",
    "thread_id": "thread_1",
    "message_id": "message_1",
    "run_id": RUN,
    "assistant_id": "asst_1",
}
BASE = 1766000000123


def frame(number: int, **data: Any) -> bytes:
    """A frame of the Run's stream, with its id."""
    data = data or {"type": "content", "content": f"part {number}"}
    return f"id: {BASE}-{number}\ndata: {json.dumps(data)}\n\n".encode()


DONE = f"id: {BASE}-99\ndata: [DONE]\n\n".encode()
BEHIND = b'data: {"type": "coding_stream", "status": "behind"}\n\n'


class Body(httpx.AsyncByteStream):
    """A response body that sends its parts, then loses its connection with ``error``."""

    def __init__(self, parts: Iterable[bytes], error: Optional[Exception]) -> None:
        self.parts, self.error = list(parts), error

    async def __aiter__(self):
        for part in self.parts:
            yield part
        if self.error is not None:
            raise self.error


def stream(*parts: bytes, lost: Optional[Exception] = None) -> httpx.Response:
    return httpx.Response(
        200, headers={"Content-Type": "text/event-stream"}, stream=Body(parts, lost)
    )


def refused(status: int, detail: str = "refused") -> httpx.Response:
    return httpx.Response(status, json={"detail": detail})


Answer = Union[httpx.Response, Exception]


class Core:
    """Answers each request in turn (a response, or an error raised before any answer)."""

    def __init__(self, *answers: Answer) -> None:
        self.answers: List[Answer] = list(answers)
        self.requests: List[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert self.answers, f"no answer left for {request.method} {request.url.path}"
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def seen(self) -> List[tuple]:
        """Each request: (method, path, Last-Event-ID)."""
        return [
            (r.method, r.url.path, r.headers.get("Last-Event-ID"))
            for r in self.requests
        ]


class Clock:
    """``asyncio`` for the inference client, its waits recorded and not waited."""

    def __init__(self) -> None:
        self.waits: List[float] = []

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    async def sleep(self, delay: float) -> None:
        self.waits.append(delay)


@pytest.fixture
def clock(monkeypatch) -> Clock:
    recorded = Clock()
    monkeypatch.setattr(inference_module, "asyncio", recorded)
    return recorded


@pytest.fixture
def serve(monkeypatch) -> Callable[..., Core]:
    """Play Core for the inference client's requests with these answers."""
    real = httpx.AsyncClient

    def play(*answers: Answer) -> Core:
        core = Core(*answers)
        transport = httpx.MockTransport(core)
        monkeypatch.setattr(
            inference_module.httpx,
            "AsyncClient",
            lambda **kwargs: real(transport=transport, **kwargs),
        )
        return core

    return play


def client() -> InferenceClient:
    return InferenceClient(base_url="http://core.test", api_key="pd-key")


def collect(chunks) -> List[Any]:
    async def read() -> List[Any]:
        return [chunk async for chunk in chunks]

    return asyncio.run(read())


def contents(chunks: List[Any]) -> List[str]:
    return [chunk.get("content") for chunk in chunks]


def test_keep_running_is_sent_only_when_asked_and_needs_a_stream(serve):
    core = serve(stream(b"data: [DONE]\n\n"), stream(DONE))
    collect(client().stream_inference_response(**REQUEST))
    collect(client().stream_inference_response(**REQUEST, keep_running=True))

    plain, kept = (json.loads(r.content) for r in core.requests)
    assert "keep_running" not in plain
    assert kept["keep_running"] is True
    # A Run keeps running only when it is streamed: refused before anything is sent.
    with pytest.raises(ValueError, match="keep_running needs stream=True"):
        collect(
            client().stream_inference_response(
                **REQUEST, stream=False, keep_running=True
            )
        )
    assert len(core.requests) == 2


def test_a_lost_connection_is_followed_after_the_last_frame_read(serve, clock):
    lost = httpx.ReadError("connection lost")
    core = serve(
        stream(frame(1), frame(2), lost=lost),
        stream(frame(3), DONE),
    )

    chunks = collect(client().stream_inference_response(**REQUEST, keep_running=True))

    # Every frame once, in turn: the follow starts after the last frame read.
    assert contents(chunks) == ["part 1", "part 2", "part 3"]
    assert core.seen() == [
        ("POST", "/v1/completions", None),
        ("GET", f"/v1/runs/{RUN}/stream", f"{BASE}-2"),
    ]
    assert core.requests[1].headers["X-API-Key"] == "pd-key"
    assert clock.waits == [inference_module.FOLLOW_WAITS[0]]


def test_a_reader_the_platform_let_go_follows_at_once_from_its_last_frame(serve, clock):
    # Core lets a reader go that fell too far behind: a note, then the end of its response.
    core = serve(stream(frame(1), BEHIND), stream(frame(2), DONE))

    chunks = collect(client().stream_inference_response(**REQUEST, keep_running=True))

    assert contents(chunks) == [
        "part 1",
        "part 2",
    ]  # the note is the client's, not shown
    assert core.seen()[1] == ("GET", f"/v1/runs/{RUN}/stream", f"{BASE}-1")
    assert clock.waits == [0.0]


def test_the_waits_grow_start_again_after_a_frame_and_then_give_up(serve, clock):
    def unreachable() -> httpx.ConnectError:
        return httpx.ConnectError("unreachable")

    last = unreachable()
    core = serve(
        stream(frame(1), lost=httpx.ReadError("lost")),
        unreachable(),
        stream(frame(2), lost=httpx.RemoteProtocolError("incomplete chunked read")),
        unreachable(),
        unreachable(),
        unreachable(),
        unreachable(),
        last,
    )

    chunks: List[Any] = []

    async def read() -> None:
        async for chunk in client().stream_inference_response(
            **REQUEST, keep_running=True
        ):
            chunks.append(chunk)

    with pytest.raises(httpx.ConnectError) as raised:
        asyncio.run(read())

    assert raised.value is last  # the error of the last try
    assert contents(chunks) == ["part 1", "part 2"]
    waits = inference_module.FOLLOW_WAITS
    # Longer each time; a frame read starts the count again; five tries in a row at most.
    assert clock.waits == [waits[0], waits[1], waits[0], *waits[1:]]
    assert [h for _, _, h in core.seen()] == [None] + [f"{BASE}-1"] * 2 + [
        f"{BASE}-2"
    ] * 5


def test_a_run_with_nothing_to_follow_ends_with_the_error_that_lost_its_stream(
    serve, clock
):
    lost = httpx.ReadError("connection lost")
    serve(
        stream(frame(1), lost=lost),
        refused(404, "This Run has no stream to follow."),
    )
    chunks: List[Any] = []

    async def read() -> None:
        async for chunk in client().stream_inference_response(
            **REQUEST, keep_running=True
        ):
            chunks.append(chunk)

    with pytest.raises(httpx.ReadError) as raised:
        asyncio.run(read())
    assert raised.value is lost
    assert contents(chunks) == ["part 1"]


@pytest.mark.parametrize(
    "answer",
    [
        httpx.ConnectError("unreachable"),
        httpx.ConnectTimeout("no connection"),
        refused(409, "This Run is running already: follow its stream."),
        refused(503, "Runs that keep running are not available now."),
    ],
)
def test_a_request_that_never_reached_the_run_is_not_followed(serve, clock, answer):
    core = serve(answer)
    with pytest.raises((httpx.TransportError, httpx.HTTPStatusError)):
        collect(client().stream_inference_response(**REQUEST, keep_running=True))
    assert len(core.requests) == 1
    assert clock.waits == []


def test_follow_run_stream_reads_after_a_frame_and_retries_a_server_error(serve, clock):
    core = serve(
        refused(503, "Runs that keep running are not available now."),
        stream(frame(4, type="coding_stream", status="lost", frames=2), frame(7), DONE),
    )

    chunks = collect(client().follow_run_stream(RUN, after=f"{BASE}-3"))

    assert chunks == [
        {"type": "coding_stream", "status": "lost", "frames": 2},
        {"type": "content", "content": "part 7"},
    ]
    assert core.seen() == [
        ("GET", f"/v1/runs/{RUN}/stream", f"{BASE}-3"),
        ("GET", f"/v1/runs/{RUN}/stream", f"{BASE}-3"),
    ]
    assert clock.waits == [inference_module.FOLLOW_WAITS[0]]


def test_follow_run_stream_says_a_refusal_and_checks_its_arguments(serve, clock):
    core = serve(refused(404, "This Run has no stream to follow."))
    with pytest.raises(httpx.HTTPStatusError) as raised:
        collect(client().follow_run_stream(RUN))
    assert raised.value.response.status_code == 404
    assert core.seen() == [("GET", f"/v1/runs/{RUN}/stream", None)]

    for run_id, after in [
        ("", None),
        ("a/b", None),
        (None, None),
        (RUN, "7"),
        (RUN, "x-1"),
    ]:
        with pytest.raises(ValueError):
            collect(client().follow_run_stream(run_id, after=after))
    assert len(core.requests) == 1


def test_the_synchronous_stream_follows_and_maps_what_the_stream_says_of_itself(
    serve, clock
):
    serve(
        stream(
            frame(2, type="coding_stream", status="lost"),
            frame(3, type="coding_stream", status="omitted", bytes=2_000_000),
            frame(4),
            frame(5, type="coding_stream", status="worker_lost"),
        )
    )
    mapper = SynchronousInferenceStream(client())
    mapper.setup(
        thread_id="thread_1",
        assistant_id="asst_1",
        message_id="message_1",
        run_id=RUN,
    )

    events = list(mapper.follow_events(after=f"{BASE}-1"))

    lost, omitted, content, worker = events
    assert isinstance(lost, CodingStreamEvent)
    assert lost.to_dict() == {
        "run_id": RUN,
        "status": "lost",
        "frames": None,
        "size": None,
        "type": "coding_stream",
    }
    assert (lost.status, lost.frames, lost.size, lost.run_id) == (
        "lost",
        None,
        None,
        RUN,
    )
    assert (omitted.status, omitted.size) == ("omitted", 2_000_000)
    assert isinstance(content, ContentEvent) and content.content == "part 4"
    assert (worker.status, str(worker)) == ("worker_lost", "worker_lost")


def test_the_synchronous_stream_asks_to_keep_running_only_when_told(serve, clock):
    core = serve(stream(DONE), stream(DONE))
    mapper = SynchronousInferenceStream(client())
    mapper.setup(
        thread_id="thread_1",
        assistant_id="asst_1",
        message_id="message_1",
        run_id=RUN,
    )
    list(mapper.stream_chunks(model="bedrock/coder"))
    list(mapper.stream_events(model="bedrock/coder", keep_running=True))

    plain, kept = (json.loads(r.content) for r in core.requests)
    assert "keep_running" not in plain
    assert kept["keep_running"] is True


def test_with_ids_gives_each_frame_its_id_and_a_note_none(serve, clock):
    """Spec 016 P1: a caller that relays the stream needs the ids to resume it."""
    note = f'id: {BASE}-3\ndata: {{"type": "coding_stream", "status": "lost"}}\n\n'.encode()
    unnumbered = b'data: {"type": "content", "content": "no id"}\n\n'
    badly_numbered = b'id: not-an-id\ndata: {"type": "content", "content": "odd"}\n\n'
    core = serve(
        stream(frame(1), frame(2), unnumbered, badly_numbered, note, DONE),
        stream(frame(4), DONE),
    )

    items = collect(
        client().stream_inference_response(**REQUEST, keep_running=True, with_ids=True)
    )

    # Each item is (id, chunk); an id that the platform did not number, or that is no frame id,
    # is None, so that nothing a caller resumes from can be made up by the stream.
    assert [(item[0], item[1].get("content")) for item in items] == [
        (f"{BASE}-1", "part 1"),
        (f"{BASE}-2", "part 2"),
        (None, "no id"),
        (None, "odd"),
        (f"{BASE}-3", None),
    ]
    assert items[-1][1]["status"] == "lost"
    # The ids are the same ones that the follow after a lost connection reads from.
    assert core.seen() == [("POST", "/v1/completions", None)]


def test_with_ids_survives_a_follow_after_a_lost_connection(serve, clock):
    lost = httpx.ReadError("connection lost")
    core = serve(stream(frame(1), frame(2), lost=lost), stream(frame(3), DONE))

    items = collect(
        client().stream_inference_response(**REQUEST, keep_running=True, with_ids=True)
    )

    assert [item[0] for item in items] == [f"{BASE}-1", f"{BASE}-2", f"{BASE}-3"]
    assert core.seen()[1] == ("GET", f"/v1/runs/{RUN}/stream", f"{BASE}-2")


def test_follow_run_stream_gives_ids_only_when_asked(serve, clock):
    serve(stream(frame(5), frame(6), DONE), stream(frame(5), frame(6), DONE))

    plain = collect(client().follow_run_stream(RUN, after=f"{BASE}-4"))
    with_ids = collect(
        client().follow_run_stream(RUN, after=f"{BASE}-4", with_ids=True)
    )

    # Without the option nothing changes: the chunks, as before.
    assert contents(plain) == ["part 5", "part 6"]
    assert all(isinstance(chunk, dict) for chunk in plain)
    assert [(i, c["content"]) for i, c in with_ids] == [
        (f"{BASE}-5", "part 5"),
        (f"{BASE}-6", "part 6"),
    ]


def test_with_ids_needs_a_stream_that_keeps_running(serve):
    core = serve()
    for kwargs in (
        {},
        {"keep_running": False},
        {"stream": False, "keep_running": True},
    ):
        with pytest.raises(ValueError, match="with_ids needs keep_running=True"):
            collect(
                client().stream_inference_response(**REQUEST, with_ids=True, **kwargs)
            )
    assert core.requests == []


def test_the_synchronous_stream_passes_the_ids_on(serve, clock):
    core = serve(
        stream(frame(1), frame(2), DONE),
        stream(frame(3), frame(4, type="call_arguments"), frame(5), DONE),
    )
    mapper = SynchronousInferenceStream(client())
    mapper.setup(
        thread_id="thread_1",
        assistant_id="asst_1",
        message_id="message_1",
        run_id=RUN,
    )

    started = list(
        mapper.stream_chunks(model="bedrock/coder", keep_running=True, with_ids=True)
    )
    followed = list(mapper.follow_chunks(after=f"{BASE}-2", with_ids=True))

    assert [(i, c["content"], c["run_id"]) for i, c in started] == [
        (f"{BASE}-1", "part 1", RUN),
        (f"{BASE}-2", "part 2", RUN),
    ]
    # The suppressed chunk (a call's arguments) takes its id with it, as its chunk is not shown.
    assert [(i, c["content"]) for i, c in followed] == [
        (f"{BASE}-3", "part 3"),
        (f"{BASE}-5", "part 5"),
    ]
    assert json.loads(core.requests[0].content)["keep_running"] is True
    assert core.seen()[1] == ("GET", f"/v1/runs/{RUN}/stream", f"{BASE}-2")
