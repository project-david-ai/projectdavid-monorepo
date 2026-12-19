# Research: Coding agent

**Date**: 2026-12-17 | **Base**: `dev` at `cb63f42` | **Spec**: [spec.md](spec.md)

This file holds what the design rests on: the facts about Core as it is, the facts from outside,
the decisions with the alternatives that were weighed, what is left to the maintainer, and the
risks. Code facts were read on `dev` at `cb63f42`; each comes with a command that reproduces it from
the repository root (line numbers are not given because they move). Outside facts were read on
2026-12-17; each names its source.

## 1. The question

Turn the coding-agent design agreed in discussion into a Spec Kit design. The research answers six
questions:

1. What can a coding agent reuse from Core as it is, and what is missing?
2. What should be borrowed from open-source coding agents, and under which licences?
3. In which order should it be built, so that every phase is useful on its own?
4. Which rules keep it safe, and which of them need the constitution to change?
5. How can a session download packages and clone repositories without opening the platform to
   abuse: crypto mining, attacks on other hosts and data exfiltration? (Added on 2026-12-17, when
   an allow-list like Claude Code's was chosen for M4.)
6. How do client apps (a terminal CLI, a UI, an IDE) reach the coding agent, on the hosted platform
   and on a self-hosted Core with its own models? (Added on 2026-12-17.)

## 2. What exists (verified on `dev` at `cb63f42`)

In the commands, set `C=apps/core/src/api/entities_api` and `S=apps/core/src/api/sandbox` first.

- **E1** Core's only inference route is `POST /v1/completions`; there is no chat completions route
  and no model list.
  `git grep -n '@router\.\(post\|get\|put\|delete\)' -- $C/routers/inference_router.py` (one route);
  `git grep -n 'chat/completions\|"/models"' -- $C/routers` (nothing).
- **E2** The key is read from `X-API-Key` only.
  `git grep -n 'APIKeyHeader(' -- $C/dependencies.py`.
- **E3** The stateless mode of that route accepts at most 32 messages of at most 16,000 characters
  and at most 4,096 completion tokens.
  `git grep -n 'max_length=16_000\|max_length=32\|le=4096' -- $C/routers/inference_router.py`.
- **E4** The stateless mode refuses managed models: the key resolver's `allow_managed` defaults to
  false and only the Run path passes true.
  `git grep -n 'allow_managed' -- $C/routers/inference_router.py`.
- **E5** The managed transport accepts four request options only (`max_completion_tokens`,
  `reasoning_effort`, `tool_choice`, `stream_options`), refuses list content for a model without
  vision, passes messages (tool calls and tool results included) and tools through, and runs claim,
  admission, dispatch, finalisation and then rejection or settlement, with its terminal marker only
  after settlement.
  `git grep -n 'supports text input only\|"max_completion_tokens",\|bridge\.\(admit\|settle\|reject\)\|_projectdavid_sse_done' -- $C/clients/unified_async_client.py`.
- **E6** An inference attempt needs no Run: lineage resolution returns at once without one, and the
  erasure fence (`_admit`) runs at reservation and at claim.
  `git grep -n 'if identity.run_id is None\|self._admit(db' -- $C/services/inference_usage_service.py`.
- **E7** The managed registry gives each model a family, a completion cap and a public flag, and no
  context window: Ergo 1.0 131,072; GPT-OSS 120B and 20B 16,000; Kimi K3 and K3.1 2,048; Qwen3
  Next 80B 8,192; Qwen3 Coder Next 16,384 (London region); the private vision model 2,048.
  `git grep -n -A 2 'BedrockModel(' -- $C/clients/bedrock_models.py`;
  `git grep -c context_window -- $C/clients/bedrock_models.py` (no match on `cb63f42`; phase 1
  added the field, and the windows that it holds since 2026-12-18 are those of O18).
- **E8** The managed Qwen worker asks for 2,048 completion tokens when the Assistant's maximum is
  unset.
  `git grep -n 'min(2048' -- $C/orchestration/workers/bedrock/bedrock_qwen.py`.
- **E9** A declared platform tool type expands to the functions the model sees
  (`PLATFORM_TOOL_MAP`), and the tool gate refuses a platform function name that the Run did not
  declare (`_PLATFORM_TOOL_NAMES`).
  `git grep -n -A 6 'PLATFORM_TOOL_MAP = {' -- $C/constants/tools.py`;
  `git grep -n -A 12 '_PLATFORM_TOOL_NAMES: frozenset' -- $C/orchestration/mixins/tool_routing_mixin.py`.
- **E10** A Run snapshots its tools and its Agent Mode when it is created.
  `git grep -n 'tools=effective_tools\|agent_mode=assistant.agent_mode' -- $C/services/runs_service.py`.
- **E11** The sandbox seam launches one Python script per execution; gVisor runs it with no network.
  `git grep -n -A 10 'class LaunchRequest' -- $S/services/isolation/base.py`;
  `git grep -n '"--network=none"' -- $S/services/isolation/gvisor.py`.
- **E12** Every runtime starts from the hardened limits: 300 s wall and CPU, 1 GiB memory, 256
  processes, 256 MiB per file, 1,024 open files, 256 MiB `/tmp`, 1 GiB workspace, 16 MiB output.
  `git grep -n -A 10 'HARDENED_LIMITS = ResourceLimits' -- $S/services/isolation/policy.py`.
- **E13** Per-Run sandbox workspaces are kept for 24 hours.
  `git grep -n 'RETENTION_SECONDS = ' -- $S/services/run_workspaces.py`.
- **E14** The sandbox service admits a Run token through Core, which checks the Run.
  `git grep -n 'internal/sandbox/admission' -- $C/routers/sandbox_auth_router.py`.
- **E15** The `computer` tool's shell is not behind the isolation seam.
  `git grep -n 'T019' -- specs/013-execution-sandbox/tasks.md`.
- **E16** The sandbox image installs `git` and not `ripgrep`.
  `grep -n '^\s*git \\' apps/core/docker/sandbox/Dockerfile`;
  `grep -c ripgrep apps/core/docker/sandbox/Dockerfile` (0).
- **E17** The legacy truncation drops the oldest non-system messages first, counts message text
  only, says itself that it may cut through a tool exchange, and a Qwen worker given no settings
  truncates at 128,000 tokens times 0.8.
  `git grep -n 'Legacy truncation' -- $C/orchestration/mixins/context_mixin.py`;
  `git grep -n 'msg_counts.pop(0)' -- $C/utilities/conversation_truncator.py`;
  `git grep -n '"max_context_window", 128000' -- $C/orchestration/workers/base_workers/qwen_base.py`.
- **E18** The engine's own turn ceiling is 200.
  `git grep -n 'max_turns: int = 200' -- $C/orchestration/engine/orchestrator_core.py`.
- **E19** Core has no request limiter; the only match is the web reader's message about a 429 from
  a site.
  `git grep -n -i -E 'rate.?limit|slowapi|throttl' -- $C`.
- **E20** The usage route can filter attempts by Run, thread, model and time.
  `git grep -n 'run_id: Optional\[str\] = Query' -- $C/routers/usage_router.py`.
- **E21** An Agent Mode Run has one worker at a time (the attempt is the lease, fenced under the
  Run's row lock), and what a lost worker left open is closed as an unknown outcome and never run
  again: INV-HRN-08 and INV-HRN-09 in [014](../014-agent-harness/contracts/invariants.md).
- **E22** Core has one outbound network policy module, used by the MCP transport, the favicon
  resolver and the web reader: `origin` refuses ambiguous origins, `public_address` refuses every
  address that is not public (loopback, private, link-local, shared, reserved), and
  `resolve_public_destination` resolves a name itself, refuses it when any answer is not public and
  returns one address to pin; MCP alone has an operator list of private origins. The web reader's
  egress (PI-06) pins one checked address per origin for a whole read and bounds its requests and
  bytes.
  `git grep -n 'def origin\|def public_address\|async def resolve_public_destination\|PROJECT_DAVID_MCP_PRIVATE_ORIGINS' -- $C/services/outbound_network_policy.py`;
  `git grep -l 'outbound_network_policy import' -- $C`;
  `git grep -n 'class PinnedWebEgress\|^MAX_REQUESTS = \|^MAX_READ_BYTES = ' -- $C/services/web_egress.py`.
- **E23** The sandbox image copies the sandbox's own code only, so the sandbox service cannot import
  Core's outbound policy module as it stands.
  `grep -n '^COPY src/' apps/core/docker/sandbox/Dockerfile`.
- **E24** `runsc` is started with `--network=none` and without `--host-uds`; the CPU limit is a
  per-process `RLIMIT_CPU`, and cgroups are used only when the deployment's settings ask for them
  (`--ignore-cgroups` otherwise).
  `git grep -n '"--network=none"\|"--ignore-cgroups"\|("RLIMIT_CPU"' -- $S/services/isolation/gvisor.py`;
  `git grep -n 'host-uds' -- $S` (no match).
- **E25** Core already gates a capability to one owner by an operator setting (the commissioning of
  the private vision model).
  `git grep -n 'MANAGED_QWEN_VL_COMMISSIONING_USER_ID' -- $C/clients/bedrock_models.py`.
- **E26** The SDK turns the frames of a Run's stream into typed events by their `type`
  (`hot_code_output`, `code_status` and `shell_status` among them, sent by Core's code interpreter
  and shell mixins) and returns nothing for a type it does not know.
  `git grep -n 'elif c_type == "hot_code_output"\|elif c_type == "code_status"\|elif c_type == "shell_status"' -- packages/sdk/src/projectdavid/clients/synchronous_inference_wrapper.py`;
  `git grep -n '"type": "shell_status"\|"type": "code_status"' -- $C/orchestration/mixins`.
- **E27** The SDK has no workspace client and no command-line script; the platform package's script
  is the self-host launcher `pdavid`.
  `git grep -n -i workspace -- packages/sdk/src/projectdavid/entity.py` (no match);
  `grep -c 'project.scripts' packages/sdk/pyproject.toml` (0);
  `grep -n -A1 '^\[project.scripts\]' packages/platform/pyproject.toml`.
- **E28** Core picks a model's handler by its prefix, the local servers `vllm/` and `ollama/`
  included, and the SDK registers an owner's own provider keys (BYOK). The self-host stack has
  overlays that add a vLLM or an Ollama server and point the API at it (the launcher's `--vllm` and
  `--ollama` flags), and a test keeps the packaged compose file equal to the root one.
  `git grep -n '"ollama/": \|"vllm/": ' -- $C/orchestration/engine/inference_provider_selector.py`;
  `git grep -n 'class ProviderKeysClient' -- packages/sdk/src`;
  `git grep -n 'VLLM_BASE_URL=http://vllm_server:8000\|OLLAMA_BASE_URL=http://ollama:11434/v1' -- packages/platform/docker-compose.vllm.yml packages/platform/docker-compose.ollama.yml`;
  `git grep -n 'def test_packaged_compose_matches_canonical_root_compose' -- packages/platform/tests`;
  `git grep -n 'pdavid --mode up --ollama' -- packages/platform/projectdavid_platform/start_orchestration.py`.
- **E29** The self-host compose puts every service, the sandbox included, on one network; the
  platform's security notes make gVisor the sandbox's default and name a doctor command for a host
  that cannot run it; the launcher generates the deployment's secrets into `.env`.
  `grep -c my_custom_network packages/platform/projectdavid_platform/docker-compose.yml`;
  `grep -c 'python -m sandbox.cli.doctor' packages/platform/SECURITY.md`;
  `git grep -n 'def _generate_dot_env_file' -- packages/platform/projectdavid_platform/start_orchestration.py`.
- **E30** The shared list of platform tool types lives in `projectdavid_common`.
  `git grep -n '^PLATFORM_TOOLS = \[' -- packages/common/src/projectdavid_common/constants/tools.py`.
- **E31** When the client closes a Run's stream, the loop treats it as a cancellation and cancels the
  Run's execution tree; a Run does not outlive the stream of the request that drives it.
  `git grep -n 'except (asyncio.CancelledError, GeneratorExit):' -- $C/orchestration/engine/orchestrator_core.py`;
  `git grep -n 'await self._native_exec.cancel_execution_tree(run_id)' -- $C/orchestration/engine/orchestrator_core.py`.
- **E32** The Run path takes a managed `bedrock/` model with no provider credential, and a provider's
  model with the owner's own key (a registered key for Hyperbolic, Together AI and DeepSeek; a
  direct key is still accepted for some); local providers take none. The direct DeepSeek route
  serves only DeepSeek Flash, and that route is chat-only: its worker runs with tools turned off.
  `git grep -n 'registered_providers = {"hyperbolic", "together-ai", "deepseek-ai"}' -- $C/routers/inference_router.py`;
  `git grep -n 'tools_enabled=False' -- $C/orchestration/workers/deepseek/deepseek_chat_inference.py`;
  `git grep -n 'async for chunk in handler.stream_flash(' -- $C/orchestration/handlers/deep_seek_handler.py`.
- **E33** Core keeps a registry of the deployment's own models: base models (a Hugging Face path
  each), fine-tuned models (each with an owner) and their vLLM deployments (status, address and
  `max_model_len`). The resolver maps `vllm/<Hugging Face path>`, `vllm/ftm_...`, `vllm/bm_...` and
  `vllm/vllm_dep_...` to an active deployment and its context capacity, and the vLLM worker uses that
  capacity as the model's window.
  `git grep -n '^class BaseModel(Base)\|^class InferenceDeployment(Base)\|^class FineTunedModel(Base)\|max_model_len = Column' -- packages/orm/src/projectdavid_orm/projectdavid_orm/models.py`;
  `git grep -n 'def resolve_vllm_route' -- $C/services/inference_resolver.py`;
  `git grep -n 'local_max_model_len or self._configured_max_context_window' -- $C/orchestration/workers/base_workers/vllm_raw_worker.py`.
