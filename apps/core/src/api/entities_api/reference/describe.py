"""The description of the API, with the words of the reference.

FastAPI makes it from the routes and their models. ``described`` adds what those don't say: the
opening pages, an order, a title and words for every operation, what each parameter and field
means, and an example of each request and of its answer. An operation that the reference doesn't
know stays as it was and comes last.

Every key that is not OpenAPI's own begins with ``x-``. ``x-displayName``, ``x-tagGroups`` and
``x-codeSamples`` are the ones that other readers of OpenAPI know too.
"""

from __future__ import annotations

import copy
import json
import re
import shlex
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from src.api.entities_api.reference import words

#: Where the page is served. A link to one of its parts is written with it, so that it leads there
#: from every other reader of the description too.
PAGE = "/mydocs"
#: What stands in the words for the address of a deployment. The page shows its own.
ADDRESS = "https://api.example.com"
#: The words of a field that has no effect begin with this. It is then marked as deprecated.
UNUSED = "Not used"
#: A request whose model has defaults that don't count: what it leaves out is the assistant's to
#: say (``services/run_settings.py``).
LEFT_OPEN = "RunCreate"
CLIENT = "from projectdavid import Entity\n\nclient = Entity()\n\n"
STREAM = "text/event-stream"
JSON = "application/json"

_LINK = re.compile(r"\[([^\]]+)\]\(#([a-z0-9-]+)\)")
_MODEL = "#/components/schemas/"
_KEY = [{"APIKeyHeader": []}]
#: The operations that take no key. Some others read it themselves, which FastAPI doesn't see.
OPEN = frozenset({"GET /", "GET /v1/health"})


def slug(title: str) -> str:
    """The name of a part of the page in its address."""
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def described(plain: Dict[str, Any]) -> Dict[str, Any]:
    """FastAPI's description with the words of the reference; ``plain`` stays as it is."""
    return _Description(copy.deepcopy(plain)).whole()


