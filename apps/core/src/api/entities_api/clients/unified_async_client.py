import asyncio
import hashlib
import hmac
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator, Dict, List, Optional

import httpx
from anyio import CancelScope
from anyio.lowlevel import checkpoint
from projectdavid_common.utilities.logging_service import LoggingUtility

# Use one import identity across the legacy and src.api package paths.
from src.api.entities_api.clients.inference_accounting_context import (
    current_accounting_scope,
)
from src.api.entities_api.services.request_activity import request_activity
from src.api.entities_api.utilities.safe_errors import (
    ContextWindowExceeded,
    ProviderConfigError,
)

from .bedrock_models import (
    MODELS,
    permits_qwen_vl_commissioning,
    valid_prompt_cache_options,
    valid_sampling,
    valid_stop,
)
from .bedrock_runtime_config import BedrockRuntimeConfig, is_bedrock_runtime_url
from .call_faults import ProviderFault, billing_step, is_passing_status, server_words
from .inference_usage import ChatCompletionFinalUsageMeter, InferenceAttemptMeter
from .managed_billing_bridge import ManagedBillingBridge
from .managed_vision import estimate_input_token_bound, prepare_managed_vision_request
from .prompt_cache import mark_request

# ------------------------------------------------------------------
# GLOBAL CLIENT CACHE (Critical for Performance)
# ------------------------------------------------------------------
# Process-local HMAC prevents credential suffix collisions without storing
# plaintext credentials in cache keys. Never log the cache key.
#
# A client holds its key, and a caller may send a key of its own: so the cache is bounded, the
# client used longest ago goes first, and a client that no call used for a while goes too. An
# owner who sends many keys cannot grow the process, and a key that was revoked does not stay
# with Core (INV-INF-19). A dropped client is closed once no call uses it.
_CLIENT_CACHE_SECRET = os.urandom(32)
_ACTIVE_CLIENTS: Dict[tuple[str, str], "AsyncUnifiedInferenceClient"] = {}
MAX_CACHED_CLIENTS = 64
CLIENT_IDLE_SECONDS = 300
CLIENT_SWEEP_SECONDS = 30
_SWEEPER: Optional[tuple] = None  # the event loop and its timer for the next sweep
_CLOSING: set = set()  # held so that a close that is under way is not collected
_REJECTION_LOG = logging.getLogger("projectdavid.billing_reconciliation")
_LOG = LoggingUtility()


class ManagedRequestRejected(RuntimeError):
    """The provider confirmed a managed request invalid: the hold is released, not settled.

    It keeps the transport's fixed text, so a caller that only knows RuntimeError is unchanged;
    a client edge may tell its caller that the request was refused (spec 016).
    """


class ManagedContextLengthExceeded(ManagedRequestRejected, ContextWindowExceeded):
    """The provider confirmed that the input and the requested output exceed the
    model's context window (spec 016, research O22): released like any rejection. Its text stays
    the transport's; the words for the caller and the code are those of a context that does not
    fit."""

    def __init__(self, transport_words: str):
        ContextWindowExceeded.__init__(self)
        self.args = (transport_words,)


def _refusal_cause(status: int, said: str) -> Optional[type]:
    """What a provider's refusal of a caller's key or model says for certain (spec 005 FR-025):
    its status, or the machine code of its error body. Its words are never read."""
    if status in (401, 403, 404):
        return ProviderConfigError
    if status == 400:
        try:
            if json.loads(said)["error"]["code"] == "context_length_exceeded":
                return ContextWindowExceeded
        except (ValueError, KeyError, TypeError):
            pass
    return None


