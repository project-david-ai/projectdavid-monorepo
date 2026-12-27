# src/api/entities_api/clients/ollama_client.py
from __future__ import annotations

import asyncio
import json
import os
from typing import Any, AsyncGenerator, Dict, List

import httpx
from httpx import TimeoutException
from projectdavid_common.utilities.logging_service import LoggingUtility

from src.api.entities_api.clients.call_faults import (
    PassingFault,
    http_fault,
    server_words,
)
from src.api.entities_api.utilities.safe_errors import SafeError

LOG = LoggingUtility()

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").removesuffix(
    "/v1"
)

# How long Core waits for the server to connect or to send the next part of its answer,
# where OLLAMA_READ_TIMEOUT_SECONDS says nothing: a model's first load can take minutes.
DEFAULT_READ_TIMEOUT_SECONDS = 600.0


class ModelServerSilent(SafeError, PassingFault):
    """The Ollama server sent nothing for the read timeout (spec 005 FR-015)."""


def _read_timeout() -> float:
    try:
        seconds = float(os.getenv("OLLAMA_READ_TIMEOUT_SECONDS", ""))
    except ValueError:
        return DEFAULT_READ_TIMEOUT_SECONDS
    return seconds if 0 < seconds < float("inf") else DEFAULT_READ_TIMEOUT_SECONDS


# ── Multimodal normalisation ──────────────────────────────────────────────────


def _is_multimodal(messages: List[Dict]) -> bool:
    """Return True if any message has list content (hydrated image blocks)."""
    return any(isinstance(m.get("content"), list) for m in messages)


def _normalise_for_ollama(messages: List[Dict]) -> List[Dict]:
    """
    Convert hydrated multimodal messages into Ollama's native /api/chat format.

    Ollama expects images as a sibling key to content, not inside the
    content array.  It also requires raw base64 strings — no data URI prefix.

    Hydrated input (from context_mixin hydration):
        {"role": "user", "content": [
            {"type": "text",  "text":  "What is in this image?"},
            {"type": "image", "image": "data:image/jpeg;base64,/9j/..."},
        ]}

    Ollama output:
        {"role": "user", "content": "What is in this image?", "images": ["/9j/..."]}

    Notes:
        - Ollama /api/chat supports only ONE image per message (as of 0.3.x).
          If a message has multiple images we log a warning and send only the
          first.  Subsequent images are silently dropped — they will not reach
          the model.
        - Plain text messages (str content) pass through untouched.
        - image_url blocks (already in OpenAI format) are also handled in case
          a message bypassed the standard hydration path.
    """
    normalised = []

    for m in messages:
        content = m.get("content")

        if not isinstance(content, list):
            # Plain text — pass straight through
            normalised.append(m)
            continue

        text_parts: List[str] = []
        image_b64_list: List[str] = []

        for block in content:
            if not isinstance(block, dict):
                continue

            btype = block.get("type")

            if btype == "text":
                text_parts.append(block.get("text", ""))

            elif btype == "image":
                # Hydrated internal format: {"type": "image", "image": "data:...;base64,<b64>"}
                data_uri = block.get("image", "")
                b64 = _strip_data_uri(data_uri)
                if b64:
                    image_b64_list.append(b64)

            elif btype == "image_url":
                # OpenAI-compatible format passed through without hydration
                url = block.get("image_url", {}).get("url", "")
                b64 = _strip_data_uri(url)
                if b64:
                    image_b64_list.append(b64)

            else:
                LOG.warning(
                    "_normalise_for_ollama: unknown block type '%s', skipping.", btype
                )

        # Ollama only supports one image per message
        if len(image_b64_list) > 1:
            LOG.warning(
                "_normalise_for_ollama: message has %d images but Ollama supports only 1 "
                "per message. Sending first image only — remaining %d dropped.",
                len(image_b64_list),
                len(image_b64_list) - 1,
            )
            image_b64_list = image_b64_list[:1]

        new_msg: Dict[str, Any] = {
            **{k: v for k, v in m.items() if k != "content"},
            "content": " ".join(text_parts).strip(),
        }

        if image_b64_list:
            new_msg["images"] = image_b64_list

        normalised.append(new_msg)

    return normalised


def _strip_data_uri(uri: str) -> str:
    """
    Strip the data URI prefix from a base64 string.

    "data:image/jpeg;base64,/9j/..."  →  "/9j/..."
    "/9j/..."                          →  "/9j/..."  (already raw, pass through)
    ""                                 →  ""
    """
    if not uri:
        return ""
    if uri.startswith("data:"):
        if ";base64," in uri:
            return uri.split(";base64,", 1)[1]
        LOG.warning(
            "_strip_data_uri: unexpected data URI format, returning empty string."
        )
        return ""
    # Already raw base64
    return uri