- **E34** Core's inference path does not check who owns a fine-tuned model: the resolver matches the
  deployment by the model's id alone, Core's API names the fine-tuned models only in account
  erasure, and the owner checks are in the training service's routes.
  `git grep -n '(InferenceDeployment.fine_tuned_model_id == target)' -- $C/services/inference_resolver.py`;
  `git grep -n 'FineTunedModel\|fine_tuned_models' -- $C` (account erasure only);
  `git grep -c 'user_id=user_id' -- apps/core/src/api/training/routers/fine_tuned_models_router.py`.
- **E35** (found while building phase 1, on `dev` at `361f83b`) The Run path records no usage
  attempt for the deployment's own models: the accounting scope opens only for Hyperbolic, Together
  AI and Bedrock ("deliberately excluded from this first rollout"), so a vLLM or Ollama call of a
  Run leaves no attempt row, whatever `INFERENCE_USAGE_PERSISTENCE` says. The design's sentence that
  a local call of the route is "recorded where usage persistence is on, as on the Run path" was
  therefore wrong in its first half; phase 1 keeps the second (the route accounts such a call as the
  Run path does) and M17 asks whether both should be metered.
  `git grep -n '_SUPPORTED = frozenset' -- $C/clients/inference_accounting_context.py`.
- **E36** (found on 2026-12-18, on `dev` at `361f83b` and on the phase 1 branch) The managed
  transport recognised one refusal from the provider only: a 400 whose error is
  `invalid_request_error` with the code `invalid_value` and a parameter name. The route answers
  that refusal 400 `provider_rejected` and any other failure of the provider 502 `upstream_error`.
  Since the decision of the same day (M8) the transport also recognises the endpoint's refusal of
  an over-long input (O22), which the route answers 400 `context_length_exceeded`; both release
  the hold.
  `git grep -n 'error.get("code") == "invalid_value"' -- $C/clients/unified_async_client.py`;
  `git grep -n 'maximum context length is' -- $C/clients/unified_async_client.py`;
  `git grep -n -A 5 'except ManagedContextLengthExceeded:' -- $C/services/openai_compat_service.py`.
- **E37** (found on 2026-12-18, while the `local` source was checked, on `dev` at `361f83b` and on
  the phase 1 branch) A prompt that Core writes as text itself, through the vLLM worker that the
  Run path and the `local` source use, lost a run's tool exchanges: the family templates print a
  message's role and text, so a call turn showed as an empty assistant turn (a client's, from the
  route, as `null`), and six of the eight templates print no `tool` message, so the model never saw
  a result. The engine also collected two calls written back to back into one block that the parser
  cannot read, so neither ran. Both were fixed in the phase 1 pull request (spec 005, PI-17; GAP-46
  and GAP-47): `text_protocol_history` writes each exchange in Core's text protocol before any
  template runs, and the engine closes a call's block at its end.
  `git grep -n 'text_protocol_history' -- $C/clients/vllm_raw_stream.py`;
  `git grep -n 'def text_protocol_history' -- $C/clients/renderers/tool_history.py`.
- **E38** (found while building phase 2a, on `dev` at `4e4250b`) The sandbox's erasure drain and the
  Code Interpreter's workspace sweeps run only while the sandbox's process namespace holds nothing
  but its supervisor and its worker (`namespace_idle`): any other process blocks them. A coding
  session is such a process for as long as it lives. The drain now closes the owner's sessions
  first and then runs beside the other owners' sessions only, whose sandboxes mount nothing of
  the owner's; the Code Interpreter's sweeps still wait while any session lives, as they already
  wait for a Computer shell (tasks T053).
  `git grep -n 'def namespace_idle' -- apps/core/src/api/sandbox/services/account_drain.py`;
  `git grep -n 'namespace_idle()' -- apps/core/src/api/sandbox/services/run_workspaces.py`.
- **E39** (phase 2a, on `dev` at `4e4250b`) The shipped compose files give the sandbox service one
  volume, for its logs: the Code Interpreter's run workspaces live on the container's own
  filesystem. Coding workspaces do the same by default (`CODING_WORKSPACE_ROOT`,
  `/app/coding_workspaces`), so a recreated sandbox container loses them before their retention
  ends; a deployment that wants them to survive mounts a volume there (tasks T054). Resolved by D42:
  the shipped compose files mount one.
  `git grep -n -A 12 '^  sandbox:' -- packages/platform/docker-compose.yml`.
- **E40** (phase 2a) The Files service stores only the extensions of `projectdavid_common`'s list,
  which has no `.diff` or `.patch`: a diff export is stored as `workspace-<thread id>.diff.txt`
  (plain text) and an archive as `workspace-<thread id>.tar.gz`.
  `git grep -n '".txt"' -- packages/common/src/projectdavid_common/constants/mime_types.py`.
- **E41** (phase 2a) Core's engine routes by its own list of platform tool types
  (`constants/platform.py`), not the shared one of E30; both gain `coding`. Core's requirements pin
  `projectdavid-common` (0.83.0 on `dev`), so the shared list reaches Core's image with the next
  release of the package that the pin takes, and nothing of the coding tool waits for it.
  `git grep -n 'PLATFORM_TOOLS' -- $C/orchestration/engine/orchestrator_core.py`;
  `git grep -n 'projectdavid-common==' -- apps/core/api_unhashed_reqs.txt`.
- **E42** (phase 2a) A stream with strict native tool calls refuses a reply whose tool calls end
  without a `tool_calls` finish, a reply cut off at its completion budget included: the managed
  transport's native-only workers and the Bonsai mode of the default worker raise before the engine
  sees the calls, and the Run fails, as any Run does on that path. No call of such a reply runs, so
  INV-COD-11's first clause holds there; its fixed text for the model, which asks for smaller steps,
  reaches the model only on the other paths (tasks T055).
  `git grep -n 'ended without tool_calls finish' -- $C/clients/delta_normalizer.py`.
- **E43** (phase 2a) The Files service hands Core a stored file as one in-memory buffer
  (`get_file_as_object` returns a `BytesIO`), so Core holds an archive that it imports into a
  workspace in memory while it streams it to the sandbox: at most `CODING_WORKSPACE_BYTES` (1 GiB
  by default), which Core checks against the file's recorded size before it reads it (tasks T056).
  `git grep -n 'def get_file_as_object' -- packages/services/src/projectdavid_services/services/file_service.py`.