# The verified refusals, by the fixed classification that the rejection log carries. One that is
# about the provider's load, not about the request, may pass (``call_faults``).
_INVALID_VALUE = "bedrock_http_400_invalid_value"
_CONTEXT_LENGTH = "bedrock_http_400_context_length"
_TURNED_AWAY = "bedrock_http_429"
_REJECTIONS = {
    _INVALID_VALUE: ManagedRequestRejected,
    _CONTEXT_LENGTH: ManagedContextLengthExceeded,
    _TURNED_AWAY: ProviderFault,
}
# The failures of a call that had no connection yet, so that nothing of it was sent.
_NEVER_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)
# The statuses with which the provider says that it will not serve a call at all: a key that it
# does not take, a right that it does not give, a model or an address that it does not know, a
# body that is too large. Nothing ran, so the hold goes back (INV-INF-09).
_REFUSED_UNSERVED = (401, 403, 404, 413)


_END = object()
# The managed calls still running, held so that a call whose reader left is not collected.
_UNFINISHED: set = set()


class _ManagedCall:
    """One managed provider call, run in a task of its own (spec 016, decided on 2026-12-18).

    The provider request, the durable accounting and the wallet settlement all run in this
    task; whoever reads the call only waits for its frames. So a reader that goes away (a Run
    stopped or cancelled while the model answers, a client that leaves the OpenAI-compatible
    route, a turn that stops reading) never cuts the call short: it runs to its end, its final
    usage is recorded and its hold settles, or is released when the provider confirms the
    request invalid, exactly as if it had been read to the end. A released call keeps no
    frames; only a shutdown of the process cancels it. Until the task ends its owner counts as
    active for account erasure, also after the request that started it ended (PI-18).
    """

    def __init__(self, raw, owner_user_id=None):
        self._raw = raw
        self._owner = owner_user_id
        self._frames: asyncio.Queue = asyncio.Queue()
        self._released = False

    def start(self):
        release = (
            request_activity.retain_account(self._owner)
            if self._owner is not None
            else None
        )
        try:
            task = asyncio.get_running_loop().create_task(self._run())
        except BaseException:
            if release is not None:
                release()
            raise
        _UNFINISHED.add(task)
        task.add_done_callback(_UNFINISHED.discard)
        if release is not None:
            task.add_done_callback(lambda _: release())

    async def _run(self):
        try:
            async for frame in self._raw:
                if not self._released:
                    self._frames.put_nowait(frame)
        except BaseException as exc:
            if not self._released:
                self._frames.put_nowait(exc)
            elif not isinstance(exc, asyncio.CancelledError):
                # Fixed words only: never a provider or billing message.
                _REJECTION_LOG.warning(
                    "MANAGED_CALL_FINISHED_WITHOUT_READER outcome=%s",
                    type(exc).__name__,
                )
            if not isinstance(exc, Exception):
                raise
        finally:
            self._frames.put_nowait(_END)

    async def next(self):
        """The next frame, or _END; the call's own exception is raised here."""
        item = await self._frames.get()
        if isinstance(item, BaseException):
            raise item
        return item

    def release(self):
        """The reader left: drop the frames still to come and let the call finish."""
        self._released = True
        while not self._frames.empty():
            self._frames.get_nowait()

    async def aclose(self):
        # The accounting scope closes the streams it tracks when its turn or Run ends; a
        # managed call is released, never cancelled.
        self.release()


async def unfinished_managed_calls() -> None:
    """Wait until every managed call whose reader left has finished (tests, shutdown)."""
    while _UNFINISHED:
        await asyncio.gather(*tuple(_UNFINISHED), return_exceptions=True)


async def _confirmed_rejection(response):
    """Recognize only the verified Bedrock HTTP contracts of a call that was not served.

    Return the refusal's fixed classification, or None. Never log the body or
    propagate provider-controlled strings: the message is only searched for the
    context-length phrase. Unrecognized, malformed, oversized and interrupted
    responses remain ambiguous.
    """
    if response.status_code == 429:
        # Denied for the account's quota or a model that is not ready, before any inference
        # (spec 016, research E83).
        return _TURNED_AWAY
    if response.status_code != 400:
        return None
    raw = bytearray()
    try:
        async for chunk in response.aiter_bytes(chunk_size=4096):
            raw.extend(chunk)
            if len(raw) > 8192:
                return None
        data = json.loads(raw)
    except (httpx.HTTPError, ValueError, UnicodeError):
        return None
    if not isinstance(data, dict) or set(data) != {"error"}:
        return None
    error = data["error"]
    if not isinstance(error, dict) or error.get("type") != "invalid_request_error":
        return None
    if (
        error.get("code") == "invalid_value"
        and isinstance(error.get("param"), str)
        and 1 <= len(error["param"]) <= 64
    ):
        return _INVALID_VALUE
    # The OpenAI-compatible endpoint's refusal of an over-long input (research O22).
    if (
        error.get("code") == "validation_error"
        and error.get("param") is None
        and isinstance(error.get("message"), str)
        and "maximum context length is" in error["message"]
    ):
        return _CONTEXT_LENGTH
    return None


