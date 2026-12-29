"""Static scan for INV-ARC-03: the text of a caught exception must not leave the handler that caught it.

An ``except Exception`` handler does not know what failed, and neither does one for a class that
libraries use to wrap foreign failures (``RuntimeError``, ``OSError``, ``httpx.RequestError``). The
text of what it caught can carry a database error, a host, a credential or another tenant's
identifier, so it may be logged and nothing else: it must not be put into a response, a stream
frame, a tool result or a stored field. What a caller may read is a fixed message, or the words of
an exception that was raised for the caller (``SafeError`` and its subclasses, ``HTTPException``).

The scan reads the source with ``ast`` and reports, for every handler that names the exception
(``except Exception as exc``) and does not catch only a class whose text this code writes for the
caller (``PLANNED_FAILURES``: validation of the caller's own input), each simple statement of the
handler that

* forms the text of the exception: an f-string, ``%`` or ``.format`` that takes it, ``str()``,
  ``repr()``, ``ascii()`` or ``format()`` of it, one of its text attributes (``.args``, ``.detail``,
  ``.response``, ``.orig``, ...), or ``traceback.format_exc()``; or
* raises an exception meant for the caller (``HTTPException``, ``SafeError`` or a subclass of
  either defined in the scanned source) that takes the exception in its arguments.

Exempt: log, ``print`` and ``echo`` calls (the log is where the text belongs), ``type(exc)``
(a class name is not the text), the numeric attributes ``returncode``, ``status_code``, ``errno``
and ``code`` (also of the response: ``exc.response.status_code``), the tests of ``if`` and ``while`` statements (reading the text to decide what to do
is not sending it) and a call to ``public_text``, ``internal_error`` or ``fail_run``, which take
the exception whole and choose the words.

What the scan does not follow, and the proofs in ``test_error_text.py`` cover instead: an exception
passed whole to a helper (``internal_error``, ``public_text``, ``fail_run``), and a wrapping
``raise OtherError(f"...{exc}") from exc`` of a class that is not meant for the caller, whose text
reaches a client only through a handler that is itself scanned (every handler is, except the ones
of the planned classes). A handler of a planned class (``except ValueError``) is not scanned: what
it says was written by the code that raised the error, or describes the caller's own input.
Command-line tools (``/cli/``) write to the operator who started them, not to a client.
"""

from __future__ import annotations

import ast
from pathlib import Path

SOURCE_ROOTS = ("apps/core/src", "packages/services/src")
OPERATOR_PARTS = ("/cli/",)

# Classes whose text this code writes for the caller, or that describes the caller's own input
# (a field that is missing, a line that is not JSON, code that does not parse, a payload that
# fails validation). A handler that catches only these is accepted as written; any other handler
# that names its exception is scanned, because a class like RuntimeError or OSError carries the
# text of whatever was wrapped in it. Add a class here only after reading every raise it catches.
PLANNED_FAILURES = {
    "ValueError",
    "KeyError",
    "SyntaxError",
    "JSONDecodeError",
    "ValidationError",
    "UsageValidationError",
    # The coding helper's refusals (sandbox/services/coding/helper.py): every raise passes one
    # of that module's fixed texts, whose placeholders take numbers only.
    "EditRefused",
    # Memory's refusals (services/agent_memory.py): every raise passes one of that module's
    # fixed texts, whose placeholders take numbers only.
    "MemoryRefused",
}
LOG_METHODS = {
    "debug",
    "info",
    "warning",
    "warn",
    "error",
    "exception",
    "critical",
    "log",
    "echo",
}
TEXT_CALLS = {"str", "repr", "ascii", "format"}
TEXT_ATTRIBUTES = {
    "args",
    "detail",
    "message",
    "msg",
    "strerror",
    "response",
    "orig",
    "statement",
    "params",
    "stderr",
    "stdout",
    "output",
}
NUMERIC_ATTRIBUTES = {"returncode", "status_code", "errno", "code"}
TRACEBACK_TEXT = {"format_exc", "format_exception", "format_exception_only"}
PUBLIC_EXCEPTIONS = {"HTTPException", "SafeError"}
# Helpers that take the exception whole and decide what a caller may read of it; what they return
# is theirs to prove (test_error_text.py), so a call to one is not a use of the exception's text.
CHOOSES_THE_WORDS = {"public_text", "internal_error", "fail_run"}

COMPOUND = (
    ast.Try,
    ast.If,
    ast.For,
    ast.AsyncFor,
    ast.While,
    ast.With,
    ast.AsyncWith,
    ast.ExceptHandler,
    ast.Match,
)


def catches_unplanned(handler: ast.ExceptHandler, planned: set[str]) -> bool:
    """True unless the handler catches only classes whose text was written for the caller."""
    if handler.type is None:
        return True
    caught = (
        handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    )
    names = {getattr(node, "id", getattr(node, "attr", None)) for node in caught}
    return not names <= planned


def _is_name(node: ast.AST, name: str) -> bool:
    return isinstance(node, ast.Name) and node.id == name