# ── Tool exchanges ────────────────────────────────────────────────────────────


class OllamaHistoryError(ValueError):
    """A tool call whose arguments are not a JSON object, which Ollama's chat API refuses."""


def _call_arguments(arguments: Any) -> Dict[str, Any]:
    if arguments is None or arguments == "":
        return {}
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except json.JSONDecodeError:
            raise OllamaHistoryError("Tool call arguments are not JSON.") from None
    if not isinstance(arguments, dict):
        raise OllamaHistoryError("Tool call arguments are not a JSON object.")
    return arguments


def ollama_chat_history(messages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The messages with every tool exchange in the shape that Ollama's /api/chat reads.

    OpenAI clients, and the history that Core saves, carry a call's arguments as a JSON
    string. Ollama's chat API takes them only as an object and refuses the whole request
    otherwise (HTTP 400), so the turn after any tool call failed. As Ollama's own
    OpenAI-compatible endpoint does, each call keeps its id and name and gets its arguments as
    the object they encode, and each result keeps its ``tool_call_id`` and gets the
    ``tool_name`` of the call it answers. Other messages pass unchanged. Arguments that are not
    a JSON object raise ``OllamaHistoryError``, as Ollama's own endpoint refuses them.
    """
    names: Dict[str, str] = {}
    out: List[Dict[str, Any]] = []
    for message in messages:
        calls = message.get("tool_calls")
        if message.get("role") == "assistant" and calls:
            converted = []
            for call in calls:
                function = call.get("function") or {}
                name = function.get("name")
                entry: Dict[str, Any] = {
                    "function": {
                        "name": name,
                        "arguments": _call_arguments(function.get("arguments")),
                    }
                }
                call_id = call.get("id")
                if isinstance(call_id, str) and call_id:
                    entry["id"] = call_id
                    if isinstance(name, str):
                        names[call_id] = name
                converted.append(entry)
            message = {**message, "tool_calls": converted}
        elif message.get("role") == "tool" and not message.get("tool_name"):
            name = message.get("name") or names.get(message.get("tool_call_id") or "")
            if name:
                message = {**message, "tool_name": name}
        out.append(message)
    return out


# ── Core streaming function ───────────────────────────────────────────────────


async def stream_ollama_raw(
    messages: List[Dict[str, str]],
    model: str = "qwen3:4b",
    *,
    base_url: str = OLLAMA_BASE_URL,
    temperature: float = 0.6,
    max_tokens: int = 10_000,
    think: bool = False,
    tools: List[Dict] | None = None,
    top_p: float | None = None,
) -> AsyncGenerator[Dict[str, Any], None]:
    url = f"{base_url}/api/chat"

    # Tool exchanges as Ollama's chat API reads them (arguments as objects, results named)
    messages = ollama_chat_history(messages)

    # Normalise multimodal messages before dispatch
    if _is_multimodal(messages):
        LOG.info(
            "stream_ollama_raw: multimodal messages detected — normalising for Ollama format."
        )
        messages = _normalise_for_ollama(messages)

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": True,
        "think": think,
        "options": {
            "temperature": temperature,
            "num_predict": max_tokens,
        },
    }
    # An Assistant's top_p (1.0 unless set otherwise) is one of Ollama's own options.
    if top_p is not None:
        payload["options"]["top_p"] = top_p

    if tools:
        payload["tools"] = tools

    seconds = _read_timeout()
    try:
        async with httpx.AsyncClient(timeout=seconds) as client:
            async with client.stream("POST", url, json=payload) as response:
                if response.status_code != 200:
                    body = await response.aread()
                    LOG.error(
                        "Ollama: HTTP %d: %s",
                        response.status_code,
                        server_words(body.decode(errors="replace")),
                    )
                    raise http_fault("Ollama", response.status_code)

                async for raw_line in response.aiter_lines():
                    raw_line = raw_line.strip()
                    if not raw_line:
                        continue

                    try:
                        chunk = json.loads(raw_line)
                    except json.JSONDecodeError as exc:
                        LOG.warning(
                            "Ollama: malformed JSON line of %d characters (%s)",
                            len(raw_line),
                            exc,
                        )
                        # DeltaNormalizer's mark of a frame that could not be read.
                        yield {"_projectdavid_sse_malformed": True}
                        continue

                    yield chunk
                    if chunk.get("done"):
                        return
    except TimeoutException as exc:
        raise ModelServerSilent(
            f"The Ollama server sent nothing for {seconds:g} seconds."
        ) from exc


class OllamaNativeStream:
    OLLAMA_BASE_URL: str = OLLAMA_BASE_URL

    async def _stream_ollama_raw(
        self,
        messages: List[Dict],
        model: str,
        *,
        temperature: float = 0.6,
        max_tokens: int = 10_000,
        think: bool = False,
        tools: List[Dict] | None = None,
        base_url: str | None = None,
        top_p: float | None = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:

        resolved_base_url = base_url or getattr(
            self, "OLLAMA_BASE_URL", OLLAMA_BASE_URL
        )

        async for chunk in stream_ollama_raw(
            messages=messages,
            model=model,
            base_url=resolved_base_url,
            temperature=temperature,
            max_tokens=max_tokens,
            think=think,
            tools=tools,
            top_p=top_p,
        ):
            yield chunk


async def _smoke_test_xml_tool_call() -> None:
    from src.api.entities_api.clients.delta_normalizer import DeltaNormalizer

    print("\n══════════════════════════════════════════")
    print("  SMOKE TEST — <fc> XML TOOL CALL CYCLE")
    print("══════════════════════════════════════════")

    tools_schema = [
        {
            "name": "get_current_weather",
            "description": "Get the current weather for a given city.",
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "The city name, e.g. London",
                    }
                },
                "required": ["city"],
            },
        }
    ]

    sys_prompt = f"""You are a helpful AI assistant. You have access to the following tools:
{json.dumps(tools_schema, indent=2)}

CRITICAL INSTRUCTIONS:
1. If you need to use a tool, you MUST wrap the JSON invocation strictly inside <fc> and </fc> tags.
2. DO NOT discuss or mention the <fc> tags in your conversational text. Only use them when calling the tool.
3. The content inside the tags MUST be valid JSON.
4. DO NOT use <think> tags or output internal reasoning. Provide direct answers or tool calls only.

Example:
<fc>{{"name": "get_current_weather", "arguments": {{"city": "London"}}}}</fc>
"""

    messages: List[Dict] = [
        {"role": "system", "content": sys_prompt},
        {"role": "user", "content": "What is the weather like in Paris right now?"},
    ]

    print(
        "\n[TURN 1] Sending prompt instructing <fc> format "
        "(Native Tools Disabled, think=False) …\n"
    )

    tool_call_received: Dict | None = None

    async for chunk in DeltaNormalizer.async_iter_deltas(
        stream_ollama_raw(
            messages, model="qwen3:4b", think=False, tools=None, temperature=0.0
        ),
        "smoke-xml-fc-t1",
    ):
        ctype = chunk.get("type")

        if ctype == "reasoning":
            print(f"[THINK] {chunk['content']}", end="", flush=True)

        elif ctype == "content":
            print(chunk["content"], end="", flush=True)

        elif ctype == "tool_call":
            tool_call_received = chunk["content"]
            fn_name = tool_call_received.get("name", "?")
            fn_args = tool_call_received.get("arguments", "{}")
            print("\n\n[FINAL ASSEMBLED XML TOOL CALL DETECTED]")
            print(f"  name      : {fn_name}")
            print(f"  arguments : {fn_args}")

        elif ctype == "error":
            print(f"\n[ERROR] {chunk['content']}")
            return

    if not tool_call_received:
        print("\n⚠️  Model did NOT emit an <fc> tool call. Check prompt alignment.")
        return

    fn_name = tool_call_received["name"]
    fn_args_raw = tool_call_received.get("arguments", "{}")
    fn_args = json.loads(fn_args_raw) if isinstance(fn_args_raw, str) else fn_args_raw
    city = fn_args.get("city", "Paris")

    fake_result = json.dumps(
        {"city": city, "temperature": "18°C", "condition": "Partly cloudy"}
    )
    print(f"\n[TOOL RESULT] Injecting fake result: {fake_result}\n")

    messages += [
        {
            "role": "assistant",
            "content": f"<fc>{json.dumps(tool_call_received)}</fc>",
        },
        {"role": "tool", "content": fake_result},
    ]

    print("[TURN 2] Sending tool result, awaiting final answer …\n")

    async for chunk in DeltaNormalizer.async_iter_deltas(
        stream_ollama_raw(
            messages, model="qwen3:4b", think=False, tools=None, temperature=0.0
        ),
        "smoke-xml-fc-t2",
    ):
        ctype = chunk.get("type")
        if ctype == "content":
            print(chunk["content"], end="", flush=True)

    print("\n\n[DONE]\n")


if __name__ == "__main__":
    asyncio.run(_smoke_test_xml_tool_call())
