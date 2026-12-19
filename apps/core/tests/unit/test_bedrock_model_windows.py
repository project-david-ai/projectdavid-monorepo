"""What the managed registry states for each model on the OpenAI-compatible route: its
context window and whether a caller's `stop` is forwarded (spec 016, O18 and O22)."""

import pytest

from src.api.entities_api.clients.bedrock_models import MODELS, valid_stop

# The figure that each model's provider documentation gives, as the registry states it: Ergo
# 1.0's exact window from the provider's coding-tool settings, GPT-OSS's exact 128,000, and the
# rounded 1M and 256K of the other model cards as their lower bounds; Qwen3 Coder Next's is the
# 262,144 that its endpoint reported for an over-long input (research O22).
STATED = {
    "global.amazon.ergo-1.0": 1_048_568,
    "us.amazon.ergo-1.0": 1_048_568,
    "openai.gpt-oss-120b-1:0": 128_000,
    "openai.gpt-oss-20b-1:0": 128_000,
    "global.moonshotai.kimi-k3.1": 1_000_000,
    "global.moonshotai.kimi-k3": 1_000_000,
    "qwen.qwen3-next-80b-a3b": 256_000,
    "qwen.qwen3-coder-next": 262_144,
    "qwen.qwen3-vl-235b-a22b": 256_000,
}


def test_every_managed_model_states_its_documented_or_measured_window():
    assert {name: spec.context_window for name, spec in MODELS.items()} == STATED


@pytest.mark.parametrize("name", sorted(MODELS))
def test_a_window_leaves_room_beyond_the_completion_cap(name):
    spec = MODELS[name]
    assert spec.context_window > spec.completion_cap


def test_stop_is_forwarded_only_for_the_qwen_text_models():
    # Decided on 2026-12-18 from the live check (research O22): both Qwen text models
    # honoured it; Ergo 1.0 answered nothing, Kimi was tried only with its reasoning
    # off, and GPT-OSS and Qwen3 VL were not tried.
    assert {name for name, spec in MODELS.items() if spec.stop} == {
        "qwen.qwen3-next-80b-a3b",
        "qwen.qwen3-coder-next",
    }


@pytest.mark.parametrize(
    "value,valid",
    [
        (["7"], True),
        (["a", "b", "c", "d"], True),
        (["a", "b", "c", "d", "e"], False),
        ([], False),
        ([""], False),
        (["a", 1], False),
        ("7", False),
        (None, False),
    ],
)
def test_stop_is_one_to_four_non_empty_strings(value, valid):
    assert valid_stop(value) is valid
