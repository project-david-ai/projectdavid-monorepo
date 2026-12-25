"""The coding tool of Agent Mode Runs (spec 016, phase 2a; contracts/coding-tools.md).

An Assistant declares ``{"type": "coding", "mode": "plan" | "build" | "approve"}`` (and optionally
an ``environment``). A Run snapshots its tools when it is created, and that snapshot alone decides
what the Run is offered (INV-COD-01): the two tools ``terminal`` and ``file_editor`` (and
``explore`` when it declares explorers, ``coding_explore``), the instruction block, and the mode.
Nothing in a request switches them on or widens the mode, and a Run without the declaration is
offered nothing new.

This module holds the parts that do not depend on the engine: the declaration's rules and fixed
texts, the definitions the model sees, the short-lived token of each call, Core's admission of a
call under the Run's row lock (INV-COD-05, PI-16), and the best-effort notice that closes a
Run's sessions when its attempt ends.
"""

from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from typing import Any, AsyncGenerator, Dict, Iterable, Mapping, Optional, Sequence

import httpx
import jwt

from src.api.entities_api.egress import policy as egress_policy
from src.api.entities_api.harness.activation import is_agent_mode, run_is_agent_mode
from src.api.entities_api.harness.vocabulary import CODING_CHECK
from src.api.entities_api.services import (
    coding_credentials,
    coding_egress,
    coding_explore,
    coding_git,
    coding_outside,
    coding_skills,
    coding_tasks,
)
from src.api.entities_api.utilities.trust_store import trust_store

log = logging.getLogger(__name__)

CODING_TYPE = "coding"
TERMINAL = "terminal"
FILE_EDITOR = "file_editor"
CODING_TOOL_NAMES: frozenset[str] = frozenset({TERMINAL, FILE_EDITOR})
#: The tools beside them (INV-COD-52, INV-COD-53): a skill of the repository, read through the
#: session, and the task list, which Core keeps itself. Unlike the two above, an Assistant's own
#: function of one of these names stays its client's: the coding tool then offers none of its own.
INVOKE_SKILL = coding_skills.TOOL
TASK_TRACKER = coding_tasks.TOOL
ENGINE_TOOLS: frozenset[str] = frozenset({INVOKE_SKILL, TASK_TRACKER})
#: The platform's own two calls before a Run that changed its workspace may end (INV-COD-41,
#: ``coding_check``): which tests there are, and their run. The model cannot make them.
PLAN_CHECK = "plan"
CHECK = "check"
#: Approve mode (tasks T045): build mode's tools and session, and each call but a ``view`` runs
#: only after its owner's yes (``coding_approval``, INV-COD-27).
APPROVE = "approve"
MODES = ("plan", "build", APPROVE)
#: The modes whose calls may change the workspace (approve mode's once approved).
WRITE_MODES = ("build", APPROVE)
DEFAULT_ENVIRONMENT = "standard"
#: Where a session has its workspace, unless its environment names another folder.
DEFAULT_WORKSPACE_PATH = "/workspace"
EDITOR_COMMANDS = {
    "build": ["view", "create", "str_replace", "insert", "undo_edit"],
    "plan": ["view"],
}
DECLARATION_FIELDS = frozenset(
    {
        "type",
        "mode",
        "environment",
        "network",
        "allowed_hosts",
        "credentials",
        "git",
        "explore",
        "test_command",
    }
)
#: The longest test command that an Assistant may name for the check of its Runs' work.
TEST_COMMAND_CHARS = 1_000
TOKEN_SECONDS = 60
TOKEN_TYPE = "coding"  # nosec B105 - a token type, not a secret
TOKEN_SCOPE = "coding"  # nosec B105 - a scope name, not a secret

# Fixed texts (contracts/coding-tools.md, sections 1, 5 and 6).
TEXT_NEEDS_AGENT_MODE = "The coding tool needs Agent Mode."
TEXT_NO_RESEARCH = "An Assistant with the coding tool cannot have deep research too: switch one of them off."
TEXT_MODE = "The coding tool needs a mode: plan, build or approve."
TEXT_ENVIRONMENT = (
    "The coding tool names an environment that this deployment does not have."
)
TEXT_ONCE = "An Assistant can declare the coding tool only once."
TEXT_FIELD = "The coding tool has a field that it does not know."
TEXT_NETWORK = egress_policy.TEXT_NETWORK
TEXT_HOST_INVALID = egress_policy.TEXT_HOST_INVALID
TEXT_HOST_COUNT = egress_policy.TEXT_HOST_COUNT
TEXT_HOST_DENIED = egress_policy.TEXT_HOST_DENIED
TEXT_TEST_COMMAND = (
    "The coding tool's test_command is one line of at most 1,000 characters."
)
TEXT_GIT = coding_git.TEXT_NOT_ENABLED
TEXT_GIT_BUILD = coding_git.TEXT_BUILD
TEXT_RUN_OVERRIDE = "A Run cannot switch on or change the coding tool."
TEXT_CHAT_ONLY = "The coding tool needs a model that can call tools."
TEXT_CUT_OFF = (
    "Your last reply was cut off before its tool call was complete. "
    "Make the change in smaller steps."
)
TEXT_NO_STEP = "Not run: the steps of this task are used up."
#: Why a coding Run goes on after a reply of which nothing is kept, and what its model is told of it
#: (INV-COD-39; contracts/coding-tools.md, 6). The reason is what is kept, never the text.
CUT_OFF, UNREAD_CALL = "cut_off", "unread_call"
TEXTS_GOES_ON = {
    CUT_OFF: (
        "Note from the platform: your last reply reached the limit of output tokens before it "
        "called a tool, so it was cut off and nothing of it was kept. Think less at a time and "
        "work in smaller steps: call the next tool soon, and write a long file in several calls. "
        "If the work is done, reply with a shorter summary."
    ),
    UNREAD_CALL: (
        "Note from the platform: your last reply began a tool call that could not be read, so no "
        "tool call of that reply was run and nothing of it was kept. Make the call again in the "
        "form that you were given for tool calls. Its name and arguments must be one valid JSON "
        'object: write a line break inside a text as \\n, a quotation mark as \\" and a backslash '
        "as \\\\. If you did not mean to call a tool, reply in words alone."
    ),
}
TEXT_UNAVAILABLE = "The coding session is not available."
TEXT_ENDED = "The coding session ended."
#: Said with the first result of a session when the thread had one before: that one was idle for
#: too long or ended with its Run, and what the model knows of it holds no more (INV-COD-46).
TEXT_NEW_SESSION = (
    "[this is a new session: the shell started again in the workspace, /tmp is empty and "
    "nothing runs in the background any more]"
)
TEXT_PLAN = "This Run is in plan mode: the workspace is read-only."
TEXT_PARAMETER = "A parameter that this command needs is missing or not valid."
TEXT_NAME_TAKEN = (
    "An Assistant that declares the coding tool cannot have a function named terminal, "
    "file_editor or coding.check."
)

