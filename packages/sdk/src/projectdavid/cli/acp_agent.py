"""``projectdavid-code --acp``: the coding agent in an editor, over the Agent Client Protocol.

Spec 016, contracts/clients-and-self-hosting.md section 6; research D35. An editor that speaks ACP
version 1 starts this command and talks to it on standard input and output (the protocol's Python
SDK, ``agent-client-protocol``, Apache 2.0, the ``acp`` extra):

* ``session/new`` packs the session's directory (the repository it is in) into the workspace of
  a new thread, and the ACP session is that thread;
* ``session/set_mode`` chooses ``build`` (the default), ``approve`` or ``plan`` for the prompts
  that follow; in approve mode each command and each change waits for the editor's permission
  (``session/request_permission``) before it runs in the sandbox, and one that the user rejects
  is not run (tasks T045);
* ``session/prompt`` adds the prompt to the thread and starts a coding Run, whose events come back
  as ``session/update`` notifications: the model's text as message chunks, each terminal command
  as an ``execute`` tool call with its output, each file_editor call as a ``read`` or ``edit``
  tool call with its diff;
* ``session/cancel`` cancels the Run and closes its stream; a Run otherwise keeps running when its
  stream closes, and a lost connection is followed again (tasks T080);
* in build and approve mode a prompt ends with the workspace's changes, shown file by file as
  one ``edit`` tool call that asks for the editor's permission (``session/request_permission``);
  only once the user allows it does ``git apply`` change the files here, all of them or none.
  Nothing is committed.

The agent's tools run in Core's sandbox, so the editor's terminal and its MCP servers are not used;
of the editor's file system only reads are used, to refuse changes to a file whose open buffer has
changes that are not saved.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import re
import sys
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    Callable,
    Dict,
    List,
    Literal,
    Mapping,
    Optional,
    TextIO,
    Tuple,
    Union,
    cast,
)
from urllib.parse import urlparse
from urllib.request import url2pathname

import httpx
from acp import PROTOCOL_VERSION, Agent, RequestError, run_agent
from acp.interfaces import Client
from acp.schema import (
    AgentCapabilities,
    AgentMessageChunk,
    AgentPlanUpdate,
    AllowedOutcome,
    AudioContentBlock,
    ClientCapabilities,
    ContentToolCallContent,
    EmbeddedResourceContentBlock,
    FileEditToolCallContent,
    ImageContentBlock,
    Implementation,
    InitializeResponse,
    NewSessionResponse,
    PermissionOption,
    PlanEntry,
    PromptResponse,
    ResourceContentBlock,
    SessionMode,
    SessionModeState,
    SetSessionModeResponse,
    TextContentBlock,
    TextResourceContents,
    ToolCallLocation,
    ToolCallProgress,
    ToolCallStart,
    ToolCallUpdate,
)

from projectdavid.cli.code import (
    EXIT_OK,
    PROG,
    WORKSPACE,
    CodeError,
    CodingAgent,
    Commands,
    Declaration,
    FileChange,
    _http_failure,
    apply_diff,
    declaration_of,
    exact,
    exact_line,
    explore_line,
    find_root,
    mode_of,
    open_deployment,
    preview_diff,
    result_facts,
    settle_apply,
    stream_note,
    unseen,
    write_private,
)
from projectdavid.clients.workspaces_client import WorkspaceTooLarge
from projectdavid.entity import Entity
from projectdavid.events import (
    CodingApprovalEvent,
    CodingCallEvent,
    CodingEditEvent,
    CodingExploreEvent,
    CodingOutputEvent,
    CodingResultEvent,
    CodingStreamEvent,
    CodingTasksEvent,
    ContentEvent,
    StreamEvent,
    WebStatusEvent,
)

#: JSON-RPC error codes.
INVALID_REQUEST = -32600
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

MODES = {
    "build": SessionMode(
        id="build",
        name="Build",
        description=(
            "The agent changes files and runs commands in its sandbox; at the end you review "
            "its changes before they reach your files."
        ),
    ),
    "approve": SessionMode(
        id="approve",
        name="Approve",
        description=(
            "The agent asks before each command and each change in its sandbox; at the end you "
            "review its changes before they reach your files."
        ),
    ),
    "plan": SessionMode(
        id="plan",
        name="Plan",
        description="The agent reads and runs commands in its sandbox but changes no file.",
    ),
}
#: The modes whose prompts end with the workspace's changes to apply.
WRITE_MODES = ("build", "approve")

#: The characters of a command's output that its tool call shows (the end of it).
OUTPUT_LIMIT = 64 * 1024
#: Files larger than this are named, not shown, in the changes to apply.
SHOWN_LIMIT = 1024 * 1024
#: The permission to apply the workspace's changes.
APPLY = "apply"
SKIP = "skip"
#: The permission to run a call that waits (approve mode), and the ends of one that did not run.
RUN = "run"
NOT_RUN = ("declined", "expired")
#: A task's status in the protocol's plan.
PLAN_STATUS: Dict[str, Literal["pending", "in_progress", "completed"]] = {
    "todo": "pending",
    "in_progress": "in_progress",
    "done": "completed",
}

ToolKind = Literal["read", "edit", "execute", "search", "fetch", "other"]
#: A file_editor operation's words in a tool call's title, and the call's kind.
EDITOR_CALLS: Dict[str, Tuple[str, ToolKind]] = {
    "view": ("Read", "read"),
    "create": ("Create", "edit"),
    "str_replace": ("Edit", "edit"),
    "insert": ("Edit", "edit"),
    "undo_edit": ("Undo the last edit of", "edit"),
}
#: What a call outside of the session does (tasks T144), for a tool call's title, and its kind.
OUTSIDE_CALLS: Dict[str, Tuple[str, ToolKind]] = {
    "web_search": ("Search the web for {query}", "search"),
    "web_read": ("Open {url}", "fetch"),
    "web_scroll": ("Read part {part} of {url}", "read"),
    "web_find": ("Look for {query} on {url}", "search"),
    "mcp_call": ("Call {name} of the MCP server {server}", "other"),
}
#: The words for a yes and for a no to such a call that waits.
OUTSIDE_ANSWERS = {
    "web_search": ("Search", "Don't search"),
    "web_read": ("Open the page", "Don't open it"),
    "mcp_call": ("Make the call", "Don't make it"),
}

#: Beside a change whose text holds characters that the editor may not show.
TEXT_UNSEEN = "The change holds characters that nobody would see in it: {}."

Update = Union[AgentMessageChunk, AgentPlanUpdate, ToolCallStart, ToolCallProgress]
PromptBlock = Union[
    TextContentBlock,
    ImageContentBlock,
    AudioContentBlock,
    ResourceContentBlock,
    EmbeddedResourceContentBlock,
]


def _version() -> str:
    try:
        return metadata.version("projectdavid")
    except metadata.PackageNotFoundError:
        return "unknown"


def _fenced(text: str, info: str = "") -> str:
    """``text`` as a Markdown code block whose fence no line of it can close."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{info}\n{text.rstrip(chr(10))}\n{fence}"


