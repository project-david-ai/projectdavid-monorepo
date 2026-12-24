"""The faults of one model call that the next call may not meet (spec 016, INV-COD-36).

A coding Run makes one model call after another, so an answer that breaks off once must not
throw away the work of all the calls before it. The clients raise these classes for a fault that
passes: the provider or the billing service was away or busy, the connection broke, or the
answer that came is not a whole turn. The engine then asks the Run's model again
(``OrchestratorCore._wait_before_asking_again``): up to three more times while nothing of an answer
has come, and once more after one that began, because that one is paid for (``AnswerFrames``). With no
try left the Run says what failed, so the classes tell apart whose fault it was.

Everything else keeps ending the Run at once, because a second call would meet it again or must
not be made: a refusal (no credit, a request that the provider confirmed invalid, a context that
no longer fits), a setting that is wrong, a cancel, and a fault of our own.

Each class keeps the type and the text that its place always raised, so a caller that knows only
``RuntimeError`` or ``ValueError`` is unchanged.
"""

from __future__ import annotations

import re
from contextlib import contextmanager
from typing import Any, AsyncIterable, Iterator, Optional

import httpx

#: Those ends of a stream that say of an answer that it, or a part of it, was held back.
WITHHELD = frozenset(
    {
        "content_filter",
        "content_filtered",
        "guardrail_intervened",
        "refusal",
        "safety",
        "sensitive",
    }
)
#: What the end of a stream says of an answer that is no whole one: nothing at all, or that a part
#: of it was withheld, that the provider failed or gave up on the way, or that one of its frames
#: could not be read (``malformed_sse``, the normaliser's own word). An answer that reached its limit
#: of output tokens (``length``) is not among them: its model can be told, and does better then.
BROKEN_OFF = WITHHELD | {
    None,
    "abort",
    "error",
    "insufficient_system_resource",
    "malformed_model_output",
    "malformed_sse",
    "malformed_tool_use",
    "network_error",
    "timeout",
}
#: What servers write in the place of ``length``.
_LIMITS = frozenset(
    {
        "max_output_tokens",
        "max_tokens",
        "model_context_window_exceeded",
        "model_length",
    }
)

#: Where a secret stands in what a server says: behind the name of one.
_SECRETS = (
    (re.compile(r"(?i)\bBearer\s+[^\s,;]+"), "Bearer [REDACTED]"),
    (
        re.compile(
            r"(?i)\b(?:api[_ -]?key|authorization|access[_ -]?token|secret)\s*[:=]\s*[^\s,;]+"
        ),
        "[REDACTED]",
    ),
)


def server_words(said: Any, *keys: str, most: int = 300) -> str:
    """What a server says of its own failure, as Core's log may hold it (INV-RUN-11): short, because
    servers repeat what they were sent, without known secrets and without the ``keys`` that it was
    called with. It goes nowhere else: no exception holds it, whose text may be shown or logged whole.
    """
    text = str(said or "")
    for key in filter(None, keys):
        text = text.replace(key, "[REDACTED]")
    for secret, instead in _SECRETS:
        text = secret.sub(instead, text)
    return text[:most]


class PassingFault(Exception):
    """The mark of a failure that says nothing about the request itself."""


class ProviderFault(PassingFault, RuntimeError):
    """The provider, the billing service or the way to one of them failed the call."""


class BillingFault(ProviderFault):
    """It was the platform's own billing service: it did not admit a call, or did not take the
    settlement of a whole answer. Neither the model nor its provider is the cause."""


class BrokenAnswer(PassingFault, ValueError):
    """The provider answered, and what came is not a whole turn that can be used. Whoever pays for
    the Run's calls pays for this one as well."""


class WithheldAnswer(BrokenAnswer):
    """The provider says that it held the answer, or a part of it, back."""


class UnreadCall(BrokenAnswer):
    """The answer is whole, but a tool call in it cannot be read. Nothing was wrong on the way, so its
    model is asked again at once, and is told of the call (INV-COD-39)."""


class AnswerFrames:
    """The frames of one answer as they come. Once a part of the answer is there, a fault that passes
    is one of an answer that broke off (``BrokenAnswer``), whatever ended it: the connection, the
    provider, or the billing service that did not take the settlement of a whole one.
    """

    def __init__(self, frames: AsyncIterable[Any]) -> None:
        self._frames = aiter(frames)
        self.began = False

    def __aiter__(self) -> AnswerFrames:
        return self

    async def __anext__(self) -> Any:
        try:
            frame = await anext(self._frames)
        except Exception as fault:
            if self.began and is_passing(fault):
                raise BrokenAnswer("The provider's answer broke off.") from fault
            raise
        # A frame that reports a failure is no part of an answer.
        self.began = self.began or not (isinstance(frame, dict) and frame.get("error"))
        return frame


def finish_word(said: Any) -> Optional[str]:
    """Core's word for the end of a reply, whatever protocol or spelling its server has for it.

    A word that nobody knows stays what it is and ends a whole reply: else a server with a word of
    its own for that could not serve a coding Run at all. The log names it (``PROVIDER_FINISH``).
    """
    word = str(said)[:80].lower() if said else None
    return "length" if word in _LIMITS else word


def broke_off(finish_reason: Optional[str]) -> bool:
    """Whether a reply that ended with this finish reason is only a part of one."""
    return finish_reason in BROKEN_OFF


def not_whole(finish_reason: Optional[str]) -> BrokenAnswer:
    """What is raised for a reply whose finish reason says that it is no whole one."""
    kind = WithheldAnswer if finish_reason in WITHHELD else BrokenAnswer
    return kind(f"The model's answer broke off ({finish_reason})")


@contextmanager
def billing_step() -> Iterator[None]:
    """A step of a call that the platform's own billing service has to take: its fault is told from
    one of the provider."""
    try:
        yield
    except ProviderFault as fault:
        raise BillingFault(str(fault)) from fault


def billing_failed(fault: BaseException) -> bool:
    """Whether the platform's billing service is why the call failed, before an answer or behind a
    whole one."""
    return isinstance(fault, BillingFault) or isinstance(fault.__cause__, BillingFault)


def is_passing_status(status_code: int) -> bool:
    """An HTTP answer that is about the server or its load, not about the request."""
    return status_code in (408, 409, 425, 429) or status_code >= 500


def http_fault(server: str, status_code: int) -> RuntimeError:
    """What a client raises for a server's answer that is no success: a passing fault or not, by
    its status alone. What the server wrote goes to the log, never into the exception.
    """
    kind = ProviderFault if is_passing_status(status_code) else RuntimeError
    return kind(f"{server} answered with HTTP {status_code}.")


def is_passing(exc: BaseException) -> bool:
    """Whether another call, a moment later, may succeed where this one failed."""
    if isinstance(exc, httpx.HTTPStatusError):
        return is_passing_status(exc.response.status_code)
    return isinstance(exc, (PassingFault, httpx.TransportError))
