"""Synthetic acceptance tests. No provider, wallet, database or Redis I/O."""

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from src.api.entities_api.clients.inference_accounting_context import (
    InferenceIdentity,
    inference_accounting_scope,
    inference_accounting_turn,
    managed_research_scope_matches,
)
from src.api.entities_api.orchestration.mixins import consumer_tool_handlers_mixin as cm
from src.api.entities_api.orchestration.mixins import delegation_mixin as dm
from src.api.entities_api.orchestration.mixins.consumer_tool_handlers_mixin import (
    ConsumerToolHandlersMixin,
)
from src.api.entities_api.orchestration.workers.base_workers.ergo_base import (
    ErgoBaseWorker,
)
from src.api.entities_api.orchestration.workers.base_workers.qwen_base import (
    QwenBaseWorker,
)

MODEL = "bedrock/global.amazon.ergo-1.0"
IDENTITY = InferenceIdentity(
    "owner", MODEL, run_id="root", thread_id="thread", requested_assistant_id="original"
)
MATCH = dict(
    model=MODEL,
    run_id="root",
    thread_id="thread",
    assistant_id="original",
    owner_user_id="owner",
)


@pytest.mark.parametrize(
    "change",
    [
        None,
        "no_scope",
        "wrong_model",
        "wrong_run",
        "wrong_thread",
        "wrong_assistant",
        "wrong_owner",
        "byok",
        "key_reference",
        "failed",
        "closed",
        "no_durability",
    ],
)
def test_managed_scope(change):
    async def check():
        if change == "no_scope":
            assert not managed_research_scope_matches(**MATCH)
            return
        identity = IDENTITY
        if change == "byok":
            identity = replace(identity, requested_model="hyperbolic/model")
        if change == "key_reference":
            identity = replace(identity, provider_key_id="pkey")
        async with inference_accounting_scope(identity, writer=object()) as scope:
            if change == "failed":
                scope.durability.failed = True
            if change == "closed":
                scope.closed = True
            if change == "no_durability":
                scope.durability = None
            args = MATCH.copy()
            if change and change.startswith("wrong_"):
                args[
                    {
                        "wrong_model": "model",
                        "wrong_run": "run_id",
                        "wrong_thread": "thread_id",
                        "wrong_assistant": "assistant_id",
                        "wrong_owner": "owner_user_id",
                    }[change]
                ] = "other"
            try:
                assert managed_research_scope_matches(**args) is (change is None)
                if change is None:
                    async with inference_accounting_turn():
                        assert managed_research_scope_matches(**args)
            finally:
                if scope.durability:
                    scope.durability.failed = False

    asyncio.run(check())


@pytest.mark.parametrize("family", [ErgoBaseWorker, QwenBaseWorker])
@pytest.mark.parametrize(
    "case", ["managed", "no_scope", "missing_core_key", "wrong_run"]
)
def test_worker_credential_guard(family, case):
    class ReachedSupervisor(Exception):
        pass

    async def check():
        model = MODEL if family is ErgoBaseWorker else "bedrock/qwen.qwen3-next-80b-a3b"
        worker = NS(
            MANAGED_BEDROCK=True,
            _get_client_instance=Mock(return_value=object()),
            start_cancellation_monitor=Mock(return_value=Mock()),
            _ensure_config_loaded=AsyncMock(),
            assistant_config={"deep_research": True},
            _batfish_owner_user_id=None,
            _native_exec=NS(
                update_run_fields=AsyncMock(),
                retrieve_run=AsyncMock(
                    return_value=NS(user_id="owner", meta_data={}, instructions=None)
                ),
            ),
            _handle_role_based_identity_swap=AsyncMock(side_effect=ReachedSupervisor),
        )

        async def invoke():
            async for _ in family.stream(
                worker,
                thread_id="thread",
                message_id=None,
                run_id="root",
                assistant_id="original",
                model=model,
                api_key=None,
                project_david_api_key=(
                    None if case == "missing_core_key" else "synthetic-core-key"
                ),
            ):
                pass

        expected = ReachedSupervisor if case == "managed" else RuntimeError
        if case == "no_scope":
            with pytest.raises(expected, match="caller provider API key"):
                await invoke()
        else:
            identity = replace(
                IDENTITY,
                requested_model=model,
                run_id="other" if case == "wrong_run" else "root",
            )
            async with inference_accounting_scope(identity, writer=object()):
                with pytest.raises(expected):
                    await invoke()
        assert worker._handle_role_based_identity_swap.await_count == (
            1 if case == "managed" else 0
        )

    asyncio.run(check())