def _code(text: Optional[str]) -> str:
    """``text`` as inline Markdown code, with nothing in it that nobody would see."""
    text = exact_line(text)
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * (longest + 1)
    padded = f" {text} " if text.startswith("`") or text.endswith("`") else text
    return f"{fence}{padded}{fence}"


def _shown(text: str) -> ContentToolCallContent:
    return ContentToolCallContent(content=TextContentBlock(text=text))


def _local_path(root: Path, path: Optional[str]) -> Optional[Path]:
    """The file here that a path in the session's workspace stands for."""
    if not path or not (path == WORKSPACE or path.startswith(WORKSPACE + "/")):
        return None
    parts = PurePosixPath(path[len(WORKSPACE) :].lstrip("/")).parts
    if ".." in parts:
        return None
    return root.joinpath(*parts)


def _workspace_path(root: Path, uri: str) -> Optional[str]:
    """The path in the session's workspace of a ``file:`` URI under ``root``."""
    parsed = urlparse(uri)
    if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
        return None
    local = Path(url2pathname(parsed.path))
    for candidate in (local, local.resolve()):
        try:
            relative = candidate.relative_to(root)
        except ValueError:
            continue
        return str(PurePosixPath(WORKSPACE, *relative.parts))
    return None


def _text(data: Optional[bytes]) -> Optional[str]:
    if data is None:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _same_text(left: str, right: str) -> bool:
    """Equal but for line endings (an editor's buffer may keep CRLF files as LF)."""
    return left.replace("\r\n", "\n") == right.replace("\r\n", "\n")


@dataclass
class _Call:
    """A coding call of the Run, as the editor's tool call ``call_id``."""

    call_id: str
    tool: str
    output: str = ""
    #: The last answer of a call that is no command, until its result is known.
    answer: str = ""
    #: What the call would do, as the editor shows it: from its start for a call to an MCP server,
    #: else from when it waited for the user (approve mode).
    proposed: List[Union[FileEditToolCallContent, ContentToolCallContent]] = field(
        default_factory=list
    )