#: The most output a call shows a client, as the model's view is capped (contracts,
#: coding-tools.md section 3): the sandbox's ``CODING_MAX_OUTPUT_CHARS`` by default.
DEFAULT_MAX_OUTPUT_CHARS = 30_000
#: How long a call may be silent before Core gives up on the sandbox's answer: the longest
#: call timeout, the session's start and a margin.
CALL_READ_SECONDS = 720

#: Routes that answer with text only (research E32): a coding Run cannot be driven by them.
CHAT_ONLY_MODELS = frozenset({"deepseek-ai/deepseek-flash"})


def is_chat_only(model: Any) -> bool:
    return isinstance(model, str) and model.strip().lower() in CHAT_ONLY_MODELS


def completion_cap(model: Any) -> Optional[int]:
    """What a coding Run asks for when its Assistant leaves the maximum on Auto (FR-021).

    A managed model's completion cap from the registry; for the deployment's own models
    (``vllm/`` and ``ollama/``), the cap in the operator's ``MODEL_LIMITS`` or 4,096; for any
    other model, nothing: the request leaves the maximum to the provider, as it does today.
    """
    if not isinstance(model, str) or not model.strip():
        return None
    from src.api.entities_api.clients.bedrock_models import (
        MODELS,
        resolve_managed_model_id,
    )
    from src.api.entities_api.services.model_limits import (
        LOCAL_DEFAULT_COMPLETION_CAP,
        LOCAL_PROVIDERS,
        load_model_limits,
    )

    name = model.strip()
    internal_name = resolve_managed_model_id(name) or name
    spec = MODELS.get(internal_name.removeprefix("bedrock/"))
    if spec is not None:
        return spec.completion_cap
    if name.split("/", 1)[0] in LOCAL_PROVIDERS:
        limits = load_model_limits().get(name)
        if limits is not None and limits.max_completion_tokens:
            return limits.max_completion_tokens
        return LOCAL_DEFAULT_COMPLETION_CAP
    return None


# -- the declaration ------------------------------------------------------------------------


def _environments(environ: Mapping[str, str] | None) -> dict[str, Any]:
    """The operator's environments (``CODING_ENVIRONMENTS``) by name, as the sandbox reads
    them; unset, the coding toolset of the sandbox image (``standard``)."""
    environ = os.environ if environ is None else environ
    raw = (environ.get("CODING_ENVIRONMENTS") or "").strip()
    if not raw:
        return {DEFAULT_ENVIRONMENT: {}}
    try:
        document = json.loads(raw)
    except ValueError:
        return {}
    return document if isinstance(document, dict) else {}


def environment_names(environ: Mapping[str, str] | None = None) -> frozenset[str]:
    """The names of the operator's environments."""
    return frozenset(_environments(environ))


def workspace_path(environment: Any, environ: Mapping[str, str] | None = None) -> str:
    """Where a session in this environment has its workspace: the ``workspace_path`` that the
    operator gave it, else ``/workspace`` (contracts/workspace-session.md, section 5).
    """
    entry = _environments(environ).get(environment)
    path = entry.get("workspace_path") if isinstance(entry, dict) else None
    path = path.rstrip("/") if isinstance(path, str) else ""
    return path or DEFAULT_WORKSPACE_PATH


def coding_entries(tools: Any) -> list[dict[str, Any]]:
    return [
        tool
        for tool in (tools if isinstance(tools, (list, tuple)) else ())
        if isinstance(tool, dict) and tool.get("type") == CODING_TYPE
    ]


def declaration_refusal(
    tools: Any,
    *,
    agent_mode: Any,
    environ: Mapping[str, str] | None = None,
    owner_id: Any = None,
    deep_research: Any = False,
) -> Optional[str]:
    """The fixed text that refuses a declaration the rules do not allow (422 at the
    Assistant's routes), or None when ``tools`` may be stored. ``owner_id`` is the owner
    of the Assistant: only a permitted owner may declare network (phase 2b)."""
    entries = coding_entries(tools)
    if not entries:
        return None
    if len(entries) > 1:
        return TEXT_ONCE
    entry = entries[0]
    if set(entry) - DECLARATION_FIELDS:
        return TEXT_FIELD
    if entry.get("mode") not in MODES:
        return TEXT_MODE
    environment = entry.get("environment", DEFAULT_ENVIRONMENT)
    if not isinstance(environment, str) or environment not in environment_names(
        environ
    ):
        return TEXT_ENVIRONMENT
    if "test_command" in entry and _test_command(entry) is None:
        return TEXT_TEST_COMMAND
    # The allow-listed network (phase 2b): the operator's switch, the owner's permission,
    # exact names, their number and the deny list (contracts/egress-and-abuse.md, 1).
    refusal = egress_policy.declaration_refusal(
        entry, owner_id=owner_id, config=egress_policy.egress_config(environ)
    )
    if refusal is not None:
        return refusal
    # Git through the git proxy (phase 2c): the operator's switch, the owner's permission and
    # build mode (contracts/git-push.md, section 3).
    refusal = coding_git.declaration_refusal(
        entry, owner_id=owner_id, config=coding_git.git_config(environ)
    )
    if refusal is not None:
        return refusal
    # Explorer sub-runs (tasks T081): a boolean, the operator's number and the name.
    refusal = coding_explore.declaration_refusal(entry, function_names(tools), environ)
    if refusal is not None:
        return refusal
    if (CODING_TOOL_NAMES | {CODING_CHECK}) & set(function_names(tools)):
        return TEXT_NAME_TAKEN
    if not is_agent_mode(agent_mode):
        return TEXT_NEEDS_AGENT_MODE
    # Deep research hands work to workers of its own, which the tool's rules do not reach.
    if deep_research:
        return TEXT_NO_RESEARCH
    return None


