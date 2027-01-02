"""Request-scoped observations of OpenAI-compatible inference usage.

No persistence, pricing, estimation, or provider-specific request options.
A missing counter is unknown; repeated snapshots are never additive.
"""

from dataclasses import dataclass
from typing import Optional
from uuid import uuid4


def _count(value):
    if type(value) is not int or value < 0:  # noqa: E721
        raise ValueError("Expected a non-negative integer token count")
    return value


def _optional_count(data, key):
    value = data.get(key)
    return None if value is None else _count(value)


def _details(data, key):
    value = data.get(key)
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("Expected a usage details object")
    return value


@dataclass(frozen=True)
class InferenceUsage:
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    cached_input_tokens: Optional[int] = None
    reasoning_output_tokens: Optional[int] = None
    cache_write_input_tokens: Optional[int] = None

    @classmethod
    def from_provider(cls, usage):
        if not isinstance(usage, dict):
            raise ValueError("Expected a usage object")
        inp = _optional_count(usage, "prompt_tokens")
        out = _optional_count(usage, "completion_tokens")
        total = _optional_count(usage, "total_tokens")
        cached = _optional_count(
            _details(usage, "prompt_tokens_details"), "cached_tokens"
        )
        # DeepSeek's name for it is the second one.
        for name in ("cached_tokens", "prompt_cache_hit_tokens"):
            flat_cached = _optional_count(usage, name)
            if cached is not None and flat_cached is not None and cached != flat_cached:
                raise ValueError("Conflicting cached token counts")
            if cached is None:
                cached = flat_cached
        cache_write = _optional_count(
            _details(usage, "prompt_tokens_details"), "cache_write_tokens"
        )
        flat_write = _optional_count(usage, "cache_write_tokens")
        if (
            cache_write is not None
            and flat_write is not None
            and cache_write != flat_write
        ):
            raise ValueError("Conflicting cache-write token counts")
        if cache_write is None:
            cache_write = flat_write
        reasoning = _optional_count(
            _details(usage, "completion_tokens_details"), "reasoning_tokens"
        )
        if inp is not None and out is not None:
            if total is not None and total != inp + out:
                raise ValueError("Inconsistent total token count")
            total = inp + out
        if total is not None and any(x is not None and x > total for x in (inp, out)):
            raise ValueError("Token component exceeds total")
        if cached is not None and inp is not None and cached > inp:
            raise ValueError("Cached tokens exceed input tokens")
        if reasoning is not None and out is not None and reasoning > out:
            raise ValueError("Reasoning tokens exceed output tokens")
        if inp is not None and cache_write is not None:
            if cache_write > inp or (cached is not None and cached + cache_write > inp):
                raise ValueError("Cache token components exceed input tokens")
        return cls(inp, out, total, cached, reasoning, cache_write)


class InferenceAttemptMeter:
    """Single-use meter. The caller owns lifetime and eventual persistence.

    The latest nonempty valid snapshot is retained, not summed. Transport
    termination is separate from usage completeness; a provider-specific
    adapter must establish whether the observation is final.
    """

    def __init__(self):
        self.attempt_id = uuid4().hex
        self.model = None
        self.provider_response_id = None
        self.usage = None
        self.invalid_usage_frames = 0
        self.conflicting_response_ids = False
        self.status = "pending"

    @property
    def authority(self):
        return "provider_reported" if self.usage is not None else "unavailable"

    @property
    def usage_is_final(self) -> Optional[bool]:
        """Generic observations do not establish provider-specific finality."""
        return None

    def begin(self, model):
        if self.status != "pending":
            raise RuntimeError("Inference attempt meter cannot be reused")
        self.model = model
        self.status = "streaming"

    def observe(self, frame):
        if not isinstance(frame, dict):
            return
        response_id = frame.get("id")
        if isinstance(response_id, str) and response_id:
            if self.provider_response_id is None:
                self.provider_response_id = response_id
            elif response_id != self.provider_response_id:
                self.conflicting_response_ids = True
        raw = frame.get("usage")
        if raw is None:
            return
        try:
            snapshot = InferenceUsage.from_provider(raw)
        except ValueError:
            self.invalid_usage_frames += 1
            return
        if snapshot != InferenceUsage():
            self.usage = snapshot

    def finish(self, status):
        if self.status == "streaming":
            self.status = status


class ChatCompletionFinalUsageMeter(InferenceAttemptMeter):
    """Opt-in OpenAI terminal-usage contract; staged for Bedrock validation.

    Only use for a provider whose include_usage contract is verified. A final
    observation is not proof that optional pricing breakdowns are available.
    The managed Bedrock transport selects this meter only behind admission.
    """

    def __init__(self):
        super().__init__()
        self._terminal_usage_candidate = False
        self._invalid_frame_shape = False

    def observe(self, frame):
        if self.status != "streaming":
            raise RuntimeError("Inference attempt is not streaming")
        self._terminal_usage_candidate = False
        if not isinstance(frame, dict) or frame.get("error"):
            self._invalid_frame_shape = True
        invalid_before = self.invalid_usage_frames
        super().observe(frame)
        if not isinstance(frame, dict):
            return
        raw = frame.get("usage")
        response_id = frame.get("id")
        self._terminal_usage_candidate = (
            isinstance(raw, dict)
            and frame.get("object") == "chat.completion.chunk"
            and frame.get("choices") == []
            and isinstance(response_id, str)
            and bool(response_id)
            and response_id == self.provider_response_id
            and all(
                raw.get(key) is not None
                for key in ("prompt_tokens", "completion_tokens", "total_tokens")
            )
            and self.invalid_usage_frames == invalid_before
        )

    @property
    def usage_is_final(self) -> Optional[bool]:
        if self.usage is None:
            return None
        return (
            self.status == "completed"
            and self._terminal_usage_candidate
            and not self._invalid_frame_shape
            and not self.invalid_usage_frames
            and not self.conflicting_response_ids
        )
