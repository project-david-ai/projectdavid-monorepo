"""Adapt the leading Bedrock <reasoning> envelopes to native deltas.

Never parse a function from content or alter the managed transport terminal marker.
"""

from contextlib import aclosing

from src.api.entities_api.clients.call_faults import BrokenAnswer

_OPEN = "<reasoning>"
_CLOSE = "</reasoning>"
#: How a reply ends that is whole, so one that has closed its reasoning. Any other may end inside of
#: it: its budget cut it off there (``length``), or the provider withheld the rest.
_WHOLE = frozenset({"stop", "tool_calls"})


class ReasoningPrefix:
    """The reasoning that GPT-OSS on Bedrock writes at the head of its text.

    Bedrock may wrap each piece of the reasoning in an envelope of its own, so a reply begins with
    one envelope or with many, one after another. Only what stands before the answer is control
    syntax: a tag quoted in the answer stays as it is written.
    """

    def __init__(self):
        self.state = "prefix"
        self.buffer = ""

    def feed(self, text):
        if self.state == "content":
            return "", text
        self.buffer += text
        thought = []
        while True:
            if self.state != "reasoning":
                # At the head of the reply, and behind an envelope, another one may begin. What
                # may still turn out to begin one is held back.
                probe = self.buffer.lstrip()
                if probe.startswith(_OPEN):
                    self.buffer = probe[len(_OPEN) :]
                    self.state = "reasoning"
                elif _OPEN.startswith(probe):
                    break
                else:
                    self.state = "content"
                    content, self.buffer = self.buffer, ""
                    return "".join(thought), content
            end = self.buffer.find(_CLOSE)
            if end < 0:
                keep = max(
                    (
                        n
                        for n in range(1, len(_CLOSE))
                        if self.buffer.endswith(_CLOSE[:n])
                    ),
                    default=0,
                )
                cutoff = len(self.buffer) - keep
                thought.append(self.buffer[:cutoff])
                self.buffer = self.buffer[cutoff:]
                break
            thought.append(self.buffer[:end])
            self.buffer = self.buffer[end + len(_CLOSE) :]
            self.state = "between"
        return "".join(thought), ""

    def finish(self, finish_reason):
        """What was held back until the reply ended, as (reasoning, content)."""
        rest, self.buffer = self.buffer, ""
        inside, self.state = self.state == "reasoning", "content"
        if inside and finish_reason in _WHOLE:
            raise BrokenAnswer("Incomplete Bedrock GPT-OSS reasoning envelope")
        return (rest, "") if inside else ("", rest)


async def normalize_reasoning(raw_stream):
    parser = ReasoningPrefix()
    async with aclosing(raw_stream):
        async for frame in raw_stream:
            if not isinstance(frame, dict):
                yield frame
                continue
            choices = frame.get("choices")
            if (
                not isinstance(choices, list)
                or len(choices) != 1
                or not isinstance(choices[0], dict)
            ):
                yield frame
                continue
            choice = choices[0]
            delta = choice.get("delta")
            if not isinstance(delta, dict):
                yield frame
                continue
            content = delta.get("content")
            if content is not None and not isinstance(content, str):
                yield frame
                continue
            reasoning, answer = parser.feed(content or "")
            if choice.get("finish_reason"):
                held, rest = parser.finish(choice["finish_reason"])
                reasoning, answer = reasoning + held, answer + rest
            if reasoning and (delta.get("reasoning_content") or delta.get("thinking")):
                raise BrokenAnswer("Ambiguous GPT-OSS reasoning representation")
            clean = dict(delta)
            if content is not None or answer:
                clean["content"] = answer
            if reasoning:
                clean["reasoning_content"] = reasoning
            yield {**frame, "choices": [{**choice, "delta": clean}]}
    # A stream that broke off without a finish reason, inside of its reasoning or with text still
    # held back. White space behind a closed envelope is neither.
    held = parser.buffer if parser.state == "prefix" else parser.buffer.strip()
    if parser.state == "reasoning" or held:
        raise BrokenAnswer("Incomplete Bedrock GPT-OSS content stream")