def _test_command(entry: Mapping[str, Any]) -> Optional[str]:
    """The owner's own command for the project's tests, or None: one line, at most
    ``TEST_COMMAND_CHARS`` long. It runs in the session, with the session's rights only.
    """
    command = entry.get("test_command")
    if not isinstance(command, str) or not command.isprintable():
        return None
    command = command.strip()
    return command if 0 < len(command) <= TEST_COMMAND_CHARS else None


def function_names(tools: Any) -> list[str]:
    """The names of the function definitions in an Assistant's ``tools``."""
    names = []
    for tool in tools if isinstance(tools, (list, tuple)) else ():
        if not isinstance(tool, dict) or tool.get("type") != "function":
            continue
        function = tool.get("function")
        name = function.get("name") if isinstance(function, dict) else None
        if isinstance(name, str):
            names.append(name)
    return names


def declaration(tools: Any) -> Optional[dict[str, Any]]:
    """The one valid declaration in ``tools``, normalised; None for anything else.

    ``network`` is ``none`` or ``allowlist``; with ``allowlist``, ``allowed_hosts`` holds the
    owner's valid additions. Whether a session gets network is the EgressPolicy's decision,
    taken when the session opens (``egress``). ``git`` is ``none``, ``fetch`` or ``push``
    (phase 2c); whether a session gets it is the GitPolicy's decision, at each admission.
    """
    entries = coding_entries(tools)
    if len(entries) != 1:
        return None
    entry = entries[0]
    mode = entry.get("mode")
    environment = entry.get("environment", DEFAULT_ENVIRONMENT)
    if mode not in MODES or not isinstance(environment, str) or not environment:
        return None
    network = entry.get("network", egress_policy.NONE)
    result: dict[str, Any] = {"mode": mode, "environment": environment}
    if network == egress_policy.ALLOWLIST:
        result["network"] = network
        result["allowed_hosts"] = egress_policy.normalised_hosts(
            entry.get("allowed_hosts")
        )
        credentials = egress_policy.normalised_hosts(entry.get("credentials"))
        if credentials:
            # Only a Run that names hosts for the owner's credentials carries the field
            # (tasks T047): nothing changes for the others.
            result["credentials"] = credentials
    else:
        result["network"] = egress_policy.NONE
    git = coding_git.declared_level(entry)
    if git != coding_git.NONE:
        # Only a Run that asks for git carries the field: nothing changes for the others.
        result["git"] = git
    if entry.get(coding_explore.FIELD) is True:
        # The same for explorers (tasks T081).
        result[coding_explore.FIELD] = True
    command = _test_command(entry)
    if command is not None:
        # The same for the owner's own test command (INV-COD-41).
        result["test_command"] = command
    return result


def run_declaration(run: Any) -> Optional[dict[str, Any]]:
    """What the Run's own snapshot declares: the only source of the coding tool's offer."""
    if run is None or not run_is_agent_mode(run):
        return None
    return declaration(getattr(run, "tools", None))


