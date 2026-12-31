import asyncio
import json
import logging
import re
import time
from typing import Any, AsyncGenerator, AsyncIterator, Dict, List, Optional, Tuple, cast

import httpx
from dotenv import load_dotenv
from projectdavid_common import ValidationInterface
from projectdavid_common.validation import StreamRequest
from pydantic import ValidationError
from pydantic_core import InitErrorDetails

from projectdavid.clients.base_client import BaseAPIClient, loggable

load_dotenv()
logging_utility = logging.getLogger(__name__)

#: A coding Run that keeps running when its stream closes (spec 016 T080) is followed again after
#: its connection is lost: this many times in a row at most, after these waits (seconds).
FOLLOW_WAITS: Tuple[float, ...] = (1.0, 2.0, 4.0, 8.0, 16.0)
#: The id of a frame of such a Run's stream.
_FRAME_ID = re.compile(r"\d{1,20}-\d{1,20}")
#: A connection lost while a stream was read, or before its answer came: the request may have
#: reached the platform. The request of an error that is not one of these never left.
_RESUMABLE = (httpx.NetworkError, httpx.TimeoutException, httpx.RemoteProtocolError)
_NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


class _LetGo(Exception):
    """The platform let this reader of a Run's stream go: it fell behind. Its buffer is followed."""


class _NothingToFollow(Exception):
    """The Run has no stream to follow."""


async def _sse(response: httpx.Response) -> AsyncIterator[Tuple[Optional[str], str]]:
    """The events of a server-sent event stream: (id, data); comments are skipped."""
    event_id: Optional[str] = None
    data: List[str] = []
    async for line in response.aiter_lines():
        if not line:
            if data:
                yield event_id, "\n".join(data)
            event_id, data = None, []
            continue
        if line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if name == "id":
            event_id = value
        elif name == "data":
            data.append(value)
    if data:
        yield event_id, "\n".join(data)


async def _kept_stream(
    client: httpx.AsyncClient,
    run_id: str,
    *,
    payload: Optional[Dict[str, Any]],
    after: Optional[str],
    with_ids: bool = False,
) -> AsyncGenerator[Any, None]:
    """The stream of a coding Run that keeps running when its stream closes (spec 016 T080).

    With ``payload`` the stream starts with the Run's request; without it, it follows the Run's
    stream after the frame ``after``. When the connection is lost, or the platform lets this
    reader go because it fell behind, the Run's stream is followed after the last frame read
    (``GET /v1/runs/{run_id}/stream``), ``FOLLOW_WAITS`` times in a row at most. A Run with no
    stream to follow ends the stream with the error that lost it.

    With ``with_ids`` each item is ``(frame_id, chunk)``, so that a caller that relays the stream
    can resume it from the last frame it passed on (spec 016 P1): the id of the frame as the
    platform numbered it, or ``None`` for a chunk that has none (a ``coding_stream`` note).
    Without it each item is the chunk, as before.
    """
    last_id, following = after, payload is None
    lost: Optional[BaseException] = None
    tries = 0
    while True:
        try:
            if following:
                request = client.stream(
                    "GET",
                    f"/v1/runs/{run_id}/stream",
                    headers={"Last-Event-ID": last_id} if last_id else None,
                )
            else:
                request = client.stream("POST", "/v1/completions", json=payload)
            async with request as response:
                if response.is_error:
                    # Read the refusal so that the caller's error carries Core's detail.
                    await response.aread()
                if lost is not None and response.status_code == 404:
                    # Nothing to follow: the Run never began, or the platform keeps none.
                    raise _NothingToFollow()
                response.raise_for_status()
                async for event_id, data in _sse(response):
                    if event_id is not None:
                        last_id = event_id
                    tries = 0
                    if data == "[DONE]":
                        return
                    try:
                        chunk = json.loads(data)
                    except json.JSONDecodeError:
                        continue
                    if (
                        isinstance(chunk, dict)
                        and chunk.get("type") == "coding_stream"
                        and chunk.get("status") == "behind"
                    ):
                        raise _LetGo()
                    if with_ids:
                        frame_id = (
                            event_id
                            if event_id is not None
                            and _FRAME_ID.fullmatch(event_id) is not None
                            else None
                        )
                        yield frame_id, chunk
                    else:
                        yield chunk
                return
        except _NothingToFollow:
            raise cast(BaseException, lost) from None
        except httpx.TransportError as exc:
            if not isinstance(exc, _RESUMABLE) or (
                not following and isinstance(exc, _NOT_SENT)
            ):
                raise
            failure: BaseException = exc
            lost = exc
        except _LetGo as exc:
            failure = exc
        except httpx.HTTPStatusError as exc:
            if not following or exc.response.status_code < 500:
                raise
            failure = exc
        if tries >= len(FOLLOW_WAITS):
            raise lost or failure
        # A reader let go follows at once; a lost connection waits longer each time.
        wait = 0.0 if isinstance(failure, _LetGo) else FOLLOW_WAITS[tries]
        tries, following = tries + 1, True
        logging_utility.warning(
            "Following the stream of Run %s again (%s)", run_id, type(failure).__name__
        )
        await asyncio.sleep(wait)


