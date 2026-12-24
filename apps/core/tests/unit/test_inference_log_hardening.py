"""Regression guard against direct customer payload logging in retained workers."""

import ast
from pathlib import Path

import pytest

WORKERS = (
    Path(__file__).resolve().parents[2]
    / "src/api/entities_api/orchestration/workers/base_workers"
)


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
    tree = ast.parse((WORKERS / filename).read_text(encoding="utf-8"))
    forbidden = {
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
        "e",
        "exc",
    }
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "LOG"
    ]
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
