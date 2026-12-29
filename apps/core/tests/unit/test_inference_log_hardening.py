"""Regression guard against direct customer payload logging in the workers."""

import ast
from pathlib import Path

import pytest

EVERY_WORKER = (
    Path(__file__).resolve().parents[2] / "src/api/entities_api/orchestration/workers"
)
WORKERS = EVERY_WORKER / "base_workers"
#: What the workers call what a Run is told and what it says.
SAID = {
    "ctx",
    "cleaned_ctx",
    "raw_ctx",
    "chunk",
    "decision_buffer",
    "assistant_reply",
    "accumulated",
    "reasoning_reply",
    "plan_buffer",
    "payload",
    "messages",
    "wire_calls",
}


@pytest.mark.parametrize(
    "path",
    sorted(path for path in EVERY_WORKER.rglob("*.py") if "LOG." in path.read_text()),
    ids=lambda path: path.stem,
)
def test_no_worker_logs_what_a_run_is_told_or_says(path):
    for call in _log_calls(path):
        for node in ast.walk(call):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "len":
                node.args = []  # a length says nothing
        assert not {
            getattr(node, "id", None) or getattr(node, "attr", None)
            for node in ast.walk(call)
        } & {*SAID, "_decision_payload"}, (path.name, call.lineno)


def _log_calls(path):
    return [
        node
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in {"logger", "LOG"}
    ]


@pytest.mark.parametrize(
    "filename",
    [
        "default_base.py",
        "gpt_oss_base.py",
        "hermes_type_default_base.py",
        "DEPRECATED_llama_base.py",
        "nvidia_base.py",
        "qwen_base.py",
    ],
)
def test_worker_logs_do_not_serialize_customer_payloads(filename):
    forbidden = {*SAID, "e", "exc"}
    calls = _log_calls(WORKERS / filename)
    assert calls
    for call in calls:
        # Permit only counts and exception class names for these variables.
        for node in ast.walk(call):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "len" and len(node.args) == 1 and not node.keywords:
                    if isinstance(node.args[0], ast.Name):
                        node.args[0] = ast.Constant(None)
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "__name__"
                and isinstance(node.value, ast.Call)
                and isinstance(node.value.func, ast.Name)
                and node.value.func.id == "type"
                and len(node.value.args) == 1
                and not node.value.keywords
            ):
                node.value.args[0] = ast.Constant(None)
        for node in ast.walk(call):
            assert not (isinstance(node, ast.Name) and node.id in forbidden), (
                filename,
                call.lineno,
                ast.unparse(node),
            )
            assert not (
                isinstance(node, ast.Attribute) and node.attr == "_decision_payload"
            )
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert "RAW_CTX_DUMP" not in node.value
                assert "PRE_ACCUM" not in node.value
            if isinstance(node, ast.keyword) and node.arg == "exc_info":
                assert (
                    isinstance(node.value, ast.Constant) and node.value.value is False
                )
        assert call.func.attr != "exception"