- **E44** (phase 2a, found by the kill list's pre-flight when it ran under `nohup`) An ignored
  signal stays ignored across exec. The Python that runs the guest helper ignores a broken pipe
  itself, and it inherits whatever the process that started it ignored, so a session's shell and
  every command in it ignored a broken pipe (`yes | head` reported a write error instead of
  ending), and under a service that ignores the hang-up a background job outlived the terminal's
  hang-up when its session closed, where the runtime does not end the whole sandbox with its first
  process (gVisor does). The helper now starts the shell with every signal at its default and none
  blocked (`default_signals`), proved under PI-16 with the hang-up ignored (M-PI16-05).
  `git grep -n 'def default_signals' -- apps/core/src/api/sandbox/services/coding/helper.py`.
- **E45** (phase 2b, on `dev` at `4e4250b`) The launcher keeps the compose file that it copied at
  the first start, and its reconciliation (`runtime_reconcile.reconcile_compose`) adds what a newer
  package defines in a generated overlay: new services, volumes, networks and environment names. It
  never adds an item to another list of an existing service (a mount, a port, a capability), on
  purpose, since that could change a service's security. So an upgraded stack gets the
  `coding-egress` service, its volumes and network and the sandbox's `CODING_EGRESS_RUN_DIR`, but not
  the sandbox's `coding_egress` mount, nor the `coding_workspaces` mount of phase 2a: its sessions
  have no network (they fail closed) and its workspaces stay in the container until the operator
  adds the two lines (clients-and-self-hosting.md, section 4).
  `git grep -n 'List merges other than' -- packages/platform/projectdavid_platform/runtime_reconcile.py`.
- **E46** (phase 2b, measured with the real runtime) Python's own client (`urllib`, `http.client`)
  opens a proxy tunnel with `CONNECT host:443 HTTP/1.0`, while pip and git send HTTP/1.1. The proxy
  takes both (h11, the HTTP library that it uses, reads either), and the forwarding proof of
  INV-COD-16 opens a tunnel each way.
  `git grep -n 'HTTP/1.0' -- tests/invariants/test_coding_egress.py`.
- **E47** (phase 2b, found by the CI job `image` with the real internet) A lookup in the proxy's
  container can fail for a moment: after the sessions, the job's single `getaddrinfo` of
  `pypi.org` failed in one run and needed a second try a second later in the next, while the
  sessions' own downloads had resolved their names. Principle VI raised the same error for a name
  that does not resolve as for an address that it refuses, so the proxy answered such a failure
  `403 This destination is not permitted.`, which pip does not retry, and an install would have
  failed on a resolver's hiccup. Principle VI now raises `DestinationUnresolved`, a kind of its
  error that every existing caller still catches, and the proxy answers a lookup that fails or does
  not end within 10 seconds with the 502 of a host that cannot be reached, pins nothing, and
  resolves the name again on the next request (INV-COD-15 restated, M-COD15-14 to M-COD15-17).
  `git grep -n 'class DestinationUnresolved' -- apps/core/src/api/entities_api/services/outbound_network_policy.py`.

## 3. Outside facts (read 2026-12-17)

- **O1** OpenHands software agent SDK, MIT (`LICENSE` of
  [OpenHands/software-agent-sdk](https://github.com/OpenHands/software-agent-sdk)). Its `terminal`
  tool keeps one shell session, takes `command`, `is_input`, `timeout` and `reset`, returns control
  after 30 seconds without new output (`NO_CHANGE_TIMEOUT_SECONDS`) and caps output at 30,000
  characters (`MAX_CMD_OUTPUT_SIZE`, both in `openhands-tools/openhands/tools/terminal/constants.py`).
  Its `file_editor` tool has `view`, `create`, `str_replace`, `insert` and `undo_edit` on absolute
  paths; `str_replace` needs a text that occurs exactly once and `create` does not overwrite. Its
  `LLMSummarizingCondenser` keeps a head and a tail and summarises the middle (defaults
  `max_size` 240 and `keep_first` 2; the SDK's default condenser uses 80 and 4).
- **O2** OpenHands sends message text as a list of parts when native function calling, prompt
  caching or vision is on (`to_chat_dict` in `openhands-sdk/openhands/sdk/llm/message.py`).
- **O3** The OpenHands application repository ([OpenHands/OpenHands](https://github.com/OpenHands/OpenHands))
  is MIT; its README places its `enterprise/` directory under a separate licence. Nothing here is
  taken from that directory.
- **O4** OpenHands reaches models through LiteLLM, which calls an OpenAI-compatible service given a
  model with the `openai/` prefix, a base URL and an API key
  ([LiteLLM, OpenAI-compatible endpoints](https://docs.litellm.ai/docs/providers/openai_compatible)).
- **O5** "The Complexity Trap: Simple Observation Masking Is as Efficient as LLM Summarization for
  Agent Context Management" (arXiv:2508.21433): on SWE-bench Verified with SWE-agent, masking old
  observations halved the cost of keeping everything and matched, sometimes slightly exceeded, the
  solve rate of LLM summarisation, across the models it tried (Qwen3-Coder 480B among them); a
  hybrid reduced cost by a further 7% and 11% compared with masking alone and summarisation alone.
- **O6** The Claude Agent SDK is governed by Anthropic's Commercial Terms of Service, except
  components whose own `LICENSE` says otherwise
  ([overview](https://code.claude.com/docs/en/agent-sdk/overview)). Its permission modes (`default`,
  `acceptEdits`, `bypassPermissions`, `plan`, and others) and its order of evaluation (hooks, deny
  rules, ask rules, the mode, allow rules, then the application's callback) are documented in
  [permissions](https://code.claude.com/docs/en/agent-sdk/permissions); subagents, hooks and sessions
  are documented beside them. Only patterns are borrowed; no code is copied.
- **O7** OpenCode, MIT (`LICENSE` of [anomalyco/opencode](https://github.com/anomalyco/opencode)),
  has two primary agents switched with Tab: Build, with all tools, and Plan, restricted, whose file
  edits and shell commands ask for approval by default ([agents](https://opencode.ai/docs/agents)).
- **O8** Qwen3 Coder Next on Bedrock: a 256K-token context window and 16K output tokens, launched
  2026-02-04 ([AWS model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-qwen-qwen3-coder-next.html)).
  Its technical report (arXiv:2603.00729) describes 80B parameters with about 3B active and reports
  70.6 on SWE-bench Verified with SWE-Agent; a hosting provider's model page reports 74.2 with the
  same scaffold ([together.ai](https://together.ai/models/qwen3-coder-next)). Published figures
  depend on the setup, which is why phase 4 measures both arms on one setup.
- **O9** GPT-OSS 120B on Bedrock: a 128K-token context window and 16K output tokens
  ([AWS model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-oss-120b.html)).
  Core caps it at 16,000 (E7).
- **O10** No public model card for Ergo 1.0 was found on 2026-12-17; its window has to come from
  the provider (M8). The provider's card and its guide for coding tools were found on 2026-12-18
  (O18).
- **O11** The SWE-bench harness, MIT ([SWE-bench/SWE-bench](https://github.com/SWE-bench/SWE-bench)),
  grades predictions in Docker with
  `python -m swebench.harness.run_evaluation --dataset_name princeton-nlp/SWE-bench_Verified --predictions_path <file> --max_workers <n> --run_id <id>`;
  it recommends an x86_64 machine with at least 120 GB of free disk, 16 GB of memory and 8 cores;
  predictions are JSON lines with `instance_id`, `model_name_or_path` and `model_patch`;
  `--predictions_path gold` checks the setup.
- **O12** The official OpenAI Python client retries 408, 409, 429 and every status from 500, and
  obeys an `x-should-retry` header (`_should_retry` in `src/openai/_base_client.py` of
  [openai/openai-python](https://github.com/openai/openai-python)).
- **O13** Claude Code's cloud environments ([cloud environments](https://code.claude.com/docs/en/cloud-environments))
  set one network access level per environment: None (no outbound access through the session's
  network), Limited (a default allowlist of package registries, GitHub and cloud SDKs, plus the
  domains listed, where a leading `*.` matches every subdomain) or Full (any domain). Outbound
  traffic passes an HTTP/HTTPS proxy that is there "for security and abuse prevention purposes",
  and a blocked host shows `CONNECT tunnel failed, response 403`. GitHub traffic goes through a
  separate proxy that keeps the real credential outside the session's VM and rejects branch
  deletions and pushes of anything but a branch; a network secret is stored outside the VM and added
  by the proxy to requests for the hosts listed, after each request leaves the VM. The default list
  includes wildcards such as `*.amazonaws.com` and `*.googleapis.com`. The resource ceilings are
  about 4 vCPUs, 16 GB of memory and 30 GB of disk.
- **O14** gVisor's `runsc` flag `--host-uds` "controls permission to access host Unix-domain
  sockets", with the values `none`, `open`, `create` and `all`, default `none`
  (`runsc/config/flags.go` of [google/gvisor](https://github.com/google/gvisor)).
- **O15** The Agent Client Protocol "standardizes communication between code editors (...) and
  coding agents"; its schema describes JSON-RPC messages, its stable protocol version is 1, and its
  repository is under the Apache 2.0 licence (`README.md` and `LICENSE` of
  [agentclientprotocol/agent-client-protocol](https://github.com/agentclientprotocol/agent-client-protocol)).
  Its agent methods include `session/new`, `session/prompt`, `session/set_mode` and
  `session/cancel`; its client methods include `session/update`, `session/request_permission`,
  `fs/read_text_file` and `fs/write_text_file`; a tool call's content can be text, a diff (`path`,
  `oldText`, `newText`) or a terminal (`schema/v1/meta.json` and `schema/v1/schema.json` of that
  repository). Its Python SDK is the `agent-client-protocol` package, Apache 2.0, and says that v2
  of the protocol is in preview ([agentclientprotocol/python-sdk](https://github.com/agentclientprotocol/python-sdk)).
- **O16** Editor support for ACP (articles of 2025 and 2026, read 2026-12-17): Zed made it and runs
  agents natively; JetBrains co-develops it and brings native support to its IDEs; Neovim and Emacs
  have it through plugins; VS Code has no native support (its agent mode is built on MCP), but
  community ACP client extensions exist on the VS Code Marketplace and on Open VSX
  ([Zed: JetBrains on ACP](https://zed.dev/blog/jetbrains-on-acp),
  [The Register, 2025-10-07](https://www.theregister.com/2025/10/07/jetbrains_acp_vs_code/),
  [ACP Client for VS Code](https://marketplace.visualstudio.com/items?itemName=formulahendry.acp-client)).
- **O17** Cursor and Windsurf, both built from VS Code, install extensions from the Open VSX
  registry, not from Microsoft's Marketplace ([Cursor: extensions](https://cursor.com/help/customization/extensions.md),
  [Windsurf: plugins](https://docs.windsurf.com/windsurf/recommended-plugins)).
- **O18** (read 2026-12-18) The context window and the output limit of each managed model in the
  provider's documentation. Ergo 1.0: a 1M-token window and 128K output tokens
  ([model card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html));
  the provider's guide for coding tools sets the exact window, 1,048,568, for OpenCode
  (`limit.context`), Codex (`model_context_window`) and Claude Code
  (`CLAUDE_CODE_MAX_CONTEXT_TOKENS`)
  ([coding tools](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0-coding-tools.html)).
  GPT-OSS 120B and 20B: 128,000 and 16K output (O9;
  [OpenAI models](https://docs.aws.amazon.com/bedrock/latest/userguide/model-parameters-openai.html),
  [20B card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-oss-20b.html)).
  Kimi K3 and K3.1: 1M, with no output limit given
  ([K3](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-moonshot-ai-kimi-k3.html),
  [K3.1](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-moonshot-ai-kimi-k3-1-highspeed.html)).
  Qwen3 Next 80B A3B: 256K and 8K
  ([card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-qwen-qwen3-next-80b-a3b.html)).
  Qwen3 Coder Next: 256K and 16K (O8). Qwen3 VL 235B A22B, the private vision model: 256K and 8K
  ([card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-qwen-qwen3-vl-235b-a22b.html)).
  The registry states each window as written, and a rounded one as its lower bound (256K as
  256,000, 1M as 1,000,000): a window stated too small makes a client condense a little early,
  while one stated too large lets it send an input that the provider refuses. Qwen3 Coder
  Next's is the limit that its endpoint reported instead (O22).
- **O19** (read 2026-12-18) `stop` is documented for GPT-OSS only: the provider's page for the
  OpenAI models says that a Chat Completions request carries the fields of OpenAI's Create chat
  completion, and maps `stop` to Converse's `stopSequences` (O18, OpenAI models). The page for
  the Chat Completions API lists no parameters and refers to OpenAI's documentation
  ([Chat Completions](https://docs.aws.amazon.com/bedrock/latest/userguide/inference-chat-completions.html)).
  Nothing found says whether Ergo 1.0, Kimi or the Qwen models honour it; O22 measured it.
- **O20** (read 2026-12-18) An input longer than the window: the provider documents the error
  only for InvokeModel, a `ValidationException` saying that the input is too long for the
  requested model
  ([knowledge center](https://repost.aws/knowledge-center/bedrock-validation-exception-errors)).
  Nothing found says what its OpenAI-compatible endpoint, which the managed transport calls,
  answers; O22 measured it for Qwen3 Coder Next. A refusal that the transport does not recognise
  gets 502 `upstream_error`, which the official OpenAI client retries (E36, O12).
- **O21** (read 2026-12-18) Reasoning on the managed models. Ergo 1.0 reasons at a fixed effort:
  the values `low` to `max` are accepted and change nothing, `none` is refused with 400, and an
  output limit under 8,192 tokens can end in an empty answer with finish `length`, because the
  reasoning uses the limit first (O18, coding tools). Kimi K3 and K3.1 take the efforts `none` to
  `max`, `max` by default, and their Chat Completions answers carry no reasoning (O18, Kimi
  cards), so the route has no `reasoning_content` to return for them (M9).
- **O22** (measured on 2026-12-18 on Bedrock's OpenAI-compatible endpoint, five requests) With
  `"stop": ["7"]` and the prompt "Write the numbers from 1 to 20, separated by commas and
  spaces, and nothing else.", Qwen3 Next 80B A3B and Qwen3 Coder Next answered
  "1, 2, 3, 4, 5, 6, " with finish `stop`, and so did Kimi K3.1 with reasoning effort `none`
  (67 completion tokens counted). Ergo 1.0, allowed 8,192 completion tokens, answered nothing
  with finish `stop`, its 49 completion tokens all reasoning: the sequence most likely matched
  inside its hidden reasoning (no request without `stop` was made). Kimi with reasoning on, Kimi
  K3, Qwen3 VL and GPT-OSS were not tried. About 300,000 tokens of input to Qwen3 Coder Next got
  a 400 whose error is `invalid_request_error` with the code `validation_error` and no
  parameter; its message says that the model's maximum context length is 262,144 tokens and
  counts the requested output tokens with the input. It came before any reply, with no usage.
  The transport did not recognise that refusal (E36), so the route answered it 502
  `upstream_error` and the hold waited for reconciliation, until the decision of the same day
  (M8). The other models' answer to an over-long input was not tried.
- **O23** (measured on 2026-12-19 with OpenHands 1.57.0, its agent SDK 1.73.1, against phase 1 on
  a local Core with a stand-in for the managed endpoint and Ollama 0.20.2 with Qwen3 4B Instruct
  2507) OpenHands sends `prompt_cache_key` (its conversation id) with every request to an `openai/`
  model, because LiteLLM lists it as an OpenAI parameter; it also sends a `max_completion_tokens`
  of its own choice (16,384 for the Ollama model, 16,000 for Qwen3 Coder Next),
  `stream_options.include_usage`, 23 tools in its default configuration, a first prompt of 12,918
  tokens, and `reasoning_effort` not at all for a model it does not know. The route
  refused `prompt_cache_key` as an unknown parameter, so every request failed with 400 and
  OpenHands stopped at once with a configuration error. `prompt_cache_retention` (sent by the SDK
  only to models it knows to accept it) and `safety_identifier` are the other hints that replace
  `user` in OpenAI's API. Ollama's chat API (`/api/chat`) types a call's arguments as an object
  (`api.ToolCallFunctionArguments`) and answered the route's string arguments with 400 ("Value
  looks like object, but can't find closing '}' symbol"), so the route's local source answered
  502 to every request that carried a tool exchange; Ollama's own OpenAI-compatible endpoint
  parses the string into an object, refuses arguments that are not a JSON object ("invalid tool
  call arguments"), keeps each call's id and gives each result the `tool_name` of the call it
  answers (`openai/openai.go`, `FromChatRequest`). With `prompt_cache_key` accepted, OpenHands
  completed a task through the route on the managed source: it found and fixed a failing test in a
  small repository with nine tool calls (shell, file editor, `python -m pytest`, finish), and each of
  its ten calls was admitted and settled once, with nothing left on hold. Its first prompt, 12,918
  tokens, took 28 minutes on the CPU model behind the stand-in, and the later turns 75 to 332
  seconds. Stopped five seconds into a call, OpenHands closed its connection; the call ran to its
  end and settled for the whole reply (D38). With the fix of D43, the same conversation, switched to
  the Ollama model of the `local` source, sent its whole history (nine tool calls and their
  results) through `/api/chat`, made a new tool call and answered; an HTTP probe of both faults was
  answered 400 `unknown_parameter` and 502 by the code before the fix and 200 after it, and
  arguments that are not a JSON object 400 `invalid_value` naming `messages`.

## 4. Decisions

- **D1 Build on Core's loop, harness and authorisation; use OpenHands from outside.** The coding
  agent is Core's engine (`OrchestratorCore.process_conversation`) with coding tools, inside the
  harness of spec 014. OpenHands is used as an external client of the route (phase 1) and as the
  baseline of the evaluation (phase 4). Why: the loop already has the lease, the fence, the record,
  checkpoints, cancellation and billing that a hosted agent needs; an embedded second loop would
  bypass all of them. Alternative: run the OpenHands SDK inside Core as the loop (the fastest path,
  section 9).
- **D2 The route comes first.** It is independent of phases 2 to 4, useful alone (managed models in
  the tools owners already use) and the instrument of phase 4.
- **D3 Chat Completions only.** It is what OpenHands (through LiteLLM), OpenCode, Aider and most
  agents speak. The Responses API and the Anthropic Messages API are later adapters over the same
  core.
- **D4 Managed public models only.** The route sells managed inference; tenant provider keys on the
  route would add a second credential path for no new capability (M1). On a self-hosted deployment
  the operator may add its own sources (D31).
- **D5 A bearer key on the two route groups only, through the one key check.** OpenAI clients send
  `Authorization: Bearer`; accepting it everywhere would change every route's surface. When both
  headers are sent they must name the same key, so a proxy cannot smuggle a second identity.
- **D6 Stateless, and no tool is run.** The caller owns its loop and its tools; the route returns
  tool calls. No Thread, Message, Run or Action is created, so the route adds no state to Core.
- **D7 Fail closed on the request.** Unknown parameters and parameters the managed transport cannot
  honour (`n` above 1, `logprobs`, JSON response formats, `stop` for a model that does not honour it
  (M8), legacy `functions`) are refused with 400 naming the parameter. Sampling controls
  (`temperature`, `top_p`, the penalties, `seed`) are accepted and not applied, because the managed
  transport keeps each model's verified provider default (E5), and they are named in a response
  header so that nothing is silently dropped. Text parts are joined because OpenHands sends them
  (O2) and the transport refuses lists (E5).
- **D8 Insufficient credit is 402, not 429.** OpenAI's own service uses 429 with the type
  `insufficient_quota`, but the official client retries 429 (O12), so an agent out of credit would
  retry until its budget of retries is spent. 402 keeps OpenAI's error type and code and is not
  retried (M2).
- **D9 `[DONE]` only after settlement.** The stream ends with `[DONE]` only when the transport's
  terminal marker arrives (E5); otherwise with an OpenAI error frame. SSE comment lines keep idle
  connections open.
- **D10 The model's cap is the default completion budget, and the registry gains a context
  window.** Agents need both numbers to size their own condensation; `GET /v1/models` shows them.
- **D11 A per-owner limit on completions in flight.** Core has no limiter (E19); without one, one
  key could hold many admissions and provider streams at once. A Redis counter per owner (Redis is
  already a Core dependency) is enough; a rate limit per minute is not proposed.
- **D12 OpenHands' tool shapes and names: `terminal` and `file_editor`.** They are proven, documented
  and familiar to models trained on agent trajectories. Search (`rg`, `grep`) and git run through the
  terminal; the environment image adds `ripgrep` (E16). Risk: a consumer function with one of these
  names would be refused by the platform tool gate (E9) once the names are platform names; a
  read-only audit of existing Assistants comes before activation (M3, R1).
- **D13 Activation is a declared tool with an explicit mode.** `{"type": "coding", "mode": "plan"}`
  or `"build"`; no default mode; Agent Mode is required, because the session's life is bound to the
  harness's attempt (D15). The Run's snapshot (E10) decides.
- **D14 The workspace belongs to the thread.** A coding task spans several user messages, each a
  Run; a per-Run workspace (as E13) would lose the work between them. Plan and build Runs on one
  thread share the workspace, which gives OpenCode's plan and build split (O7) without a mode switch
  inside a Run.
- **D15 One session sandbox per attempt.** A persistent shell is what coding agents need (O1):
  working directory, environment and background processes survive between calls. The session is a
  gVisor sandbox started on the attempt's first coding call and closed when the attempt ends, is
  superseded or is cancelled, and on idle and lifetime limits. Every call is admitted only while its
  attempt is current (E14, E21). This changes principle IX's unit of disposal from one execution to
  one attempt for coding sessions (plan.md, proposed amendment). Alternative: a sandbox per command
  with the working directory and environment emulated (section 9).
- **D16 The guest does every path operation.** Import (archive extraction), editing, search and the
  diff run inside a sandbox; the host stores the baseline and the undo history and never opens a
  path that the guest controls, so a symbolic link made in the guest cannot reach the host.
- **D17 Network is off by default; an owner can turn on an allow-list, reached through the
  platform's egress proxy only (decided on 2026-12-17, M4).** A session sees the read-only toolset of
  an environment image that the operator allow-lists and prepares in advance (by default a coding
  toolset; for phase 4, the SWE-bench instance images). Its Run's declaration may add
  `"network": "allowlist"`: the session then downloads over HTTPS from the operator's default list
  of package registries and git hosts, plus up to 20 exact host names of the owner, through the
  egress proxy and nothing else (contracts/egress-and-abuse.md). The levels follow Claude Code's
  cloud environments (None and Limited, O13) without its Full level, because unrestricted egress
  on a service that any owner with credit can use is what mining pools, scans and floods need.
  This replaces the first proposal (no network until a policy-gated mirror): an allow-list gives
  installs and clones now, and a mirror can later be a cache behind the same proxy. It is built as
  phase 2b, after the sessions of phase 2a, and needs the second step of the amendment of
  principles IX and VI (plan.md).
- **D18 Results are exported, not pushed.** The owner exports a diff against the baseline, or an
  archive, as a file of the owner. The platform holds no git credential and pushes nothing; pushing
  is the client's business.
- **D19 Condensation masks first and summarises second, for coding Runs only.** Masking is
  deterministic, free and as good as summarisation on the evidence (O5); a summary is made only when
  masking is not enough, is billed to the Run's owner, is stored as a thread message and is trusted
  only when the engine's ledger event records it. Ordinary Runs keep the legacy truncation (PG-01,
  M11).
- **D20 A cut-off tool call is never executed.** A reply that ended at its completion budget may hold
  an incomplete call; executing a truncated `create` writes half a file.
- **D21 Coding Runs ask for the model's completion cap when the Assistant leaves it unset.** 2,048
  tokens (E8) is too small to create a file.
- **D22 The evaluation is paired and graded offline.** Both arms use the same instance lists, model,
  completion cap, budgets and task text; the official harness grades; tokens come from the usage
  ledger and from the arm's own metrics, and cost is computed with a price table that the operator
  supplies at evaluation time (Core holds no monetary rates, E7).
- **D23 This change is the design only, numbered 016.** The constitution's governance asks that an
  amendment update the constitution, the catalogue, the tests and the kill list together, which only
  the change that builds a phase can do; so nothing outside this folder changes now. Number 015 is
  used by the execution-authority work that is in review.
- **D24 The guest keeps no network; one host socket per session leads to the proxy.** A session
  keeps `--network=none` (E11, E24) and gets one host socket, mounted alone, that it can reach
  because gVisor starts that session with `--host-uds=open` (O14); a relay on the guest's loopback
  serves the usual proxy variables. Why: there is no raw IP, UDP, ICMP or DNS left to filter, and a
  connection's session is known from its socket, not from anything the guest says. Alternative:
  gVisor's network stack with firewall rules on the host (section 9).
- **D25 The proxy ends the guest's TLS with a certificate of a deployment CA.** Only so can it hold
  a request to downloads (methods, no body but git's fetch negotiation, no push), refuse credentials
  and check that `Host` is the allowed name. The certificate is given to guests only; the key stays
  in the proxy. Alternative: an allow-list of tunnels only (section 9).
- **D26 The proxy is a container of its own that reuses Core's outbound policy.** Principle VI's
  policy and the web reader's pinning exist in Core (E22) but not in the sandbox image (E23). A
  container of its own can carry them, and its network can have no route to the platform's
  services, so a fault in the proxy reaches nothing of the platform.
- **D27 A narrower default list than Claude Code's, and exact names only for owners.** Package
  registries and git hosts, written as exact names, without the cloud-storage and site-hosting
  wildcards of Claude Code's default list (O13), because a host whose access logs anyone can read
  turns a download's URL into a channel out (R8). Owners add exact names only; IP literals,
  single-label names and the operator's deny list are refused; the list is checked before a name is
  resolved.
- **D28 Compute is bounded and recorded for every session, network or not.** Two CPUs, a CPU-time
  budget measured on the host (the runtime's CPU limit today is per process, E24), the session
  limits of D15, and the session's totals (requests, bytes, CPU seconds) in its closing event.
  Mining is a compute abuse first; compute and egress are metered per session and charged once
  the billing service has a rate for them (M14).
- **D29 Clients drive the coding agent through the SDK and the routes that exist.** A CLI, a UI or
  an editor uses an Assistant with the coding tool, threads, files, Runs and their stream, plus a
  new `workspaces` client (E27). No second client protocol is added
  (contracts/clients-and-self-hosting.md).
- **D30 Coding calls reach a client as frames of the Run's stream.** Four new frame types
  (`coding_call`, `coding_output`, `coding_edit`, `coding_result`) beside those of the code
  interpreter and the shell (E26), typed by the SDK, capped like the model's view, sent only to the
  stream of the request that drives the Run and never stored. Alternative: a live terminal
  connection like the computer tool's (section 9).
- **D31 The route's sources: managed by default; a self-hosted deployment may add its own open
  models** (decided on 2026-12-17, M15). The operator may turn on `local`: the open models that the
  deployment serves itself through OpenAI-compatible servers, as its own models are served today:
  base models downloaded from Hugging Face with an active vLLM deployment, its fine-tuned models
  (each only to its owner, D37), and models of its own vLLM or Ollama servers that the operator
  lists (E28, E33). Those calls go only to the deployment's own inference, are recorded and are
  never billed by the platform. Provider keys are not a source of the route: an agent that brings a
  provider key can call that provider directly (M1). The hosted platform keeps `managed` alone.
- **D32 Windows and completion caps for models outside the managed registry** come from the
  deployment's record when the model has one (`max_model_len`, E33) and otherwise from one operator
  map (`MODEL_LIMITS`), which also gives completion caps (4,096 when it names none, the stateless
  mode's cap today, E3). The route, the completion budget of coding Runs and condensation all read
  them, so that self-hosted models are not second-class.
- **D33 The self-host stack carries the coding agent.** The env example documents its settings;
  phase 2b adds the egress proxy on a network of its own (the stack's services share one network
  today, E29), a socket volume shared with the sandbox, and CA files that the launcher creates.
- **D34 A reference CLI is a later phase; editors come after it.** The CLI is a thin layer over the
  SDK: it packs the current repository, streams the events and applies the exported diff to the
  local checkout only after the user confirms; it never commits or pushes. What comes after it for
  editors is D35.
- **D35 After the CLI, editors come through an ACP mode of the same CLI** (`projectdavid-code --acp`;
  decided on 2026-12-17, M16, which the maintainer left to this design). It is a small Python layer
  over the CLI, with no new language, build or extension registry; it reaches Zed and JetBrains IDEs
  natively, Neovim and Emacs through plugins, and VS Code, Cursor and Windsurf through the ACP client
  extensions (O16, O17). ACP's tool-call updates carry the coding frames (a command and its output,
  an edit as a diff), plan and build map to session modes, and the editor's permission request and
  file writes apply the diff only after the user accepts (O15). It pins ACP v1, the stable version.
  A VS Code extension over the CLI's event stream follows only if VS Code, Cursor and Windsurf users
  need more than the ACP clients give; tools that run on the user's machine stay out (section 9).
- **D36 A coding Run uses any model of the Run path that has a tool loop**: a managed model (billed
  from the owner's credit by the managed transport), a provider's model with the owner's own key, or,
  on a self-hosted Core, the deployment's own models (E32, E33). A Run that declares the coding tool
  with a chat-only route (today the direct DeepSeek Flash route, E32) is refused when its stream is
  requested, with a fixed text, instead of running as plain chat.
- **D37 One owner check for fine-tuned models, in the resolver that the route and the Run path
  share.** A fine-tuned model is resolved only for its owner, and another owner gets the answer of an
  unknown model. The route needs it for its `local` source, and the Run path lacks it today (E34,
  PG-02), so phase 1 adds it once for both instead of a second check at the route.
- **D38 A managed call that its reader leaves runs to its end and settles (decided on
  2026-12-18).** Until then a call was read in its reader's task: a client that left the route
  before the final usage, a Run stopped while the model answered, a page left or a turn that ended
  without reading on closed the provider stream, the attempt ended `cancelled` or `closed`, and
  its hold stayed on the owner's credit with no final usage to settle it. Each managed call now
  runs in a task of its own that its readers only wait on: whoever leaves, the call reaches its
  end, its final usage is recorded and its hold settles (or is released on a confirmed invalid
  request), so the owner pays for the whole reply within its budget and no credit stays locked.
  The Run itself is still cancelled at once (E31); only the model call in progress finishes. On
  the route, a call that nobody reads keeps the owner's in-flight slot until it ends (INV-INF-09,
  INV-INF-14). Alternative considered: keep cancelling and leave the hold to a reconciliation;
  refused, since it locks the owner's credit for a reply the provider may have finished.
- **D39 Account erasure waits for a call that outlives its caller (decided on 2026-12-18, in the
  review of phase 1).** Once a call runs on without its reader (D38), the request that started it
  can end while the provider still answers. Erasure waited for the account's requests in progress
  and its Runs, not for its attempts, and the end of an attempt took the same fence as new work, so
  an erasure in that window deleted the call's attempt with the account and refused its end: the
  usage was never recorded and the billing service had nothing to settle the hold from (GAP-50).
  Now erasure deletes nothing while an attempt of the account is reserved or streaming, in any
  process, nor while a managed call of the account still runs in the erasing process, until its end
  is recorded and its request to settle has returned; the end of an attempt admitted before the
  quarantine is recorded while the erasure is pending; and the attempt of a call whose process died
  is closed by an operator with proof that it cannot run
  (`python -m src.api.entities_api.daemons.recover_inference_attempts`), never because of its age
  (PI-18, constitution 1.8.0, principle II). Core serves an attempt's record only to a key of its
  owner, and the quarantine revokes every key, so a billing service that holds credit for an account
  settles or releases it before it asks Core to erase the account; an erasure started in Core alone
  leaves such holds to the service's own reconciliation. The billing service's own release of a hold
  is its rule, not Core's; what Core guarantees it is that a record which has ended never changes, so
  a release decided on an ended record cannot race with a late settlement. Alternative considered:
  let erasure cancel the account's calls and delete at once; refused, since it loses the usage of a
  reply the provider may have finished and leaves a hold that nothing can settle.
- **D40 The context `coding` keeps the ids that the design gave it (decided while building phase
  2a, 2026-12-19).** The rules of phase 2a are catalogued as INV-COD-01 to 11, INV-COD-18 and PI-16,
  and INV-COD-12 to 17 stay with phases 3 and 2b, whose tasks (T031, T041) and contracts already
  name them. The constitution's rule that a new invariant takes the next number of its context is
  met for the context's first block; each later phase takes the ids that the design reserved for
  it. Alternative considered: renumber 18 as 12 and shift the others; refused, since every
  contract, task and requirement of this spec names the design's ids.
- **D41 An erasure drain runs beside other owners' coding sessions (phase 2a, 2026-12-19).** The
  drain closes the owner's sessions (reason `erasure`) and then removes the owner's directories,
  the coding workspaces included, while the processes of other owners' live sessions run (E38).
  Core admits no coding call of an owner under erasure (INV-COD-04), and a call that was admitted
  before keeps the sandbox busy, which blocks the drain as before. Alternative considered: close
  every session on the host before any drain; refused, since one owner's erasure would end every
  other owner's work.
- **D42 The shipped compose files keep the workspaces on a volume (phase 2a, 2026-12-19, tasks
  T054).** Every compose file that the platform ships, and the generated one, mounts the named
  volume `coding_workspaces` at `/app/coding_workspaces` in the sandbox service and in no other
  service, so a workspace outlives a recreated container until its retention ends, as principle
  IX and the contract promise (E39). The image makes the directory, owned by the service user with
  mode 0700: a new volume takes the owner and mode of the image's directory, and without it the
  volume is root's and the service cannot write to it (measured on Docker Engine 29.9.3, with a
  probe image and a control). The workspaces then stay on the host's disk across upgrades, bounded
  by the same retention and size as before and removed by the same deletion and erasure (they also
  go when the operator removes the stack's volumes, as the launcher's `--clear-volumes` does).
  Alternatives considered: leave the choice to each deployment (the shipped stack would break its
  own retention at every upgrade); a bind mount of a host directory (the service user's id would
  have to own a host path that the stack does not create).
- **D43 The route takes OpenAI's prompt cache and safety hints and sends Ollama the exchange in
  its own shape (found while running T016 with OpenHands, 2026-12-19; the fix was chosen the same
  day).** `prompt_cache_key`, `prompt_cache_retention` and `safety_identifier` are accepted, not
  applied and named in `X-ProjectDavid-Ignored-Params`, as `user` is, since they are the hints that
  replace it (O23). The Ollama client turns each call's arguments into the object they encode and
  names each result after its call before it posts to `/api/chat`, for the route and the Run path
  alike, as `text_protocol_history` does for the prompts that Core writes itself (E37); arguments
  that do not encode a JSON object are refused before Ollama is called, with 400 `invalid_value`
  naming `messages` on the route, as Ollama's own endpoint refuses them. Alternatives considered:
  refuse the hints with 400, which leaves OpenHands unable to start a task; drop arguments that do
  not parse or send them as `{}`, which runs a call the model did not write.
- **D44 The egress proxy runs Core's code from Core's API image (phase 2b, 2026-12-19).** The proxy
  is `src/api/entities_api/egress`, started as `python -m src.api.entities_api.egress` by a service
  of its own (`coding-egress`) with its own user, capabilities, network, volumes and settings. Why:
  the outbound policy and the libraries that the proxy needs (h11, cryptography, certifi) are
  already in that image, pinned and scanned, and every release already builds, verifies and pins
  it; an image of its own would add a build, a publication and a pin to each release for the same
  code. The service gets only the proxy's settings and no credential, so the rest of the image's
  code has nothing to act on (INV-COD-14 checks the service in every compose file). Alternative
  considered: an image of its own (`apps/core/docker/coding_egress`, as plan.md first laid out),
  smaller but a second artefact for every release.
- **D45 The proxy creates the deployment's CA in its own volume (phase 2b).** On its first start
  with network on, the proxy creates the CA (an ECDSA P-256 key, a certificate for ten years) in
  the volume `coding_egress_ca`, which no other service mounts, and never replaces it; a CA with one
  file missing stops it instead. It reads the key before it gives up root; each name's certificate
  lasts seven days and is made again a day before its end. An operator may give its own CA, both
  files or neither. Why: written by the launcher, the key would sit in a host directory beside
  `.env`, and the deployments that do not use the launcher (the generated and the development
  compose files, a deployment's own) would each need a step of their own; created in the proxy's
  volume, the key never leaves the one container that uses it, and rotating it is removing that
  volume. Alternative considered: the launcher creates the files (as clients-and-self-hosting.md
  first proposed).
- **D46 The second wall is in the proxy's own network namespace, and the proxy resolves through
  public resolvers (phase 2b).** Before it serves, the proxy writes routing rules (`ip rule ...
  prohibit`, through netlink, so the image needs no network tool) that refuse every range that
  principle VI refuses, private, shared, link-local (the metadata service), multicast and reserved,
  checks that they refuse, and gives up root, every capability and any way back. Its names are
  resolved by Docker's resolver with public upstreams (1.1.1.1 and 8.8.8.8), because a host's own
  resolver is often a private address that the rules refuse, and a resolver inside a private network
  may answer a public name with an internal address. Why: rules on the host (as the design said)
  would have to be installed by each operator in the host's firewall, outside any compose file;
  rules in the container's namespace come with the service everywhere, and a rule is evaluated
  before the routing tables, so it covers the container's own network and gateway too. Alternatives
  considered: host firewall rules (not portable, not checkable from a compose file); an internal
  network with a separate forwarding container (one more service and the same rules).
- **D47 Every answered request counts against the request bound, and the bound is checked first
  (phase 2b).** The tunnel's `CONNECT` and every request inside it count, the refused ones too, and
  over the bound the log keeps one line a second with a count. Why: a guest that repeats a refused
  request must slow itself down and must not flood the log; counting only forwarded requests would
  leave refusals free. The connection bound answers the same 429, and the byte budget is checked
  before the address is resolved, so a spent session costs no lookup.
- **D48 A session whose network policy changes closes before its next call (phase 2b).** The
  EgressPolicy is computed at every admission from the Run's snapshot and the operator's settings
  as they are then; when it differs from the one the session opened with (a switch, an owner's
  permission or a list changed), the session closes with `network_changed` before the call runs, and
  the call opens a new session with the new policy. Why: a withdrawn permission or a denied host must
  reach a live session, not only the next one, and a session's socket and host list are fixed when it
  opens. The workspace is kept; the shell's state is lost, as with any closed session.

## 5. Relation to each bounded context

| Context (spec) | What the design uses | What changes when it is built |
|---|---|---|
| identity (002) | the key check, expiry, the erasure fence | INV-IAM-10: a bearer on the two route groups (phase 1) |
| conversation (003) | threads and messages | the workspace hangs off a thread; a summary is a message (phases 2, 3) |
| agent (004) | the Assistant's tools and Agent Mode | the `coding` tool type with its mode (phase 2) |
| runs (005) | the Run, its snapshot, the Action lifecycle | coding calls are Actions; PG-01 is registered here (phase 3) |
| ledger (006) | attempts, actors, events | content-free events for sessions and condensations (phases 2, 3) |
| accounting (007) | accounted attempts, the managed transport | INV-INF-08 to 14, a context window per model, the route's sources and the model limits map (phase 1); summary calls are accounted (phase 3) |
| tooling (009) | the platform tool gate; the outbound network policy (principle VI) | two platform function names (phase 2a); the egress proxy applies the outbound policy to a session's requests (phase 2b) |
| training (010) | base models, fine-tuned models and their vLLM deployments | the deployment's own open models become the route's `local` source; INV-TRN-03 adds the owner check on fine-tuned models, closing PG-02 (phase 1) |
| distribution (011) | the platform CLI that installs and runs a deployment (`packages/platform`) | the coding settings in the env example and the workspaces' volume (phase 2a); the egress proxy service, its network and its volumes (phase 2b) |
| sdk (012) | the client and its typed stream events | the `workspaces` client and four coding events (phase 2a); a CLI and its ACP mode later |
| sandbox (013) | the isolation seam, gVisor, limits, admission; since 2026-12-18 the computer shell runs through the same seam with no network (INV-SBX-10) and the sandbox container reaches only the API (INV-SBX-11) | a session launch kind with a terminal, beside the computer shell's (which has none), environment images, admission by attempt, a CPU-time budget (phase 2a); the session's egress socket (phase 2b), which the computer shell may share later (013 T028) |
| harness (014) | the attempt, the fence, no replay, the record | sessions closed with their attempt; PI-16 (phase 2) |
| authority (015, in review) | the registry of routed tools, read-only keys | the coding names join the registry; read-only keys refused by completions |

## 6. Assumptions made (no sign-off was waited for)

- The four phases are built in order, and each is one pull request into `dev` that catalogues its
  invariants, except phase 2, which is two (2a without network, then 2b with the allow-list).
- The managed billing service keeps its admission, settlement and rejection contract; the route
  adds no call to it.
- Bedrock's OpenAI-compatible endpoint accepts the message shapes that the Run path already sends
  (tool calls and tool results), which is what the Run path relies on today.
- gVisor can keep a sandbox alive with an interactive process for the length of an attempt; the
  memory cost per live session is not measured (R3).
- The SWE-bench instance images can serve as environment images: their repository directory
  becomes the workspace and their prepared Python environment stays read-only.
- gVisor lets a sandbox started with `--network=none` connect to a host socket mounted into it when
  `--host-uds=open` is set (O14); measured with the real runtime in phase 2b (2026-12-19): a session
  reaches its socket, and nothing else.
- The package tools in use honour the proxy variables and a CA bundle named by a variable (pip, npm,
  git, cargo and Go do); a tool that does not cannot connect at all, which fails closed. Measured in
  phase 2b for pip, git and Python's own client; npm, cargo and Go were not run.

## 7. Left to the maintainer

The review of this design on 2026-12-17 approved it and its phased plan. It accepted M2, M3, the
open parts of M4, M7, M10 and M14 as proposed, the maintainer took on the data of M8, and it
confirmed M15 and M16. M1, M5, M6, M9 and M11 to M13 stay open, each with its proposal, and
M17 was added while phase 1 was built.

- **M1** Whether tenant provider keys may use the route on the hosted platform (proposed: no; for
  self-hosted deployments, see M15).
- **M2** 402 or 429 for insufficient credit. Accepted on 2026-12-17: 402, as proposed (D8).
- **M3** The tool names. Accepted on 2026-12-17: OpenHands' names, `terminal` and `file_editor`
  (D12), activated only after the read-only audit of consumer functions that use them (R1); the
  alternative was prefixed names. Since phase 2a the audit is a command
  (`python -m src.api.entities_api.daemons.coding_tool_names_audit`, tasks T026); running it on a
  deployment is the operator's step.
- **M4** Network for sessions. Decided on 2026-12-17: an allow-list through the platform's egress
  proxy (D17, D24 to D28). Its open parts were accepted as proposed in the review the same day:
  the default list of contracts/egress-and-abuse.md, section 5; owners may add up to 20 exact names;
  the rollout starts with the owners that the operator lists, then every owner. The bounds were
  measured on 2026-12-19 (section 11, P5): a common pip install and a full clone used 5.5 % of the
  request bound and 2.2 % of the bytes received, so the defaults stay; npm, Cargo and Go were not
  measured.
- **M5** Workspace retention and size (proposed: 72 hours after the last session closes, 1 GiB).
- **M6** Session limits (proposed defaults in contracts/workspace-session.md), confirmed by
  measurement in phase 2. Measured on 2026-12-19 (section 10, P1 to P4): on a 4-vCPU guest twenty
  idle sessions took 577 MiB in all and opened in 2.3 s, so the defaults (two sessions per owner,
  2 GiB of memory each as a ceiling, 10 minutes idle, 4 hours alive) hold there; the confirmation
  of the defaults stays open.
- **M7** The amendment of principles IX and VI (text in plan.md). Accepted on 2026-12-17 as
  proposed: two steps, IX's unit of disposal with phase 2a and the network of IX and VI with phase
  2b, each a MAJOR version (plan.md treats the first as a weakening of IX; the second relaxes "no
  network").
- **M8** The context window of each managed model (Qwen3 Coder Next and GPT-OSS 120B are on public
  model cards; Ergo 1.0, Kimi, Qwen3 Next 80B and GPT-OSS 20B are not verified here), and whether
  Bedrock's endpoint honours `stop`, so that the route can accept it. Decided on 2026-12-17: the
  maintainer provides the authoritative capability data of each managed model, and the registry
  takes its windows, caps and `stop` support from it (T006, T013); until a value arrives, the route
  leaves it out or refuses the parameter, as written. On 2026-12-18 the registry took each window
  from the provider's documentation instead of leaving it out (O18), and Qwen3 Coder Next's from
  a live check (O22); the maintainer's data replaces any value that it contradicts. Decided on
  2026-12-18 from that check (O22): the route accepts `stop` for Qwen3 Next 80B A3B and Qwen3
  Coder Next only, since a stop sequence can end a reasoning model's turn inside its hidden
  reasoning (Ergo 1.0 answered nothing); and the transport treats the endpoint's refusal of an
  over-long input as a confirmed rejection, for that shape with its "maximum context length"
  message only, so that the route answers `context_length_exceeded` and the hold is released
  (E36). Still open: `stop` for GPT-OSS (documented, O19, not tried), Kimi and Qwen3 VL; how the
  other models refuse an over-long input; the windows that are still rounded (Kimi, Qwen3 Next
  80B, Qwen3 VL); and whether the completion caps should change for coding agents (Kimi's 2,048
  is too small for file creation).
- **M9** Whether the route forwards reasoning text as `reasoning_content` (proposed: yes; the caller
  pays for those tokens).
- **M10** The evaluation's size, cost ceiling and acceptance margin. Accepted on 2026-12-17 as
  contracts/evaluation-protocol.md proposes: 50 development and 100 held-out instances and its
  starting margin; whether a result is good enough stays the maintainer's call.
- **M11** Whether ordinary Runs adopt the condensation, which would close PG-01 for all Runs.
- **M12** Which environment images are allow-listed (proposed: the coding toolset image; SWE-bench
  instance images only in the evaluation deployment).
- **M13** The order of the later phases: approve mode, explorer sub-runs, steering, and coding Runs
  that go on when their stream closes (E31).
- **M14** Billing of a session's compute and egress. Accepted on 2026-12-17 as proposed: this work
  meters them, recorded per session from phases 2a and 2b, and they are charged only when the
  billing service offers a rate for them, since Core holds no monetary rates (D22). The commercial
  tariffs and the financial model are the maintainer's, outside this design, and the integration
  with billing is planned jointly. Until then the CPU budget, the byte bounds and the sessions per
  owner bound what one owner can use.
- **M15** The route's sources on self-hosted deployments. Decided on 2026-12-17: managed models, and,
  when the operator turns it on, the open models that the deployment serves itself (Hugging Face
  models on its vLLM or Ollama servers, its fine-tuned models included). Provider keys on the route
  stay a later option (D31, M1).
- **M16** What comes after the CLI for editors. Decided on 2026-12-17, left to this design by the
  maintainer: an ACP mode of the CLI (D35). Open: whether a VS Code extension follows, once the ACP
  mode is used; tools that run on the user's own machine would need their own design.
- **M17** Whether calls to the deployment's own models (vLLM and Ollama) are metered, on the route
  and on the Run path alike (E35). Proposed: yes, as usage attempts of the owner that no billing
  reads, once the accounting scope covers those providers and their workers report the final usage;
  until then the route accounts them as the Run path does, which records nothing.

## 8. Risks

- **R1 Name collisions.** Making `terminal` and `file_editor` platform names refuses a consumer
  function of the same name on Runs that do not declare the coding tool (E9). Mitigation: the audit
  of M3 before activation, and a refusal text that names the cause.
- **R2 A retry after an ambiguous settlement.** The OpenAI client retries a 5xx (O12); an attempt
  whose usage was not final stays held for reconciliation while the retry is a new attempt, so the
  owner may pay for both after reconciliation. This is the Run path's behaviour today; the route
  adds a retrying client to it. Mitigation: the in-flight limit; since 2026-12-18 a call that its
  client leaves is no longer held (D38), which leaves only failures without final usage; a held
  attempt is the billing service's to reconcile.
- **R3 Session density.** A live gVisor sentry per active coding Run costs memory for the length of
  the attempt; spec 013 measured short executions only. Mitigation: idle and lifetime limits, a
  per-owner session limit, and a measurement in phase 2.
- **R4 Model quality.** The model's published SWE-bench figures depend on the scaffold (O8); the
  phase 4 comparison is what says whether Core's scaffold is good enough.
- **R5 Steering by repository content.** A file in the workspace, a downloaded package or a
  fetched page can contain text that tries to steer the model. The session has no platform
  credential, edits stay in the workspace, and the owner receives a diff to review; nothing is
  pushed. With network on, such text cannot add a host (the list is the Run's snapshot), upload,
  push or send a credential (contracts/egress-and-abuse.md, section 6).
- **R6 Cost of long Runs.** A coding Run can make hundreds of calls. The turn budget, the
  condensation, the completion cap and admission before every call bound it; the evaluation reports
  cost per resolved task.
- **R7 Spec 015 is not merged.** Where the coding tools join the authority layer depends on which
  lands first (spec.md, Assumptions).
- **R8 A channel out through listed hosts.** A download's URL can carry data, and a host on which an
  attacker can read request records (the access logs of a site or bucket they own, the records of a
  token they supplied) receives it. Mitigations: network off by default, a default list without such
  hosts, exact names for owners, credentials refused, request and byte bounds. What remains: low
  bandwidth, through hosts that the operator or the owner chose to list.
- **R9 The proxy is a shared point of trust.** It sees every session's requests in the clear and
  holds the CA key. Mitigations: its own container with no route to the platform, the key only
  there, no content logged or stored, one socket per session, and no network at all when it fails.
  A stolen key lets an attacker impersonate hosts to the platform's own guests only, and is rotated.
- **R10 Shared addresses.** Every session leaves from the platform's addresses, so an upstream's
  limits for anonymous clients are shared by all sessions, and one owner's abuse touches the
  reputation of all. Mitigations: per-session bounds, sessions per owner, the log for abuse reports,
  the owner gates; later, a caching mirror in front of the registries and credentials added by the
  proxy (tasks.md, later phases).
- **R11 Compute abuse.** A session can spend its CPU budget on work that is not the task, mining
  among it, with or without network. Mitigations: the bounds of D28, sessions only inside admitted
  Runs, CPU seconds recorded and visible beside the Run's calls, the owner gates, and charging for
  compute (M14).
- **R12 Content in the stream.** Coding frames carry the owner's commands, output and edits to the
  owner's own stream; a client that logs its stream keeps them. Mitigations: they go only to the
  driving request's stream, are capped, and are never stored or logged by the platform (INV-COD-18).
- **R13 Self-hosted deployments differ.** A host may not run gVisor, a stack may predate the egress
  proxy, and a local model may have no known window. Mitigations: coding calls are refused with a
  fixed text and the doctor names the cause; a stack without the proxy has no network (fail closed);
  `MODEL_LIMITS` and a conservative default window.
- **R14 A closed stream ends the Run.** A client that loses its connection, or a CLI interrupted by
  its user, cancels the Run (E31). Mitigations: the workspace keeps every change made so far, the
  thread keeps the tool messages, and the client continues with a new message on the same thread;
  Runs that go on without their stream are a later decision (M13).
- **R15 ACP is young.** v2 is in preview (O15) and VS Code's support comes from community extensions
  (O16). Mitigations: the ACP mode pins v1 through the protocol's own SDK and is a thin layer over
  the CLI, so a protocol change touches that layer only; the CLI and the SDK do not depend on it.
- **R16 A sandbox escape chooses the proxy's hosts.** The sandbox service opens each session's
  socket, with the host list that Core's admission gave it, on the proxy's control socket; a process
  that escaped into the sandbox's container could open one for hosts of its choosing. It still gets
  only HTTPS downloads from public addresses, within bounds, each logged, and reaches nothing of the
  platform through the proxy, but it could carry data out in download URLs (R8). Mitigation now: the
  first wall (gVisor) and the container's own limits; later, a grant that Core signs for each
  session's list and the proxy checks (tasks T059).

## 9. Alternatives considered

- **The fastest path**: run the OpenHands SDK as the loop inside Core, with the route and a gVisor
  runtime. It would reach a working agent soonest, but its loop would sit beside Core's: no lease,
  fence, record, cancellation or per-turn admission from the harness, and two loops to keep in step.
  Rejected for the product (D1); OpenHands stays the external baseline.
- **A local translation proxy** between an agent and `POST /v1/completions`: fragile, because agent
  tool calls do not map onto the Run path's `action_required` flow, and it would need a thread and a
  Run for every call. Rejected for the route of D2.
- **A sandbox per command**, with the working directory and environment carried by the platform: it
  fits principle IX as written and costs about 70 ms of start-up per command (gVisor's measured p50
  in [013 benchmarks](../013-execution-sandbox/benchmarks.md)), but it loses background processes
  and interactive programs, and every command starts cold. It was the fallback had the amendment of
  M7 been refused; M7 was accepted on 2026-12-17.
- **Reusing the `computer` tool's shell**: it is not behind the isolation seam (E15) and is not
  acceptable for coding.
- **Summarisation only, or masking only**: summarisation costs a model call each time and loses
  detail; masking alone cannot shrink a history whose recent part is already too large. The hybrid
  is what the evidence supports (O5).
- **The Responses API first**: fewer agents speak it today than Chat Completions; it can be added as
  an adapter later (D3).
- **No network until a policy-gated mirror** (the first proposal for M4): the safest, but no install
  or clone works until a mirror exists, and a mirror covers only what it mirrors. Replaced by D17 on
  2026-12-17; a mirror can later sit behind the same proxy as a cache.
- **gVisor's own network stack with firewall rules on the host**: the guest gets a real interface,
  so raw IP, UDP and DNS have to be filtered outside it, and one wrong rule opens everything.
  Rejected for D24.
- **An allow-list of tunnels only** (the proxy checks the tunnel's host name and passes the
  encrypted stream through): no CA is needed, but an upload, a push with a supplied token and a
  `Host` inside the tunnel that differs from its name cannot be seen or refused. Rejected for D25.
- **A level with unrestricted network** (Claude Code's Full): rejected (D17).
- **A live terminal connection for coding sessions**, like the computer tool's room: richer (a client
  could type into the shell), but a second channel into a session beside the model's calls, with its
  own admission. The stream frames of D30 show the same work without it; a read-only view can be
  added later.
- **Tools on the user's own machine first**: the files would never leave the machine, but the
  platform's sandbox would no longer bound what a command does; the user's approval of every change
  would be the only control. Left for its own design (M16).
- **A VS Code extension as the first editor step**: the most used editor family, with a native UI,
  but a TypeScript project with its own build and two registries to publish to (the Marketplace,
  and Open VSX for Cursor and Windsurf, O17), while the ACP mode reaches the same editors through
  existing ACP clients. Kept as the step after the ACP mode if it is needed (D35).
- **An MCP server that offers the coding agent as a tool**: VS Code's agent mode, Cursor and many
  agents speak MCP, but the host's own agent would drive and the user would not see Project David's
  session, its edits or its plan mode as an agent of the editor. Not chosen (D35).
- **Provider keys on the self-hosted route now**: they add a second credential path to the route
  (M1) for agents that can already call their provider directly. Left as a later option (M15).

## 10. Measurements (phase 2a, 2026-12-19)

Measured, not estimated: one cloud guest (a Firecracker VM with 4 vCPUs of a 2.3 GHz Xeon, 16 GB of
memory, cgroup v1, no `/dev/kvm`), runsc `release-20261207.4` on the `systrap` platform as an
ordinary user, no cgroups for the sessions, the sandbox's `CodingService` driven directly (no Core,
no network hop) and an environment root built from the Python base image with git and a C
toolchain, like the image's `standard` root. Each figure is of one run; they are of the same order
as spec 013's ([013 benchmarks](../013-execution-sandbox/benchmarks.md)), whose one-off execution
starts in about 71 ms.

- **P1 Start-up.** The first call of a workspace opens its session: preparing the container,
  starting runsc, starting the guest helper and running `true` took 361 ms at the median and
  367 ms at the 90th percentile over ten opens (a cold page cache added about 4 s to the very
  first open of the run). A later call in an open session (`true`) took 76 ms at the median; a
  `file_editor` `create` 3.5 ms; `python3` on a one-line file 108 ms.
- **P2 Memory.** An idle session alone: 76 MiB of proportional set size over the 20 host processes
  of its tree. Pages that sessions share are divided between them, so twenty idle sessions took
  577 MiB in all, 28.8 MiB each.
- **P3 CPU.** Opening a session and its first call used 0.3 to 0.6 s of CPU time on the host,
  counted on the session's processes as the CPU-time budget counts it (`measure_cpu`).
- **P4 Density.** Twenty sessions of twenty owners, opened at once: all twenty ready in 2.3 s;
  closing all twenty took 0.22 s.

How to repeat: a script that builds a `CodingService` from `CODING_ENVIRONMENTS` and
`create_runtime` with `SANDBOX_RUNTIME=gvisor`, opens sessions through `service.call` and reads
`Pss` from `/proc/<pid>/smaps_rollup` for each process of `process_tree(launched.accounting_pid)`,
run as an ordinary user with a scratch directory outside `/tmp`, as the real-runtime probes are.

## 11. Measurements (phase 2b, 2026-12-19)

Measured, not estimated, in one run of the CI job `image`, in its step "Coding sessions download
through the egress proxy, and nothing else leaves"
(`apps/core/tests/sandbox_isolation/coding_network.py`): a GitHub-hosted Ubuntu 24.04 runner, runsc
`release-20261207.4` on the `systrap` platform as an ordinary user without cgroups, the compose
file's proxy service with its default bounds, the real internet, and one session started by the
sandbox service in its own container.

- **P5 Downloads against the bounds.** A `pip download` of `numpy==2.1.3`, `pandas==2.2.3` and
  `requests==2.32.3` with their dependencies (10 files, 29.6 MiB on disk) took 3.5 s, and a full
  `git clone` of `psf/requests` (6,497 commits, 18.3 MiB on disk) took 1.1 s. Together they made 33
  requests through the proxy, received 46,421,249 bytes (44.3 MiB) and sent 23,911 bytes; none was
  refused. Against the default bounds of section 4 of contracts/egress-and-abuse.md: 33 of the 600
  requests that any minute allows (5.5 %), 2.2 % of the 2 GiB received, 0.04 % of the 64 MiB sent,
  and every request ended far within 300 s (neither step took 4 s). The session's CPU time was 5 s
  of its 7,200.

What this means for M4: the defaults hold for pip and git, and they stay as proposed. The bound
that such work comes nearest is the request rate: the two steps' pace, 33 requests in 4.6 s, would
be 430 requests a minute if a longer install kept it up, under the 600 that any minute allows. pip
does not retry a 429 (pip 25.0.1 retries 500, 502, 503, 520 and 527 only), so an install that
passes the bound fails and has to be run again rather than slowing down. Not measured: npm, Cargo
and Go, whose clients fetch several files at once; whether a large JavaScript install stays under
600 requests in any minute is for a run of `npm ci` through the proxy to show, and until then the
operator can raise `CODING_EGRESS_REQUESTS_PER_MINUTE`.

How to repeat: the job runs the measurement on every change to the sandbox's paths and prints it on
the line `measured (not a check)`, with the closing events of the sessions above it. It never fails
the job.
