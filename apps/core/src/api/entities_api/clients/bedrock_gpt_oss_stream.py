"""Adapt the verified leading Bedrock <reasoning> envelope to native deltas.

Never parse a function from content or alter the managed transport terminal marker.
"""

from contextlib import aclosing

_OPEN = "<reasoning>"
_CLOSE = "</reasoning>"


class ReasoningPrefix:
    def __init__(self):
        self.state = "prefix"
        self.buffer = ""

    def feed(self, text):
        if self.state == "content":
            return "", text
        self.buffer += text
        if self.state == "prefix":
            # Only a leading envelope is control syntax; quoted tags in a
            # normal answer remain literal content.
            probe = self.buffer.lstrip()
            if probe.startswith(_OPEN):
                self.buffer = probe[len(_OPEN) :]
                self.state = "reasoning"
            elif _OPEN.startswith(probe):
                return "", ""
            else:
                self.state = "content"
                content, self.buffer = self.buffer, ""
                return "", content
        end = self.buffer.find(_CLOSE)
        if end >= 0:
            reasoning = self.buffer[:end]
            content = self.buffer[end + len(_CLOSE) :]
            self.buffer = ""
            self.state = "content"
            return reasoning, content
        keep = max(
            (n for n in range(1, len(_CLOSE)) if self.buffer.endswith(_CLOSE[:n])),
            default=0,
        )
        cutoff = len(self.buffer) - keep
        reasoning, self.buffer = self.buffer[:cutoff], self.buffer[cutoff:]
        return reasoning, ""

    def finish(self):
        if self.state == "reasoning":
            raise ValueError("Incomplete Bedrock GPT-OSS reasoning envelope")
        content, self.buffer = self.buffer, ""
        self.state = "content"
        return content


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
                answer += parser.finish()
            if reasoning and (delta.get("reasoning_content") or delta.get("thinking")):
                raise ValueError("Ambiguous GPT-OSS reasoning representation")
            clean = dict(delta)
            if content is not None or answer:
                clean["content"] = answer
            if reasoning:
                clean["reasoning_content"] = reasoning
            yield {**frame, "choices": [{**choice, "delta": clean}]}
    if parser.state == "reasoning" or parser.buffer:
        raise ValueError("Incomplete Bedrock GPT-OSS content stream")