def egress(
    coding: Optional[Mapping[str, Any]],
    owner_id: Any,
    environ: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """The session's EgressPolicy (phase 2b): ``{"network": "none"}``, or ``allowlist`` with
    its hosts, from the Run's snapshot and the operator's settings as they are now."""
    return egress_policy.session_policy(
        coding, owner_id=owner_id, config=egress_policy.egress_config(environ)
    )


def load_run_declaration(run_id: str) -> Optional[dict[str, Any]]:
    """``run_declaration`` of the stored Run with its EgressPolicy (the engine reads it once
    per call): the instruction block and the terminal's description say what it allows.
    """
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.models.models import Assistant, Run

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        coding = run_declaration(run)
        if coding is None:
            return None
        # Its Assistant's own functions of the two names that the coding tool serves beside
        # the session's: those stay the Assistant's (INV-COD-52, INV-COD-53).
        assistant = db.get(Assistant, getattr(run, "assistant_id", None) or "")
        own = ENGINE_TOOLS & set(
            function_names(getattr(assistant, "tool_configs", None))
        )
        owner_id = getattr(run, "user_id", None)
        policy = egress(coding, owner_id)
        loaded = {
            **coding,
            # An explorer answers one question of another Run: no skills, no task list.
            **({"explorer": True} if coding_explore.binding(run) is not None else {}),
            **({"own": sorted(own)} if own else {}),
            "egress": policy,
            # What the instruction block says of git (phase 2c): never a token.
            "git_access": coding_git.instruction_access(
                db,
                coding,
                owner_id=owner_id or "",
                thread_id=getattr(run, "thread_id", None) or "",
            ),
        }
        if policy.get("credentials"):
            # The hosts that the owner has a credential for, from the rows alone (tasks T047):
            # what the instruction block says, never a value.
            loaded["credential_hosts"] = coding_credentials.present_hosts(
                db, owner_id, policy["credentials"]
            )
        return loaded


def run_tools_refusal(run_tools: Any, assistant_tools: Any) -> Optional[str]:
    """A Run's tools may leave the coding tool out, never add it or change it: the fixed
    text that refuses them, or None."""
    requested = coding_entries(run_tools)
    if not requested:
        return None
    declared = coding_entries(assistant_tools)
    if len(requested) != 1 or len(declared) != 1 or requested[0] != declared[0]:
        return TEXT_RUN_OVERRIDE
    return None


# -- the steps of a Run (INV-COD-38) ------------------------------------------------------------

#: The most steps that a coding Run may take, and how many it gets where its owner named no number.
#: Other Runs keep the engine's own number.
CODING_STEPS = 500


#: What the newest result ends with once half of a Run's steps are used, in its last quarter and
#: at its last step (contracts/coding-tools.md, 6). A reply of the model is one step.
STEPS_LEFT = "[steps left: {left} of {budget}, this reply included]"
STEPS_CLOSE = (
    "[steps left: {left} of {budget}, this reply included; do what is still missing, check it, "
    "then reply without a tool call]"
)
STEPS_LAST = (
    "[last step: the result of a tool call would not reach you; reply with what is done, how "
    "you checked it and what is still open]"
)


def step_budget(run_id: str, most: int) -> int:
    """How many replies of its model the Run may take, ``most`` for one that is no coding Run.

    An Assistant whose owner allows it more than one turn (``max_turns``; 1 is what every
    Assistant has that nobody asked for more) gives its coding Runs that many, never more than
    ``CODING_STEPS``; the coding Runs of any other Assistant get all of those. The Run's own
    snapshot decides, as it does for everything the tool offers.
    """
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.models.models import Run

    with SessionLocal() as db:
        run = db.get(Run, run_id)
        if run_declaration(run) is None:
            return most
        own = run.max_turns
        return min(own, CODING_STEPS) if own and own > 1 else CODING_STEPS


def closing(step: int, budget: int) -> bool:
    """Whether step ``step`` lies in the last quarter of the budget, in which a Run is to bring
    its work to an end."""
    return (budget - step + 1) * 4 <= budget


def steps_line(step: Optional[int], budget: Optional[int]) -> Optional[str]:
    """What the newest result says of the steps that are left before step ``step`` is taken;
    None in the first half of the budget, which the instruction block has named."""
    if not step or not budget:
        return None
    left = budget - step + 1
    if left <= 1:
        return STEPS_LAST
    if left * 2 > budget:
        return None
    text = STEPS_CLOSE if closing(step, budget) else STEPS_LEFT
    return text.format(left=left, budget=budget)


#: After how many turns in a row that changed no file a Run in build or approve mode is reminded,
#: and of what (INV-COD-38). It is not told to change something: a task may need no change.
REMIND_AFTER = 12
NO_CHANGE = (
    "[no change of a file seen in the last {idle} steps: if the task needs one, make a small one "
    "now and test it; if not, reply without a tool call]"
)
#: A command that shows that it changes a file: a redirection into one, a tool that edits in place,
#: git or patch with somebody's change, a script that writes. What it does not show is not seen, and
#: a reminder too many costs a line; what goes to ``/tmp`` is no work on the project.
_CHANGES = re.compile(
    r"(?<![<>&\d=-])>{1,2}\s*[\"']?(?!/dev/|/tmp/|&)[\w~$/{}-]*[./]\w"
    r"|\b(?:sed|perl)\s+(?:-\S+\s+)*-(?:\w*i|-in-place)|\btee\s+(?!/dev/|/tmp/)"
    r"|\bgit\s+(?:apply|am|revert|cherry-pick|merge|mv|rm|restore)(?![\w-])|\bpatch\s+-"
    r"|(?<!stdin)(?<!stdout)(?<!stderr)\.write(?:_text|_bytes|lines)?\("
    r"|\bopen\([^()]*,\s*[\"'][wa]"
)


def changes_a_file(tool: Any, arguments: Any) -> bool:
    """Whether a call shows that it changes a file of the project."""
    if tool in ENGINE_TOOLS:
        return False
    command = arguments.get("command") if isinstance(arguments, Mapping) else None
    if tool == FILE_EDITOR:
        return command != "view"
    return isinstance(command, str) and _CHANGES.search(command) is not None


#: After how many turns without an update a Run is reminded of the open steps of its task list
#: (INV-COD-53), so that the list that the user follows says what is done.
REMIND_TASKS_AFTER = 8
TASKS_STALE = (
    "[your task list still has {open} steps that are not done: mark each finished one done "
    "with task_tracker, or change the list if the plan changed]"
)


#: After how many turns a Run that keeps a task list and has written none is asked to write it,
#: and again every ``REMIND_TASKS_AFTER`` turns: by then the task takes more than a couple of
#: steps, and a model does not always write the list on the word of its instructions.
WRITE_TASKS_AFTER = 3
TASKS_MISSING = (
    "[you have written no task list for this task, and the user follows that list: write it "
    "now with task_tracker (command plan), in the same reply as your next call]"
)


def tasks_line(
    open_steps: int, since: int, written: bool, *, tracked: bool
) -> Optional[str]:
    """What the newest result says of the Run's task list (INV-COD-53). ``since`` counts the
    turns since the Run wrote its list, or since it began where ``written`` is False, and
    ``open_steps`` the steps of that list that are not done. ``tracked``: the Run keeps one.
    """
    if not written:
        due = since - WRITE_TASKS_AFTER
        if not tracked or due < 0 or due % REMIND_TASKS_AFTER:
            return None
        return TASKS_MISSING
    if not open_steps or not since or since % REMIND_TASKS_AFTER:
        return None
    return TASKS_STALE.format(open=open_steps)


def no_change_line(idle: int) -> Optional[str]:
    """What the newest result says after ``idle`` turns in a row that changed no file."""
    if not idle or idle % REMIND_AFTER:
        return None
    return NO_CHANGE.format(idle=idle)


def goes_on_text(reason: str, step: Optional[int], budget: Optional[int]) -> str:
    """What the model is told when its reply without a tool call did not end its Run, before it
    takes step ``step``: why (``reason``), and the steps that are left by the same rule.
    """
    said = (TEXTS_GOES_ON.get(reason), steps_line(step, budget))
    return "\n".join(text for text in said if text)


# -- what the model is offered ---------------------------------------------------------------


#: The terminal description's ``{network}`` sentence (contracts/coding-tools.md, 2).
NETWORK_NONE = "There is no network."
NETWORK_ALLOWLIST = (
    "Downloads over HTTPS from the allowed hosts work through the configured proxy; "
    "nothing else on the network does."
)


def has_network(coding: Optional[Mapping[str, Any]]) -> bool:
    """Whether the session's EgressPolicy (``coding["egress"]``) is the allow-list."""
    policy = coding.get("egress") if coding else None
    return (
        isinstance(policy, Mapping)
        and policy.get("network") == egress_policy.ALLOWLIST
        and bool(policy.get("hosts"))
    )


def offered(coding: Mapping[str, Any]) -> Dict[str, bool]:
    """Which of the tools beside ``terminal`` and ``file_editor`` the Run is offered: none for
    an explorer, none that its Assistant has a function of its own for, and no
    ``invoke_skill`` where the operator reads no skills."""
    main, own = not coding.get("explorer"), coding.get("own") or ()
    return {
        "skills": main and INVOKE_SKILL not in own and coding_skills.max_chars() > 0,
        "tasks": main and TASK_TRACKER not in own,
    }


def engine_tools(coding: Optional[Mapping[str, Any]]) -> frozenset[str]:
    """Which of ``invoke_skill`` and ``task_tracker`` the coding tool serves for the Run."""
    if not coding:
        return frozenset()
    offer = offered(coding)
    served = {INVOKE_SKILL: offer["skills"], TASK_TRACKER: offer["tasks"]}
    return frozenset(name for name, on in served.items() if on)


def session_mode(mode: Any) -> str:
    """The mode that a session enforces: build for the modes that may write, else plan.

    The sandbox knows plan and build only: an approve-mode call reaches it only once approved.
    """
    return "build" if mode in WRITE_MODES else "plan"


def explorer_count(coding: Optional[Mapping[str, Any]]) -> int:
    """How many explorers a call of the Run may start: 0 when it is offered no ``explore``."""
    return coding_explore.explorers() if coding_explore.declared(coding) else 0


#: The first field of every call: what it is for, in the model's words, for whoever follows the
#: work (INV-COD-47). The definitions ask for it; a call that comes without one runs all the same.
NOTE = {
    "type": "string",
    "description": "What this call is for, in a few words, for the user who follows the work.",
}
NOTE_CHARS = 200


def note(arguments: Mapping[str, Any]) -> Optional[str]:
    """The note of a call as whoever follows the work is shown it: one line of at most
    ``NOTE_CHARS`` printable characters. None when the call has none."""
    value = arguments.get("note")
    words = value.split() if isinstance(value, str) else []
    text = "".join(c for c in " ".join(words) if c.isprintable())
    return text[:NOTE_CHARS].strip() or None


def tool_definitions(
    mode: str,
    *,
    network: bool = False,
    explorers: int = 0,
    skills: bool = False,
    tasks: bool = False,
) -> list[dict[str, Any]]:
    commands = EDITOR_COMMANDS[session_mode(mode)]
    terminal = {
        "type": "function",
        "function": {
            "name": TERMINAL,
            "description": (
                "Run a command in a persistent bash shell inside the workspace sandbox. "
                "Each task starts in a new shell, in the workspace and with an empty /tmp; "
                "from then on the working directory and environment persist between calls. "
                f"{NETWORK_ALLOWLIST if network else NETWORK_NONE} "
                "A call returns when the command finishes or at its timeout in seconds "
                "(120 unless you give one, at most 600); without one of yours it also "
                "returns after 30 seconds without new output, so give one to a command that "
                "may be silent for longer, such as a long test run. A command that has not "
                "finished keeps running: an empty command waits for it and reads more "
                "output; with is_input, the text is typed into it (C-c interrupts it); "
                "another command moves it to the background. With background, a command "
                "starts there, so that you can go on beside a server, a build or a long "
                "test run: at most four run at once, and every result says which run and "
                "how one ended. background_id names one of them: an empty command waits for "
                "it and reads its output, is_input types into it, reset stops it. All of "
                "them end with the task. Long output keeps its head and tail, and names the "
                "file that has all of it."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "note": dict(NOTE),
                    "command": {"type": "string"},
                    "is_input": {"type": "boolean", "default": False},
                    "timeout": {"type": "number", "minimum": 1, "maximum": 600},
                    "reset": {"type": "boolean", "default": False},
                    "background": {"type": "boolean", "default": False},
                    "background_id": {"type": "integer", "minimum": 1},
                },
                "required": ["note", "command"],
            },
        },
    }
    editor = {
        "type": "function",
        "function": {
            "name": FILE_EDITOR,
            "description": (
                "View, create and edit files inside the workspace. Paths are absolute. "
                "str_replace changes a text that occurs exactly once. create never "
                "overwrites. undo_edit reverts the last change this tool made to a file."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "note": dict(NOTE),
                    "command": {"type": "string", "enum": list(commands)},
                    "path": {"type": "string"},
                    "file_text": {"type": "string"},
                    "old_str": {"type": "string"},
                    "new_str": {"type": "string"},
                    "insert_line": {"type": "integer", "minimum": 0},
                    "view_range": {
                        "type": "array",
                        "items": {"type": "integer"},
                        "minItems": 2,
                        "maxItems": 2,
                    },
                },
                "required": ["note", "command", "path"],
            },
        },
    }
    defined = [terminal, editor]
    if explorers > 0:
        # Explorer sub-runs (tasks T081): only for a Run that declares them.
        defined.append(
            coding_explore.tool_definition(explorers, coding_explore.explorer_seconds())
        )
    if skills:
        defined.append(coding_skills.definition(NOTE))
    if tasks:
        defined.append(coding_tasks.definition(NOTE))
    return defined