@dataclass
class _Session:
    """An ACP session: a thread whose workspace is ``root`` packed."""

    root: Path
    thread_id: str
    mode: str
    #: The prompt being answered, and its Run's stream.
    turn: Optional[asyncio.Task[Any]] = None
    stream: Optional[asyncio.Task[None]] = None
    cancelled: bool = False
    calls: Dict[str, _Call] = field(default_factory=dict)
    commands: Commands = field(default_factory=Commands)
    last_call: Optional[str] = None
    counter: int = 0


class CodingAcpAgent:
    """The coding agent as an ACP agent: sessions are threads and prompts are coding Runs.

    It implements the protocol's methods that it supports and no other: it is not a subclass of
    ``acp.Agent``, whose empty methods would answer the ones that it leaves out (``session/load``
    among them) as if they had worked.
    """

    def __init__(
        self,
        coding: CodingAgent,
        *,
        model: str,
        network: bool = False,
        mode: str = "build",
        explore: bool = False,
        hosts: Tuple[str, ...] = (),
        credentials: Tuple[str, ...] = (),
    ) -> None:
        self.coding = coding
        self.model = model
        self.network = network
        self.explore = explore
        self.hosts = hosts
        self.credentials = credentials
        self.initial_mode = mode
        self.sessions: Dict[str, _Session] = {}
        self.can_read = False
        self._conn: Optional[Client] = None

    # -- the protocol ------------------------------------------------------------------------

    def on_connect(self, conn: Client) -> None:
        self._conn = conn

    async def initialize(
        self,
        protocol_version: int,
        client_capabilities: Optional[ClientCapabilities] = None,
        client_info: Optional[Implementation] = None,
        **kwargs: Any,
    ) -> InitializeResponse:
        files = client_capabilities.fs if client_capabilities is not None else None
        self.can_read = bool(files is not None and files.read_text_file)
        return InitializeResponse(
            protocol_version=PROTOCOL_VERSION,
            # No session/load, text and file links in prompts only, no MCP servers.
            agent_capabilities=AgentCapabilities(),
            agent_info=Implementation(
                name=PROG, title="Project David coding agent", version=_version()
            ),
        )

    async def new_session(
        self,
        cwd: str,
        additional_directories: Optional[List[str]] = None,
        mcp_servers: Optional[List[Any]] = None,
        **kwargs: Any,
    ) -> NewSessionResponse:
        directory = Path(cwd)
        if not directory.is_absolute() or not directory.is_dir():
            raise RequestError(INVALID_PARAMS, f"Not a directory: {cwd}")

        def start() -> Tuple[Path, str]:
            root, _is_git = find_root(directory)
            thread_id, _status = self.coding.new_thread(root)
            return root, thread_id

        try:
            root, thread_id = await asyncio.to_thread(start)
        except WorkspaceTooLarge as exc:
            raise RequestError(INTERNAL_ERROR, str(exc)) from None
        except (httpx.HTTPError, CodeError) as exc:
            raise self._failure(exc) from None
        self.sessions[thread_id] = _Session(root, thread_id, self.initial_mode)
        return NewSessionResponse(
            session_id=thread_id,
            modes=SessionModeState(
                current_mode_id=self.initial_mode, available_modes=list(MODES.values())
            ),
        )

    async def set_session_mode(
        self, session_id: str, mode_id: str, **kwargs: Any
    ) -> SetSessionModeResponse:
        session = self._session(session_id)
        if mode_id not in MODES:
            raise RequestError(
                INVALID_PARAMS,
                f"No mode {mode_id!r}: the modes are build, approve and plan.",
            )
        session.mode = mode_id
        return SetSessionModeResponse()

    async def prompt(
        self, session_id: str, prompt: List[PromptBlock], **kwargs: Any
    ) -> PromptResponse:
        session = self._session(session_id)
        if session.turn is not None and not session.turn.done():
            raise RequestError(
                INVALID_REQUEST,
                "A prompt is already running in this session: wait for it, or cancel it.",
            )
        text = self._prompt_text(session, prompt)
        session.turn = asyncio.current_task()
        session.cancelled = False
        session.calls.clear()
        session.last_call = None
        try:
            return await self._turn(session, text)
        except (httpx.HTTPError, CodeError) as exc:
            raise self._failure(exc) from None
        finally:
            session.turn = None
            session.stream = None

    async def cancel(self, session_id: str, **kwargs: Any) -> None:
        session = self.sessions.get(session_id)
        if session is None or session.turn is None:
            return
        session.cancelled = True
        if session.stream is not None:
            session.stream.cancel()

    # -- a prompt ----------------------------------------------------------------------------

    async def _turn(self, session: _Session, text: str) -> PromptResponse:
        declaration = Declaration(
            mode=session.mode,
            network=self.network,
            explore=self.explore,
            hosts=self.hosts,
            credentials=self.credentials,
        )

        def start() -> Tuple[str, str, str]:
            assistant_id = self.coding.assistant(declaration, self.model)
            message_id, run_id = self.coding.start_run(
                session.thread_id, assistant_id, text, self.model
            )
            return assistant_id, message_id, run_id

        assistant_id, message_id, run_id = await asyncio.to_thread(start)
        self.coding.state.remember_model(self.model)
        if session.cancelled:
            await asyncio.to_thread(self.coding.cancel, run_id)
            return PromptResponse(stop_reason="cancelled")

        stream = asyncio.ensure_future(
            self._stream(session, assistant_id, message_id, run_id)
        )
        session.stream = stream
        try:
            await stream
        except asyncio.CancelledError:
            # The Run keeps running when its stream closes (tasks T080): cancel it.
            if not session.cancelled:  # the request itself was cancelled
                stream.cancel()
                await asyncio.to_thread(self.coding.cancel, run_id)
                raise
            await asyncio.to_thread(self.coding.cancel, run_id)
            return PromptResponse(stop_reason="cancelled")
        except httpx.TransportError as exc:
            raise RequestError(
                INTERNAL_ERROR,
                f"The Run's stream was lost ({str(exc) or type(exc).__name__}) and could not "
                "be followed again: the Run may go on. The workspace keeps what the Run "
                "changed so far.",
            ) from None

        status, error = await asyncio.to_thread(self.coding.outcome, run_id)
        if status != "completed":
            await self._say(
                session, f"The Run ended as {status}" + (f": {error}" if error else ".")
            )
        if session.mode in WRITE_MODES and not session.cancelled:
            await self._offer_changes(session, run_id)
        return PromptResponse(
            stop_reason="cancelled" if session.cancelled else "end_turn"
        )

    async def _stream(
        self, session: _Session, assistant_id: str, message_id: str, run_id: str
    ) -> None:
        events = self.coding.events(
            thread_id=session.thread_id,
            assistant_id=assistant_id,
            message_id=message_id,
            run_id=run_id,
            model=self.model,
        )
        try:
            async for event in events:
                await self._show(session, event)
        finally:
            await events.aclose()

    def _prompt_text(self, session: _Session, prompt: List[PromptBlock]) -> str:
        """The prompt as the message's text: file links become paths in the workspace."""
        inline: List[str] = []
        attached: List[str] = []
        for block in prompt:
            if isinstance(block, TextContentBlock):
                inline.append(block.text)
            elif isinstance(block, ResourceContentBlock):
                inline.append(self._reference(session, block.uri))
            elif isinstance(block, EmbeddedResourceContentBlock) and isinstance(
                block.resource, TextResourceContents
            ):
                named = self._reference(session, block.resource.uri)
                inline.append(named)
                attached.append(f"{named}:\n{_fenced(block.resource.text)}")
            else:
                raise RequestError(
                    INVALID_PARAMS,
                    "This agent takes text and links to files; not images, audio or other "
                    "content.",
                )
        text = "".join(inline).strip()
        if attached:
            text += "\n\n" + "\n\n".join(attached)
        if not text:
            raise RequestError(INVALID_PARAMS, "The prompt is empty.")
        return text

    @staticmethod
    def _reference(session: _Session, uri: str) -> str:
        return _code(_workspace_path(session.root, uri) or uri)

    # -- the Run's events --------------------------------------------------------------------

    async def _show(self, session: _Session, event: StreamEvent) -> None:
        if isinstance(event, ContentEvent):
            if event.content:
                await self._update(
                    session,
                    AgentMessageChunk(content=TextContentBlock(text=event.content)),
                )
        elif isinstance(event, CodingCallEvent):
            await self._call(session, event)
        elif isinstance(event, CodingOutputEvent):
            call = self._call_of(session, event.action_id)
            # A file's view is the model's to read; a command's output is shown.
            if call is not None and call.tool == "terminal" and event.content:
                call.output += event.content
                if len(call.output) > OUTPUT_LIMIT:
                    call.output = call.output[-OUTPUT_LIMIT:]
                await self._update(
                    session,
                    ToolCallProgress(
                        tool_call_id=call.call_id,
                        content=[_shown(_fenced(call.output))],
                    ),
                )
            elif call is not None:
                call.answer = event.content
        elif isinstance(event, CodingEditEvent):
            call = self._call_of(session, event.action_id)
            if call is not None and event.diff:
                await self._update(
                    session,
                    ToolCallProgress(
                        tool_call_id=call.call_id,
                        content=[_shown(_fenced(event.diff, "diff"))],
                    ),
                )
        elif isinstance(event, CodingApprovalEvent):
            await self._approval(session, event)
        elif isinstance(event, CodingResultEvent):
            await self._result(session, event)
        elif isinstance(event, CodingStreamEvent):
            said = stream_note(event)
            if said:
                await self._say(session, f"[{said}]")
        elif isinstance(event, CodingExploreEvent):
            await self._explore(session, event)
        elif isinstance(event, CodingTasksEvent):
            # The model's task list, which the editor shows as the agent's plan.
            entries = [
                PlanEntry(
                    content=exact_line(task["title"]),
                    priority="medium",
                    status=PLAN_STATUS[task["status"]],
                )
                for task in event.tasks
            ]
            await self._update(session, AgentPlanUpdate(entries=entries))
        elif isinstance(event, WebStatusEvent) and event.status == "failed":
            # A web tool's own word on a call: the call's result says how it ended.
            if event.tool_call_id is None:
                await self._say(session, f"Error: {event.message}")

    async def _call(self, session: _Session, event: CodingCallEvent) -> None:
        session.counter += 1
        call_id = event.action_id or f"call-{session.counter}"
        session.calls[call_id] = _Call(call_id, event.tool)
        session.commands.add(event)
        session.last_call = call_id
        locations = content = None
        kind: ToolKind
        if event.operation in OUTSIDE_CALLS:
            title, kind = OUTSIDE_CALLS[event.operation]
            title = title.format(
                query=_code(event.query),
                url=_code(event.url),
                part=(event.page or 0) + 1,
                name=_code(event.name),
                server=_code(event.server),
            )
            if event.arguments:
                content = [_shown(_fenced(exact(event.arguments), "json"))]
                session.calls[call_id].proposed = [*content]
        elif event.operation == "skill":
            title, kind = f"Use the skill {_code(event.name)}", "read"
        elif event.tool == "terminal":
            kind = "execute"
            where = "the terminal"
            if event.background_id:
                where = f"{_code(session.commands.numbered(event.background_id))} in the background"
            if event.operation == "reset":
                title = f"Stop {where}" if event.background_id else "Reset the terminal"
                title += f", then run {_code(event.command)}" if event.command else ""
            elif event.operation == "input":
                title = f"Type {_code(event.command)} into {where}"
            elif event.background_id:
                title = f"Read {where}"
            else:
                title = _code(event.command)
                title += " in the background" if event.background else ""
        else:
            local = _local_path(session.root, event.path)
            shown = event.path or ""
            if local is not None:
                shown = local.relative_to(session.root).as_posix()
                if shown == ".":
                    shown = session.root.name
                locations = [ToolCallLocation(path=str(local))]
            verb, kind = EDITOR_CALLS.get(
                event.operation, (event.operation or event.tool, "other")
            )
            title = f"{verb} {exact_line(shown)}".rstrip()
        raw_input = {
            key: value
            for key, value in (
                ("tool", event.tool),
                ("operation", event.operation),
                ("command", event.command),
                ("path", event.path),
                ("note", event.note),
                ("query", event.query),
                ("url", event.url),
                ("page", event.page),
                ("server", event.server),
                ("name", event.name),
                ("arguments", event.arguments),
            )
            if value or (key == "page" and value is not None)
        }
        await self._update(
            session,
            ToolCallStart(
                tool_call_id=call_id,
                title=title,
                kind=kind,
                status="in_progress",
                locations=locations,
                content=[*content] if content else None,
                raw_input=raw_input,
            ),
        )

    async def _result(self, session: _Session, event: CodingResultEvent) -> None:
        call = self._call_of(session, event.action_id)
        if call is None:
            return
        session.commands.number(event)
        facts = result_facts(event, session.commands)
        failed = event.outcome in ("refused", "failed") + NOT_RUN or (
            event.outcome == "ok" and event.exit_code not in (None, 0)
        )
        content: List[Union[FileEditToolCallContent, ContentToolCallContent]] = []
        if call.tool == "terminal":
            shown = _fenced(call.output) if call.output else ""
            if facts:
                shown = (shown + "\n" if shown else "") + "[" + "] [".join(facts) + "]"
            content = [_shown(shown)] if shown else []
        elif event.outcome in NOT_RUN:
            # The change stays shown, under the fact that it was not made.
            content = call.proposed + [_shown("[" + "] [".join(facts) + "]")]
        elif event.outcome == "refused" and call.answer:
            # The user did not refuse it: the platform's own words say why it was not run.
            content = call.proposed + [_shown(_fenced(call.answer))]
        call.answer = ""
        await self._update(
            session,
            ToolCallProgress(
                tool_call_id=call.call_id,
                status="failed" if failed else "completed",
                content=[*content] if content else None,
                raw_output={
                    "outcome": event.outcome,
                    "exit_code": event.exit_code,
                    "truncated": event.truncated,
                    "refused_hosts": list(event.refused_hosts),
                },
            ),
        )

    async def _explore(self, session: _Session, event: CodingExploreEvent) -> None:
        """An ``explore`` call (tasks T081) as one tool call whose content lists what its
        explorers did, one line each."""
        shown = explore_line(event)
        if event.event in ("started", "refused"):
            session.counter += 1
            call_id = event.action_id or f"call-{session.counter}"
            started = _Call(call_id, "explore", output=shown or "")
            session.calls[call_id] = started
            count = event.tasks or 0
            title = (
                "Explore"
                if event.event == "refused"
                else f"Explore with {count} explorer{'' if count == 1 else 's'}"
            )
            await self._update(
                session,
                ToolCallStart(
                    tool_call_id=call_id,
                    title=title,
                    kind="search",
                    status="failed" if event.event == "refused" else "in_progress",
                    content=[_shown(started.output)] if started.output else None,
                    raw_input={"tool": "explore", "tasks": count},
                ),
            )
            return
        call = session.calls.get(event.action_id or "")
        if call is None or call.tool != "explore":
            return
        if shown and event.event != "finished":
            call.output = f"{call.output}\n{shown}" if call.output else shown
            if len(call.output) > OUTPUT_LIMIT:
                call.output = call.output[-OUTPUT_LIMIT:]
        status: Optional[Literal["completed", "failed"]] = None
        if event.event == "finished":
            status = "completed" if event.outcome == "ok" else "failed"
        await self._update(
            session,
            ToolCallProgress(
                tool_call_id=call.call_id,
                status=status,
                content=[_shown(call.output)] if call.output else None,
            ),
        )

    @staticmethod
    def _call_of(session: _Session, action_id: Optional[str]) -> Optional[_Call]:
        return session.calls.get(action_id or session.last_call or "")

    async def _approval(self, session: _Session, event: CodingApprovalEvent) -> None:
        """A call that waits for the user (approve mode): ask the editor, then tell Core.

        The Run waits for the answer, at most ``event.seconds``; a call that the user rejects,
        or that is not answered in time, is not run, and its result says so.
        """
        call = self._call_of(session, event.action_id)
        if call is None or not event.action_id:
            return
        call.proposed = self._proposed(session, event)
        await self._update(
            session,
            ToolCallProgress(
                tool_call_id=call.call_id,
                status="pending",
                content=[*call.proposed] if call.proposed else None,
            ),
        )
        run, skip = OUTSIDE_ANSWERS.get(
            event.operation,
            (
                ("Run", "Don't run")
                if event.tool == "terminal"
                else ("Make the change", "Don't change")
            ),
        )
        permission = await self._client().request_permission(
            session_id=session.thread_id,
            tool_call=ToolCallUpdate(tool_call_id=call.call_id, status="pending"),
            options=[
                PermissionOption(option_id=RUN, name=run, kind="allow_once"),
                PermissionOption(option_id=SKIP, name=skip, kind="reject_once"),
            ],
        )
        outcome = permission.outcome
        approved = isinstance(outcome, AllowedOutcome) and outcome.option_id == RUN
        decided = await asyncio.to_thread(self.coding.decide, event.action_id, approved)
        if approved and decided:
            await self._update(
                session,
                ToolCallProgress(tool_call_id=call.call_id, status="in_progress"),
            )
        elif not decided:
            await self._say(
                session,
                "The call no longer waited (its time ran out), so it did not run.",
            )

    @staticmethod
    def _proposed(
        session: _Session, event: CodingApprovalEvent
    ) -> List[Union[FileEditToolCallContent, ContentToolCallContent]]:
        """What a call that waits would do, as the tool call's content: all of it. What nobody would
        see in it is written out, or named beside a change that the editor shows."""
        if event.operation in OUTSIDE_CALLS:
            asked = event.arguments or event.query or event.url or ""
            lang = "json" if event.arguments else ""
            return [_shown(_fenced(exact(asked), lang))] if asked else []
        if event.tool == "terminal":
            command = exact(event.command)
            return [_shown(_fenced(command, "sh"))] if command else []
        texts = (event.file_text, event.old_str, event.new_str)
        hidden = unseen("".join(text or "" for text in texts))
        beside = [_shown(TEXT_UNSEEN.format(hidden))] if hidden else []
        local = _local_path(session.root, event.path)
        path = str(local) if local is not None else (event.path or "")
        if event.operation == "create":
            return [
                FileEditToolCallContent(
                    path=path, old_text=None, new_text=event.file_text or ""
                ),
                *beside,
            ]
        if event.operation == "str_replace":
            return [
                FileEditToolCallContent(
                    path=path,
                    old_text=event.old_str or "",
                    new_text=event.new_str or "",
                ),
                *beside,
            ]
        if event.operation == "insert":
            where = (
                f"after line {event.insert_line}" if event.insert_line else "at the top"
            )
            return [_shown(f"Insert {where}:\n{_fenced(exact(event.new_str))}")]
        if event.operation == "undo_edit":
            return [_shown("Undo the last edit of this file.")]
        return []

    # -- the workspace's changes -------------------------------------------------------------

    async def _offer_changes(self, session: _Session, run_id: str) -> None:
        """Show the workspace's changes and apply them here once the user allows it."""
        state = self.coding.state
        diff = await asyncio.to_thread(self.coding.diff, session.thread_id)
        if not diff.strip():
            return
        exported = state.diff_file(session.thread_id)
        applied = state.diff_file(session.thread_id, applied=True)
        settled = await asyncio.to_thread(settle_apply, session.root, applied)
        if settled is not None:
            await self._say(session, f"An earlier apply stopped half way: {settled}.")
        previous = applied if applied.is_file() else None
        write_private(exported, diff)
        if previous is not None and previous.read_bytes() == diff:
            return
        changes, refused = await asyncio.to_thread(
            preview_diff, session.root, exported, previous
        )
        if refused is not None:
            await self._say(
                session,
                f"The workspace's changes do not apply here: {refused}. "
                f"The whole diff is at {exported}.",
            )
            return
        if not changes:  # applying it would leave every file as it is
            write_private(applied, diff)
            return

        call_id = f"apply-{run_id}"
        count = f"{len(changes)} file" + ("" if len(changes) == 1 else "s")
        title = f"Apply the workspace's changes to {session.root.name} ({count})"
        await self._update(
            session,
            ToolCallStart(
                tool_call_id=call_id,
                title=title,
                kind="edit",
                status="pending",
                content=[self._change(session.root, change) for change in changes],
                locations=[
                    ToolCallLocation(path=str(session.root / change.path))
                    for change in changes
                ],
                raw_input={"diff": str(exported)},
            ),
        )
        permission = await self._client().request_permission(
            session_id=session.thread_id,
            tool_call=ToolCallUpdate(tool_call_id=call_id, title=title, kind="edit"),
            options=[
                PermissionOption(option_id=APPLY, name="Apply", kind="allow_once"),
                PermissionOption(
                    option_id=SKIP, name="Don't apply", kind="reject_once"
                ),
            ],
        )
        outcome = permission.outcome
        if not isinstance(outcome, AllowedOutcome) or outcome.option_id != APPLY:
            await self._update(
                session, ToolCallProgress(tool_call_id=call_id, status="failed")
            )
            await self._say(
                session,
                f"Not applied. The whole diff is at {exported}, and the next prompt offers "
                "the workspace's changes again.",
            )
            return
        refused = await self._unsaved(session, changes)
        if refused is None:
            refused = await asyncio.to_thread(
                apply_diff, session.root, exported, previous, record=applied
            )
        if refused is not None:
            await self._update(
                session, ToolCallProgress(tool_call_id=call_id, status="failed")
            )
            await self._say(
                session,
                f"Not applied: {refused}. Your files are unchanged; the whole diff is at "
                f"{exported}.",
            )
            return
        await self._update(
            session, ToolCallProgress(tool_call_id=call_id, status="completed")
        )
        await self._say(
            session,
            "Applied. Nothing was committed: review the change with `git diff`.",
        )

    @staticmethod
    def _change(
        root: Path, change: FileChange
    ) -> Union[FileEditToolCallContent, ContentToolCallContent]:
        before, after = _text(change.before), _text(change.after)
        sizes = [
            len(data) for data in (change.before, change.after) if data is not None
        ]
        if not change.plain:
            return _shown(f"{change.path}: its type or its mode changes.")
        if (change.before is not None and before is None) or (
            change.after is not None and after is None
        ):
            return _shown(f"{change.path}: a binary file changes.")
        if max(sizes, default=0) > SHOWN_LIMIT:
            return _shown(f"{change.path}: too large to show here.")
        return FileEditToolCallContent(
            path=str(root / change.path), old_text=before, new_text=after or ""
        )

    async def _unsaved(
        self, session: _Session, changes: List[FileChange]
    ) -> Optional[str]:
        """Why not to change files whose open buffers have changes that are not saved."""
        if not self.can_read:
            return None
        for change in changes:
            before = _text(change.before)
            if before is None or not change.plain:
                continue
            try:
                opened = await self._client().read_text_file(
                    session_id=session.thread_id, path=str(session.root / change.path)
                )
            except (
                Exception
            ):  # nosec B112 - a file the editor cannot read has no buffer
                continue
            if not _same_text(opened.content, before):
                return (
                    f"{change.path} has changes in the editor that are not saved: save or "
                    "undo them, then send a prompt to be offered the changes again"
                )
        return None

    # -- helpers -----------------------------------------------------------------------------

    def _session(self, session_id: str) -> _Session:
        session = self.sessions.get(session_id)
        if session is None:
            raise RequestError(
                INVALID_PARAMS,
                f"No session {session_id!r}: start one with session/new.",
            )
        return session

    def _client(self) -> Client:
        if self._conn is None:
            raise RuntimeError("The ACP connection is not open.")
        return self._conn

    async def _update(self, session: _Session, update: Update) -> None:
        await self._client().session_update(session_id=session.thread_id, update=update)

    async def _say(self, session: _Session, text: str) -> None:
        """A notice of the agent's own, as a paragraph of its message."""
        await self._update(
            session, AgentMessageChunk(content=TextContentBlock(text=f"\n\n{text}\n"))
        )

    def _failure(self, exc: Union[httpx.HTTPError, CodeError]) -> RequestError:
        if isinstance(exc, httpx.HTTPError):
            exc = _http_failure(exc, self.coding.client.base_url)
        return RequestError(INTERNAL_ERROR, str(exc))