async def _logged(
    chunks: AsyncGenerator[Any, None],
) -> AsyncGenerator[Any, None]:
    """The chunks of a stream, its failure logged as the plain stream's is."""
    try:
        async for chunk in chunks:
            yield chunk
    except httpx.HTTPStatusError as e:
        logging_utility.error(
            f"Inference Stream HTTP Error: {e.response.status_code} {e.request.url}"
        )
        raise
    except Exception as e:
        logging_utility.error("Inference Stream Unexpected Error: %s", loggable(e))
        raise
    finally:
        await chunks.aclose()


class InferenceClient(BaseAPIClient):
    def __init__(self, base_url: Optional[str] = None, api_key: Optional[str] = None):
        super().__init__(
            base_url=base_url,
            api_key=api_key,
            timeout=280.0,
            connect_timeout=10.0,
            read_timeout=280.0,
            write_timeout=30.0,
        )
        self._async_client: Optional[httpx.AsyncClient] = None
        logging_utility.info("InferenceClient initialized using BaseAPIClient.")

    @property
    def async_client(self) -> httpx.AsyncClient:
        if self._async_client is None or self._async_client.is_closed:
            self._async_client = httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(280.0, connect=10.0),
                headers=({"X-API-Key": self.api_key} if self.api_key else {}),
            )
        return self._async_client

    async def aclose(self):
        if self._async_client:
            await self._async_client.aclose()

    async def create_completion(self, **kwargs) -> Dict[str, Any]:
        """
        Returns a single assembled completion dict.

        Uses stream=False to let the server buffer and assemble the response —
        more efficient than streaming and reassembling client-side.
        Falls back to client-side assembly if the server returns SSE chunks.
        """
        run_id = kwargs.get("run_id", "unknown")
        final_text = ""

        # Ask the server to buffer — single JSON response, no SSE parsing overhead.
        # stream_inference_response handles the non-streaming path transparently:
        # it yields the assembled content as a single chunk so this loop still works.
        async for chunk in self.stream_inference_response(**kwargs, stream=False):
            if chunk.get("type") == "error":
                raise ValueError("Inference failed; server returned an error chunk.")
            final_text += chunk.get("content", "")

        return {
            "id": f"chatcmpl-{run_id}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": kwargs.get("model"),
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": final_text},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0},
        }

    def create_completion_sync(self, **kwargs) -> Dict[str, Any]:
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)

        if loop.is_running():
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor() as executor:
                future = executor.submit(
                    lambda: asyncio.run(self.create_completion(**kwargs))
                )
                return future.result()
        else:
            return loop.run_until_complete(self.create_completion(**kwargs))

    def create_stateless_completion(
        self,
        *,
        model: str,
        prompt: Optional[str] = None,
        messages: Optional[List[Dict[str, str]]] = None,
        provider_api_key: Optional[str] = None,
        max_tokens: int = 256,
        temperature: float = 0.2,
        top_p: float = 1.0,
    ) -> Dict[str, Any]:
        """Run one bounded completion without conversation entity identifiers."""
        if (prompt is None) == (messages is None):
            raise ValueError("Provide exactly one of prompt or messages")

        payload: Dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "top_p": top_p,
            "stream": False,
            "stateless": True,
        }
        if prompt is not None:
            payload["prompt"] = prompt
        if messages is not None:
            payload["messages"] = messages
        if provider_api_key is not None:
            payload["api_key"] = provider_api_key

        response = self.client.post("/v1/completions", json=payload)
        response.raise_for_status()
        completion = response.json()

        choices = completion.get("choices")
        if not isinstance(choices, list) or not choices:
            raise ValueError("Stateless completion response has no choices")
        if not isinstance(choices[0], dict) or not isinstance(
            choices[0].get("text"), str
        ):
            raise ValueError("Stateless completion response has no text")

        return completion

    async def stream_inference_response(
        self,
        model: str,
        thread_id: str,
        message_id: str,
        run_id: str,
        assistant_id: str,
        user_content: Optional[str] = None,
        api_key: Optional[str] = None,
        meta_data: Optional[Dict[str, Any]] = None,
        timeout: float = 600.0,
        stream: bool = True,
        provider_key_id: Optional[str] = None,
        reasoning_effort: Optional[str] = None,
        keep_running: bool = False,
        with_ids: bool = False,
    ) -> AsyncGenerator[Any, None]:
        """
        Streams or buffers inference depending on the `stream` flag.

        stream=True  (default):
            Opens an SSE connection to /v1/completions and yields each chunk
            as it arrives. Used by SynchronousInferenceStream and any caller
            that needs live token-by-token delivery.

        stream=False:
            Sends a regular POST to /v1/completions with stream=False in the
            payload. The server runs the full generator, assembles the content,
            and returns a single JSON object. This method yields that object as
            one chunk so all callers (including create_completion) stay unchanged.
            All server-side side effects (tool calls, file generation, status
            events) still execute — only the delivery mechanism differs.

        NOTE on api_key vs self.api_key:
        - self.api_key  → platform API key; sent as X-API-Key header
                          so the server can authenticate the caller.
        - api_key param → direct LLM provider key, sent in the JSON body.
        - provider_key_id → ID of a previously registered provider credential;
                            Core resolves it against the authenticated user.

        keep_running=True (a streamed coding Run only, spec 016 T080): the Run goes on when its
        stream closes, and a stream whose connection is lost is followed again after the last
        frame read, so no frame is read twice. A Run that keeps running is cancelled only by
        ``runs.cancel_run``. Core refuses it (422) for any other Run or without ``stream``, and
        (409) while a worker executes the Run.

        with_ids=True (only with ``keep_running``, spec 016 P1): each item is ``(frame_id, chunk)``
        instead of the chunk, where ``frame_id`` is the id that the platform gave the frame (or
        ``None`` for a ``coding_stream`` note), the value that ``follow_run_stream(after=...)``
        takes to resume after that frame. Without it nothing changes.
        """
        if with_ids and not (keep_running and stream):
            raise ValueError("with_ids needs keep_running=True.")
        payload: Dict[str, Any] = {
            "model": model,
            "api_key": api_key,
            "thread_id": thread_id,
            "message_id": message_id,
            "run_id": run_id,
            "assistant_id": assistant_id,
            "stream": stream,
        }

        if user_content:
            payload["content"] = user_content

        if meta_data:
            payload["meta_data"] = meta_data

        if provider_key_id is not None:
            payload["provider_key_id"] = provider_key_id

        if keep_running:
            if not stream:
                raise ValueError("keep_running needs stream=True.")
            payload["keep_running"] = True
        if reasoning_effort is not None:
            payload["reasoning_effort"] = getattr(
                reasoning_effort, "value", reasoning_effort
            )

        try:
            StreamRequest(**payload)
        except ValidationError as exc:
            # Pydantic errors can include the provider credential as input data.
            errors = [
                {**error, "input": "<redacted>"}
                for error in exc.errors(include_url=False)
            ]
            raise ValidationError.from_exception_data(
                exc.title,
                cast(List[InitErrorDetails], errors),
                hide_input=True,
            ) from None

        headers = {"X-API-Key": self.api_key} if self.api_key else {}

        # ── PATH A: BUFFERED ──────────────────────────────────────────────────
        # Regular POST — server returns a single JSON object.
        # Yield as one chunk so callers are transparent to the mode.
        if not stream:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(timeout, connect=10.0),
                headers=headers,
            ) as client:
                try:
                    response = await client.post("/v1/completions", json=payload)
                    response.raise_for_status()
                    data = response.json()
                    if data.get("type") == "error":
                        yield data
                        return
                    # Server returns {run_id, content, type, model, elapsed_s}
                    # Normalise to the same shape as a content chunk so
                    # callers don't need to branch.
                    yield {
                        "type": "content",
                        "content": data.get("content", ""),
                        "run_id": data.get("run_id", run_id),
                        "model": data.get("model", model),
                        "elapsed_s": data.get("elapsed_s"),
                    }
                except httpx.HTTPStatusError as e:
                    logging_utility.error(
                        f"Buffered inference HTTP error: "
                        f"{e.response.status_code} {e.request.url}"
                    )
                    raise
                except Exception as e:
                    logging_utility.error("Buffered inference error: %s", loggable(e))
                    raise
            return

        if keep_running:
            async with httpx.AsyncClient(
                base_url=self.base_url,
                timeout=httpx.Timeout(timeout, connect=10.0),
                headers=headers,
            ) as client:
                async for chunk in _logged(
                    _kept_stream(
                        client, run_id, payload=payload, after=None, with_ids=with_ids
                    )
                ):
                    yield chunk
            return

        # ── PATH B: STREAMING ─────────────────────────────────────────────────
        # SSE connection — yield each chunk as it arrives.
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers=headers,
        ) as client:
            try:
                async with client.stream(
                    "POST", "/v1/completions", json=payload
                ) as response:
                    if response.is_error:
                        # Read the refusal so that the caller's error carries Core's detail.
                        await response.aread()
                    response.raise_for_status()
                    lines = response.aiter_lines()
                    try:
                        async for line in lines:
                            line = line.strip()
                            if not line or not line.startswith("data:"):
                                continue

                            data_str = line[len("data:") :].strip()
                            if data_str == "[DONE]":
                                break

                            try:
                                yield json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                    finally:
                        await lines.aclose()

            except httpx.HTTPStatusError as e:
                logging_utility.error(
                    f"Inference Stream HTTP Error: "
                    f"{e.response.status_code} {e.request.url}"
                )
                raise
            except Exception as e:
                logging_utility.error(
                    "Inference Stream Unexpected Error: %s", loggable(e)
                )
                raise

    async def follow_run_stream(
        self,
        run_id: str,
        *,
        after: Optional[str] = None,
        timeout: float = 600.0,
        with_ids: bool = False,
    ) -> AsyncGenerator[Any, None]:
        """Follow the stream of a coding Run that keeps running when its stream closes (spec 016
        T080), as ``stream_inference_response`` yields it: after the frame ``after`` (the id of
        the last frame read) or from the start of what the platform keeps of it. With
        ``with_ids`` each item is ``(frame_id, chunk)`` (spec 016 P1), see
        ``stream_inference_response``.

        Only the Run's owner follows it, from any process; a lost connection is followed again.
        A ``coding_stream`` chunk says where frames are gone, and why a stream that went quiet
        brings nothing more. Core answers 404 for a Run that is not yours or that has no stream
        to follow (it was not streamed to keep running, or what was kept of it expired).
        """
        if not isinstance(run_id, str) or not run_id or "/" in run_id:
            raise ValueError("run_id must be a Run's id.")
        if after is not None and (
            not isinstance(after, str) or _FRAME_ID.fullmatch(after) is None
        ):
            raise ValueError("after must be the id of a frame of the Run's stream.")
        async with httpx.AsyncClient(
            base_url=self.base_url,
            timeout=httpx.Timeout(timeout, connect=10.0),
            headers={"X-API-Key": self.api_key} if self.api_key else {},
        ) as client:
            async for chunk in _logged(
                _kept_stream(
                    client, run_id, payload=None, after=after, with_ids=with_ids
                )
            ):
                yield chunk

    def close(self):
        if hasattr(self, "client") and self.client:
            self.client.close()
