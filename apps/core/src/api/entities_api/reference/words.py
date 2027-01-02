"""What the reference says: its three documents, read.

``operations.md`` holds every operation of the API, in the order of the page:

- ``# Group``, ``## Resource`` and ``### Title of an operation``. A name in parentheses is what the
  side bar shows instead. A resource has the name of its tag.
- Under a title, first the operation, such as ```GET /v1/runs?limit=20```: its query is the
  example's. Then the words, then the example. An operation with several examples has each under a
  heading of its own, ``#### Title of the example``.
- An example is made of fenced blocks: ``json`` is its body, ``form`` the fields of an upload,
  ``python`` the same call with the SDK. ``answer`` is its answer where the application declares
  no model of it, and a stream's frames where it streams.

``fields.md`` holds the parameters and the fields: under ``# Everywhere`` the words of a name
wherever it stands, and under a schema's name or an operation the words that hold only there.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, NamedTuple, Optional, Tuple
from urllib.parse import parse_qsl

FOLDER = Path(__file__).parent
EVERYWHERE = "Everywhere"
BLOCKS = {"json", "form", "python", "answer"}

_NAMED = re.compile(r"(.+?)(?: \(([^()]+)\))?$")
_OPERATION = re.compile(r"`(GET|POST|PUT|PATCH|DELETE) (/[^\s`?]*)(?:\?([^\s`]*))?`$")
_FIELD = re.compile(r"- `([^`]+)`: (.+?)(?: Example: `(.+)`)?$", re.DOTALL)


@dataclass(frozen=True)
class Example:
    """One way to call an operation, and its answer where the reference writes it."""

    title: str
    body: Any
    form: Tuple[Tuple[str, str], ...]
    python: str
    answer: str

    @property
    def streams(self) -> bool:
        """Whether the answer is the frames of a stream, and not JSON."""
        return bool(self.answer) and self.answer[0] not in '{["'


NO_EXAMPLE = Example("", None, (), "", "")


@dataclass(frozen=True)
class Operation:
    """One operation: how it is called, what it does, and examples of it."""

    method: str
    path: str
    title: str
    label: str
    words: str
    query: Tuple[Tuple[str, str], ...]
    examples: Tuple[Example, ...]

    @property
    def name(self) -> str:
        return f"{self.method} {self.path}"


@dataclass
class Resource:
    """The operations of one tag."""

    tag: str
    label: str
    words: str = ""
    operations: List[Operation] = field(default_factory=list)


@dataclass
class Group:
    """Resources that stand together in the side bar."""

    name: str
    resources: List[Resource] = field(default_factory=list)


class Section(NamedTuple):
    """A heading of a document, and the text up to the next heading."""

    level: int
    heading: str
    text: str


def sections(text: str) -> List[Section]:
    """The headings of a document, each with the text below it."""
    found: List[Tuple[int, str, List[str]]] = []
    fenced = False
    for line in text.splitlines():
        fenced ^= line.startswith("```")
        heading = None if fenced else re.match(r"(#{1,4}) (.+)", line)
        if heading:
            found.append((len(heading[1]), heading[2].strip(), []))
        elif found:
            found[-1][2].append(line)
    return [Section(level, name, "\n".join(lines)) for level, name, lines in found]


def _blocks(text: str) -> Tuple[str, Dict[str, str]]:
    """The words of a section, and its fenced blocks by their kind."""
    words: List[str] = []
    blocks: Dict[str, str] = {}
    kind: Optional[str] = None
    held: List[str] = []
    for line in text.splitlines():
        if not line.startswith("```"):
            (words if kind is None else held).append(line)
        elif kind is None:
            kind, held = line[3:].strip(), []
        else:
            if kind in blocks or kind not in BLOCKS:
                raise ValueError(f"a {kind!r} block that is unknown or doubled")
            blocks[kind] = "\n".join(held)
            kind = None
    if kind is not None:
        raise ValueError(f"a {kind} block without an end")
    return "\n".join(words).strip(), blocks


def _named(heading: str) -> Tuple[str, str]:
    found = _NAMED.match(heading)
    if found is None:
        raise ValueError("a heading without a name")
    return found[1], found[2] or found[1]


def _example(title: str, blocks: Dict[str, str]) -> Example:
    return Example(
        title=title,
        body=json.loads(blocks["json"]) if "json" in blocks else None,
        form=tuple(
            (name, value)
            for name, _, value in (
                line.partition("=") for line in blocks.get("form", "").splitlines()
            )
        ),
        python=blocks.get("python", ""),
        answer=blocks.get("answer", ""),
    )


def _operation(heading: str, text: str, further: List[Section]) -> Operation:
    title, label = _named(heading)
    first, _, rest = text.strip().partition("\n")
    called = _OPERATION.match(first.strip())
    if called is None:
        raise ValueError(f"no operation under {title!r}")
    words, blocks = _blocks(rest)
    examples = [_example("", blocks)] if blocks or not further else []
    if examples and further:
        raise ValueError(f"{title!r}: every example needs a heading, or none")
    for section in further:
        beside, blocks = _blocks(section.text)
        if beside or not blocks:
            raise ValueError(f"{title!r}, {section.heading!r}: blocks alone")
        examples.append(_example(section.heading, blocks))
    return Operation(
        method=called[1],
        path=called[2],
        title=title,
        label=label,
        words=words,
        query=tuple(parse_qsl(called[3] or "", keep_blank_values=True)),
        examples=tuple(examples),
    )


def _read(name: str) -> str:
    return (FOLDER / name).read_text(encoding="utf-8")


@lru_cache(maxsize=1)
def groups() -> Tuple[Group, ...]:
    """Every operation of the reference, in the order of the page."""
    found: List[Group] = []
    read = sections(_read("operations.md"))
    for place, (level, heading, text) in enumerate(read):
        if level == 1:
            found.append(Group(heading))
        elif level == 2:
            tag, label = _named(heading)
            found[-1].resources.append(Resource(tag, label, text.strip()))
        elif level == 3:
            further = []
            for section in read[place + 1 :]:
                if section.level != 4:
                    break
                further.append(section)
            found[-1].resources[-1].operations.append(
                _operation(heading, text, further)
            )
    return tuple(found)


@lru_cache(maxsize=1)
def fields() -> Dict[str, Dict[str, Tuple[str, Any, bool]]]:
    """The words of every parameter and field, by where they hold: with each its example, and
    whether it has one."""
    found: Dict[str, Dict[str, Tuple[str, Any, bool]]] = {}
    for _, heading, text in sections(_read("fields.md")):
        here = found.setdefault(heading, {})
        for entry in re.split(r"\n(?=- `)", text.strip()):
            if not entry.startswith("- `"):
                continue
            line = " ".join(part.strip() for part in entry.splitlines())
            read = _FIELD.match(line)
            if read is None or read[1] in here:
                raise ValueError(f"fields.md, {heading}: {line[:60]!r}")
            example = json.loads(read[3]) if read[3] else None
            here[read[1]] = (read[2], example, bool(read[3]))
    return found


@lru_cache(maxsize=1)
def introduction() -> str:
    """The pages before the operations: address, keys, errors, lists, streams."""
    return _read("introduction.md").strip()