def _root_name(node: ast.AST) -> str | None:
    """The name an attribute chain starts from (``exc`` for ``exc.response``)."""
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def mentions(node: ast.AST, name: str) -> bool:
    """True when ``name`` is used in ``node`` other than as a class (``type(exc)``) or a number."""
    if isinstance(node, ast.Call):
        callee = getattr(node.func, "id", getattr(node.func, "attr", None))
        if callee == "type" or callee in CHOOSES_THE_WORDS:
            return False
    if (
        isinstance(node, ast.Attribute)
        and node.attr in NUMERIC_ATTRIBUTES
        and _root_name(node.value) == name
    ):
        return False
    if isinstance(node, ast.Name):
        return node.id == name
    return any(mentions(child, name) for child in ast.iter_child_nodes(node))


def forms_text(tree: ast.AST, name: str) -> bool:
    """True when ``tree`` turns the exception called ``name`` into text."""
    # ``exc.response.status_code`` reads a number off the response: the response is not read as text.
    numeric_owners = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr in NUMERIC_ATTRIBUTES
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.FormattedValue) and mentions(node.value, name):
            return True
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            if mentions(node.right, name):
                return True
        if isinstance(node, ast.Attribute):
            if (
                node.attr in TEXT_ATTRIBUTES
                and _is_name(node.value, name)
                and id(node) not in numeric_owners
            ):
                return True
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        callee = getattr(function, "id", getattr(function, "attr", None))
        arguments = list(node.args) + [keyword.value for keyword in node.keywords]
        if isinstance(function, ast.Name) and callee in TEXT_CALLS:
            if any(mentions(argument, name) for argument in arguments):
                return True
        if isinstance(function, ast.Attribute) and callee == "format":
            if any(mentions(argument, name) for argument in arguments):
                return True
        if callee in TRACEBACK_TEXT:
            return True
        if (
            callee == "getattr"
            and len(node.args) >= 2
            and _is_name(node.args[0], name)
            and isinstance(node.args[1], ast.Constant)
            and node.args[1].value in TEXT_ATTRIBUTES
        ):
            return True
    return False


def _is_log_call(statement: ast.stmt) -> bool:
    if not (isinstance(statement, ast.Expr) and isinstance(statement.value, ast.Call)):
        return False
    function = statement.value.func
    if isinstance(function, ast.Attribute):
        return function.attr in LOG_METHODS
    return isinstance(function, ast.Name) and function.id in {"print", "echo"}


def statements(handler: ast.ExceptHandler):
    """The simple statements of a handler, looking into nested blocks but not nested functions."""
    pending = list(handler.body)
    while pending:
        statement = pending.pop(0)
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        if isinstance(statement, COMPOUND):
            for field in ("body", "orelse", "finalbody", "handlers"):
                pending.extend(getattr(statement, field, None) or [])
            if isinstance(statement, ast.Match):
                for case in statement.cases:
                    pending.extend(case.body)
            continue
        yield statement


def public_exception_names(trees: list[ast.AST]) -> set[str]:
    """``HTTPException``, ``SafeError`` and every class that derives from them in ``trees``."""
    names = set(PUBLIC_EXCEPTIONS)
    classes = [
        node
        for tree in trees
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef)
    ]
    grown = True
    while grown:
        grown = False
        for node in classes:
            bases = {
                getattr(base, "id", getattr(base, "attr", None)) for base in node.bases
            }
            if node.name not in names and bases & names:
                names.add(node.name)
                grown = True
    return names


def _raises_public(statement: ast.stmt, public: set[str]) -> ast.Call | None:
    if not (isinstance(statement, ast.Raise) and isinstance(statement.exc, ast.Call)):
        return None
    function = statement.exc.func
    if getattr(function, "id", getattr(function, "attr", None)) in public:
        return statement.exc
    return None


def sites_in(text: str, public: set[str] | None = None) -> list[tuple[int, str]]:
    """``(line, source)`` of every statement in ``text`` that sends the text of a caught exception."""
    tree = ast.parse(text)
    public = public or public_exception_names([tree])
    planned = PLANNED_FAILURES | public
    found = []
    for handler in ast.walk(tree):
        if not (
            isinstance(handler, ast.ExceptHandler)
            and handler.name
            and catches_unplanned(handler, planned)
        ):
            continue
        for statement in statements(handler):
            if _is_log_call(statement):
                continue
            call = _raises_public(statement, public)
            if call is not None:
                arguments = list(call.args) + [
                    keyword.value for keyword in call.keywords
                ]
                flagged = any(
                    mentions(argument, handler.name) for argument in arguments
                )
            elif isinstance(statement, ast.Raise):
                flagged = False  # a wrapping re-raise: its text is read by a handler that is scanned
            else:
                flagged = forms_text(statement, handler.name)
            if flagged:
                source = " ".join(
                    (ast.get_source_segment(text, statement) or "").split()
                )
                found.append((statement.lineno, source))
    return sorted(found)


def error_text_sites(code_root: Path) -> list[str]:
    """``path:line`` of every statement in the source tree that sends the text of a caught exception."""
    paths = [
        path
        for root in SOURCE_ROOTS
        for path in sorted((code_root / root).rglob("*.py"))
        if "__pycache__" not in path.parts
        and not any(
            part in path.relative_to(code_root).as_posix() for part in OPERATOR_PARTS
        )
    ]
    texts = {path: path.read_text(encoding="utf-8-sig") for path in paths}
    public = public_exception_names([ast.parse(text) for text in texts.values()])
    sites = []
    for path, text in texts.items():
        for line, _ in sites_in(text, public):
            sites.append(f"{path.relative_to(code_root).as_posix()}:{line}")
    return sorted(sites)