def network_line(coding: Mapping[str, Any]) -> str:
    """What the instruction block says of the network: none, or the hosts and the rules."""
    if not has_network(coding):
        if git_level(coding) in ("fetch", "push"):
            # The workspace's repository is the one way out (phase 2c), said on its own line.
            return (
                "There is no network apart from git for the workspace's repository: nothing "
                "else can be downloaded or uploaded."
            )
        return "There is no network: nothing can be downloaded or uploaded."
    hosts = [str(host) for host in coding["egress"]["hosts"]]
    line = (
        "Downloads over HTTPS work through the configured proxy from these hosts only: "
        + ", ".join(hosts)
        + ". Nothing can be uploaded or pushed through it, no credential can be sent, and "
        "every other host, address or protocol is refused."
    )
    held = [str(host) for host in coding.get("credential_hosts") or ()]
    if held:
        # The proxy adds the owner's stored credential (tasks T047): the session never has it.
        line += (
            " The proxy adds the owner's own credential to requests for "
            + ", ".join(held)
            + ", so do not look for one, ask for one or put one in a URL."
        )
    return line


def git_level(coding: Mapping[str, Any]) -> str:
    """The session's git as the instruction block knows it: ``none`` for a Run without it."""
    access = coding.get("git_access")
    if not isinstance(access, Mapping) or coding.get("git") not in ("fetch", "push"):
        return "none"
    level = access.get("git")
    return level if level in ("fetch", "push") else "unavailable"