@pytest.mark.parametrize(
    "case",
    ["managed", "registered", "wrong_model", "raw_key", "incomplete", "http_error"],
)
def test_child_http_contract(monkeypatch, case):
    requests = []

    def handler(request):
        requests.append(request)
        if case == "http_error":
            return httpx.Response(403)
        body = 'data: {"type":"status","status":"complete"}\n\n'
        if case != "incomplete":
            body += "data: [DONE]\n\n"
        return httpx.Response(200, text=body)

    original = httpx.AsyncClient
    monkeypatch.setattr(
        dm.httpx,
        "AsyncClient",
        lambda **kw: original(transport=httpx.MockTransport(handler), **kw),
    )

    async def check():
        registered = case == "registered"
        model = "hyperbolic/model" if registered else MODEL
        adapter = dm._RegisteredProviderInferenceClient(
            base_url="https://core.invalid",
            core_api_key="synthetic-core-key",
            **({"provider_key_id": "pkey"} if registered else {"managed_model": MODEL}),
        )

        async def collect():
            return [
                frame
                async for frame in adapter.stream_inference_response(
                    model="bedrock/other" if case == "wrong_model" else model,
                    thread_id="child-thread",
                    message_id="msg",
                    run_id="child-run",
                    assistant_id="child-assistant",
                    api_key="synthetic-raw-key" if case == "raw_key" else None,
                )
            ]

        if case in {"wrong_model", "raw_key", "incomplete", "http_error"}:
            with pytest.raises((RuntimeError, httpx.HTTPStatusError)):
                await collect()
        else:
            assert await collect() == [{"type": "status", "status": "complete"}]
        if case in {"wrong_model", "raw_key"}:
            assert not requests
        else:
            assert len(requests) == 1
            request = requests[0]
            assert request.url.path == "/v1/completions"
            assert request.headers["X-API-Key"] == "synthetic-core-key"
            payload = json.loads(request.content)
            assert payload["run_id"] == "child-run" and payload["model"] == model
            assert "api_key" not in payload
            if registered:
                assert payload["provider_key_id"] == "pkey"
            else:
                assert "provider_key_id" not in payload

    asyncio.run(check())


@pytest.mark.parametrize(
    "case",
    [
        "managed",
        "registered",
        "legacy",
        "no_scope",
        "wrong_owner",
        "wrong_model",
        "wrong_thread",
        "managed_with_key",
        "byok_to_managed",
        "missing_key",
        "missing_core_key",
    ],
)
def test_delegation_dispatch(case):
    async def check():
        managed = case not in {"registered", "legacy", "byok_to_managed", "missing_key"}
        model = MODEL if managed else "hyperbolic/model"
        child_model = (
            "bedrock/other"
            if case == "wrong_model"
            else MODEL if case == "byok_to_managed" else model
        )
        parent = NS(
            id="root",
            thread_id="wrong" if case == "wrong_thread" else "thread",
            assistant_id="original",
            user_id="owner",
            model=model,
            meta_data={"delegated_model": child_model},
        )
        child = NS(id="child", status="completed")
        native = NS(
            create_action=AsyncMock(return_value=NS(id="action")),
            retrieve_run=AsyncMock(
                side_effect=lambda rid: parent if rid == "root" else child
            ),
            link_research_delegation=AsyncMock(),
            update_action_status=AsyncMock(),
            retire_research_worker_actor=AsyncMock(),
        )
        sync = NS(setup=Mock(), stream_events=Mock(), inference_client=None)

        async def events(*args, **kwargs):
            if False:
                yield None

        worker = NS(
            _native_exec=native,
            _batfish_owner_user_id="other" if case == "wrong_owner" else "owner",
            _delete_ephemeral_thread=False,
            _research_status=lambda *args: json.dumps(args),
            create_ephemeral_worker_assistant=AsyncMock(
                return_value=NS(id="child-assistant")
            ),
            create_ephemeral_thread=AsyncMock(return_value=NS(id="child-thread")),
            create_ephemeral_message=AsyncMock(return_value=NS(id="msg")),
            create_ephemeral_run=AsyncMock(return_value=child),
            _create_project_david_client=Mock(
                return_value=NS(
                    synchronous_inference_stream=sync, base_url="https://core.invalid"
                )
            ),
            _stream_sync_generator=events,
            submit_tool_output=AsyncMock(),
            _ephemeral_clean_up=AsyncMock(),
        )

        async def invoke():
            return [
                frame
                async for frame in dm.DelegationMixin.handle_delegate_research_task(
                    worker,
                    "thread",
                    "root",
                    "supervisor",
                    {"task": "test"},
                    "call",
                    None,
                    provider_key_id=(
                        "pkey"
                        if case in {"registered", "managed_with_key", "byok_to_managed"}
                        else None
                    ),
                    inference_api_key="synthetic-legacy" if case == "legacy" else None,
                    project_david_api_key=(
                        None if case == "missing_core_key" else "synthetic-core-key"
                    ),
                )
            ]

        if managed and case != "no_scope":
            async with inference_accounting_scope(IDENTITY, writer=object()):
                await invoke()
        else:
            await invoke()
        accepted = case in {"managed", "registered", "legacy"}
        assert worker.create_ephemeral_run.await_count == int(accepted)
        assert native.link_research_delegation.await_count == int(accepted)
        assert worker.submit_tool_output.await_args.kwargs["is_error"] is not accepted
        if accepted:
            assert worker.create_ephemeral_run.await_args.kwargs["model"] == model
            assert sync.setup.call_args.kwargs["api_key"] == (
                "synthetic-legacy" if case == "legacy" else None
            )
            if case != "legacy":
                assert sync.inference_client.managed_model == (
                    MODEL if case == "managed" else None
                )
                assert sync.inference_client.provider_key_id == (
                    "pkey" if case == "registered" else None
                )

    asyncio.run(check())