class _Discard(io.StringIO):
    """Text that nobody reads."""

    def write(self, text: str) -> int:
        return len(text)


class _ProtocolStdout(io.TextIOBase):
    """Standard output while the protocol owns it.

    The protocol's bytes go to the real standard output (its file descriptor and its
    ``buffer``); text that anything prints goes to ``text`` instead, so that it cannot break the
    protocol's messages.
    """

    def __init__(self, real: TextIO, text: TextIO) -> None:
        super().__init__()
        self._real = real
        self._text = text

    @property
    def buffer(self) -> Any:
        return self._real.buffer

    def fileno(self) -> int:
        return self._real.fileno()

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        return self._text.write(text)

    def flush(self) -> None:
        self._text.flush()

    def close(self) -> None:
        """The protocol's transport closes its pipe on the way out; standard output stays."""


def serve(
    options: argparse.Namespace,
    *,
    environ: Mapping[str, str],
    client_factory: Callable[..., Entity],
    stdout: TextIO,
    stderr: TextIO,
) -> int:
    """Serve the editor until it closes the connection."""
    wanted = declaration_of(options, mode_of(options))
    client, state, model = open_deployment(options, environ, client_factory)
    agent = CodingAcpAgent(
        CodingAgent(client, state),
        model=model,
        network=wanted.network,
        mode=wanted.mode,
        explore=wanted.explore,
        hosts=wanted.hosts,
        credentials=wanted.credentials,
    )
    saved = sys.stdout
    # Standard output is the protocol's: what a library prints goes to standard error with
    # --verbose, and nowhere otherwise.
    sys.stdout = cast(
        TextIO, _ProtocolStdout(stdout, stderr if options.verbose else _Discard())
    )
    try:
        # The agent has the protocol's methods that it supports and no other: the connection
        # looks each method up and answers "method not found" for the ones it lacks.
        asyncio.run(run_agent(cast(Agent, agent)))
    finally:
        sys.stdout = saved
    return EXIT_OK