def git_line(coding: Mapping[str, Any]) -> Optional[str]:
    """What the instruction block says of git (phase 2c), or None for a Run without it."""
    access = coding.get("git_access")
    if git_level(coding) == "none" or not isinstance(access, Mapping):
        return None
    level = access.get("git")
    if level not in ("fetch", "push"):
        if access.get("bound") is False:
            return (
                "Git: this workspace was not created from a repository, so there is no "
                "repository to fetch from or push to."
            )
        return "Git: access to the workspace's repository is not available now."
    repository, branch = access.get("repository"), access.get("branch")
    line = (
        f"Git: the workspace is a clone of {repository}, on the branch {branch}. "
        "`git fetch` of that repository works through the platform's git proxy, with no "
        "credential in the session"
    )
    if level == "fetch":
        return line + "; nothing can be pushed."
    return (
        line
        + f". `git push` may only create or fast-forward the branch {branch}: never "
        "force-push, delete a branch, push a tag or push another branch. Commit your work "
        "and push it when the tests pass; if a push is refused as not a fast-forward, "
        "fetch and merge instead of rewriting the branch."
    )


def instructions(coding: Mapping[str, Any], tracked: bool = False) -> str:
    """The instruction block of the coding tool (the include list of the ``coding`` type);
    ``tracked`` where the Run is offered ``task_tracker``."""
    environment = coding.get("environment", DEFAULT_ENVIRONMENT)
    mode = coding.get("mode")
    if mode == "build":
        mode_line = "You are in build mode: you may change files in the workspace and run commands."
    elif mode == APPROVE:
        mode_line = (
            "You are in approve mode: you may change files in the workspace and run commands, "
            "but each command and each change runs only after the user approves it, and one "
            "that the user declines is not run; viewing a file needs no approval."
        )
    else:
        mode_line = (
            "You are in plan mode: the workspace is read-only. Read, search and run "
            "commands to understand the code, and describe the change; do not try to "
            "write files."
        )
    git = git_line(coding)
    explorers = explorer_count(coding)
    return "\n".join(
        [
            "### CODING WORKSPACE",
            f"The workspace is at {workspace_path(environment)}. {network_line(coding)}",
            *([git] if git else []),
            mode_line,
            *([coding_explore.instruction_line(explorers)] if explorers else []),
            (
                "The environment has bash, the core utilities, git, rg (ripgrep), diff, "
                "patch, Python 3 with pytest, Node.js with npm, and build tools."
                if environment == DEFAULT_ENVIRONMENT
                else "The environment is one that the operator prepared; check what it "
                "contains with the terminal."
            ),
            *(
                [
                    HOW_TO_WORK,
                    *([HOW_TO_TRACK] if tracked else []),
                    tests_rule(coding.get("test_command")),
                ]
                if mode in WRITE_MODES
                else [HABITS]
            ),
            *([together_line(coding)] if coding.get("together", 1) > 1 else []),
            *([steps_rule(coding["steps"])] if coding.get("steps") else []),
        ]
    )


def together_line(coding: Mapping[str, Any]) -> str:
    """How the model gets several calls run at the same time (``coding_together``, INV-COD-44).
    In approve mode a command waits for its owner, so only views are among them."""
    reads = "views of files"
    if coding.get("mode") != APPROVE:
        reads += (
            " and commands that only read, such as rg, cat, ls, sed -n and git diff"
        )
    return (
        f"Send calls that do not need each other's results together in one reply: up to "
        f"{coding['together']} neighbouring ones run at the same time when they are {reads}. Every "
        "other call runs alone, in its place."
    )


HABITS = (
    "Habits: view a file before editing it; keep each edit small; run the tests after a change; "
    "search with rg."
)
#: How a Run that may change files goes about its task. Long tasks lose their time before the first
#: change, on what a small change and a test would have told at once.
HOW_TO_WORK = (
    "How to work:\n"
    "- Work from the code in front of you: read what the task is about, make a small change early "
    "and let a test decide, then go on from what it shows. Do not search the repository's history, "
    "the disk or installed packages for a finished fix; the history is worth reading when the task "
    "is about something that worked before.\n"
    "- Turn the task into a short list of what must be true when it is done, and have a test for "
    "each point that a test can show. While you work, run the tests near the change, not the "
    "whole suite. In your last reply name each point with its test, or say why it has none.\n"
    "- A question or a review needs no change: find out what it asks and answer it.\n"
    "- View a file before editing it, keep each edit small, search with rg.\n"
    "- Before you are done, look through your changes: delete scratch files, run the project's "
    "linter on them, and its formatter only on files that followed it."
)
#: The line that follows where the Run keeps its task list (INV-COD-53).
HOW_TO_TRACK = (
    "- For a task of more than a couple of steps, keep that list with task_tracker: write it "
    "before you start, mark a step in_progress while you work on it and done once it is "
    "checked, and send each update in the same reply as your next call."
)


def tests_rule(command: Optional[str] = None) -> str:
    """How the work of a task is checked before the task may end (INV-COD-41 to 43), and the two
    lines that ``coding_check`` reads in the last reply."""
    named = f" with `{command}`" if command else ""
    return (
        "Tests: a task that changes code is done only when tests show it, and the platform checks "
        "that itself. Add or extend a test in the project's own suite that fails without your "
        "change and passes with it. When you reply without a tool call, the platform runs all "
        f"tests of the project{named} and compares them with the state before the task: what "
        "passed there must still pass, what failed there does not count. So do not run all of "
        "them yourself. You read what it finds and go on until it passes. Where no test can show "
        "a change, say why in your last reply, in a line `No new test: <why>`; where the task "
        "itself asks for something that an existing test forbids, change that test, or what it "
        "runs with, and say why, in a line `Changed tests: <why>`."
    )


