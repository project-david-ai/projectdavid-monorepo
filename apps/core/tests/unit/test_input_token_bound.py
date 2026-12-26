"""Unit tests for conservative offline gpt2 input_token_bound estimation."""

import json
import math
from pathlib import Path

import pytest

from src.api.entities_api.clients import input_token_bound as itb
from src.api.entities_api.clients import managed_vision as vision


def test_offline_tokenizer_bound_is_much_tighter_than_bytes_and_above_real_bpe():
    backend = itb._load_offline_backend_tokenizer()
    if backend is None:
        pytest.skip("local gpt2 tokenizer cache unavailable")

    models_py = (
        Path(__file__).resolve().parents[4]
        / "packages"
        / "orm"
        / "src"
        / "projectdavid_orm"
        / "projectdavid_orm"
        / "models.py"
    )
    text = models_py.read_text(encoding="utf-8")
    payload = {"messages": [{"role": "user", "content": text}]}
    bound = itb.estimate_input_token_bound(payload, context_window=1_000_000)
    raw_bytes = len(json.dumps(payload, ensure_ascii=True, separators=(",", ":")))

    # Cuts hold substantially below the naive ASCII byte bound.
    assert bound < raw_bytes * 0.55

    # Remains strictly above modern BPE token counts when tiktoken is installed.
    tiktoken = pytest.importorskip("tiktoken")
    for name in ("cl100k_base", "o200k_base"):
        enc = tiktoken.get_encoding(name)
        for sample in (
            text,
            "1234567890" * 200,
            "{}[](),:;.!?" * 200,
            "你好世界测试代码" * 200,
            "the quick brown fox jumps over the lazy dog " * 100,
            " " * 2000,
            "a b c d e f " * 200,
        ):
            sample_payload = {"messages": [{"role": "user", "content": sample}]}
            sample_bound = itb.estimate_input_token_bound(
                sample_payload, context_window=1_000_000
            )
            real = len(enc.encode(sample))
            assert sample_bound >= math.ceil(real * 1.15) + 1_024 or (
                sample_bound >= real + 1_024
            ), (name, sample[:20], sample_bound, real)


def test_offline_fallback_uses_strict_ascii_bytes_when_cache_missing(monkeypatch):
    monkeypatch.setattr(itb, "_load_offline_backend_tokenizer", lambda: None)
    payload = {"messages": [{"role": "user", "content": "hi"}]}
    bound = itb.estimate_input_token_bound(payload, context_window=1_000_000)
    expected = (
        len(
            json.dumps(
                {"messages": [], "tools": []}, ensure_ascii=True, separators=(",", ":")
            )
        )
        + len(
            json.dumps(payload["messages"][0], ensure_ascii=True, separators=(",", ":"))
        )
        + itb.INPUT_TOKEN_TEMPLATE_OVERHEAD
    )
    assert bound == expected


def test_image_uses_fixed_allowance_and_clamps_to_context_window():
    uri = "data:image/png;base64," + "A" * 200_000
    payload = {
        "messages": [
            {
                "role": "user",
                "content": [{"type": "image_url", "image_url": {"url": uri}}],
            }
        ]
    }
    bound = itb.estimate_input_token_bound(payload, context_window=1_000_000)
    assert (
        itb.ESTIMATED_TOKENS_PER_IMAGE < bound < itb.ESTIMATED_TOKENS_PER_IMAGE + 2_000
    )
    assert itb.estimate_input_token_bound(payload, context_window=5_000) == 5_000


def test_managed_vision_without_byte_limit_allows_over_1m_text_but_validates_images():
    huge = [{"role": "user", "content": "x" * 1_200_000}]
    assert vision.prepare_managed_vision_request(huge, enforce_byte_limit=False) == huge
    with pytest.raises(vision.ManagedVisionTooLong):
        vision.prepare_managed_vision_request(huge, enforce_byte_limit=True)
    with pytest.raises(vision.ManagedVisionRefused):
        vision.prepare_managed_vision_request(
            [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image_url",
                            "image_url": {"url": "https://example.com/not-data.png"},
                        }
                    ],
                }
            ],
            enforce_byte_limit=False,
        )
