"""The context window that the managed registry states for each model (spec 016, research O18)."""

import pytest

from src.api.entities_api.clients.bedrock_models import MODELS

# The figure that each model's provider documentation gives, as the registry states it: Ergo
# 1.0's exact window from the provider's coding-tool settings, GPT-OSS's exact 128,000, and the
# rounded 1M and 256K of the other model cards as their lower bounds.
DOCUMENTED = {
    "global.amazon.ergo-1.0": 1_048_568,
    "us.amazon.ergo-1.0": 1_048_568,
    "openai.gpt-oss-120b-1:0": 128_000,
    "openai.gpt-oss-20b-1:0": 128_000,
    "global.moonshotai.kimi-k3.1": 1_000_000,
    "global.moonshotai.kimi-k3": 1_000_000,
    "qwen.qwen3-next-80b-a3b": 256_000,
    "qwen.qwen3-coder-next": 256_000,
    "qwen.qwen3-vl-235b-a22b": 256_000,
}


def test_every_managed_model_states_the_window_its_documentation_gives():
    assert {name: spec.context_window for name, spec in MODELS.items()} == DOCUMENTED


@pytest.mark.parametrize("name", sorted(MODELS))
def test_a_window_leaves_room_beyond_the_completion_cap(name):
    spec = MODELS[name]
    assert spec.context_window > spec.completion_cap