def steps_rule(budget: int) -> str:
    """How many steps the task has and how it ends: a model that is not told goes on checking
    until its budget ends the Run as failed."""
    return (
        f"Steps: this task has at most {budget}. Each reply of yours is one step, however many "
        "tools it calls; once half of them are used, the newest result ends with the number that "
        "is left. When the work is done and checked, reply without a tool call and say what you "
        "did or found: that ends the task."
    )


def extend_system_message(
    content: str, coding: Mapping[str, Any], *, servers: bool = False
) -> str:
    """A system message with the coding tool's definitions and its instruction block.

    The builders end the message with ``tools:`` and a JSON list on one line (the workers that
    call tools natively take the list from there). The two definitions (and ``explore`` for a
    Run that declares explorers, tasks T081) join that list, in place of any entry with the same
    names, and the instruction block goes before it. ``invoke_skill`` and ``task_tracker`` join
    it where the list has no function of that name already (INV-COD-52, INV-COD-53). The block
    says what comes from outside the session where the list has the platform's web tools, or
    where the Run has tools of MCP ``servers`` (INV-COD-49).
    """
    marker = "tools:\n"
    at = content.rfind(marker)
    explorers = explorer_count(coding)
    names = CODING_TOOL_NAMES | ({coding_explore.TOOL} if explorers else set())
    tools: list[Any] = []
    tail = ""
    head = content
    if at != -1:
        listed, _, tail = content[at + len(marker) :].partition("\n")
        head = content[:at]
        try:
            parsed = json.loads(listed)
        except ValueError:
            parsed = []
        tools = [
            tool
            for tool in (parsed if isinstance(parsed, list) else [])
            if not (
                isinstance(tool, dict)
                and isinstance(tool.get("function"), dict)
                and tool["function"].get("name") in names
            )
        ]
    tools, web = coding_outside.web_definitions(tools)
    own = set(iter_names(tools))
    offer = offered(coding)
    tools.extend(
        definition
        for definition in tool_definitions(
            coding.get("mode", "plan"),
            network=has_network(coding),
            explorers=explorers,
            **offer,
        )
        if definition["function"]["name"] not in own
    )
    outside = coding_outside.instruction_line(
        coding.get("mode"), web=web, servers=servers
    )
    tracked = offer["tasks"] and TASK_TRACKER not in own
    block = "\n".join(filter(None, [instructions(coding, tracked), outside]))
    head = head.rstrip()
    heading = "### AVAILABLE TOOLS"
    if head.endswith(heading):
        head = head[: -len(heading)].rstrip()
        head = f"{head}\n\n{block}\n\n{heading}" if head else f"{block}\n\n{heading}"
    else:
        head = f"{head}\n\n{block}" if head else block
    message = f"{head}\n\n{marker}{json.dumps(tools, sort_keys=True)}"
    return f"{message}\n{tail}" if tail else message


def operation(tool: str, arguments: Mapping[str, Any]) -> str:
    """The operation of a call, as the record names it (never its content)."""
    if tool == INVOKE_SKILL:
        return "skill"
    if tool == TASK_TRACKER:
        return "tasks"
    if tool == TERMINAL:
        if arguments.get("reset") is True:
            return "reset"
        return "input" if arguments.get("is_input") is True else "command"
    command = arguments.get("command")
    return command if command in EDITOR_COMMANDS["build"] else "view"