class _Description:
    def __init__(self, document: Dict[str, Any]):
        self.document = document
        self.models = document.get("components", {}).get("schemas", {})
        self.fields = words.fields()
        self.known = self._parts()

    def _parts(self) -> set[str]:
        """What a link can lead to: the opening pages, and what this deployment offers."""
        found = {
            slug(section.heading)
            for section in words.sections(words.introduction())
            if section.level == 2
        }
        for _, resource, operation in self._operations():
            found |= {slug(resource.label), slug(operation.title)}
        return found

    def _operations(
        self,
    ) -> Iterator[Tuple[words.Group, words.Resource, words.Operation]]:
        """The operations of the reference that this deployment has."""
        for group in words.groups():
            for resource in group.resources:
                for operation in resource.operations:
                    methods = self.document["paths"].get(operation.path, {})
                    if operation.method.lower() in methods:
                        yield group, resource, operation

    def _linked(self, text: str) -> str:
        """The links between the parts of the page, without those that lead nowhere here."""
        return _LINK.sub(
            lambda link: (
                f"[{link[1]}]({PAGE}#{link[2]})" if link[2] in self.known else link[1]
            ),
            text,
        )

    def whole(self) -> Dict[str, Any]:
        for name, model in self.models.items():
            # One that a model brings along gives way to those of its fields.
            for given in ("example", "examples"):
                model.pop(given, None)
            for field, schema in model.get("properties", {}).items():
                self._say(schema, self._words(name, field))
                if name == LEFT_OPEN:
                    schema.pop("default", None)
        paths: Dict[str, Any] = {}
        tags: Dict[str, Dict[str, Any]] = {}
        groups: Dict[str, List[str]] = {}
        for place, (group, resource, operation) in enumerate(self._operations()):
            method = operation.method.lower()
            route = self.document["paths"][operation.path][method]
            paths.setdefault(operation.path, {})[method] = self._operation(
                route, resource, operation, place
            )
            if resource.tag not in tags:
                tags[resource.tag] = {
                    "name": resource.tag,
                    "x-displayName": resource.label,
                    "description": self._linked(resource.words),
                }
                groups.setdefault(group.name, []).append(resource.tag)
        for path, item in self.document["paths"].items():
            paths[path] = {**paths.get(path, {}), **item}
        self.document["paths"] = paths
        self.document["tags"] = list(tags.values())
        self.document["x-tagGroups"] = [
            {"name": name, "tags": held} for name, held in groups.items()
        ]
        self.document["info"]["description"] = self._linked(words.introduction())
        return self.document

    # -- the words and the example of one field ------------------------------------------------

    def _words(self, where: str, name: str) -> Tuple[str, Any, bool]:
        """What the reference says of a field, its example, and whether it has one."""
        for place in (where, words.EVERYWHERE):
            said = self.fields.get(place, {}).get(name)
            if said is not None:
                return said
        return "", None, False

    def _say(self, schema: Dict[str, Any], said: Tuple[str, Any, bool]) -> None:
        text, example, given = said
        if text:
            schema["description"] = self._linked(text)
            schema.pop("deprecated", None)
            if text.startswith(UNUSED):
                schema["deprecated"] = True
        if given:
            schema["examples"] = [example]

    def sample(self, schema: Dict[str, Any]) -> Any:
        """A value of this kind, made of the examples of its fields."""
        if "const" in schema:
            return schema["const"]
        if schema.get("examples"):
            return schema["examples"][0]
        if "$ref" in schema:
            model = self.models[schema["$ref"].removeprefix(_MODEL)]
            return self.sample(model)
        if "default" in schema:
            return schema["default"]
        if "enum" in schema:
            return schema["enum"][0]
        for choice in schema.get("anyOf", []) + schema.get("oneOf", []):
            if choice.get("type") != "null":
                return self.sample(choice)
        if "properties" in schema:
            return {
                name: self.sample(field)
                for name, field in schema["properties"].items()
                # One that may be null and has no example is not always there.
                if field.get("examples") or not _may_be_null(field)
            }
        if schema.get("type") == "array":
            return [self.sample(schema.get("items", {}))]
        empty: Dict[Any, Any] = {"boolean": False, "object": {}, "string": "text"}
        return empty.get(schema.get("type"), 0)

    # -- one operation -------------------------------------------------------------------------

    def _operation(
        self,
        route: Dict[str, Any],
        resource: words.Resource,
        operation: words.Operation,
        place: int,
    ) -> Dict[str, Any]:
        route["tags"] = [resource.tag]
        route["summary"] = operation.title
        route["description"] = self._linked(operation.words)
        route["x-displayName"] = operation.label
        route["x-order"] = place
        named = route.pop("parameters", [])
        # A route that reads its key itself names the header as a parameter.
        if operation.name not in OPEN:
            route["security"] = copy.deepcopy(_KEY)
            named = [given for given in named if given["name"].lower() != "x-api-key"]
        for parameter in named:
            said = self._words(operation.name, parameter["name"])
            self._say(parameter["schema"], said)
            if said[0]:
                parameter["description"] = self._linked(said[0])
        if named:
            route["parameters"] = named
        self._request(route, operation, {given["name"] for given in named})
        self._answer(route, operation)
        route["x-codeSamples"] = list(self._samples(route, operation))
        return route

    def _request(
        self, route: Dict[str, Any], operation: words.Operation, named: set[str]
    ) -> None:
        bodies = [(e.title, e.body) for e in operation.examples if e.body is not None]
        if not bodies:
            return
        request = route.setdefault("requestBody", {"required": True, "content": {}})
        # A route that reads its body itself says nothing of it: the words of the operation do, and
        # what the first example holds is what it needs.
        content = request["content"].setdefault(JSON, {})
        schema = content.setdefault(
            "schema", self._fields_of(operation, named, bodies[0][1])
        )
        for name, field in schema.get("properties", {}).items():
            self._say(field, self._words(operation.name, name))
        content.update(_examples(bodies))

    def _fields_of(
        self, operation: words.Operation, named: set[str], body: Any
    ) -> Dict[str, Any]:
        properties = {
            name: {"type": _kind(example)}
            for name, (_, example, _) in self.fields.get(operation.name, {}).items()
            if name not in named
        }
        return {
            "type": "object",
            "properties": properties,
            "required": [name for name in properties if name in body],
        }

    def _answer(self, route: Dict[str, Any], operation: words.Operation) -> None:
        status = next(s for s in route["responses"] if s.startswith("2"))
        answer = route["responses"][status]
        content = answer.setdefault("content", {})
        model = content.get(JSON, {}).get("schema")
        frames, whole = [], []
        for example in operation.examples or (words.NO_EXAMPLE,):
            if example.streams:
                frames.append((example.title, example.answer))
            elif example.answer or model:
                whole.append((example.title, self._answered(model, example)))
        if frames:
            content[STREAM] = {"schema": {"type": "string"}, **_examples(frames)}
        if whole:
            content.setdefault(JSON, {"schema": {}}).update(_examples(whole))
        else:
            content.pop(JSON, None)
        if not content:
            del answer["content"]

    def _answered(self, model: Optional[Dict[str, Any]], example: words.Example) -> Any:
        """The answer to an example: what the reference says of it, or else what its model does,
        with the values that were sent."""
        said = json.loads(example.answer) if example.answer else {}
        made = self.sample(model) if model else None
        if not isinstance(made, dict) or not isinstance(said, dict):
            return said or made
        sent = example.body if isinstance(example.body, dict) else {}
        return {
            **{name: sent.get(name, value) for name, value in made.items()},
            **said,
        }

    def _samples(
        self, route: Dict[str, Any], operation: words.Operation
    ) -> Iterable[Dict[str, str]]:
        """The call in the shell and with the SDK, for each example of the operation."""
        for example in operation.examples or (words.NO_EXAMPLE,):
            of = {"x-example": slug(example.title)} if example.title else {}
            beside = f" ({example.title})" if example.title else ""
            yield {
                "lang": "Shell",
                "label": "cURL" + beside,
                "source": self._curl(route, operation, example),
                **of,
            }
            if example.python:
                own = re.search(r"^(from|import) ", example.python, re.MULTILINE)
                yield {
                    "lang": "Python",
                    "label": "Python" + beside,
                    "source": example.python if own else CLIENT + example.python,
                    **of,
                }

    def _curl(
        self, route: Dict[str, Any], operation: words.Operation, example: words.Example
    ) -> str:
        address = operation.path
        for parameter in route.get("parameters", []):
            if parameter["in"] == "path":
                value = str(self.sample(parameter["schema"]))
                address = address.replace("{%s}" % parameter["name"], value)
        if operation.query:
            address += "?" + "&".join(f"{k}={v}" for k, v in operation.query)
        sends = example.body is not None or bool(example.form)
        method = operation.method
        call = "curl" + (" -N" if example.streams else "")
        if method != ("POST" if sends else "GET"):
            call += f" -X {method}"
        lines = [f'{call} "$ENTITIES_BASE_URL{address}"']
        if route.get("security"):
            lines.append('-H "X-API-Key: $ENTITIES_API_KEY"')
        lines += [f"-F {shlex.quote(f'{k}={v}')}" for k, v in example.form]
        if example.body is not None:
            lines.append('-H "Content-Type: application/json"')
            lines.append("-d " + shlex.quote(written(example.body)))
        return " \\\n  ".join(lines)


