"""A Run's own settings (specs/005-run-execution, FR-020, INV-RUN-14).

A setting that a Run request sets is applied to the Run's model calls or refused with 422, and
the Run records what its models are asked with: ``temperature`` and ``top_p`` replace the
Assistant's, ``max_completion_tokens`` caps the completion of each model call, and the rest keeps
what Core does. The released SDKs send a fixed value of some settings whether or not their caller
set one; such a value is read as not set.
"""

from __future__ import annotations

from typing import Any, Optional

from fastapi import HTTPException

from src.api.entities_api.clients.bedrock_models import (
    MODELS,
    SAMPLING_RANGE,
    SAMPLING_SETTINGS,
    BedrockModel,
)
from src.api.entities_api.services.file_search_limits import refuse_too_many_stores

#: What the released SDKs send by themselves (the request schema's own defaults are not these).
SDK_PLACEHOLDERS = {
    "temperature": 1.0,
    "top_p": 1.0,
    "tool_choice": "none",
    "max_completion_tokens": 1000,
    "max_prompt_tokens": 500,
}
#: The values that keep what Core does, beside the placeholders.
_KEPT = {
    "tool_choice": {"auto"},
    "response_format": {"text", "auto"},
    "truncation_strategy": {"auto"},
}
_RANGES = {"temperature": (0.0, 2.0), "top_p": (0.0, 1.0)}

TEXT_NOT_FOR_THIS_MODEL = "{name} cannot be set for this model."
TEXT_OUT_OF_RANGE = "{name} is out of range."
TEXT_UNSUPPORTED = "{name} is not supported; leave it out or send {kept}."
TEXT_RESOURCES = "A Run can set tool_resources.file_search only."


def asked(run_data: Any, name: str) -> Any:
    """What the request set ``name`` to, or None where it left it to Core."""
    fields = getattr(run_data, "model_fields_set", None)
    if fields is not None and name not in fields:
        return None
    value = getattr(run_data, name, None)
    value = getattr(value, "value", value)  # an enum of the schema
    if name in SDK_PLACEHOLDERS and value == SDK_PLACEHOLDERS[name]:
        return None
    return value


def sampling(worker: Any, name: str, default: Any = None) -> Any:
    """The ``temperature`` or ``top_p`` of a model call of the worker's Run: what the Run's
    admission recorded, else the Assistant's."""
    value = (getattr(worker, "_run_settings", None) or {}).get(name)
    return value if value is not None else worker.assistant_config.get(name, default)


def managed_sampling(worker: Any, model: str) -> dict:
    """The sampling that the worker's call to the managed model ``model`` carries: what the Run
    recorded, where the model takes it."""
    spec = MODELS.get(model)
    recorded = getattr(worker, "_run_settings", None) or {}
    values = {
        name: _managed_value(spec, recorded.get(name)) for name in SAMPLING_SETTINGS
    }
    return {name: value for name, value in values.items() if value is not None}


def _managed_value(spec: Optional[BedrockModel], value: Any) -> Any:
    """``value`` as a managed model is given it: no more than the model takes, and nothing for a
    model that sets its own."""
    if spec is None or not spec.sampling or value is None:
        return None
    return min(value, SAMPLING_RANGE[1])


def run_settings(run_data: Any, assistant: Any, *, model: str) -> dict:
    """The settings that the Run records, or ``HTTPException`` 422 for one Core cannot apply.

    ``model`` is the Run's resolved model. A managed one takes sampling only if its entry says so,
    in the range that Bedrock documents; an Assistant's untouched value leaves it its own default,
    and the Run records none.
    """
    settings: dict = {}
    managed = model.startswith("bedrock/")
    spec = MODELS.get(model.removeprefix("bedrock/")) if managed else None
    for name, (low, high) in _RANGES.items():
        value = asked(run_data, name)
        if value is None:
            value = getattr(assistant, name, None)
            if managed:
                untouched = value == SDK_PLACEHOLDERS[name]
                value = None if untouched else _managed_value(spec, value)
            settings[name] = value
            continue
        if managed:
            if spec is None or not spec.sampling:
                _refuse(TEXT_NOT_FOR_THIS_MODEL.format(name=name))
            low, high = SAMPLING_RANGE
        if not low <= value <= high:
            _refuse(TEXT_OUT_OF_RANGE.format(name=name))
        settings[name] = value

    cap: Optional[int] = asked(run_data, "max_completion_tokens")
    if cap is not None and cap < 1:
        _refuse(TEXT_OUT_OF_RANGE.format(name="max_completion_tokens"))
    if asked(run_data, "max_prompt_tokens") is not None:
        _refuse(
            TEXT_UNSUPPORTED.format(name="max_prompt_tokens", kept="no value"),
        )
    for name, kept in _KEPT.items():
        value = asked(run_data, name)
        if value is not None and value not in kept:
            _refuse(
                TEXT_UNSUPPORTED.format(
                    name=name, kept=" or ".join(f"'{k}'" for k in sorted(kept))
                )
            )

    # A Run may name other vector stores for its file search, or none; nothing reads another
    # resource of a Run, so another one is refused.
    own = assistant.tool_resources or {}
    resources = getattr(run_data, "tool_resources", None)
    if resources is None:
        resources = own
    else:
        if any(
            kind != "file_search" and value != own.get(kind)
            for kind, value in resources.items()
        ) or not _names_stores(resources.get("file_search", {})):
            _refuse(TEXT_RESOURCES)
        refuse_too_many_stores(resources)
        if "file_search" not in resources and "file_search" in own:
            # Recorded as the file search of no store: the Run searches none.
            resources = {**resources, "file_search": {"vector_store_ids": []}}

    return {
        **settings,
        "max_completion_tokens": cap,
        "max_prompt_tokens": None,
        # What happens: the model chooses among the tools and may call several at once.
        "tool_choice": "auto",
        "parallel_tool_calls": True,
        "response_format": "text",
        "truncation_strategy": "auto",
        "tool_resources": resources,
    }


def run_vector_stores(worker: Any) -> Optional[dict]:
    """The Run's ``tool_resources`` where they say which stores to search, else None."""
    resources = (getattr(worker, "_run_settings", None) or {}).get("tool_resources")
    return resources if resources and "file_search" in resources else None


def _names_stores(file_search: Any) -> bool:
    if not isinstance(file_search, dict):
        return False
    ids = file_search.get("vector_store_ids", [])
    return isinstance(ids, list) and all(isinstance(i, str) for i in ids)


def _refuse(detail: str) -> None:
    raise HTTPException(status_code=422, detail=detail)