def background_of(tool: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """What a call has to do with the background, for whoever sees or approves it: that its
    command starts there, or the number of the one that it reads, types into or stops.
    """
    number = arguments.get("background_id")
    if tool != TERMINAL:
        return {}
    if isinstance(number, int) and not isinstance(number, bool) and number > 0:
        return {"background_id": number}
    return {"background": True} if arguments.get("background") is True else {}


#: What a result can say of a command in the background, and of how many it can.
BACKGROUND_STATES = ("running", "ended", "stopped")
MOST_IN_BACKGROUND = 32


def background_facts(told: Any) -> list[dict[str, Any]]:
    """What a result says of the commands in the background, checked: the Action that started
    each, its number, whether it runs, ended or was stopped, for how long it ran and its exit
    code. Never a command (INV-COD-10)."""
    facts = []
    for command in (told if isinstance(told, list) else [])[:MOST_IN_BACKGROUND]:
        if not isinstance(command, Mapping):
            continue
        action_id, state = command.get("action_id"), command.get("state")
        if not isinstance(action_id, str) or state not in BACKGROUND_STATES:
            continue
        fact: dict[str, Any] = {"action_id": action_id[:64], "state": state}
        for key in ("number", "exit_code", "duration_ms"):
            value = command.get(key)
            if isinstance(value, int) and not isinstance(value, bool):
                fact[key] = value
        facts.append(fact)
    return facts


def called_before(thread_id: str, action_ids: Sequence[Optional[str]]) -> bool:
    """Whether the thread has another call of the tool, so that a session that has just opened
    for ``action_ids`` is not the first that its model works in."""
    from src.api.entities_api.db.database import SessionLocal
    from src.api.entities_api.models.models import Action, Run

    with SessionLocal() as db:
        other = (
            db.query(Action.id)
            .join(Run, Action.run_id == Run.id)
            .filter(
                Run.thread_id == thread_id,
                Action.tool_name.in_((TERMINAL, FILE_EDITOR, INVOKE_SKILL)),
                Action.id.notin_([known for known in action_ids if known]),
            )
            .first()
        )
        return other is not None


def stored_arguments(tool: str, arguments: Mapping[str, Any]) -> dict[str, str]:
    """What the Action keeps of a call: the operation, never a command, a path or content."""
    return {"operation": operation(tool, arguments)}


# -- the token of one call --------------------------------------------------------------------


def mint_token(
    *,
    run_id: str,
    attempt_id: str,
    action_id: Optional[str] = None,
    action_ids: Sequence[str] = (),
) -> str:
    """A token for one call, or for the calls that run together (``action_ids``): the Run, its
    attempt, the Action or each of the Actions, and the scope, for 60 s."""
    secret = os.getenv("SANDBOX_AUTH_SECRET")
    if not secret:
        raise RuntimeError("Sandbox secret missing.")
    now = int(time.time())
    return jwt.encode(
        {
            "sub": f"run_{run_id}",
            "type": TOKEN_TYPE,
            "scopes": [TOKEN_SCOPE],
            "attempt_id": attempt_id,
            **(
                {"action_ids": list(action_ids)}
                if action_ids
                else {"action_id": action_id}
            ),
            "iat": now,
            "exp": now + TOKEN_SECONDS,
        },
        secret,
        algorithm="HS256",
    )


# -- the sandbox service --------------------------------------------------------------------


def sandbox_base_url() -> Optional[str]:
    url = os.getenv("SANDBOX_SERVER_URL")
    return url.rstrip("/") if url else None


def coding_call_url() -> Optional[str]:
    base = sandbox_base_url()
    return f"{base}/ws/coding/call" if base else None


def coding_calls_url() -> Optional[str]:
    """Where the calls of one reply that run at the same time go (INV-COD-44)."""
    base = sandbox_base_url()
    return f"{base}/ws/coding/calls" if base else None


def max_output_chars(environ: Mapping[str, str] | None = None) -> int:
    """The cap of what a client is shown of one call (the sandbox's setting, same default)."""
    environ = os.environ if environ is None else environ
    try:
        value = int((environ.get("CODING_MAX_OUTPUT_CHARS") or "").strip())
    except ValueError:
        return DEFAULT_MAX_OUTPUT_CHARS
    return value if value > 0 else DEFAULT_MAX_OUTPUT_CHARS


class CallsNotServed(ValueError):
    """The sandbox service knows no calls that run together (an older release); none ran."""


def stream_call(
    token: str, tool: str, arguments: Mapping[str, Any], follows: Optional[str] = None
) -> AsyncGenerator[dict[str, Any], None]:
    """The sandbox's answer to one call, as it comes: output lines, then the result. One that
    ``follows`` another call, named by its Action, is run only in the session where that one ran.

    Raises ``httpx.HTTPError`` or ``ValueError`` when the sandbox cannot be reached or refuses
    the call; the caller turns that into a fixed text.
    """
    payload = {"token": token, "tool": tool, "arguments": dict(arguments)}
    if follows is not None:
        payload["follows"] = follows
    return _stream(coding_call_url(), payload)


def stream_calls(
    token: str, calls: Sequence[Mapping[str, Any]]
) -> AsyncGenerator[dict[str, Any], None]:
    """The sandbox's answer to calls that run at the same time, as it comes: each message names
    its call by its place (``call``). Raises as ``stream_call`` does, and ``CallsNotServed``
    when the service has no such route."""
    return _stream(coding_calls_url(), {"token": token, "calls": list(calls)})


async def _stream(
    url: Optional[str], payload: Mapping[str, Any]
) -> AsyncGenerator[dict[str, Any], None]:
    if not url:
        raise ValueError("The sandbox service is not configured.")
    timeout = httpx.Timeout(CALL_READ_SECONDS, connect=5, write=30, pool=5)
    async with httpx.AsyncClient(
        timeout=timeout,
        verify=trust_store(),
        follow_redirects=False,
        trust_env=False,
    ) as client:
        async with client.stream("POST", url, json=payload) as response:
            if response.status_code == 404:
                raise CallsNotServed("The sandbox does not serve this call.")
            if response.status_code != 200:
                raise ValueError("The sandbox refused the call.")
            async for line in response.aiter_lines():
                if not line.strip():
                    continue
                message = json.loads(line)
                if isinstance(message, dict):
                    yield message


def _post_close(run_id: str, reason: str, attempt_id: Optional[str]) -> None:
    try:
        _post_sandbox_close(run_id, reason, attempt_id)
    finally:
        # The attempt's git sockets close with it, which revokes their tokens (phase 2c).
        try:
            coding_git.close_attempt(run_id, attempt_id)
        except (
            Exception
        ):  # best effort, like the sandbox's notice; the hour bounds a token
            log.warning(
                "The git sockets of a coding attempt that ended were not closed."
            )
        # And its egress sockets, which the sandbox service also closes with the session (T059).
        try:
            coding_egress.close_attempt(run_id, attempt_id)
        except Exception:  # best effort, like the sandbox's notice
            log.warning(
                "The egress sockets of a coding attempt that ended were not closed."
            )


def _post_sandbox_close(run_id: str, reason: str, attempt_id: Optional[str]) -> None:
    base, key = sandbox_base_url(), os.getenv("ADMIN_API_KEY")
    if not base or not key:
        return
    try:
        with httpx.Client(
            timeout=httpx.Timeout(10, connect=3),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            client.post(
                base + "/ws/internal/coding/sessions/close",
                headers={"X-API-Key": key},
                json={"run_id": run_id, "attempt_id": attempt_id, "reason": reason},
            )
    except httpx.HTTPError:
        # Best effort: the sandbox refuses the next call of that attempt and closes the
        # session then, and sweeps idle sessions on its own (contracts, section 3).
        log.warning("The sandbox was not told that a coding attempt ended.")


def notify_sessions_closed(
    run_id: str, reason: str, *, attempt_id: Optional[str] = None
) -> None:
    """Ask the sandbox to close a Run's sessions, without waiting for it."""
    thread = threading.Thread(
        target=_post_close, args=(run_id, reason, attempt_id), daemon=True
    )
    thread.start()


def close_after_commit(
    db: Any, run: Any, reason: str, *, attempt_id: Optional[str] = None
) -> None:
    """Close the Run's coding sessions once the transaction that ended the attempt commits.

    Nothing is sent when that transaction rolls back, and nothing at all for a Run that does
    not declare the coding tool.
    """
    if run_declaration(run) is None:
        return
    from sqlalchemy import event

    run_id = run.id
    decided = {"done": False}

    def after_commit(_session: Any) -> None:
        if not decided["done"]:
            decided["done"] = True
            notify_sessions_closed(run_id, reason, attempt_id=attempt_id)

    def after_rollback(_session: Any) -> None:
        decided["done"] = True

    event.listen(db, "after_commit", after_commit, once=True)
    event.listen(db, "after_rollback", after_rollback, once=True)


def iter_names(tools: Iterable[Any]) -> list[str]:
    names = []
    for tool in tools:
        try:
            names.append(tool["function"]["name"])
        except (KeyError, TypeError):
            continue
    return names