def _kind(value: Any) -> str:
    """The JSON kind of a value."""
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "integer" if isinstance(value, int) else "number"
    return {list: "array", dict: "object"}.get(type(value), "string")


def _examples(given: List[Tuple[str, Any]]) -> Dict[str, Any]:
    """One example of a body, or several by their names."""
    if len(given) == 1:
        return {"example": given[0][1]}
    return {
        "examples": {
            slug(title): {"summary": title, "value": value} for title, value in given
        }
    }


def _may_be_null(schema: Dict[str, Any]) -> bool:
    return any(choice.get("type") == "null" for choice in schema.get("anyOf", []))


def written(value: Any, indent: str = "", width: int = 76) -> str:
    """JSON as a person writes it: what is short stands on one line."""
    line = json.dumps(value, ensure_ascii=False)
    if not isinstance(value, (dict, list)) or not value:
        return line
    if len(indent) + len(line) <= width and (indent or not isinstance(value, dict)):
        return line
    within = indent + "  "
    if isinstance(value, dict):
        rows = [
            f"{within}{json.dumps(key)}: {written(held, within, width)}"
            for key, held in value.items()
        ]
        return "{\n" + ",\n".join(rows) + f"\n{indent}}}"
    rows = [within + written(held, within, width) for held in value]
    return "[\n" + ",\n".join(rows) + f"\n{indent}]"


def install(app: Any) -> None:
    """Have the application describe itself with the words of the reference."""
    plain = app.openapi
    last: Dict[str, Optional[Dict[str, Any]]] = {"plain": None, "described": None}

    def openapi() -> Dict[str, Any]:
        document = plain()
        if last["plain"] is not document:
            last.update(plain=document, described=described(document))
        return last["described"] or document

    app.openapi = openapi