@pytest.mark.parametrize(
    "case",
    [
        "supervisor",
        "ordinary",
        "wrong_run",
        "wrong_thread",
        "wrong_owner",
        "missing_ledger",
        "wrong_actor",
    ],
)
def test_transcript_identity(case):
    async def check():
        run = NS(
            id="root",
            thread_id="other" if case == "wrong_thread" else "thread",
            user_id="other" if case == "wrong_owner" else "owner",
            assistant_id="original",
        )
        worker = NS(
            ephemeral_supervisor_id="supervisor",
            assistant_id="other" if case == "wrong_actor" else "supervisor",
            _active_run_id="other" if case == "wrong_run" else "root",
            _ledger_epoch_id=None if case == "missing_ledger" else "epoch",
            _ledger_actor_id="actor",
            _run_user_id="owner",
            _native_exec=NS(retrieve_run=AsyncMock(return_value=run)),
        )
        resolve = ConsumerToolHandlersMixin._transcript_assistant_id
        if case in {"supervisor", "ordinary"}:
            assert (
                await resolve(
                    worker,
                    "thread",
                    "original" if case == "ordinary" else "supervisor",
                    "root",
                )
                == "original"
            )
        else:
            with pytest.raises(ValueError):
                await resolve(worker, "thread", "supervisor", "root")

    asyncio.run(check())


@pytest.mark.parametrize("terminal_error", [False, True])
def test_transcript_persistence(monkeypatch, terminal_error):
    async def check():
        run = NS(
            id="root", thread_id="thread", user_id="owner", assistant_id="original"
        )
        worker = NS(
            ephemeral_supervisor_id="supervisor",
            assistant_id="supervisor",
            _active_run_id="root",
            _ledger_epoch_id="epoch",
            _ledger_actor_id="actor",
            _run_user_id="owner",
            _research_output_role="supervisor",
            _native_exec=NS(
                retrieve_run=AsyncMock(return_value=run), update_run_status=AsyncMock()
            ),
            _save_assistant_message=Mock(),
            _close_mcp_run_sessions=AsyncMock(),
            get_function_call_state=Mock(return_value=None),
        )

        async def resolve(*args):
            return await ConsumerToolHandlersMixin._transcript_assistant_id(
                worker, *args
            )

        worker._transcript_assistant_id = resolve

        async def tracked(fn, *args, **kwargs):
            return fn(*args, **kwargs)

        monkeypatch.setattr(cm, "run_tracked_sync", tracked)
        if terminal_error:
            await ConsumerToolHandlersMixin.handle_error(
                worker, "test", "thread", "supervisor", "root"
            )
        else:
            await ConsumerToolHandlersMixin.finalize_conversation(
                worker, "test", "thread", "supervisor", "root"
            )
        assert worker._save_assistant_message.call_args.args == (
            "thread",
            "original",
            "root",
            "test",
        )
        assert worker.assistant_id == "supervisor"

    asyncio.run(check())