class AsyncUnifiedInferenceClient:
    """
    A generic, asynchronous client for OpenAI-compatible inference providers.
    Designed for long-lived connection pooling.
    """

    def __init__(
        self,
        api_key: str,
        base_url: str,
        timeout: int = 600,
        enable_chunk_logging: bool = False,
    ):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.enable_chunk_logging = enable_chunk_logging
        #: The exchanges that use the connection now, when the client was last used, and
        #: whether the cache dropped it (then the last exchange closes it).
        self.calls = 0
        self.used_at = time.monotonic()
        self.retired = False
        self._timeout = timeout

        # ---------------------------------------------------------
        # FILE-LEVEL LOGGING SETUP (DEBUGGING)
        # ---------------------------------------------------------
        if self.enable_chunk_logging:
            log_file = os.path.abspath("unified_inference_debug.log")
            logging.basicConfig(
                level=logging.INFO,
                format="%(asctime)s - %(levelname)s - %(message)s",
                handlers=[
                    logging.FileHandler(log_file, mode="a", encoding="utf-8"),
                    logging.StreamHandler(),
                ],
                force=True,
            )
            self.file_logger = logging.getLogger("UnifiedLocalLogger")
            self.file_logger.setLevel(logging.INFO)
        else:
            self.file_logger = None

        self.client = self._open_client()

    def _open_client(self) -> httpx.AsyncClient:
        """The connection pool."""
        return httpx.AsyncClient(
            timeout=self._timeout,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            # LIMITS: Allow high concurrency
            limits=httpx.Limits(max_keepalive_connections=20, max_connections=100),
            # HTTP/2: Disabled to prevent buffering issues with some LLM providers
            http2=False,
            trust_env=not is_bedrock_runtime_url(self.base_url),
            follow_redirects=False,
        )

    @asynccontextmanager
    async def _in_use(self):
        """The connection pool, for one exchange with the provider."""
        self.calls += 1
        try:
            if self.client.is_closed:
                self.client = self._open_client()  # dropped before this exchange began
            yield self.client
        finally:
            self.calls -= 1
            self.used_at = time.monotonic()
            if self.retired and not self.calls:
                with CancelScope(shield=True):
                    await self.client.aclose()

    async def stream_chat_completion(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        tools: Optional[List[Dict[str, Any]]] = None,
        temperature: float = 0.1,
        *,
        usage_meter: Optional[InferenceAttemptMeter] = None,
        **kwargs,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        scope = current_accounting_scope()
        if scope is not None and scope.closed:
            raise RuntimeError("Inference accounting scope is closed")
        if is_bedrock_runtime_url(self.base_url):
            if usage_meter is not None:
                raise RuntimeError("Inference accounting unavailable.")
            usage_meter = ChatCompletionFinalUsageMeter()
        elif scope is not None and usage_meter is None:
            usage_meter = InferenceAttemptMeter()

        raw = self._stream_chat_completion(
            messages,
            model,
            tools,
            temperature,
            usage_meter=usage_meter,
            accounting_scope=scope,
            **kwargs,
        )
        if is_bedrock_runtime_url(self.base_url):
            # A managed call holds credit: it runs to its end whoever stops reading it.
            call = _ManagedCall(
                raw, scope.identity.owner_user_id if scope is not None else None
            )
            if scope is not None:
                scope.track(call)
            call.start()
            try:
                while (frame := await call.next()) is not _END:
                    yield frame
            finally:
                call.release()
                if scope is not None:
                    scope.discard(call)
            return
        if scope is not None:
            scope.track(raw)
        try:
            async for frame in raw:
                yield frame
        finally:
            try:
                with CancelScope(shield=True):
                    if scope is not None:
                        await scope.close_stream(raw)
                    else:
                        await raw.aclose()
            finally:
                if scope is not None:
                    scope.discard(raw)

    async def _stream_chat_completion(
        self,
        messages: List[Dict[str, Any]],
        model: str,
        tools: Optional[List[Dict[str, Any]]],
        temperature: float,
        *,
        usage_meter: Optional[InferenceAttemptMeter],
        accounting_scope,
        **kwargs,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        managed = is_bedrock_runtime_url(self.base_url)
        bridge = None
        receipt = None
        spec = MODELS.get(model) if managed else None
        if managed:
            if (
                spec is None
                or accounting_scope is None
                or accounting_scope.closed
                or accounting_scope.identity.provider != "bedrock"
                or accounting_scope.identity.provider_key_id is not None
                or accounting_scope.durability is None
                or accounting_scope.durability.failed
                or type(usage_meter) is not ChatCompletionFinalUsageMeter
            ):
                raise RuntimeError("Inference accounting unavailable.")
            # The private vision model must also be gated on internal dispatches
            # that do not enter through the public inference router.
            if (
                spec.vision
                and not spec.public
                and not permits_qwen_vl_commissioning(
                    f"bedrock/{model}", accounting_scope.identity.owner_user_id
                )
            ):
                raise RuntimeError("Inference provider unavailable.")
            bridge = ManagedBillingBridge.load()
            config = (
                BedrockRuntimeConfig.load_for_model(model)
                if spec.runtime_region is not None
                else BedrockRuntimeConfig.load()
            )
            if (
                self.base_url != config.base_url
                or not hmac.compare_digest(self.api_key, config.api_key)
                or self.enable_chunk_logging
                or accounting_scope.identity.requested_model != f"bedrock/{model}"
                or set(kwargs)
                - {
                    "max_completion_tokens",
                    "reasoning_effort",
                    "tool_choice",
                    "stream_options",
                    "stop",
                    "sampling",
                    "prompt_cache_options",
                }
                or ("stop" in kwargs and not (spec.stop and valid_stop(kwargs["stop"])))
                or (
                    "sampling" in kwargs
                    and not (spec.sampling and valid_sampling(kwargs["sampling"]))
                )
                or (
                    "prompt_cache_options" in kwargs
                    and not (
                        spec.prompt_caching
                        and valid_prompt_cache_options(kwargs["prompt_cache_options"])
                    )
                )
                or not isinstance(kwargs.get("max_completion_tokens"), int)
                or isinstance(kwargs.get("max_completion_tokens"), bool)
                or not 1 <= kwargs["max_completion_tokens"] <= spec.completion_cap
                or kwargs.get("stream_options", {"include_usage": True})
                != {"include_usage": True}
            ):
                raise RuntimeError("Inference provider unavailable.")
            if spec.prompt_reuse:
                # One account serves every owner here, so one prompt cache does too: each
                # request begins with its owner's mark (INV-INF-18).
                messages, tools = mark_request(
                    messages, tools, accounting_scope.identity.owner_user_id
                )
            # Validate the final context, including native tools, before any
            # durable claim, wallet admission or provider request.
            if spec.vision:
                # It decodes images: off the event loop, which would hold up every other
                # request, and still before the claim (spec 007 FR-031).
                messages = await asyncio.to_thread(
                    prepare_managed_vision_request,
                    messages,
                    tools,
                    allow_prompt_cache_breakpoint=(
                        spec.prompt_caching and "prompt_cache_options" in kwargs
                    ),
                )
            elif any(isinstance(m.get("content"), list) for m in messages):
                raise ValueError("This managed model supports text input only")
            kwargs["stream_options"] = {"include_usage": True}
        elif (
            accounting_scope is not None
            and accounting_scope.identity.provider == "bedrock"
        ):
            # A Bedrock identity must never escape the managed transport via a
            # different endpoint or a cached generic inference client.
            raise RuntimeError("Inference provider unavailable.")

        url = f"{self.base_url}/chat/completions"

        sampling = kwargs.pop("sampling", {})
        payload = {
            "messages": messages,
            "model": model,
            "temperature": temperature,
            "stream": True,
            **kwargs,
        }

        if managed:
            # A managed model keeps its own default: a caller's ``temperature`` is not sent. What
            # a Run records for a model that takes sampling travels as ``sampling``.
            payload.pop("temperature")
            payload.update(sampling)

        if tools:
            payload["tools"] = tools
            if "tool_choice" not in payload:
                payload["tool_choice"] = "auto"

        if self.enable_chunk_logging:
            self.file_logger.info(f"START STREAM: {model} -> {url}")

        chunk_count = 0
        malformed_frame = False
        sse_done = False
        provider_error = False
        status = "incomplete"
        if usage_meter is not None:
            usage_meter.begin(model)

        claimed = False
        release_hold = False
        try:
            if accounting_scope is not None and accounting_scope.durability is not None:
                interrupted = await accounting_scope.claim(usage_meter)
                claimed = True
                if interrupted:
                    raise asyncio.CancelledError
                # A cancellation deferred during the committed claim must be
                # observed before sending anything to the provider.
                await checkpoint()
            if bridge is not None:
                with billing_step():
                    receipt = await bridge.admit(
                        accounting_scope.identity,
                        usage_meter.attempt_id,
                        model,
                        payload["max_completion_tokens"],
                        input_token_bound=estimate_input_token_bound(
                            payload, context_window=spec.context_window
                        ),
                    )
                if receipt.authorized_max_completion_tokens is not None:
                    payload["max_completion_tokens"] = (
                        receipt.authorized_max_completion_tokens
                    )
                # Cancellation after a committed hold must not dispatch.
                await checkpoint()
            # Context manager ensures request cleanup, but keeps connection open in pool
            async with (
                self._in_use() as http,
                http.stream("POST", url, json=payload) as response,
            ):
                if response.status_code != 200:
                    if managed:
                        rejection = await _confirmed_rejection(response)
                        if rejection is not None:
                            release_hold = True
                            _REJECTION_LOG.info(
                                "MANAGED_PROVIDER_REJECTION attempt_id=%s classification=%s",
                                usage_meter.attempt_id,
                                rejection,
                            )
                            raise _REJECTIONS[rejection](
                                "Inference provider unavailable."
                            )
                        if response.status_code in _REFUSED_UNSERVED:
                            # The provider would not serve the call: its hold goes back.
                            release_hold = True
                            _REJECTION_LOG.info(
                                "MANAGED_PROVIDER_REFUSED attempt_id=%s status=%d",
                                usage_meter.attempt_id,
                                response.status_code,
                            )
                        if response.status_code >= 500:
                            # The provider failed before a reply began. Its hold goes back at
                            # once, and the operator bears such a call if the provider charges
                            # for it nevertheless (spec 016, research D133).
                            release_hold = True
                            _REJECTION_LOG.info(
                                "MANAGED_PROVIDER_FAILED attempt_id=%s status=%d",
                                usage_meter.attempt_id,
                                response.status_code,
                            )
                        if is_passing_status(response.status_code):
                            raise ProviderFault("Inference provider unavailable.")
                        raise RuntimeError("Inference provider unavailable.")
                    said = (await response.aread()).decode(errors="replace")
                    _LOG.error(
                        "The provider answered with HTTP %d: %s",
                        response.status_code,
                        server_words(said, self.api_key),
                    )
                    if self.enable_chunk_logging:
                        self.file_logger.error("HTTP ERROR: %s", response.status_code)
                    if cause := _refusal_cause(response.status_code, said):
                        raise cause()
                    raise httpx.HTTPStatusError(
                        f"The provider answered with HTTP {response.status_code}.",
                        request=response.request,
                        response=response,
                    )

                async for line in response.aiter_lines():
                    if not line:
                        continue

                    # Optimization: Strip efficiently
                    line = line.strip()

                    if line.startswith("data:"):
                        clean_line = line[5:].strip()
                        if clean_line == "[DONE]":
                            sse_done = True
                            status = (
                                "failed"
                                if provider_error
                                else "incomplete" if malformed_frame else "completed"
                            )
                            # Preserve transport termination independently of the
                            # provider's optional model-level finish_reason.
                            if not claimed:
                                yield {
                                    "_projectdavid_sse_done": True,
                                    "malformed_frame": malformed_frame,
                                }
                            break
                        try:
                            chunk_data = json.loads(clean_line)
                            chunk_count += 1
                            if isinstance(chunk_data, dict) and chunk_data.get("error"):
                                provider_error = True
                                status = "failed"
                                if managed:
                                    raise ProviderFault(
                                        "Inference provider unavailable."
                                    )
                            if usage_meter is not None:
                                usage_meter.observe(chunk_data)

                            if self.enable_chunk_logging:
                                # Logging logic...
                                pass

                            yield chunk_data

                        except json.JSONDecodeError:
                            malformed_frame = True
                            continue

                if malformed_frame and not sse_done and not claimed:
                    yield {"_projectdavid_sse_malformed": True}

        except asyncio.CancelledError:
            status = "cancelled"
            raise
        except GeneratorExit:
            if status not in ("completed", "failed"):
                status = "closed"
            raise
        except Exception as e:
            status = "failed"
            if receipt is not None and isinstance(e, _NEVER_SENT):
                release_hold = True
                _REJECTION_LOG.info(
                    "MANAGED_PROVIDER_UNREACHED attempt_id=%s classification=%s",
                    usage_meter.attempt_id,
                    type(e).__name__,
                )
            if self.enable_chunk_logging:
                self.file_logger.error("STREAM EXCEPTION: %s", type(e).__name__)
            raise
        finally:
            if usage_meter is not None:
                usage_meter.finish(status)
                if accounting_scope is not None:
                    if claimed:
                        interrupted = await accounting_scope.finalize(usage_meter)
                        if interrupted:
                            raise asyncio.CancelledError
                    if claimed or accounting_scope.durability is None:
                        accounting_scope.report(usage_meter)
                    if (
                        release_hold
                        and status == "failed"
                        and claimed
                        and receipt is not None
                    ):
                        # Only after committed Core finalization. A failed or lost
                        # acknowledgement is not permission to retry inference.
                        try:
                            await bridge.reject(accounting_scope.identity, receipt)
                        except Exception:
                            _REJECTION_LOG.warning(
                                "MANAGED_REJECTION_RELEASE_UNCONFIRMED attempt_id=%s",
                                usage_meter.attempt_id,
                            )

        if bridge is not None:
            # Never release a success marker on missing or ambiguous usage.
            # The Portal independently retrieves the durable ledger; no raw
            # measurements from this process are accepted by settlement.
            if not sse_done:
                # The answer ended before the provider said that it was whole.
                raise ProviderFault("Managed billing reconciliation required.")
            if (
                receipt is None
                or usage_meter.usage_is_final is not True
                or usage_meter.usage is None
                or any(
                    getattr(usage_meter.usage, field) is None
                    for field in spec.required_usage
                )
                # GPT-OSS cache reads are a subset of aggregate input tokens.
                # The meter validates that subset and Portal prices all input
                # at the existing aggregate rate. Cache writes remain rejected.
                or (
                    spec.family == "gpt_oss"
                    and usage_meter.usage.cache_write_input_tokens
                )
                # A host that is taken to keep no prompt cache reports none: its requests carry
                # no owner's mark, and no price of a cached token was agreed for them.
                or (
                    not spec.prompt_reuse
                    and (
                        usage_meter.usage.cached_input_tokens
                        or usage_meter.usage.cache_write_input_tokens
                    )
                )
            ):
                raise RuntimeError("Managed billing reconciliation required.")
            try:
                await bridge.settle(accounting_scope.identity, receipt)
            except Exception as fault:
                # The reply is whole and its final usage is on record, so it goes to its
                # reader. The hold stays, and the billing service settles it later from that
                # record (spec 016, research D134).
                _REJECTION_LOG.warning(
                    "MANAGED_SETTLEMENT_DEFERRED attempt_id=%s classification=%s",
                    usage_meter.attempt_id,
                    type(fault).__name__,
                )

        # Do not deliver a terminal transport marker before durable finalization
        # and, for managed inference, a request to the billing service to settle.
        if claimed and sse_done:
            yield {
                "_projectdavid_sse_done": True,
                "malformed_frame": malformed_frame,
            }
        elif claimed and malformed_frame:
            yield {"_projectdavid_sse_malformed": True}

    async def aclose(self):
        """Manually close the underlying client."""
        self.retired = True
        await self.client.aclose()


# ------------------------------------------------------------------
# FACTORY FUNCTION (Use this in your Worker!)
# ------------------------------------------------------------------
def get_cached_client(
    api_key: str, base_url: str, enable_logging: bool = False
) -> AsyncUnifiedInferenceClient:
    """
    Returns a cached client instance for the given API key/Base URL combo.
    This prevents SSL Handshake overhead on every request.
    """
    fingerprint = hmac.new(
        _CLIENT_CACHE_SECRET, api_key.encode("utf-8"), hashlib.sha256
    ).hexdigest()
    cache_key = (fingerprint, base_url.rstrip("/"))

    _expire_idle_clients()
    client = _ACTIVE_CLIENTS.pop(cache_key, None)
    # Re-create if closed
    if client is None or client.client.is_closed:
        client = AsyncUnifiedInferenceClient(
            api_key=api_key, base_url=base_url, enable_chunk_logging=enable_logging
        )
    client.used_at = time.monotonic()
    _ACTIVE_CLIENTS[cache_key] = client  # the newest use stands last
    while len(_ACTIVE_CLIENTS) > MAX_CACHED_CLIENTS:
        _retire(_ACTIVE_CLIENTS.pop(next(iter(_ACTIVE_CLIENTS))))
    _watch_idle_clients()
    return client


def _retire(client: AsyncUnifiedInferenceClient) -> None:
    """Close a client that the cache dropped, now or when its last exchange ends."""
    client.retired = True
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return  # nothing is sent over a client outside an event loop
    task = loop.create_task(_close_if_unused(client))
    _CLOSING.add(task)
    task.add_done_callback(_CLOSING.discard)


async def _close_if_unused(client: AsyncUnifiedInferenceClient) -> None:
    # Asked when the close runs, not when it was scheduled: an exchange that is under way, also
    # one that began in between, closes the client as it ends.
    if not client.calls:
        await client.aclose()


def _expire_idle_clients() -> None:
    """Drop every client that no exchange has used for ``CLIENT_IDLE_SECONDS``."""
    idle_since = time.monotonic() - CLIENT_IDLE_SECONDS
    for cache_key, client in list(_ACTIVE_CLIENTS.items()):
        if not client.calls and client.used_at <= idle_since:
            if _ACTIVE_CLIENTS.pop(cache_key, None) is not None:
                _retire(client)


def _watch_idle_clients() -> None:
    """Expire idle clients also while no request arrives: one timer at a time."""
    global _SWEEPER
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    if _SWEEPER is not None and _SWEEPER[0] is loop:
        return
    _SWEEPER = (loop, loop.call_later(CLIENT_SWEEP_SECONDS, _sweep_clients))


def _sweep_clients() -> None:
    global _SWEEPER
    _SWEEPER = None
    _expire_idle_clients()
    if _ACTIVE_CLIENTS:
        _watch_idle_clients()
