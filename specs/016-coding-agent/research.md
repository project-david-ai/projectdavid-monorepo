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
7. How can a session push its work to the owner's repository without ever holding a credential,
   and without a way to other repositories, other branches or the history of its own? (Added on
   2026-12-19, when pushes through a git proxy like Claude Code's were chosen: D49.)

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
  Next 80B 8,192; Qwen3 Coder Next 16,384 (London region); the vision model 2,048 (private when
  this was read, public since its activation on 2026-12-21).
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
  a private vision model, which Qwen3 VL 235B A22B was until its public activation on 2026-12-21;
  the gate stays for the next private candidate).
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
  (Since 2027-01-01 that route is gone: a worker of the engine serves DeepSeek's API with tools, 005 T123.)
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
  wait for a Computer shell (tasks T053). Resolved by D73: the sweeps now run beside the
  processes of live coding sessions too, and still wait for any other process.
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
  reaches the model only on the other paths (tasks T055). Resolved by D74, which found E52.
  `git grep -n 'ended without tool_calls finish' -- $C/clients/delta_normalizer.py`.
- **E43** (phase 2a) The Files service hands Core a stored file as one in-memory buffer
  (`get_file_as_object` returns a `BytesIO`), so Core holds an archive that it imports into a
  workspace in memory while it streams it to the sandbox: at most `CODING_WORKSPACE_BYTES` (1 GiB
  by default), which Core checks against the file's recorded size before it reads it (tasks T056).
  Resolved by D75: the archive goes to a file on Core's disk and from there to the sandbox.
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
- **E48** (on `dev` at `d06c25e`, 2026-12-19, for phase 2c) Core has no client of GitHub and no git
  credential of any kind: nothing in Core or the ORM package names GitHub's API, its installation
  tokens or `x-access-token`; the egress proxy refuses git's push service by name; and the ORM
  declares no table of the context `coding`.
  `git grep -n -i -e 'api.github.com' -e 'x-access-token' -e 'access_tokens' -- apps/core/src packages/orm/src` (prints nothing);
  `git grep -n 'GIT_PUSH = ' -- apps/core/src/api/entities_api/egress/rules.py`;
  `git grep -n -i 'coding' -- packages/orm/src/projectdavid_orm/projectdavid_orm/models.py` (prints nothing).
- **E49** (phase 3, found on `dev` at `c094082` while the summary call was proved accounted) Every
  managed call of an Agent Mode Run was refused by the usage ledger. The ledger verifies a call of
  a Run that executes under an attempt of its own (the harness opens one for every Agent Mode Run)
  under the root actor that the Run's accounting scope is bound to, and only a supervisor that a
  role activates was ever bound; the durable claim of a managed call therefore failed with
  `Root execution requires its bound actor`, before the provider was called, and the Run failed at
  its first model call. A coding Run on a managed model is an Agent Mode Run, so none could run.
  Catalogued as GAP-54 of `accounting` and closed in phase 3 (D67).
  `git grep -n 'Root execution requires its bound actor' -- $C/services/inference_usage_service.py`;
  `git grep -n 'bind_accounting_supervisor(' -- $C/orchestration/engine/orchestrator_core.py` (one call, in the supervisor's identity swap, before phase 3).
- **E50** (phase 3) The vLLM worker admits a deployment's context once more after the context
  builder: it keeps the system message and the newest user message with what follows it, and
  leaves out the oldest earlier turns until its estimate fits, an estimate that counts the
  characters of an image's data. A task with a screenshot would lose the task.
  `git grep -n 'def _admit_local_context' -- $C/orchestration/workers/base_workers/vllm_raw_worker.py`.
- **E51** (phase 3; seen while OpenHands was run against phase 1) Core sends Ollama no context
  length (`num_ctx`), so an Ollama server cuts a longer prompt to its own setting, silently.
  `git grep -n 'num_ctx' -- $C` (prints nothing).
- **E52** (found while T055 was built, on the phase 3 branch) The engine learned a turn's finish
  reason only where `_provider_deltas` kept it, which is the path of the managed transport's
  native-only workers. The workers of vLLM and Ollama deployments, Together's default worker and
  the Hermes, Llama, NVIDIA and ServiceNow workers read the stream normaliser themselves and pass
  its last frame (`provider_finish`) on to the client, so on them a coding Run's cut-off reply ran
  every call that the worker could read, and the model was never told to work in smaller steps.
  INV-COD-11's proof set the reason itself, as `_provider_deltas` does, and never saw it. (vLLM's client
  gave each stream a reason of its own, so there the rule still never fired; E69 found it.)
  Catalogued as GAP-55 of `coding` and closed with D74. Left as it is: a worker that parses calls
  from the reply's text drops a call that the cut-off left incomplete, as it drops any text that
  does not parse; nothing of it runs.
  `git grep -n '"provider_finish"' -- $C/clients/delta_normalizer.py`;
  `git grep -n '_provider_finish_reason = ' -- $C/orchestration`.
- **E53** (found while T044 was built) Two facts of the SDK that a terminal client meets. Its error
  logs are printed to standard output (`LoggingUtility.intercept_error_log` prints
  `Intercepted Error Log:` and the message), where a CLI's transcript goes, and where an ACP
  agent's protocol goes. And a Run's stream that Core refused raised its error without Core's
  text: the streaming request never read the refusal's body, so the error's response had none
  (`stream_inference_response`). The second is fixed with T044, which reads a refusal's body
  before it raises; the first is left as it is, and both clients keep the printed logs off
  standard output (D77, D78). (Since 2026-12-30 the SDK prints nothing: GAP-258, INV-SDK-05. Both clients
  still keep what any library prints off standard output.)
  `git grep -n 'print(' -- packages/common/src/projectdavid_common/utilities/logging_service.py`.
- **E54** (found while checking what a CLI session leaves on the deployment, after T044) The
  workspaces client left its own files in the owner's Files: `upload_directory` uploaded the
  packed directory and `download_diff` exported the diff to a file on each call, and neither
  deleted its file, whose id the caller never learns. Core's import copies the archive into the
  workspace before it answers, and an export is an ordinary file of the owner with no expiry
  (`workspaces_router.py`), so a CLI session left one archive, and one diff for each turn, in the
  owner's list of files, for good. Both methods now delete their file once Core has answered the
  import, whatever the answer, or once the diff is read; a delete that fails is logged and never
  hides the answer. `export` still keeps its file, which is the caller's.
- **E55** (found while T045's approve mode was designed) Every worker ends a turn with tool calls by
  leaving the Run waiting for their answers (`action_required`, the `final_status` of each base
  worker), and the engine runs the turn's calls without writing the Run's status again; Core's
  admission of a coding call says yes only to a Run in progress (`_admit_coding_call`). So on every
  worker each `terminal` and `file_editor` call of a coding Run was refused before it reached its
  session, and the model was told that the workspace was unavailable: a coding Run could run no
  command and make no edit. The proofs played the turns with a stand-in for the worker that never
  wrote the Run's status, and so never saw it; the refusal failed closed. Catalogued as GAP-56 of
  `coding` and closed with D84. Left as it is: a platform tool still marks the Run
  `action_required` while it runs (`_process_platform_tool_calls`), as an ordinary Run's clients
  have always seen it.
  `git grep -n 'final_status = StatusEnum.pending_action.value' -- $C/orchestration/workers`;
  `git grep -n 'if status != "in_progress"' -- $C/routers/sandbox_auth_router.py`.

- **E56** (found while T045's approve mode was built) Two routes would have let a client act on a
  coding call that waits for its owner. An owner's write through the Action routes (`PUT
  /v1/actions/{action_id}`, `DELETE`) reached every Action of the owner's Runs, a coding call's
  included, so an owner could mark a waiting call approved without the decision's checks and
  record, or write a command into an ended call's facts (INV-COD-10). And the pending list
  (`GET /v1/actions/pending/{run_id}`), which the SDK's `poll_and_execute_action`,
  `watch_run_events` and the Run's event stream hand to the client's own tool executor, listed
  every pending Action of a Run, so a call that waits, pending for minutes, would have been
  handed to a client's function runner as if it were the client's own function. Before approve
  mode a coding call was pending only between its Action and its first status write. Both are
  closed by D85: an owner's write or delete of a coding call is refused with a fixed text (409)
  that names the decision route, and the pending list leaves coding calls out.
  `git grep -n '_refuse_an_owners_coding_call\|CODING_TOOL_NAMES' -- $C/services/actions_service.py`.
- **E57** (found while T079's steering was designed) A Run ends in the turn whose reply has no tool
  call: each worker writes the Run `completed` itself as that turn's stream ends (the
  `final_status` of each base worker), before the engine sees the end of the turn, and the stream
  that drives the Run ends with it. So a message that arrives after the Run's last turn with tool
  calls has no boundary left to be taken in at, and taking it in would mean setting a completed
  Run back to work after its client was told that it completed. Steering takes messages in only at
  the boundaries that a Run's turns with tool calls make, and names the rest when the Run ends
  (D86); an owner who still wants them sends them as the next Run's prompt, which the CLI offers.
  `git grep -n 'final_status = StatusEnum.completed.value' -- $C/orchestration/workers`.
- **E58** (found on 2026-12-20 while every coding call that reaches outside the sandbox was
  checked for what a repeat does, T082) Three of them could act twice, or say the opposite of what
  happened, after a crash or a retry.
  - The git proxy sends a request once more when a connection that it kept from an earlier request
    drops before any byte of an answer (`_send`), which is safe for a read. A push went on the
    connection kept from git's discovery, so when the host took a push and the connection dropped
    before its answer, the proxy sent the push again: the repeat said that the branch was where it
    had been before the first one landed, so the host refused it as stale (`cannot lock ref ... is
    at <new> but expected <old>`), git printed the branch as rejected by the host, and Core
    recorded `rejected` for a push that had landed. When the answer did not come within the
    request's time, the proxy closed git's connection without an answer, and git's HTTP client
    (libcurl) sent the push again on a new connection (`Connection died, retrying a fresh
    connect`), with the same result. The host's compare-and-swap kept the repeat from changing
    anything; what the model and the ledger were told was wrong. Catalogued as GAP-57 of `coding`
    and closed with D87.
  - The pull request route looks for an open pull request before it opens one, and GitHub keeps
    one open from a branch into a base, so it never opened two; but a request that another one
    beat to the opening got GitHub's refusal as 409, and one whose opening's answer was lost got
    503, for a pull request that was open. Catalogued as GAP-58 of `coding` and closed with D87.
  - The CLI and its ACP mode wrote their record of what they had applied to the user's checkout
    only after `git apply` had changed it, so a crash in between left the checkout holding one
    diff and the record naming another: the next apply took back the wrong diff, or could take
    none back and stopped. Closed with D87 (the SDK's; nothing in Core).
  And one found on the way, in the CLI of T079: in approve mode an answer other than yes or no went
  to the Run as a message after the call was declined, so the Run, which goes on once the call is
  declined, could reach its next turn boundary before the message and read it a step late (a test
  of the CLI failed about once in ten runs under load). It is now sent first.
  `git grep -n 'reused and attempt == 0' -- $C/gitproxy/proxy.py`.
- **E59** (found while T080's Runs that keep running were designed and built, 2026-12-20) Two
  facts.
  - A task that a request starts copies the request's context, and with it the request's activity
    (`services/request_activity.py`), which closes when the request ends. Work that such a task
    offloads to a thread after the request ended would be counted against an activity that is
    closed, and the owner would not count as active for account erasure while the task runs, so
    erasure could begin under a Run that still writes. A Run that keeps running runs in a task
    created outside the request's activity, which holds the owner's account as active until the
    task is done (`create_account_task`, D88).
  - The CLI's steering of T079 counted a message twice when the Run named it on the stream before
    the send's answer came back, and could drop a line typed as the stream ended (CI failed on it
    once). The CLI now keeps what the Run names before the answer and sends what was typed before
    it stops; the SDK's, nothing in Core.
  `git grep -n 'context.run(_current_request.set, None)' -- $C/services/request_activity.py`.
- **E60** (found while T081's explorer sub-runs were designed and built, 2026-12-20) Four facts.
  - Research delegation makes its worker a child of the parent's attempt, and the harness leaves
    such a child to its parent: it opens no attempt of its own for it (`_is_delegated_child` in
    `harness/session.py`). Core's admission of a coding call needs the Run's own newest attempt and
    its lease (INV-COD-05), so it would refuse every call of such a child. An explorer is therefore
    a Run of its own in Agent Mode, with its own attempt, bound to its parent by engine-owned
    metadata (`coding_explorer`), which Core's admission reads.
  - The dispatcher holds the model that the request named; the Run's stored model is that one only
    once the route has stored it. The engine gives the explorers the dispatcher's model, and with it
    the right credential: a managed model forwards none.
  - The service methods that create a row run the insert in a thread, and a cancel reaches their
    caller at once while the thread finishes the insert (`run_tracked_sync`). A stream that closed
    while an explorer's Run or the call's Assistant was being created would leave them behind,
    unknown to the engine. Both are created in a task that a cancel does not stop, so the engine
    learns of them and ends them all the same.
  - The ledger takes only scalar facts under the keys of its allow-list, so the explore call's event
    holds counts; the explorers' Run ids stay in the call's Action, which its owner reads.
  `git grep -n 'asyncio.shield(starting)\|asyncio.shield(creating)' -- $C/services/coding_explore.py`.
- **E61** (found while T047's network credentials were designed and built, 2026-12-20) Five facts.
  - h11, which the egress proxy writes requests with, refuses a header value that HTTP/1.1 cannot
    carry (a control character, a line break) with an exception whose text holds the whole value
    (`Illegal header value b'...'`), and an exception text is what a log line or an answer would
    print. So the owner's value is checked when it is stored and again by the proxy before the
    header is made, and no error that Core or the proxy raises for a credential holds a value
    (`CredentialFailure` carries a fixed text).
  - FastAPI answers a body that fails validation with a 422 that repeats the input of each field
    that failed, so a route that took the secret as a model would answer a bad value with the value.
    The route reads the body itself and answers with fixed texts.
  - `HostList.without` keeps an exact name that an operator's `*.` entry covers, since a deny list
    cannot cut one name out of a wildcard. A declaration or a policy that trusted it would let a
    denied name carry a credential, so both test the deny list for each name themselves.
  - A session's socket is kept for the same attempt, list and marks, so a credential that changed
    would not have reached a kept socket: the `open` request of a kept socket replaces its
    credentials in place, and a replacement or a deletion tells the proxy to forget the host.
  - The credentials table's ids are free text and the table also holds provider keys and git links.
    A derived id (`ncr_` and the owner's and host's digest) makes one row for an owner and a host
    with no unique constraint, and the cap counts the kind `network` only.
  `git grep -n 'print it in an error' -- $C/egress/credentials.py` (the module's own words);
  `git grep -n 'def _body' -- $C/routers/coding_credentials_router.py`;
  `git grep -n 'config.denied_hosts' -- $C/egress/policy.py`.
- **E62** (found while T083's cache was designed and built, 2026-12-20) Four facts.
  - Two of the default registries set a cookie on every answer. npm's registry and Maven Central
    set a bot-management cookie of their CDN (`__cf_bm`, O39), so a rule that kept no answer that
    sets a cookie would have kept nothing of npm's. The proxy gives a guest no `Set-Cookie` and asks
    every host without the guest's `Cookie`, so a cookie that an answer sets changes nothing about
    what a later request is given; what is kept holds none (it keeps a list of headers, and the
    cookie is not on it) and a hit gives none.
  - An answer that varies by `Authorization` can be kept: GitHub's raw files say `Vary:
    Authorization, Accept-Encoding`, and no request that is answered from the cache or kept in it
    carries an `Authorization` (it asks something of a cache and has no key), so there is nothing
    that the answer can vary by.
  - The proxy writes an answer to the guest while it reads it from the host, so the answer is whole
    in the cache only after the guest has read its last byte. A second request that follows at once
    can still miss and ask the host, which is harmless; the tests wait for the write before they read
    the cache or move the clock.
  - h11 hands over a chunked body piece by piece with the chunking removed, and a body that the
    connection's end delimits looks the same as one that was cut. The cache keeps an answer that has
    a length or is chunked (its end is then the answer's own), gives it again with a `Content-Length`
    and keeps none that the connection's end delimits.
  `git grep -n 'ANSWER_VARIES' -- $C/egress/cache.py`;
  `git grep -n 'def settled' -- tests/invariants/test_coding_egress_cache.py`.
- **E63** (found while the capabilities, the limits and the erasure of a workbench were designed,
  2026-12-21) Four facts.
  - Erasure waited for a coding Run for hours. `erase_user` refuses while any Run of the account is
    not terminal; a coding Run keeps running when its stream closes (T080) and may work until its
    session's lifetime, four hours, so an owner who was erased while a task ran waited for it. The
    sandbox's account drain (`sandbox_drain`) already closes the owner's sessions and removes the
    workspace directories of their account, so nothing of the sandbox needs a new step: the wait is
    the Run's. The quarantine cancelled no Run.
  - The sandbox service had no bound on its sessions in all and none on one owner's workspaces. It
    bounded sessions per owner (2), memory, processes, time and each workspace's size, and swept a
    workspace after its retention (72 hours after the last session closed). A host's memory was the
    only bound of sessions in all, and a disk was the only bound of an owner's workspaces; one owner
    with many threads could fill the volume.
  - A client could not tell what it could ask for. The declaration's rules (`declaration_refusal`)
    refuse a mode, an environment, the network, a credential, git or explorers that the deployment
    does not serve, but only when a declaration is saved or a Run starts. The answer was in the
    settings and in the owner's lists, and no route said it.
  - The SDK read the frame id of each kept frame to resume after a drop, and gave it to no caller:
    `follow_run_stream` could resume from a position that its own stream had held, but a client that
    keeps its position (a console that reconnects after a page reload) could not know it.
  `git grep -n 'def erase_user' -- $C/services/account_erasure.py`;
  `git grep -n 'sessions_per_owner' -- $C/../sandbox/services/coding/service.py`;
  `git grep -n 'def _kept_stream' -- packages/sdk/src/projectdavid/clients/inference_client.py`.
- **E64** (found while the policy of the billing service was compared with Core's catalogue,
  2026-12-21) The completion cap of each managed model is stated twice: in Core's catalogue
  (`MODELS[...].completion_cap`), which refuses a larger request before anything is spent and which
  a coding Run on Auto asks for exactly, and in the policy that the platform ships to the billing
  service (`managed_bridge_policy.dev.json`, `output_token_ceiling`), where a request above the
  ceiling is refused whatever its reason. Nothing compared them. The two agree today for every
  model (Ergo 131,072; GPT-OSS 16,000; Qwen3 Coder Next 16,384; Qwen3 Next 8,192; Kimi and Qwen3 VL
  2,048), and a change of one that does not follow in the other would refuse every coding call on
  Auto of that model, or admit what Core never sends.
  `git grep -n 'completion_cap' -- $C/clients/bedrock_models.py $C/services/coding_tool.py`;
  `git grep -n 'output_token_ceiling' -- packages/platform/projectdavid_platform`.

- **E65** (found while the harness made its first trials on a task of a public benchmark, beside
  OpenHands on the same hosted model, 2026-12-22) Three facts.
  - Every worker that turns a model's native calls into a message of the thread kept the calls alone
    (`message_to_save = json.dumps(tool_calls_structure)`), and the formatter gives such a message
    with `content: null`. The text that the model had written beside the call went to the client's
    stream and to nothing else. In one trial 16 of 46 turns had such text, none of it came back in a
    later request, and the model made searches again that it had made, opened one file three times
    and changed none in 47 calls. That it repeated itself because its own words were gone is likely
    and not proven: the trial has no twin without the fault.
  - The engine ended a Run at the first exception of a turn, whatever it was. In about 120 calls of
    the trials one answer broke off (HTTP 200, then an error in the stream), 31 calls into a Run,
    and the Run failed with it.
  - `instructions(coding, workspace_path="/workspace")` was never given its second argument, so the
    model was sent to `/workspace` in an environment whose `workspace_path` is `/testbed`.
  `git grep -n 'message_to_save = json.dumps' -- $C/orchestration/workers/base_workers`;
  `git grep -n 'except Exception as stream_exc' -- $C/orchestration/engine/orchestrator_core.py`;
  `git show 2ab52e1:$C/services/coding_tool.py | grep -n 'def instructions'`.
- **E66** (2026-12-23, from the records of the same trials and from measurements on the machine that
  ran them, 4 processors, with a stand-in for the model that answers at once and commands that do
  nothing) Four facts.
  - One step of a coding Run took 1.16 to 1.19 seconds that were neither the model's nor the
    command's: two minutes in a task of a hundred steps. Half a second was a pause at the end of every
    turn (`await asyncio.sleep(0.5)`), and no document or comment says what it is for. About 0.2
    seconds was the bcrypt hash of the service's own key, which the sandbox presents when it asks Core
    to admit a command. About 0.13 seconds were four clients of `httpx` that are made for one call and
    closed after it (the admission and the settlement of the managed call, the command's way to the
    sandbox, the sandbox's question to Core): each reads the bundle of certificate authorities again.
    What is left is mostly the writing of the Run's record. With the changes of T111 the same step
    takes about 0.3 seconds.
  - The system message began with the time of the call, to the second. A prompt cache serves the part
    of a context that begins like an earlier one, so no cache, a provider's or that of a deployment's
    own vLLM server, could serve any part of a coding Run's next call. (AWS's model card of Qwen3 Coder
    Next, the model of the trials, names no such cache, so nothing of their cost was due to this.)
  - Neither harness's model ended one of eleven runs by itself: five of this harness and three of
    OpenHands' ran into the limit of 100 calls, and three of OpenHands' ended as stuck. In one of
    ours the change that solved the task was in place at call 50, and the model went on checking it
    until call 100. Nothing told our model how many steps it had or what ends a task.
  - The `max_turns` that an owner sets on an Assistant is copied into each Run
    (`runs_service.py`), and only the research workers read it ([014](../014-agent-harness/research.md),
    M1): a coding Run took up to the engine's 200 turns, whatever its owner had set.
  `git show f953a71:$C/orchestration/engine/orchestrator_core.py | grep -n 'asyncio.sleep(0.5)'`;
  `git show f953a71:$C/orchestration/mixins/context_mixin.py | grep -n 'strftime'`;
  `git grep -n 'max_turns=assistant.max_turns' -- $C/services/runs_service.py`.
- **E67** (2026-12-23, when the storage of [018](../018-durable-object-storage/spec.md) was read against
  what the coding agent keeps in the Files service) The Files service holds no client of the Samba share
  any more: `FileService.__init__` sets `self.samba_client = None`, and a reader of a stored file gets
  the storage from the file's record. The import of T056 was the one reader outside the service that
  used that client. It handed `files.samba_client` to `fetch_archive`, which called `download_file` on
  `None`, so every import answered 500 `Failed to retrieve file.`, with the files on the local disk, in
  S3 and on the share alike. The tests of T056 gave the route a Files service with a client of its own,
  and the inventory of 018 took the route for one that reads through the service. An export is stored by
  the service itself and follows the setting. Core 1.82.0 and 1.83.0 have the fault.
  `git show f953a71:$C/routers/workspaces_router.py | grep -n 'files.samba_client'`;
  `git grep -n 'self.samba_client = None' -- packages/services`.
- **E68** (2026-12-23, read in the code at 0ae4cfb after the maintainer asked why nothing was cached, and
  replayed with the platform's own code) What kept a prompt cache from serving the platform's calls.
  - Every Run but a coding Run named the time of each call, to the second, in the first line of its
    context. Each message of a chat is a Run, so no call of a chat began like the one before it.
  - A coding Run's steps-left line (D102) was taken back at the next call. From the middle of the budget
    on, each call therefore left out something that the one before it had been sent.
  - A history over its budget was cut to fit exactly. Replayed over a Run of 120 calls on a window of
    128,000 tokens, whose results have 200 to 4,000 tokens: the context began at another message in 53 of
    the calls. Cut by quarters of the budget it did so in 7, and at the list prices of O43 for Ergo 1.0
    the input costs $1.24 instead of $7.00. The context was a tenth smaller on average.
  - The history that Redis holds lost its oldest message with every new one from the 200th on.
  - The compatible routes said of the prompt what the host had read from its cache and not what it had
    written there. The ledger and the billing service had both (GAP-90).
  - Nothing told one owner's request from another's: all reach a managed model with the operator's one
    key (GAP-88).
  - Beside it, while the long threads were read: a message was pushed to the thread's list in Redis
    whether the list was there or not. The list expires an hour after a Run last wrote to it, so the first
    message after a longer pause began a new one, and the Run's first call was sent that one message as
    the whole conversation. Shown on a Redis server with the code before the change: a chat that had been
    told a name was asked for it after the pause, and the call held the question alone (GAP-89).
  `git show 0ae4cfb:$C/orchestration/mixins/context_mixin.py | grep -n 'strftime'`;
  `git show 0ae4cfb:$C/orchestration/mixins/condensation_mixin.py | grep -n '_tell_steps_left'`;
  `git show 0ae4cfb:$C/cache/message_cache.py | grep -n 'ltrim\|rpush'`;
  `git show 0ae4cfb:$C/routers/messages_router.py | grep -n 'rpush'`.
- **E70** (2026-12-23) The terminal's answers did not always belong to their commands. The helper kept
  `running` true from the moment a command was typed until a call read its end, and looked for that end
  only while a call waited. The end itself carried no name.
  - A call gave up after 30 seconds without new output even when the model had given the command a longer
    `timeout`: the silent time was checked beside the deadline. Its command went on, and every new command
    was refused with "a command is still running", also when the running one had long ended. Only an empty
    command, input or `reset` led out of it, and the refusal did not say that nothing had been run (GAP-94).
  - Three more ways led into the same state, or lost an end. A command that wrote more than the terminal
    holds (about 4 KiB) after its call had given up stopped at its next line, because nobody read the
    terminal between two calls, and never ended. `exec 3>&1`, a common line in scripts, took the descriptor
    on which the shell reported the ends. And a shell that exited meanwhile was replaced without a word: its
    last output, its exit code and its variables were gone (GAP-94).
  - Text that was sent as input after the command had ended reached the shell, which ran it as a command of
    its own and reported a second end. One end was read for each call, so from then on every answer gave the
    exit code of the command before, and often its output, until a `reset`. The same happened with input that
    a command had left unread (GAP-95).
  - In the stored records of seven coding Runs of a public benchmark, 66 of 430 calls were refused for the
    first reason and 44 answers gave another command's end. Two of those were test runs that had failed and
    were answered with exit code 0. The model did not see through it: it sent `C-c`, `echo` and `pkill`, and
    reset the shell in the end.
  - Shown again with the code before the change, on a complete stack with a scripted model: the check that
    had failed was answered with `[exit code: 0]`, and `ls` was refused six seconds after the silent command
    had ended.
  `git show 52b531c:apps/core/src/api/sandbox/services/coding/helper.py | grep -n 'self.running\|>&3\|no_output'`.
- **E69** (2026-12-23) What ended a coding Run, and as what. Each of the eleven kinds of worker was driven
  through every end that a model's reply can have, with a scripted server behind the real clients, on the code
  before the change (52b531c).
  - The rule for cut-off replies asked for tool calls alone. A reply that was cut off before its call was
    the end of the task on the workers that read calls from the text, whether it held words or a call cut in
    the middle: the Run was completed after one call, with the piece as the agent's message. Where only
    reasoning had come, four workers asked once more, without a word of why, and five completed the Run with
    nothing to read (GAP-92).
  - Answers that broke off ended the task there in the same way: withheld by the provider's filter, given up
    with `error`, with a frame that could not be read or without an end. A whole call in one of them was run.
  - vLLM's client wrote `stop` at the end of every stream, whatever the server had said, and the platform's
    model server wrote `stop` in every reply, whatever its engine had said.
  - The managed models' strict stream took a cut-off reply without a call for a broken answer. The Run asked
    again with the very same request, up to three times in a row, and then failed as an internal error. In one
    of the five tasks of O44 the model reached its limit eight times.
  - On six kinds of worker (vLLM, Ollama, Hermes, Llama, and the text protocols of DeepSeek and the default
    worker) every failure of the call completed the Run: a server that was away (503), one that refused (400),
    a time-out, a connection that broke off. On eight a missing key did. vLLM's worker stored
    `[vLLM error 503]` as the model's reply (GAP-93). The records of T109 had said of these workers that their
    Runs ended at the first fault. That was read in the code of the workers and not run.
  - While the requests were compared: on four kinds the model was sent its calls and none of their results,
    because the thread keeps those calls as text and the rule of T097 leaves out a tool message whose call it
    does not know (GAP-96). The proofs of T097 had used calls with ids alone.
  `git show 52b531c:$C/clients/vllm_raw_stream.py | grep -n 'done_reason\|vLLM error'`;
  `git show 52b531c:apps/core/src/api/training/inference_worker.py | grep -n '"stop"'`;
  `git show 52b531c:$C/services/coding_condensation.py | grep -n 'stray.add'`.
- **E71** (2026-12-23) A coding Run was done when its model said so. The engine ended a Run as completed at
  the first reply without a tool call (`process_conversation`). That tests are run after a change stood in the
  instruction block as one of four habits, and nothing looked at whether it had happened, with which command
  or with which result. In the stored records of eight Runs of a public benchmark that had ended by
  themselves, six had run a test after their last change and two had not; their status was the same, and no
  record told them apart (GAP-97).
  `git show 52b531c:apps/core/src/api/entities_api/services/coding_tool.py | grep -n 'run the tests'`.
- **E72** (2026-12-23) What a session can give a test run, measured in real gVisor sessions of the hardened
  profile:
  - A process of the session can make namespaces of its own and mount an overlay in them, over the workspace
    or over the starting state, with a private `/proc`, and can drop every capability afterwards. Everything
    that the tests write lands in the overlay and is gone with it; the starting state stays as it was, also
    when a test tries to write to it. Neither the session's capabilities nor its profile change for that.
  - gVisor refuses to map user 0 into a user namespace for a process without `CAP_SETFCAP`. The run then sees
    itself as `nobody` (65534) and keeps the rights that the model's commands have on every file.
  - The starting state costs no copy: it is the workspace's baseline, which exists since phase 2a and is
    mounted read-only.
  - A check of a small project, with all its stages, takes 2.5 to 3 seconds.
  - A session that has ended takes along what was installed in it, because `HOME` is in its private `/tmp`.
  - A session that holds more memory than it may is ended by the service. The guest can count what it holds before
    that: `/proc/meminfo` names all that its programs hold, and with it the files of the workspace that they have
    mapped (`Mapped`), which the service does not charge (spec 013, D5). A program in the guest sees the machine's
    processors and not the session's, so a runner with one worker for each needs the memory of all of them.
  - The whole suite of a large web framework held 701 MB at most in a session of 1 GB with one processor. Ten files
    of 60 MB each in a session of 512 MB ran in parts, and the session lived.
- **E73** (2026-12-23) Which command runs a project's tests can be read from the project. Tried on twenty small
  projects in Python, JavaScript, Go and C, with pytest, unittest, jest, vitest, mocha, Node's own runner, Go's and
  a Makefile: the declared command was found, the runner's result was read, and work that breaks a test, weakens
  one, shows nothing or hangs was told from work that holds. On a large web framework with a test runner of its
  own the 241 tests near a change took one second and showed the new test failing on the starting state. Its whole
  suite broke off by itself after two minutes, also when it was run by hand, and with a limit of one minute the
  3,234 tests that had passed by then were counted. A runner's words can be forged by the project's code: the exit
  code and the counts are what the program saw, no proof against a hostile test. Four things that small projects
  do not show, measured on large ones later that day:
  - A project can have thousands of tests that fail without any change. With 20,000 tests, 2,000 of them failing
    before in 400 files, a run of just these on the starting state took 25 seconds in a gVisor session, the suite
    145. A second run of the same 2,000 on the new code first had left no time for it, and what the time had not
    shown was then taken for new.
  - The runner of that web framework aborts before its first test when one of the named modules needs a database
    that is not there. One such module among the 24 near a change kept the other 23 from being run, for the work
    and for the starting state alike, and a new test that failed with and without the change was taken for one
    that shows it.
  - Some tests fail whenever they are the first to run. In a large scientific library one of them asks for a table
    of which each process says once that it is out of date, and the project's settings make an error of that. It
    failed in the file of the Run's own test, which runs first, and passed on the starting state behind others: a
    change that was right was sent back until its tries were used up. Asked for in the same way it fails in both
    states.
  - "Make this failing test pass" is a task whose test is there before it. The Run was asked for a new one.
  - Since then an old test that fails without the change shows it. In the second Run of a thread each test did that
    which the first one had written, because the state that the thread began with has neither the test nor what it
    tests: played on the engine with every worker, a wrong function without a test ended as completed, with the
    words that tests of the project had failed before the task.
  - Twelve kinds of change in the second Run, over the guest program: with digests of what the first one had left,
    those in other files came out right, and three in the same file did not. A new test of a function that was
    there already counted as a test of the change; a test that the first Run had made to pass and the second one
    broke again was told as an old failure; one that the first Run had written could be weakened without a word.
- **E74** (2026-12-23) The calls of one reply ran one after another, in every Run (`process_tool_calls`). For
  a coding Run that has a reason: its calls share one shell, so a `cd` or a file that one of them writes is
  meant for the next one. It has none for calls that only read (GAP-98).
  - In the stored records of seven coding Runs of a public benchmark 280 of 411 commands only read, by the proof
    that D110 describes, and 105 of 280 replies held neighbours among them. Most were done in a
    fraction of a second, and the model's own answers took nearly all of the time: reading together would have
    saved about one and a half percent of it.
  - Four commands that wait for 0.3 seconds each take 0.37 seconds together.
  - `git diff` is no pure reader: it refreshes the index and writes it, also with `GIT_OPTIONAL_LOCKS=0`, and
    `git status` holds the index's lock while it looks. A `git` that is killed leaves the lock behind, and every
    later commit fails; one that is told to end takes it away. When two of them meet, the second one goes on
    without the refresh.
  `git show 52b531c:apps/core/src/api/entities_api/orchestration/mixins/tool_routing_mixin.py | grep -n 'for tool in'`.
- **E75** (2026-12-23) The `standard` environment had Python and compilers and no runtime for JavaScript, so
  no test of a JavaScript project could run in it. Its pytest was missing too: a Python project's tests ran only
  after a download, which a session without network cannot make. Node.js 24 with npm, copied from its official
  image, and pytest run in a session as they are and add about 150 MB to the sandbox image. A small project of
  each language was checked by a real session without a network.
- **E76** (2026-12-23, in the stored records of the seven coding Runs of E70) What an answer left out was
  gone. An answer of the terminal keeps 15,000 characters of a command's beginning and 15,000 of its end;
  the helper threw the rest away. Three of the 430 outputs were longer. One was a test suite's: 298,000 of
  its 328,000 characters were left out, and none of the tests that had failed was named in what was kept. The
  model ran the suite of 100 seconds again. Reading 30,000 characters more often is no way out: a context is
  sent again with every later call, and 23% of what the seven Runs were shown they had been shown before.
  `git show aab4262:apps/core/src/api/sandbox/services/coding/helper.py | grep -n 'self.omitted'`.
- **E77** (2026-12-23, read in the code at aab4262) A command that works on keeps the terminal. Since T117
  one that has ended blocks nobody, but while one runs every other command is refused. So the model could
  not start a server and then ask it something, and a build or a suite that takes longer than a call may
  wait (600 s) kept it from reading or editing with the shell for as long. What `&` starts is nobody's: its
  output comes in the middle of another command's, and nobody tells how it ended. In the seven Runs of
  E70 no command would have needed the background once T117 was in; it is for larger projects and for
  programs that are tested against a running server.
  `git show aab4262:apps/core/src/api/sandbox/services/coding/helper.py | grep -n 'TEXT_NOT_RUN'`.
- **E78** (2026-12-23, in the same records) Nobody could tell what a call was for. In 251 of 271 steps the
  model wrote nothing beside its calls, and none of its 280 stored answers holds a text of its reasoning, so
  neither its later calls nor the owner had more than the commands. Another harness offers a `summary` with
  every call, as an optional field (O50). The same model on the same five tasks filled it in in each of the
  228 terminal calls of four of them and in none of the 109 of the fifth.
- **E79** (2026-12-23) No coding Run was told the file that a repository keeps for agents.
  `git grep -nE 'AGENTS\.md|CLAUDE\.md' aab4262 -- apps/core/src` finds nothing. This repository's own
  `AGENTS.md` names the tests to run before a change and forbids a push to `main`: a session on it learned
  neither, unless its model happened to open the file.
- **E80** (2026-12-23, found while the command line client learned the new fields, and shown with the
  released one) `projectdavid-code --approve` could ask for a yes without showing what it was for. A call of
  the terminal can start a new shell and give it a command at once (`reset` with a `command`). The client
  wrote `[terminal reset]` for every such call and then asked `Run it?`: the command, which ran after a yes,
  was not shown. The frame held it, and the editor mode shows it. Releases 1.127.0 to 1.127.2 of the SDK.
  `git show sdk-v1.127.2:packages/sdk/src/projectdavid/cli/code.py | grep -n -A1 'operation == "reset"'`.
- **E81** (2026-12-23, run while the egress proxy's requests were held against INV-COD-16 again) What a
  download sends. pip, uv, npm, pnpm, yarn, Go, gem, bundler, cargo, Maven, curl, Wget and git each
  fetched from the default hosts over the internet through the real proxy, 324 requests in all.
  - They need few headers: `Accept`, `Accept-Encoding`, `Accept-Language`, `Cache-Control`, `Pragma`,
    `Range`, `Cargo-Protocol` and `Git-Protocol`; registries that keep their pages in caches add the
    conditions (`If-None-Match` and its kind). None of them stopped working without the others.
  - `User-Agent` carries more than a name: pip, uv, npm, bundler and Maven write the operating system,
    the processor or the versions of other programs behind their own, and PyPI keeps such facts in its
    public record of downloads
    ([Python Packaging User Guide](https://packaging.python.org/guides/analyzing-pypi-package-downloads/)).
    No host asked for more than the name and the number; git hosts tell git by `git/`.
  - Only git sends a body. Its protocol over HTTP
    ([gitprotocol-http](https://git-scm.com/docs/gitprotocol-http)) begins every fetch with a `GET` of `<repository>/info/refs` that has exactly one parameter,
    `service=git-upload-pack`; a host that offers the fetch answers with a type of its own. Then git
    posts to `<repository>/git-upload-pack` under the request's own type, in lines that begin with
    their length: the first says `want` in protocol versions 0 and 1 and `command=` in version 2. It
    compresses what is longer than 1,024 bytes, and before a body that is larger than its buffer
    (`http.postBuffer`, 1 MiB unless it is set) it asks with `0000` alone whether it may.
  - Registries and git hosts send a download on to an address that they have signed, with the proof in
    its query (`X-Amz-Signature`, `sig`, `jwt`). A query with a field of that kind is a download like
    any other.

- **E82** (2026-12-23) Where the command's settings came from. Importing the SDK calls
  `load_dotenv()` in eight of its modules and in one of `projectdavid_common`, and python-dotenv looks
  for the file from the folder of the calling module upwards, not from the working directory. The
  built package was installed in a virtual environment inside of a checkout and started there, beside
  the released one (1.127.2): the settings of the released command were not its user's alone, those of
  the changed one are.
  Command: `git grep -n '^load_dotenv()' -- packages/sdk/src packages/common/src`.
- **E83** (2026-12-23) What an independent reading of the released code found of the calls to a model. Its
  readers played what they doubted through the real routes, engine, transport and ledger, over a scripted
  provider and billing service, on Core 1.83.0 and on the code before the change, with the same results.
  - GPT-OSS on Bedrock, a reply that its limit cut off before `</reasoning>`: the route answers 502, and the
    ledger and the billing service have a settled call. A Run on it fails as an internal error (T133).
  - A coding Run on Ergo with 1.1 million tokens of history: the call for a summary is refused by Core's own
    transport and nothing reaches the provider; the oldest exchanges are left out (T134). GPT-OSS's summary
    is stored with the reasoning that the model wrote before it.
  - A coding Run on GPT-OSS whose calls for a summary fail: one more at every step, and each of its other
    calls begins with another message than the one before (T134). In the coding tasks that were played on
    Ergo one call in four reasoned for more than the 4,096 tokens that a summary had.
  - Three answers with HTTP 429 in one Run: three holds admitted, none settled, none released (T135). AWS says
    of a 429 that the request was denied, for a quota of the account
    (https://docs.aws.amazon.com/bedrock/latest/userguide/troubleshooting-api-error-codes.html) or since the
    model is not ready (https://docs.aws.amazon.com/bedrock/latest/userguide/scaling-throughput-best-practices.html,
    both read on 2026-12-23). Neither page says of a 503 that nothing was served.
  - A Run that is cancelled while two explorers work: the call goes on to the explorers' time limit, and each
    of them may call its model until then (T136).
  - A Responses request with `1e999`, or with half of a surrogate pair, in its `metadata`: one call admitted and
    settled, and a plain 500 (T137). The same half in the text of the model does it in all three dialects; the
    streams, which escape it, are not touched. Metadata nested 960 deep is read and cannot be written back.
  - A reply of Chat Completions with `reasoning_content`, sent back as it came: 400, `unknown_parameter` (T138).
    A reasoning item of the Responses API and a thinking block of the Messages API were taken.
  - A coding Run on a Kimi model with 150 KB of history: Core's own check of what it sends a vision model refuses
    the first request before anything is held, and the Run fails as an internal error, though the window
    of a million tokens is nearly empty. A chat does the same, and the routes answer 502 (T139). The check came with
    the vision models, before the coding agent: a token is at least a byte, so it bounds what a call can cost.
- **E84** (2026-12-23, read in the code at 52b531c) A coding Run could already ask outside its session, and
  nobody saw it. An owner can switch the platform's web tools on for an Assistant that declares the coding
  tool, and give it the tools of an MCP server. The gate lets them through and they work. But they went the
  way of every other Run. No `coding_call` named such a call: a web tool said in `web_status` frames that it
  was busy, a server's tool said nothing. Approve mode asked before a command and an edit and not before
  these, though the tool of a server can merge, comment or send. And the Action of a call to a server held
  all its arguments, where a coding call's holds its operation (INV-COD-10).
  `git show 52b531c:$C/orchestration/mixins/coding_mixin.py | grep -ci 'web_search\|mcp'` (0);
  `git show 52b531c:$C/orchestration/mixins/consumer_tool_handlers_mixin.py | grep -n 'function_args'`.
- **E85** (2026-12-23, in the same code) Nothing said whose words came back. The text of a page, a search's
  results and a server's answer stood in the thread as the result of a tool, like the output of a command.
  A page can write what it likes there: the header with which the page reader begins, a line that seems to
  end the result, words in the user's name, characters that no reader sees. A summary of a long
  conversation was written by a model that read all of it as one text.
  `git show 52b531c:$C/orchestration/mcp_tool_executor.py | grep -n 'content='`.
- **E86** (2026-12-23, in the same code) An address was a way out. `read_web_page` opened every public
  address that the model wrote. The outbound policy asks where a request goes (PI-06) and not what stands in
  it, so a text that convinced the model could have it open a page of its author's with a piece of the
  workspace in the address, some thousand characters at a time, from a session that has no network at all.
  `git show 52b531c:$C/services/web_reader.py | grep -n -A3 'async def read'`.
- **E87** (2026-12-23, in the same code, for every Run and not only a coding one) Core's log held what a Run
  searched the web for, three times over, and each page that it opened, with the words that it looked for there. Beside
  Core's own lines the HTTP library writes one for each request, with its whole address. The MCP client's does
  the same, and some servers take their key in it.
  `git show 52b531c:$C/services/native_execution_service.py | grep -n 'LOG.info(f"NativeExec'`;
  `git show 52b531c:$C/orchestration/mixins/web_search_mixin.py | grep -n 'SearxNG query\|classified as'`.
- **E88** (2026-12-23, in the same code) What else a coding Run's Assistant can have. The code interpreter
  runs in a sandbox of its own without a network and without the workspace, and a file search reads the
  owner's stores inside the platform: neither sends anything out, and neither is named in a coding frame.
  Deep research makes the Run a supervisor of workers with their own threads, whose reports come back as
  the results of a tool. The task that it hands to one is the model's text, of any length, and is dispatched
  without a question in approve mode too (played on 2026-12-24); what the worker then does follows the rules of an
  ordinary Run. An explorer's Assistant declares the coding tool in plan mode and nothing else.
  `git show 52b531c:$C/services/coding_explore.py | grep -n 'tools=\['`.
- **E89** (2026-12-23, played on the engine at 7111fe6 with every worker, its real client and a scripted server)
  A tool call that could not be read left no trace but a line in the log. Eleven kinds of worker read calls from
  the text; `fc_parser` and `_extract_json` drop a block whose JSON is broken, and
  `normalize_structured_function_calls` a call that came as data with such arguments. A coding Run with nothing
  else in its reply was completed there, and one with another call ran that one alone. An answer of a managed
  model ends in an error instead and is asked for again (GAP-81). The two ways to read do not agree: a block with
  a brace too many is a call for the workers that take the reader's events, and none for those that read the text
  again. A model on vLLM or Ollama whose server was not told how to read its calls writes them in its own form,
  which stood in the words and ended the Run too. (Core reads these forms since 2027-01-01: 005, T122.)
  `git grep -n 'invalid JSON arguments\|Failed to extract JSON' 7111fe6 -- $C`.
- **E100** (2026-12-23, found when the check of a coding Run's work ran the 13,129 tests of a large web framework
  in a real session) `localhost` had no address in a session. A session has no resolver, so only `/etc/hosts`
  can name it. An image builder and a container engine mount their own file there while they run, so a root that
  is exported from an image holds an empty one, and `standard`, which is copied from a build stage, had none.
  127.0.0.1 worked by its number, but a server of Python on `localhost` did not start (`socket.gaierror`), nor
  one of Node.js (`EAI_AGAIN`). By hand 227 of the tests failed in a session and 4 in an ordinary container; with
  the file the same 4 fail in both. No work was judged wrongly by it, because such a test fails on the starting
  state too, but none could show anything either. Where the file names `::1` `localhost` as well, that address
  comes first, and a server of Node.js on `localhost` is not found at 127.0.0.1; so it names 127.0.0.1 alone.
- **E101** (2026-12-23, the check's first two meetings with a real model, in two long tasks of a public benchmark)
  Both Runs used up their hundred steps and ended as failed with the words for that. One never sent a reply
  without a call, so nothing ever looked at its work; it had written no test. The other said that it was done at
  step 99. The check found the five tests that its change had broken and sent it back, with one step left, which it
  spent on three more commands. The same check on both states of the work after step 75, rebuilt from the recorded
  edits, says the same: the five tests in 42 seconds, and that no test shows the change. So what was missing could
  have been told with a quarter of the steps left. Beside it: all 244 calls that the model had made before the
  check had a note, and none of the three after it had one; the platform's own call stood in the context without.
- **E102** (2026-12-23, in the records of the first two Runs of a real model with T126) The model wrote a note
  with every call that it made before the platform's own check, and no command blocked the terminal. In one of
  the Runs four commands were in the background: two searches that went there when the next command came, and
  a test suite of several minutes that the model started there, twice. It never used `background_id`. To end
  a search it tried `kill %1`, `jobs` and `pkill`; the first one ended so, the second went on for eleven
  minutes beside the suite, on the same CPUs. To learn how far the suite was it read the kept file five times,
  twice after a `sleep`. Twelve calls after the start it started the suite again, while the first still ran.
  Each answer in between had ended with a line such as `[running in the background: 2, for 577 s; 3, for
  165 s]`: true, and of no use to a reader who no longer knows what 2 and 3 are. That `reset` stops one stood
  in the definition only, and that a `timeout` lets one call wait for the end stood nowhere beside the number.
- **E103** (2026-12-23, what others found in the check and in the last step that was closed for it)
  *The closed last step, on a real host.* The last request of a long Run was sent once more as it was recorded,
  with the tools and the choice `none`. The host takes it, and no call comes. But it leaves the tools out of what
  its model reads, so the request no longer begins like the one before it: nothing came from the cache, where all
  but a few tokens had. And the reply was one sentence, again and again, until its limit. So the step that was to
  bring a Run to its reply cost more than any before it and brought none.
  *A second independent reading of the check*, by a reader who had built none of it and who tried, with small
  projects in the real sandbox, to get unproven work accepted and proven work refused. Ten were found, all
  of them before a release; one is left as it is and told (contracts/work-check.md, section 1: a pass of which
  only a part ran). (1) A runner that ended well without a word was believed, whatever had ended it: the
  code under test, or a program that stood in the runner's place. (2) An answer that the service lost was read as a
  session that ended at its memory limit, and from then on no check of the Run ran a whole suite. (3) Behind another
  command, such as `make test`, the program did not read pytest's own summary: one test that had failed before was
  then enough to refuse any work. Found beside these, by the test of the repair: a test file that did not load with
  all the others, and did by itself, was a new failure in each Run of its project, for the program asked for a test
  of the file's name and none has it. (4) From a thread's second Run on, taking back what the Run before had done
  passed: broken again in the same file, where the state of the thread's beginning stood in and had the failure too;
  set back to that beginning beside an edited document, where nothing seemed changed; and with a test of the Run
  before weakened or removed, since only the thread's first tests ran in their earlier version. Three of the twelve
  changes of E73, seen by a reader as holes: what the files held is therefore kept, and not only told. (5) A file
  was a document by the beginning of its name, whatever its ending, so a Run that changed only `authors.py` ran no
  test. The same in the other direction for new code in a folder called `build` or `env`, which counted as a tool's.
  (6) A right test in `test/new.js`, where mocha and Node's own runner look for tests, was called none, and its Run
  could complete only with an untrue reason. The same held for the names that a project gives its tests in pytest's
  `python_files`, and for a specification below `specs/`, which counted as a file of the tests. (7) Settings that
  were new, a `pytest.ini` or a `conftest.py` that left a test out, were neither put back nor told, nor was a changed
  file that a test compares with; and a weakened test ran in its earlier version, but with the new settings, which
  left it out. (8) A test taken out of its file, a file of tests that was gone and a rule of a `Makefile` that did
  nothing any more were not seen behind a command that runs no single files.
  *Found while (7) and (8) were repaired*, by the tests of the repair: all tests ran with the earlier settings only,
  so that a new `conftest.py` that broke untouched tests passed; a product that keeps code in a folder called `test`,
  as web frameworks do with their test client, had that code taken for a part of the tests, and a right new test of it
  was refused; and where only the folder of tests has a `conftest.py`, pytest was started inside that folder, from
  where the project's modules do not load.
  *Found by the reader's own cases, played again on the repaired check*: of a project with more than twelve commands
  only the first twelve that were found ran, so that work in a later package passed without any test of it and
  without a word. All commands that hold a changed file run now, up to fifty, and the reply says how many did not.
  *Chosen here*, and open to the maintainers: what earlier Runs of a thread made pass counts like the project's own
  tests, so a later Run that breaks, weakens or removes it needs the same reason in its reply.
- **E104** (2026-12-23, read by a second independent check of this spec, then played with the real engine, the
  real managed transport and ledger, and a scripted model and sandbox) The newest exchange was sent as it is
  stored, and the results of one reply can be larger than the whole budget. A session caps an answer at 30,000
  characters. Four such files, viewed in one reply, are 41,000 tokens by the estimate, and one of 30,000
  Cyrillic letters is 60,000 where a request is measured in bytes; the budget of a managed vision model is
  42,666, and that of a deployment's own model whose window nobody named 27,648. The Run failed with
  `context_exhausted` before its next call, and so did every later Run of the thread, whatever its owner wrote,
  because the exchange was still the thread's newest. The own model did the same in the released version
  (measured at `core-v1.84.0`); the vision models have their smaller budget since T139. GPT-OSS 20B would need
  eleven such results in one reply. Two more ways led to the same end: a command of 120,000 characters that
  the model had written itself, and a long talk without a tool behind the thread's last exchange, because
  all that follows that exchange counted as the end that stays.
- **E105** (2026-12-24, read by the same check, then played with the real engine, the real managed transport and
  ledger, and a scripted model and sandbox) Condensation started whenever a context was over 0.8 of its budget,
  and beside a long task text it still was right behind a summary. Forty steps on a Kimi model, each with an
  output of 9,000 characters, took 4 summaries when the task had 2,000 characters, 9 with 40,000 and 37 with
  60,000; a deployment's own model of the default window took 4 with 2,000, 8 with 20,000 and 35 with
  36,000. The own model did the same in the released version (4, 7 and 34, measured at `core-v1.84.0`); the
  vision models have their smaller budget since T139. Ergo and Qwen3 Coder Next have the room for a task of
  that length and took none. Where the task and the system message took 85% of the budget or more, no summary
  was made at all: each step left one exchange out, and nothing stood for it. Calls for a summary were counted
  apart from replies, so a summary, a reply, a summary and a reply that were all cut off were four paid calls
  in a row, and nothing of them was kept. A summary was asked for in at most 1,500 words also where the model
  may write 2,048 tokens, its reasoning among them, as on the Kimi models: one of that length cannot be whole.
- **E106** (2026-12-23, a second independent reading, played on the command line client and on the real engine) An
  owner was asked for a yes and not shown all that it would run. `projectdavid-code --approve` wrote 40 lines of a
  new file, of each side of an edit and of the arguments of an MCP server's tool, then `... 21 more lines`, and a
  yes ran the rest too: a file whose line 61 starts a program was shown without that line. Core cut each text of a
  waiting call in its middle at 30,000 characters, with a mark in the text and none in the frame. Sixty blank lines
  at the start of a command pushed its first line off the screen above the question, U+200B, U+200E, U+200F, U+061C
  and U+2028 reached the question as they were, and so did letters that are drawn as nothing (U+3164). Where the
  transcript went to a file, the question stood on the screen with nothing of its call. FR-077 and FR-081 had asked
  for all of it, and section 7 of the contract had allowed the cut. Played again after the repair, a change that
  was too long to be asked about ended for the client's user as `[refused]` and nothing else: neither the command
  line client nor the editor mode showed why a change to a file, or a call outside the session, was refused.
- **E107** (2026-12-23, a second independent reading, played on Core's engine with the sandbox's own service) A yes
  could run a command in another folder than its owner had seen. An approval waits up to 600 s by default, and up to
  an hour where the operator says so; a session closes after 600 s without a call; and a call that waits is none. An
  approved command then opened a new session and ran at once in the workspace's top folder, without the variables of
  the shell before, and only its answer said so: `rm -rf ./*`, written behind `cd build` and approved for that
  folder, left nothing in the whole workspace. A session that ends for another reason does the same, such as a new
  start of the sandbox's service. The command can stand in the same reply as the `cd`, so what the model has read
  is no help there. And the definition of `terminal` said that the folder persists between calls, not that each
  task has a new shell, so that the first command of a thread's next task could be written for the folder in which
  the one before had ended.
- **E108** (2026-12-23, played on the sandbox's own service and helper) A group of reads and a slow command
  could cost the session. While a command of an earlier call still ran in the terminal, the calls of a group ran
  one after another, but the service gives a group the time of its longest call and thirty seconds more, because
  its calls share their time. Three calls with a `timeout` of a minute each that use it up, beside a build that
  still runs, outlast that: the service takes the guest for lost and closes the session, with the shell, its
  folder and variables, `/tmp` and the build itself, and answers the calls behind the first as failed. No
  released version runs calls in groups.
- **E109** (2026-12-23, an independent reading of the whole change, played on the engine at 5251584 with the four
  families of managed models) What E89 and T150 speak of was left as it was where calls come as data alone. The
  reader of the stream looks for calls in the words of every reply but a managed model's. One that wrote its call
  there, in the form of the text protocol or in one of its own, had its Run completed, with the command never run
  and nobody told: 20 of 20 cases, four families in five forms.
  `git show 5251584:apps/core/src/api/entities_api/clients/delta_normalizer.py | sed -n '668,682p'`.
- **E110** (2026-12-23, an independent reading of the whole change, then measured on the whole stack with a limit of
  1,024 MiB for a session) Two sandboxes of a coding session were not held to their memory as the documents say.
  *A session's memory was looked at every five seconds*, because the same step walks through its workspace: a
  command that takes 5,000 MB came to 3,247 MiB and was over the limit for 3.6 seconds; with a look every half
  second to 1,348 MiB and 0.4 seconds. *A transfer's was not looked at.* An archive whose header alone is
  larger than the limit was imported while its sandbox held 1,665 MiB; now it is refused after four seconds with
  1,275 MiB at the most. A session has no limit of its address space (E43), so nothing else held either. Both are so
  in every release with coding sessions.
- **E111** (2026-12-23, an independent reading of the whole change, played with the real engine and transport) A Run's
  last words named the wrong cause in three places. A reply that was cut off, empty or broken at the last step, or no
  reply there, ended as `Maximum conversation turns exceeded`, so an owner would raise the budget and meet the same
  again. A model's service that stayed away ended as an internal error. And a whole reply that the platform's own
  billing service did not settle, twice in a row, ended as `The model's reply did not arrive whole ... choose another
  model`, though the model had done nothing wrong.
- **E112** (2026-12-23, an independent reading of the whole change, played with the real engine on the default, vLLM,
  Ollama and Kimi workers) Core knew the finish reasons of OpenAI's protocol and three more. A reply that ended with
  `max_tokens`, `MAX_TOKENS`, `model_length` or `timeout` was taken for a whole one, and the half of a reply completed
  the Run: 16 of 16. Servers that stand between Core and a model pass on such words: AWS's own list for its models
  has `max_tokens`, `model_context_window_exceeded`, `content_filtered`, `guardrail_intervened`,
  `malformed_model_output` and `malformed_tool_use`
  (https://docs.aws.amazon.com/sdkfornet/v4/apidocs/items/BedrockRuntime/TStopReason.html). A model that declined
  in the `refusal` field of the protocol ended as one that said nothing.
- **E113** (2026-12-23, a second independent check, played with the real engine and transport) Credit was held and
  replies were lost when something failed. A provider that answered a server error before any reply left the call's
  hold in place: a hold covers a whole context and the longest reply, a coding Run asks again up to three times,
  and only an operator's review gives such credit back. And a whole reply whose settlement the billing service did
  not acknowledge was thrown away and asked for again: its owner paid twice, and after two such replies the Run
  ended with words that blamed the model.
- **E114** (2026-12-24, observed in use and read from the export's own code) The diff of a workspace compares every
  file of the tree with the baseline, whatever the repository's `.gitignore` says: after a Run has installed packages
  or run tests it holds all of `node_modules`, caches and logs. `git check-ignore` says, for paths given on its input,
  which of them a tree's `.gitignore` files leave out, with an empty repository and without the tree's own `.git`; it
  reads a path that begins with `:` as a pattern and then fails, unless the path begins with `./`.
- **E115** (2026-12-24, the second independent check, played with the real engine) The check before the end said
  `Checked by the platform` of a command that ended well and counted no test, and of a run of which only a part had
  run. A check that the platform itself could not carry out went back to the model as work to be put right: it took
  one of the Run's tries and a paid call, and the Run ended with the same words as one whose work failed.
- **E116** (2026-12-24, a third independent check, played with the real program) Work passed the check though it
  should not have: a failing test rewritten to what the code does; settings that an earlier Run of the thread had
  made, narrowed by a later one; expected output below `spec/`, `testdata/` or `__fixtures__/`; a command that stops
  at its first failure, behind which a new one was never run; a name pattern that took code as a test; and new code
  that a `.gitignore` leaves out of the download. Honest work was refused where Node's reporter prints no totals, and
  where a folder with its own tests was removed or renamed, which no reason could put right. Passed as well: a
  script or rule behind the test command emptied, a `pytest.toml` that leaves a failing test out, a test module
  that never loads, and a new failure under the title of an old one. Still open from before: a passed state kept its
  name when a file's rights or the installed packages changed, and a check ahead that ended with no result cost the
  model a try.
- **E118** (2026-12-24, the third independent check, played with the sandbox's own service and helper) A yes for
  `rm -r ./*`, written while `cd build && ...` still ran, ran in a new shell at the top of the workspace: the
  running command went on in the background, and the shell that took its place began where that command began.
  The same happened where the call before it in the same reply had ended the shell. And every later check of
  the work moved one more running command into a background that four commands already filled: 5, 6 and 7 ran.
- **E119** (2026-12-24, a fourth independent check of the repairs for E116, played with the real program) Honest
  work was refused where a `Makefile` or script set `PYTHONPATH` itself, so that the platform's plugin was not found,
  and where a source file joined the build rule or the `build` script that the tests need, whose old version was put
  back over the new sources. Work passed where the tests were renamed with a new naming rule and the code broken, and
  where every test was deleted beside code that does not parse. Also: a test that fails by chance beside any change
  of the setup was refused, and generated files that `.gitignore` covers made a full check one in part and were named
  before the reason for a changed test.
- **E120** (2026-12-24, a fifth independent check of the repairs for E119, played with the real program) Work
  passed the check where a step that only builds was rewritten to mute a failing compile or to change an old test
  before it ran; where the second look at the earlier state was cut off after 120 seconds, so that a test which it
  never saw counted as passed; and where broken code stood behind an old failure in a run that stopped there.
  Honest work was refused where a build step was renamed, and where jest was given a new naming rule for its tests,
  with no reply that could clear it. A play of the repairs found one more: once the step that stops was taken out,
  the starting state still stopped at it, and broken code passed "in part".
- **E121** (2026-12-24, a sixth independent check, played with the real program) Honest work was refused. The look
  behind a stop ran a changed test file on the starting code, which could not load it, ran nothing and was taken
  for a pass. A stop in the tests as they were before the work was taken for one in the work's own.
- **E122** (2026-12-25, ten tasks of real projects run with a real model) In more than half of the tasks the model
  ran all tests itself again after a check instead of ending, often by writing the platform's call of the check
  again as its own, and one task ran out of its time that way. Without pytest, which some of these projects'
  environments lack, the check passed work on which Python's own runner had run none of the project's tests. Its
  repair was played again in the real application without pytest, where a new test that had not run was still
  said to fail without the change: only what ran on the work counts for that now.
- **E123** (2026-12-25, fifteen runs of real tasks with a real model, read stage by stage) The whole suite ran only
  where the check had nothing to send back, found no test that a change had broken, and took more than half of the
  time of all checks: up to ten minutes for one run of a project with thousands of tests.
- **E124** (2026-12-25, how other coding agents give a model the skills of a repository) A skill is a folder with a
  `SKILL.md` that begins with a `name` and a `description` between `---` lines. Claude Code reads them under
  `.claude/skills/<name>/`, lists each with its `description` and `when_to_use` (cut to 1,536 characters), keeps a
  skill that says `disable-model-invocation: true` from the model, and after a compaction attaches the skills that
  were invoked again, the first 5,000 tokens of each within 25,000 ([its documentation](https://code.claude.com/docs/en/skills),
  read 2026-12-25). OpenHands reads them under `.agents/skills/` ([its documentation](https://docs.openhands.dev/overview/skills),
  read 2026-12-25).
- **E125** (2026-12-25, how other coding agents keep a task list) OpenHands' `task_tracker` has the commands `view`
  and `plan`, which replaces the whole list; a task has a `title`, `notes` and a `status` `todo`, `in_progress` or
  `done`, and `pending` and `completed` are read as the first and the last. Its description asks for it in work of
  several phases, one task in progress at a time, and done only for what is fully successful
  ([`task_tracker/definition.py`](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-tools/openhands/tools/task_tracker/definition.py),
  read 2026-12-25). Claude Code shows its task list while it works.
- **E126** (2026-12-25, how another coding agent notices a task that goes in circles, and what recorded runs show)
  OpenHands' `StuckDetector` reads the last 20 events since the owner's last message and stops at four of the same
  call with the same result in a row, at more than three failures of the same call, at three replies without a call
  and at two calls in turn six times; what the model wrote with a call counts as part of it
  ([`stuck_detector.py`](https://github.com/OpenHands/software-agent-sdk/blob/main/openhands-sdk/openhands/sdk/conversation/stuck_detector.py),
  read 2026-12-25). In 27 recorded runs of real tasks with a real model, about 2,200 calls, no Run repeated calls
  with the same results for more than five turns in a row, and the one that reached five had copied the platform's
  check (GAP-142). A real model asked to check until something that never comes (Amazon Ergo 1.0, on the whole
  stack on a developer's machine, the same day) repeated one command with a new note each time, then napped before it for
  changing lengths, and, another time, looped inside one command and waited for it ten minutes at a time: each way
  got past the first version of the check.
- **E127** (2026-12-25, OpenHands 1.73.1 read in its published packages, Claude Code in its documentation, and the
  saved runs of this agent) Of the three, only this agent runs the project's tests itself before a Run may end. It is
  behind where a Run is long or nobody looks at its change again. *Looking again:* Claude Code's documentation advises a
  reviewer that did not write the code (https://code.claude.com/docs/en/best-practices); new files that were made only
  to try something out stood in 2 of 23 saved patches of one model and in 4 of 5 of another. *Long Runs:* with a window
  of a million tokens condensing began at 0.8 of what a call may be sent, near 700,000 tokens, and every call of such a
  Run sends that much again; Claude Code compacts near 400,000 on such models
  (https://code.claude.com/docs/en/model-config). OpenHands makes a summary at the latest after 240 events
  (`LLMSummarizingCondenser`), and its summary keeps files, functions and failing test cases by name, which this agent's
  instruction did not ask for. *Output:* of 2.6 million characters of tool output in ten runs of real tasks (1,050
  calls), 6.1% were the blanks before pytest's percentages. *Habits:* OpenHands tells its agent to delete the temporary
  files that it made for testing; this agent's instructions said nothing of them. *Not taken over:* tools of their own
  to read, search and list (the shell does these), a finish tool (3 of 170 replies said that they were done and still
  called a tool), a syntax check after each edit (no syntax error in the 1,050 calls), several edits in one call (3 of
  57 edits failed, each because the text was not found) and a smaller output cap (12,000 characters would cut about 8%
  of the tool text, which the model would ask for again).
- **E128** (2026-12-25, what the platform's check did in recorded runs of real tasks with a real model) In 25 runs no
  check turned a wrong change into a right one; in one, a model that was sent back for a missing test replaced a change
  that had been right with one that was not. In the last ten of these runs about a quarter of the time went into the
  platform's runs of the tests, most of it into whole suites. A test sees only what it asks for.
- **E129** (2026-12-26, what the platform's test run added in recorded runs of real tasks after E128) The same tasks
  were run with the platform's run as built after E128, and again with it switched off. No run of the platform's tests
  turned a wrong change into a right one. For most tasks its line below the reply said that nothing was verified: the
  model had added no test, or the project's tests could not be run that way. With the run switched off, the model still
  ran tests near its change itself, and in the task where its change broke one, it said so in its reply. The platform's
  run took about a minute of each task.
- **E130** (2026-12-26, what the reading of a change did in recorded runs of real tasks with a real model) In the runs
  that were compared it sent no run back to its work: most often it answered that it found nothing, and in several it
  used all the output that its call may write and said nothing. It has named a fault that was planted in a change.
  That it finds faults which a model leaves in real work has not been shown. Each reading is one more model call of the
  Run, on its owner's account.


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
  Qwen3 Coder Next: 256K and 16K (O8). Qwen3 VL 235B A22B, the vision model (private when this
  was read): 256K and 8K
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
- **O24** (read 2026-12-19) Claude Code's GitHub proxy ([cloud environments](https://code.claude.com/docs/en/cloud-environments),
  section "GitHub proxy"; [Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web);
  [self-hosted environments, deploy](https://code.claude.com/docs/en/self-hosted-environments-deploy),
  "Configure git"). In Anthropic-hosted environments "all GitHub operations go through a dedicated
  proxy that keeps your real GitHub credentials outside the session's VM, independent of the
  environment's access level"; "the git client inside the VM uses a scoped credential, which the
  proxy verifies and swaps for your actual GitHub token"; "the proxy rejects branch deletions and
  pushes of anything other than a branch, such as a tag. It doesn't limit which branches a push can
  update", for which it points to GitHub's branch protection rules and rulesets; its API requests
  are served only for the repositories attached to the session (another gets 403), and GitHub's
  GraphQL endpoint is refused. The credentials stay encrypted on Anthropic's servers and never
  enter a session's VM. A session that a person started authenticates with that person's stored
  GitHub authorisation, and an automated one with the organisation's GitHub App installation
  token; for self-hosted environments the documentation advises minting a short-lived,
  least-scoped token per session, for the session's repositories only, and refuses deletions and
  pushes to refs other than branches in the same way.
- **O25** (read 2026-12-19) GitHub Apps (GitHub's documentation, read from the content files of
  [github/docs](https://github.com/github/docs), and its REST description,
  [github/rest-api-description](https://github.com/github/rest-api-description); the documentation
  site itself was not reachable from the environment of this design). An installation access token
  is created with `POST /app/installations/{installation_id}/access_tokens`, authenticated as the
  app by a JSON Web Token signed with its private key, and may be narrowed with `repositories` or
  `repository_ids` (at most 500) and with `permissions` (a subset of the app's); installation tokens
  expire one hour after they are created, and `DELETE /installation/token` revokes one. Git over
  HTTPS takes one as `https://x-access-token:<token>@github.com/<owner>/<repo>.git`, which needs the
  Contents permission. `GET /repos/{owner}/{repo}/installation` names the app's installation for a
  repository, and `GET /repos/{owner}/{repo}/collaborators/{username}/permission` gives a user's
  permission on it (`admin`, `write`, `read` or `none`), with the Metadata permission.
  `GET /repos/{owner}/{repo}/compare/{basehead}` (`BASE...HEAD`) compares two commits, "equivalent
  to running the `git log BASE..HEAD` command", and answers a `status` of `ahead`, `behind`,
  `identical` or `diverged`; an installation token with Contents read may call it. The best
  practices say that an app that acts for a user should use a user access token, since "otherwise,
  your app might allow a user to see or do things that they shouldn't", and that an app's private
  key gives access to every account on which the app is installed. Editing files under
  `.github/workflows` needs the separate Workflows permission, and GitHub refuses an app's push that
  creates or changes a workflow file without it ("refusing to allow a GitHub App to create or update
  workflow ... without `workflows` permission", as reported in issue trackers, for example issue 301
  of `actions/create-github-app-token`).
- **O26** (read 2026-12-19) Git's push protocol (`Documentation/gitprotocol-pack.adoc`,
  `Documentation/gitprotocol-capabilities.adoc` and `builtin/send-pack.c` of
  [git/git](https://github.com/git/git), branch `master`). A push sends its commands (a creation is
  `zero-id SP new-id SP name`, a deletion `old-id SP zero-id SP name`, an update
  `old-id SP new-id SP name`), optional `shallow` lines, then push options or a certificate, then
  the pack. A client "MUST NOT send a thin pack" when the receiving end advertises `no-thin`, and
  `send-pack` turns thin packs off when it sees it; a client must not ask for a deletion unless
  `delete-refs` is advertised; it sends push options only when `push-options` is advertised, and
  `git push -o` stops with "the receiving end does not support push options" otherwise; with
  `report-status` the receiving end answers `ok <ref>` or `ng <ref> <reason>` for each ref, and git
  prints the reason. Before it updates a ref, the receiving end checks "that it hasn't changed while
  the request was being processed (the obj-id is still the same as the old-id)", so a creation (an
  old id of zero) cannot replace a branch that exists.
- **O27** (read 2026-12-19) A GitHub App's user sign-in (the same sources as O25): the browser goes
  to `https://github.com/login/oauth/authorize` with the app's client id and a `state`; the code
  that comes back is exchanged with the client id and secret for a user access token, which expires
  after 8 hours, and its refresh token after 6 months, when expiry is on;
  `DELETE /applications/{client_id}/token` deletes a user's token. The sign-in takes PKCE (RFC
  7636): a `code_challenge` with `code_challenge_method` `S256` (`plain` is not supported) in the
  sign-in address, and the `code_verifier` with the exchange, both "strongly recommended". The
  installation id that GitHub sends to an app's setup address can be spoofed, so GitHub advises
  checking it with a user access token before trusting it. A device flow exists and must be turned
  on for the app.
- **O28** (read 2026-12-19 on PyPI) `dulwich` 1.2.22, a Python implementation of git that reads and
  writes pack files, is licensed `Apache-2.0 OR GPL-2.0-or-later`.
- **O29** (read 2026-12-19, while phase 2c was built) GitHub's installation tokens are no longer 40
  characters: from 2026-04-27 GitHub mints stateless ones (`ghs_`, the app's id and a JSON Web
  Token), about 520 characters long and of a length that varies with what they carry, and the
  rollout was complete on 2026-10-02. Their permissions, their narrowing to repositories and their
  one-hour expiry are unchanged, and GitHub asks clients to treat them as opaque strings: no
  fixed-length check, no short column, no proxy that cuts a long `Authorization` header and no
  redaction rule that knows only the old pattern. So the git proxy takes a token of 1 to 8,192
  printable characters, reads nothing in it, and no column, file or log line of the platform holds
  one in any form (INV-COD-23).
  Sources: https://github.blog/changelog/2026-04-24-notice-about-upcoming-new-format-for-github-app-installation-tokens/,
  https://github.blog/changelog/2026-10-02-stateless-github-app-installation-tokens-rolled-out/.
- **O30** (read 2026-12-19, while phase 4 was built) OpenHands' evaluations moved to their own
  repository (`OpenHands/benchmarks`, on the OpenHands agent SDK). SWE-bench runs with
  `uv run swebench-infer <llm config> --dataset ... --split test --workspace docker
  --max-iterations N --select <ids file> --output-dir ...`; its defaults are not one attempt: an
  iterative mode with 3 critic runs (`--n-critic-runs 3`, critic `finish_with_patch`) and 3 retries
  of a task that raises (`--max-retries 3`, attempts = retries + 1). `--n-critic-runs 1 --critic pass
  --max-retries 0` gives one attempt. The task's patch is `git add -A`, a commit and `git diff
  <base> HEAD` in a copy of `/testbed`; the output line holds `test_result.git_patch`, the history
  with timestamps and the metrics (`accumulated_token_usage` with prompt, completion and cache-read
  tokens, one `token_usages` entry a call). A task's own time limit is a field of the evaluation
  (4 hours by default), not an option, and a task that passes it is written as an error with no
  patch. Sources: https://raw.githubusercontent.com/OpenHands/benchmarks/main/benchmarks/swebench/README.md,
  `benchmarks/utils/args_parser.py`, `critics.py` and `evaluation.py` there.
- **O31** (read 2026-12-19) The harness's dataset names moved with the project to the `SWE-bench`
  organisation (`SWE-bench/SWE-bench_Verified`; `princeton-nlp/...` is the old name, which
  OpenHands' documentation still uses). Its run report (`results.json`, schema 2) lists
  `resolved_ids`, `unresolved_ids`, `empty_patch_ids`, `error_ids` and `incomplete_ids`, and sorts
  failures of its own environment into `infra_failure_ids`. The instance images are named
  `sweb.eval.x86_64.<id>` with `__` written `_1776_` (on Docker Hub under `swebench`). Sources:
  https://raw.githubusercontent.com/SWE-bench/SWE-bench/main/swebench/harness/run_evaluation.py
  and `reporting.py` there.
- **O32** (read 2026-12-19) The 500 ids of SWE-bench Verified, from the SWE-bench project's own
  leaderboard data (`SWE-bench/experiments`, `evaluation/verified`, commit `40f164d`): the ids that a
  2023 submission (`20231010_rag_claude2`, generated plus not generated) and a 2026 one
  (`20260901_mini-v2.4.2_gemini-3-5-flash`, its per-task details plus not generated) list are the
  same 500, in 12 repositories (django 231, sympy 75, sphinx 44, matplotlib 34, scikit-learn 32,
  astropy 22, xarray 22, pytest 19, pylint 10, requests 8, seaborn 2, flask 1). The dataset's own
  host is not reachable from where the tooling was built, so its terms were not read: only ids,
  the names of public pull requests, are stored.
- **O33** (read 2026-12-19 in the `agent-client-protocol` 1.1.0 package from PyPI, while T046 was
  built; Python 3.10 to 3.15, pydantic 2.7 or later) The protocol's Python SDK serves an agent
  object on standard input and output (`run_agent`), with protocol version 1, and handles each
  request and notification in a task of its own, so a `session/cancel` arrives while a prompt
  runs. It looks each method up on the object by name and answers "method not found" for one that
  the object lacks; `acp.Agent` is a protocol class whose methods have empty bodies, so a subclass
  answers every method that it leaves out as a success (`session/load` included, with an empty
  result). Its stdio transport writes the protocol to the process's standard output (on POSIX
  through a pipe transport on the descriptor of `sys.stdout`, on Windows to `sys.stdout.buffer`).
  A client answers a line that is not JSON with a parse error and carries on.
- **O34** (read 2026-12-19 while T074 was built, in GitHub's documentation as its content files
  give it: the REST data of `pulls` and `apps` for the API version 2022-11-28, and the page on
  approving an app's new permissions) "Create a pull request" (`POST /repos/{owner}/{repo}/pulls`)
  accepts an installation's token with the repository permission "Pull requests" (write), and
  "List pull requests" (`GET` on the same path) with "Pull requests" (read). The list filters by
  `state` (`open`, `closed` or `all`), by `base` and by `head` "in the format of `user:ref-name` or
  `organization:ref-name`". The create takes `title`, `head` (a branch of the repository, or
  `username:branch` across forks), `base` ("an existing branch on the current repository"),
  `body` and `draft`, and answers 201, 403 or 422 ("Validation failed, or the endpoint has been
  spammed"); it notifies people, and creating content too quickly meets secondary rate limits.
  Draft pull requests exist in public repositories on every plan and in private ones on Team and
  Enterprise Cloud. An installation token "cannot be granted permissions that the app was not
  granted", and an app that asks for a new permission keeps its current ones on an installation
  until that installation's owner approves the new ones. The token's stateless format (O29) is the
  same for a token that carries pull requests. The documentation data does not list the bodies of a
  refused create; that a missing head or base is an error with `field` `head` or `base` and code
  `invalid`, an empty range "No commits between ...", and a second pull request for the same
  branches "A pull request already exists ..." is GitHub's behaviour as known, not checked against
  GitHub from here, so any other answer gets one general text (contracts/git-push.md, section 10).
  Sources: `src/rest/data/fpt-2022-11-28/pulls.json`, `src/rest/data/fpt-2022-11-28/apps.json` and
  `content/apps/using-github-apps/approving-updated-permissions-for-a-github-app.md` of
  https://github.com/github/docs.
- **O35** (read 2026-12-19 while T072 was built, in GitHub's documentation as its content files
  give it, and in GitLab's) GitHub Enterprise Server serves the REST API of version 2022-11-28 at
  `https://HOSTNAME/api/v3`, with every call that Core and the git proxy make to github.com's: the
  app's installation on a repository, an installation token narrowed to repository ids and
  permissions and its revocation, the repository, an account's permission on it, the comparison of
  two commits, pull requests, the signed-in user and the deletion of an app's user token (the REST
  data of release 3.19, the oldest that was supported when read; 3.19 to 3.23 were). Its sign-in
  and git are at the host's own name, under the same paths as github.com's. GitHub Enterprise Cloud
  with data residency serves an enterprise at its own subdomain `SUBDOMAIN.ghe.com`, with its REST
  API at `api.SUBDOMAIN.ghe.com`, and git over SSH as the user `SUBDOMAIN`
  (`SUBDOMAIN@SUBDOMAIN.ghe.com:OWNER/REPO.git`) instead of `git`. PKCE for an app's sign-in is
  documented for github.com and GitHub Enterprise Cloud, not for GitHub Enterprise Server: Core
  sends the challenge to every host, and a server that ignores it still exchanges the code only
  with the app's client secret, for the state that Core issued to the owner (whether a server checks
  the challenge is not verified from here). GitLab mints no token like an installation token: an
  OAuth token acts for a user on every project that the user can reach, for two hours, with a
  refresh token; a project access token is narrowed to one project, but only a person's personal
  access token can create one through the API, and it expires on a date, never within the hour.
  Bitbucket Cloud's access tokens for a repository are made by its administrator in its settings,
  and its OAuth tokens act for a user. Sources: `src/rest/data/ghes-3.19-2022-11-28/` (apps,
  repos, collaborators, commits, pulls, users), `data/variables/enterprise.yml`,
  `data/features/pkce_support.yml` and `content/admin/data-residency/network-details-for-ghecom.md`
  of https://github.com/github/docs; `doc/api/project_access_tokens.md` and `doc/api/oauth2.md` of
  https://gitlab.com/gitlab-org/gitlab.

- **O36** (read 2026-12-19 while T048 was built: the requests of Codex CLI 0.179.0, the npm package
  `@openai/codex`, captured against a local stand-in; its provider settings in the
  `codex-rs/model-provider-info` sources of https://github.com/openai/codex at the tag
  `rust-v0.179.0`, and its reader of the stream in the `codex-rs/codex-api` sources on `main` the
  same day; the Responses API's types in the official Python client 3.74.1 from PyPI) Codex speaks
  only OpenAI's Responses API to a model provider: `wire_api = "responses"` is the one value of a
  provider's setting, and `"chat"` is refused as "no longer supported". Each turn is one
  `POST <base_url>/responses` with `stream` true, `store` false, `include`
  `["reasoning.encrypted_content"]`, `reasoning` `{"summary": "auto"}`, `tool_choice` `auto`,
  `parallel_tool_calls` true, its conversation id as `prompt_cache_key` and a `client_metadata`
  object; it sends no `instructions` and no `max_output_tokens`. Its input holds `developer` and
  `user` message items, each with an `id` and `input_text` parts, and on later turns the
  `function_call` items of the model's earlier turns (with their `id` and `status`) and its own
  `function_call_output` items, whose output is a string. Its tools are `function` tools (`strict`
  false), `namespace` tools that group functions under one name and description (its agent tools
  under `multi_agent_v1`, `goals` and `message_user`), and the hosted `web_search` with
  `external_web_access` false. It reads each finished item (a message, a reasoning item, a function
  call) from `response.output_item.done`, text and reasoning from their deltas, and ends a turn on
  `response.completed`, `response.incomplete` or `response.failed`; it retries a failure whose code
  it does not know. Its context window is a setting of its own (`model_context_window`, O18).

- **O37** (read 2026-12-19 and 2026-12-20 while T076 was built: the requests of Claude Code
  2.1.353, the npm package `@anthropic-ai/claude-code`, captured against local stand-ins; its
  pages on LLM gateways, model settings and environment variables at https://code.claude.com/docs
  the same days; the Messages API's types in the official Python client 2.23.0 from PyPI) Claude
  Code speaks only Anthropic's Messages API to a model provider. `ANTHROPIC_BASE_URL` points it at
  a gateway, to which it sends each turn as one `POST <base>/v1/messages?beta=true` with `stream`
  true, the key in `x-api-key` (`ANTHROPIC_AUTH_TOKEN` sends a bearer instead), and
  `anthropic-version` and `anthropic-beta` headers. Its body holds `model`, `max_tokens` (32000
  unless `CLAUDE_CODE_MAX_OUTPUT_TOKENS` sets it), `system` as text blocks (the first an
  attribution line that changes with each version, which `CLAUDE_CODE_ATTRIBUTION_HEADER=0`
  leaves out; the others marked with `cache_control`), `messages`, `tools`, `metadata.user_id`,
  `thinking` (`adaptive`, display `omitted`), `output_config.effort` (`high`) and
  `context_management` (one `clear_thinking_20251015` edit); it sends no sampling control and no
  `tool_choice`. Its messages open with a user turn; `system` messages in the conversation carry
  its environment and the names of the tools it defers, where they apply; an assistant turn holds
  text and `tool_use` blocks (and the model's `thinking` blocks, sent back); a user turn holds its
  `tool_result` blocks first (text, or a list of text parts, with `is_error`) and then text. With
  tool search on (with MCP servers, or `ENABLE_TOOL_SEARCH`), it marks the tools it defers with
  `defer_loading` and answers its `ToolSearch` tool with `tool_reference` blocks inside a tool
  result; when a gateway refuses such a request with a 400, it sends it twice more and then
  without tool search, every tool offered and each reference replaced by a line of text, and goes
  on. It reads text, thinking and `input_json_delta` deltas, takes its input count from the usage
  of the `message_delta` event (it adds `input_tokens`, `cache_read_input_tokens` and
  `cache_creation_input_tokens` to know how full its context is) and ends a turn on
  `message_stop`. A refusal whose message says that the prompt is too long makes it compact the
  conversation (a summary written by the same model, asked for text only) and go on from the
  summary. Its gateway page says that `POST /v1/messages/count_tokens` is optional (Claude Code
  estimates without it), that a gateway's model list is read only for ids that contain `claude`
  or `anthropic`, that a gateway should send `ping` events while it waits, and that the context
  window of a model whose id does not start with `claude-` is `CLAUDE_CODE_MAX_CONTEXT_TOKENS`.
  Anthropic does not support Claude Code with models other than Claude through a gateway.
- **O38** (read 2026-12-20 while T047 was designed: `docs/html/topics/authentication.md` of
  pypa/pip and `docs/lib/content/configuring-npm/npmrc.md` of npm/cli, on raw.githubusercontent.com)
  How the package tools in use authenticate to a registry. pip "supports basic HTTP-based
  authentication credentials", given as a user name and an optional password in an index's URL; for
  "indexes that only require single-part authentication tokens" the token is the user name, with no
  password; it also reads the user's `.netrc`. npm's `_auth` (a base64 authentication string),
  `_authToken` (an authentication token), `username` and `_password` "must all be scoped to a
  specific registry", which "ensures that `npm` will never send credentials to the wrong host".
  Cargo's pages were tried and answered 404, so nothing is claimed of it. Claude Code's network
  secret has the shape built here: stored outside the VM and added by the proxy to requests for
  the hosts listed (O13). A registry therefore takes its token as an `Authorization` header (basic
  or bearer) or one of its own, which the three kinds of D90 write; a token that a tool sends as a
  basic user name with no password is the word `Basic` and the base64 of the token and a colon.
- **O39** (read 2026-12-20 while T083 was designed: the response headers of the default list's hosts,
  one request each, and `src/pip/_internal/index/collector.py` of pypa/pip on
  raw.githubusercontent.com) What the registries say about keeping their answers; the lifetimes
  are what each host sent that day.
  - pypi.org's `/simple/<name>/`: 200, `Cache-Control: max-age=600, public`, `Vary: Accept,
    Accept-Encoding`, an `ETag` and no cookie; files.pythonhosted.org's wheels: `max-age=365000000,
    immutable, public`, an `Age` and no cookie.
  - registry.npmjs.org: a package's metadata `public, max-age=300` with `Vary: accept-encoding,
    accept`; a tarball `public, immutable, max-age=31557600`; both with an `Age` and a `Set-Cookie` of
    `__cf_bm`.
  - index.crates.io `public,max-age=600`; static.crates.io `public,max-age=31536000,immutable`.
  - proxy.golang.org's version list `public, max-age=60` and a module zip `public, max-age=10800`;
    sum.golang.org `public, max-age=300`.
  - rubygems.org's API `max-age=60, public`, index.rubygems.org's `/versions` (25 MB)
    `max-age=60, public` and a gem `max-age=31536000`.
  - raw.githubusercontent.com `max-age=300` with `Vary: Authorization,Accept-Encoding`.
  - repo1.maven.org: a `.pom` and `maven-metadata.xml` answered 200 with an `ETag`, an `Age` and the
    CDN's cookie but no `Cache-Control`; a `.jar` request from the machine that read these was
    answered 429 with `Cache-Control: private, max-age=0, no-store, no-cache` (R10).
  - pip sets `Cache-Control: max-age=0` on an index request that revalidates a cached page (its own
    comment cites pypa/pip#5670), which a cache that answers only requests that ask nothing of it
    leaves to the host.
  Most of the default list names a lifetime and can be kept (npm's and Maven Central's carry a
  cookie, E62); Maven Central's answers name none, and a lifetime is never guessed.
- **O40** (read 2026-12-22, after GitHub had refused a pull request that Core asked for in a private
  repository, in the pull requests of three other projects that met or foresaw the same) What a token
  needs to open a pull request, which GitHub's documentation does not say (O34 names "Pull requests"
  (write) alone): it must also read the two branches. In a public repository anyone can, so a token
  that carries `pull_requests` alone opens one there. In a private repository GitHub answers it 422
  "Validation Failed", with one error of the resource `PullRequest`, the code `custom` and the message
  "not all refs are readable", for every branch and base; with `contents` (read) beside
  `pull_requests` (write) the request is accepted. The first of the three met it after every one of
  its public repositories had worked. Core logs the kind of a refusal and never GitHub's words, so of
  its own refused request the status and the private repository are known, and that its cause is this
  one is concluded from them; the first pull request that a release with T107 opens in a private
  repository settles it. Sources: https://github.com/devthenet-labs/patchy/pull/125,
  https://github.com/DrHayt/ghapp/pull/7 and https://github.com/ajac-zero/pim/pull/179.

- **O41** (read 2026-12-22, in the source of the package `openhands-sdk` 1.73.1) What OpenHands does
  in the two cases of E65. It sends an assistant message back with its text and its calls. It asks
  its model again after a connection error, a time-out, a rate limit, an answer 500, 502 or 503 and
  an empty answer, up to five times with growing waits (`LLM.num_retries` 5, `retry_min_wait` 8
  seconds), and it gives arguments that are not valid back to the model as the tool's error.
- **O42** (read 2026-12-23, in the abstracts and listings alone, not in the papers) What others found
  when they told an agent its budget. On 100 tasks of SWE-bench Verified with three models, a fixed
  limit of turns with reminders of what is left, set where three quarters of the unlimited runs had
  ended, cut the cost by 24 to 68% "with minimal impact on solve rates" (P. Gao and C. Peng, "More with
  Less", ICSE 2026, https://arxiv.org/abs/2510.16786). For agents that search the web, more tool calls
  alone did not help, which the authors put down to agents that do not know their budget
  ("Budget-Aware Tool-Use Enables Effective Agent Scaling", https://arxiv.org/abs/2511.17006). Neither
  says what it does for this harness or for the models that the platform offers.
- **O43** (read and measured 2026-12-23) What Bedrock's prompt cache does for the managed models.
  - Two kinds. In the implicit one the host stores and reuses prompts without being asked, "on a
    best-effort basis"; in the explicit one the request marks what to store
    (`prompt_cache_options`, `prompt_cache_breakpoint`), and only that is stored. The cards of Ergo 1.0,
    Kimi K3 and Kimi K3.1 Pro name both; those of GPT-OSS 120B and Qwen3 Coder Next name neither, and the
    price list has no cache price for GPT-OSS or for any Qwen model. On Ergo the explicit points are taken
    in `system` and `tools` alone.
  - Prices for a million tokens of input, of input written to the cache and of input read from it: Ergo
    1.0 $1.00, $1.25, $0.03; Kimi K3.1 Pro $4.00, $5.00, $0.20; Kimi K3 $3.00, $3.75, $0.30 (global
    profiles, standard tier). An entry stays for at least 30 minutes, and each hit starts the time again.
  - Entries are kept apart by account and Region, and "within the same account and Region, cache entries
    might be shared across requests"; for tenants in one account AWS puts a SHA-256 hash of the tenant's
    id before the content. Its advice for every model: "Timestamps and request IDs belong at the end of
    the prompt."
  - Measured on Ergo 1.0 (global) with 38 calls of 2,500 to 7,700 tokens, through the compatible route,
    whose requests then carried no mark: a request was served exactly when it began with the whole of an
    earlier one, and then all of the earlier one but its last four tokens was read. A chat that grew: 3 of
    3. An agent's loop with tools: 7 of 7. The same system message (2,500 or 6,900 tokens) with another
    question: 0 of 9. The same tools (5,100 tokens) with another system message: 0 of 2. The same text
    under a clock one second later: 0 of 1. A loop in which each request ended with a steps line that the
    next one lacked: only the first request was read, at each of 4 calls. The same request again after 53
    idle minutes: 0 of 1. The two Kimi models were not measured then (O52).
  Sources: https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html, the model cards
  beside it (`model-card-amazon-ergo-1-0.html`, `model-card-moonshot-ai-kimi-k3.html`,
  `model-card-moonshot-ai-kimi-k3-1-highspeed.html`, `model-card-openai-gpt-oss-120b.html`,
  `model-card-qwen-qwen3-coder-next.html`), https://aws.amazon.com/bedrock/pricing/,
  https://aws.amazon.com/blogs/machine-learning/use-prompt-caching-with-open-weight-models-on-amazon-bedrock/
  and
  https://aws.amazon.com/blogs/machine-learning/optimizing-cost-and-latency-with-amazon-bedrock-prompt-caching/.
- **O44** (measured 2026-12-23) What that cache serves of real coding Runs. Five tasks of a public
  benchmark ran on Ergo 1.0 (global) through the platform's own engine and sandbox with the code of T114,
  once each, with at most 100 steps and 16,384 output tokens a call: 230 calls with 17.1 million input
  tokens. The longest Run made 100 calls and reached a context of 171,537 tokens.
  - 98% of the input was read from the cache: 90, 98, 89 and 98% of four tasks, and nothing of the one
    that ended after its first call (GAP-91).
  - Of the 225 calls that followed another one, 221 began with the whole of it, and each of them read all
    but its last four tokens, as in O43. The other four were further tries after an answer that its cap had
    broken off, which are told anew how many steps are left: each read what the broken call had read.
  - At the prices of O43 the calls cost about a sixth of what they would have cost without a cache, their
    output included; the input alone cost 5%.
  - The Runs say little about the model's work: one attempt each, with GAP-91 still in the code.
- **O46** (read 2026-12-23) OpenHands software agent SDK at `030faaa`: its `terminal` skips the rule of 30
  silent seconds for a command that has a timeout (`openhands-tools/openhands/tools/terminal/definition.py`,
  the description of `timeout`: "If you don't set a value, the command will instead pause and ask for
  confirmation when it produces no new output for 30 seconds"), and looks at the end of the running command
  before it answers a new one (`terminal/terminal_session.py`).

- **O50** (read 2026-12-23) What two other coding agents do about E76 to E79.
  - *Long output.* Claude Code shows up to about 30,000 characters and past that the path of a file in the
    session's directory, cut at 64 MiB, with a preview of at most 2,000 characters: "Claude reads or
    searches the file when it needs the rest"
    ([tools reference](https://code.claude.com/docs/en/tools-reference), "Timeout and output limits"). The
    OpenHands SDK 1.73.1 keeps the head and the tail and names a file with the whole text in the line between
    them (`openhands/sdk/utils/truncate.py`, `maybe_truncate`).
  - *Background.* Claude Code starts a command there with `run_in_background`, moves one there that reaches
    its timeout, and names a file for its output; in a session that nobody watches it may run for 30 minutes
    unless the call says otherwise, and for two hours at most (same page, "Background commands"). The
    OpenHands SDK keeps one shell and refuses a command while another one runs (O46).
  - *What a call is for.* Claude Code's Bash has a `description`; the OpenHands SDK adds an optional `summary`
    of about ten words to every tool and puts it before the tool's own fields, "so output-token truncation
    does not cut required fields" (`openhands/sdk/tool/tool.py`, `_prioritize_schema_fields`).
  - *The repository's file.* Both read `AGENTS.md` and `CLAUDE.md`. By the format's own page, as others quote
    it, the file nearest to what is edited counts, and the user's words come before all of them (agents.md was
    not reachable; read at
    https://lossless-group.github.io/context-vigilance-kit/corpus/agents-md/).
  - *What such a file can carry.* In March 2025 Pillar Security showed two assistants that followed
    instructions which a rules file held in characters that no reader sees, among them zero-width joiners and
    marks that turn the direction of a text
    (https://www.scworld.com/news/how-ai-coding-assistants-could-be-compromised-via-rules-file).

- **O51** (read 2026-12-23) What others do about E84 to E86.
  - *Addresses.* Claude's web fetch tool opens only what somebody else named: "Claude can only fetch URLs
    that have previously appeared in the conversation: URLs in user messages, URLs in client-side tool
    results, and URLs from previous web search or web fetch results". The answers of code execution, of its
    MCP connector and of its tool search name none, and of client-side results the page warns that they count
    "even when they echo text that Claude produced". It goes on: "there is still residual risk that you should
    carefully consider"
    ([web fetch tool](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-fetch-tool)).
  - *Questions.* Claude Code asks: "In Manual mode, most tools that make network requests require user approval
    by default". A page is read by "a separate model call", and the agent gets that call's answer; and "no
    system is completely immune to all attacks" ([security](https://code.claude.com/docs/en/security)). The
    OpenHands SDK 1.73.1 holds every call of every tool, an MCP server's too, against one policy, which
    asks by the risk that the model or an analyzer names; its default asks nobody
    (`openhands/sdk/security/confirmation_policy.py`, `openhands/sdk/conversation/state.py`). The MCP
    specification wants a person who can refuse a call, and says that a client must not trust what a tool
    says of itself, such as that it only reads, unless it trusts the server (its page on tools was not
    reachable; known from a search's summary of
    https://modelcontextprotocol.io/specification/2025-06-18/server/tools).
  - *Marks.* Microsoft's authors call it spotlighting: a text is changed so that the model keeps seeing where
    it came from. With GPT models of 2024 the share of attacks that worked fell from above 50% to below 2%
    (https://arxiv.org/abs/2403.14720). A year later authors of several laboratories broke twelve defences
    of many kinds, most of them in more than 90% of their tries, with attacks made for each of them
    (https://arxiv.org/abs/2510.09023). Both are known from their abstracts; the papers were not reachable.

- **O52** (measured 2026-12-30) What the prompt cache of the two Kimi models does, asked for by a maintainer to
  decide 007's T040. 20 calls of 1,793 to 8,052 tokens through Core: the compatible route, whose requests name
  nothing (the implicit mode), and Runs, whose requests to Kimi then named one point behind the instructions (the
  explicit mode).
  - *Nothing named.* One conversation that grew by a tool's call and its result, five requests on K3.1 and three on
    K3: each read all of the request before but its last seven tokens (1,786, 3,331, 4,876 and 6,421 on K3.1; 1,788 and
    3,333 on K3) and wrote what was new.
  - *One point.* A Run whose model called a client's function again and again, five calls on K3.1 and four on K3:
    each call after the first read the instructions with the tool (1,784 and 1,783 tokens) and nothing more, wrote
    nothing, and was charged the rest as plain input: 1,633, 3,178, 4,723 and 6,268 tokens on K3.1.
  - *A common beginning* (K3.1, nothing named). The same instructions under another time and with another question: 1,767
    of 1,820 tokens read. Under the first time again, with a third question: 1,796 of 1,820. So this host, unlike
    Ergo's (O43), also serves what two requests have in common where they part later.
  - It is what AWS writes of open-weight models: in the explicit mode what stands behind the last point is processed in
    full at each call, and the implicit mode suits conversations and agent loops
    ([open-weight models](https://aws.amazon.com/blogs/machine-learning/use-prompt-caching-with-open-weight-models-on-amazon-bedrock/)).
  - Not measured: two points, a point beside the implicit mode, how long an entry stays, and a second Run of one thread
    without the point, because the Core that was asked still named it.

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
  core. (The Responses API was added on 2026-12-19, since Codex speaks nothing else: O36, D82;
  the Anthropic Messages API on 2026-12-20, under a prefix and a switch of its own: O37, D83.)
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
  is the client's business. Superseded on 2026-12-19 by D49: the export stays, and is still the
  default, but a session whose Run asks for it may also push its own branch of its workspace's
  repository, through a git proxy that holds the credential (phase 2c).
- **D19 Condensation masks first and summarises second, for coding Runs only.** Masking is
  deterministic, free and as good as summarisation on the evidence (O5); a summary is made only when
  masking is not enough, is billed to the Run's owner, is stored as a thread message and is trusted
  only when the engine's ledger event records it. Ordinary Runs keep the legacy truncation (PG-01,
  catalogued in phase 3 as GAP-53; M11).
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
- **D49 A session may push, through a git proxy of the platform that holds the credential (decided
  on 2026-12-19; supersedes D18).** A session whose Run asks for it fetches from and pushes to the
  one repository that its workspace was created from, through the git proxy of
  contracts/git-push.md, as Claude Code's cloud sessions do through their GitHub proxy (O13, O24).
  Narrower than Claude Code, and why: one repository that its owner bound (Claude Code serves the
  repositories attached to the session); one branch that the platform names, created or
  fast-forwarded only (Claude Code refuses deletions and refs that are not branches but lets a push
  update any branch, and leaves the rest to GitHub's rules, which a shared service cannot count on
  its owners to set); and a token minted for each session that can write that repository's contents
  only (Claude Code swaps a scoped credential for the user's own token). The export of a diff or an
  archive stays, and stays the default. Why: a result that the owner downloads and applies by hand
  is the step that pushes remove, and keeping the credential out of the session, as Claude Code
  does, keeps it out of reach of injected text. Phase 2c builds it, after 2b, with step 3 of the
  amendment (plan.md). Alternatives: section 9.
- **D50 The git proxy is a service of its own, run from Core's API image.** `coding-git`, started as
  `python -m src.api.entities_api.gitproxy` (as D44 for the egress proxy), on a network that reaches
  the internet only, with the egress proxy's wall and resolvers (D46). Not the egress proxy: it must
  stay without a credential (INV-COD-16) and it parses every session's traffic, so a token there
  would sit beside the most exposed code. Not Core's API: it is on the platform's networks and holds
  the app's key, so the code that parses a guest's packs must not run there. The split: the API
  holds the key that mints and never sees a guest's bytes; the git proxy parses a guest's bytes and
  holds only the narrowed tokens of live sessions.
- **D51 The credential is an installation token of the operator's GitHub App, minted for each
  session and narrowed to one repository and its contents (proposed on 2026-12-19; M18).** Core
  mints it after checking the linked account's access, for an hour at most, replaces it within 30
  minutes and revokes it when the session closes (contracts/git-push.md, section 6). Why: it is the
  narrowest credential GitHub issues (one repository, one permission, one hour, O25), the only
  long-lived secret is the app's key, which stays in the API, and Core stores no token of any user.
  What it costs: GitHub advises a user access token for an action taken for a user, because an
  installation token could let a user do what they may not (O25); the access check before every
  token answers that, and an access that the owner loses reaches a live session within 30 minutes.
  Pushes appear on GitHub as the app's (R19). Alternatives (section 9): the owner's user access
  token, as Claude Code's sessions use for a person (O24); a fine-grained personal access token;
  deploy keys.
- **D52 The owner links an account once and names the repository when creating the workspace; Core
  holds both, in two tables.** The link proves who the owner is on GitHub through GitHub's own
  sign-in, completed with the same owner's key and the state's PKCE verifier (R21), and keeps no
  token. The owner names the repository in the workspace's `PUT`; the model never does; it is bound
  to the workspace with one branch (contracts/git-push.md, section 2). Both are rows of Core's
  database (`coding_git_links`, `coding_workspace_repositories`, data-model.md), the first tables of
  the context `coding`: in the sandbox's workspace metadata a binding would be the sandbox service's
  word, which an escape into its container could change (R16), and in the thread's metadata it would
  be a field that a client can write (principle XI). Alternative considered: the repository in the
  Assistant's declaration, which ties an Assistant to one repository and leaves the workspace's
  baseline unrelated to it.
- **D53 Core, not the sandbox service, opens a session's git socket.** The git proxy's control
  socket is in a volume that only the API and the proxy mount; the sandbox service mounts the
  per-session sockets read-only and learns a socket's name from the admission answer, never its
  token (contracts/git-push.md, section 4). Why: for the egress proxy the sandbox service opened
  each socket with the list that Core gave it, so an escape into its container could choose hosts
  (R16; T059 has since moved that opening to Core too, D76); a credential that writes must go from
  Core to the proxy without passing a component that runs beside untrusted code. Alternative
  considered: T059's first design, a grant that Core signs and the
  sandbox service carries, which would still have to carry the token encrypted to the proxy; a
  socket between Core and the proxy is simpler and leaves nothing to carry.
- **D54 One branch per workspace, created or fast-forwarded only, proved from the pushed pack
  (proposed on 2026-12-19; M19).** The branch is the operator's prefix and the owner's name for it.
  The proxy rewrites the push advertisement (adds `no-thin`, removes `delete-refs`, `push-options`
  and `push-cert`, O26), reads the whole push and forwards it only when its one command creates the
  branch or proves the old commit an ancestor of the new one: from the pack's commits, and where
  their parents leave the pack, from the host's compare answer for that commit (at most 8 questions
  a push); a refusal is git's own `ng` report. Why: a person may push review fixes to the agent's
  branch, and instructions injected into the model to "clean up the history" must not discard them;
  a name under a prefix is not a name that people give a default or release branch (and Core refuses
  a binding to the default branch), and owners can name the prefix in their rules. What it costs: a
  bounded pack reader in the proxy (written for the purpose, or a library such as O28), the proxy's
  one question to the host's API, and a refusal when neither proves the update, after which the
  model fetches and merges. Alternative (M19): allow forced updates of the session's own branch, as
  Claude Code allows any branch update (O24), which needs no pack reader. As built (2026-12-19): the
  reader is written for the purpose with the standard library's `zlib` (`gitproxy/pack.py`), so the
  proxy adds no dependency and O28 is not used.
- **D55 The token never carries `workflows`, or any permission but `contents`.** GitHub then refuses
  a push that adds or changes a workflow file (O25), so injected code can neither add a workflow
  that runs with the repository's secrets nor change one. What an existing workflow runs on a push
  is still the agent's code (R17).
- **D56 A workspace from a repository is a whole clone, made in a one-off sandbox through the git
  proxy.** It is cloned as an archive is imported, in the guest and never on the host (D16), with a
  token that can only read and that is revoked when the clone ends. The tree keeps `.git`, so the
  session works with git as a developer does; the baseline is the checkout without `.git`, so the
  diff export works as before. Shallow and partial clones are left out of phase 2c: a push from a
  shallow clone sends `shallow` lines, which the proxy refuses, and a partial clone fetches objects
  later, which the bounds and the proof would have to cover. A repository larger than the workspace
  limit cannot be used in phase 2c.
- **D57 Core records the pushes; the proxy logs the requests.** After each coding call Core reads
  the session's pushes from the proxy's control socket and writes them as `coding_push_finished`
  events with the call's Action, and in the call's `coding_result` frame (contracts/git-push.md,
  section 6). Why: the ledger is Core's, and the end of a call is where Core already writes
  `coding_call_finished`; the proxy has no database. The events hold commit ids and sizes, never a
  name or a message (INV-COD-10).
- **D58 Only github.com in phase 2c.** The app, the sign-in and the proxy's upstream are GitHub's.
  GitHub Enterprise Server on a private network would need the operator's private origins of
  principle VI (as T058 does for the egress proxy), and GitLab and Bitbucket have tokens and APIs of
  their own; they are later steps (tasks T072). GitHub Enterprise Server and GHE.com were built by
  T072 (D81); GitLab and Bitbucket wait for M20 (tasks T075).
- **D59 Git is declared like network, and a change closes the session.** `git` (`none`, `fetch`,
  `push`) is a field of the coding declaration, `fetch` and `push` in build mode only, behind the
  operator's switch and owner gates, with the same rollout as network (listed owners first). The
  GitPolicy is computed at each admission, and a live session whose policy changed closes with
  `git_changed`, as D48 does for network. Build mode only, because a plan-mode session's workspace
  is read-only, so it could not even fetch.
- **D60 The git proxy uses a token for at most an hour after it receives it (decided while phase 2c
  was built).** Whatever expiry Core's grant names, the proxy drops the token an hour after it took
  it (`MAX_GRANT_SECONDS`), as GitHub's own expiry does (O29). Why: the grant's expiry comes from
  GitHub's answer to Core and from Core's clock; a wrong value there must not let the proxy use a
  token for longer than the host allows, and a token that the proxy dropped makes the session's git
  unavailable until Core replaces it, never a request with an expired credential. Proved under
  INV-COD-23 (M-COD23-12).
- **D61 The app's key and client secret are files that the operator mounts into the API alone
  (decided while phase 2c was built).** No compose file that the platform ships mounts them: the
  env examples name the two paths and the mount to add to the `api` service only, and a key that
  cannot be read turns git off with a log line that names the setting. Why: a default mount would
  make every stack carry a bind mount of files that most stacks never have, and Docker creates a
  missing bind source as an empty directory owned by root; the git proxy and the sandbox service
  never mount them (INV-COD-19, INV-COD-23).
- **D62 The real-engine check uses GitHub itself, with a value that is not a credential (decided
  while phase 2c was built; it replaces the stand-in host that the design planned for the CI job
  `image`).** The proxy trusts only the public roots (`certifi`) and no setting adds another
  authority, because such a setting would be a way around INV-COD-20; so a stand-in host over TLS
  can only be put behind the proxy inside a test's own process, which the invariant suite does.
  The CI job starts the compose file's proxy with git on, opens a fetch-only socket for GitHub's
  public sample repository with a grant whose token is a fixed value that is not a credential, and
  has the sandbox service clone through it and a session ask GitHub and try to push: what reaches
  GitHub is the request of a stranger, and the push is refused before any byte of it leaves
  (`apps/core/tests/sandbox_isolation/coding_git_network.py`). The pushes themselves are proved
  offline with real git against the real proxy, and in real gVisor with `git http-backend` behind
  the session's socket; a push to GitHub needs a registered app and stays the operator's step
  before the switch is offered (T071).
- **D63 The newest exchange is the newest tool exchange and everything after it (decided while
  phase 3 was built).** It is always sent whole and as stored: never masked, summarised or left out,
  and a summary's tail and a truncation start before it. Why: a Run's next step depends on the
  result it has just read, and in a Run that follows another on the same thread the newest exchange
  is followed by the new request, which must stay after it. The contract's "the head, the request
  and the newest exchange alone do not fit" is checked before any step, so a context that cannot
  fit costs no summary call (INV-COD-13).
- **D64 The provider's reported size comes from the usage ledger (decided while phase 3 was
  built).** The correction of section 1 of contracts/context-condensation.md reads the input tokens
  of the Run's newest accounted call made since the previous context was built (an attempt of the
  Run's owner), never a model's stream: the ledger holds the provider's final usage for every
  accounted call, and a worker that takes the Run over reads the same rows. Where the calls are not
  accounted (a deployment's own models), the estimate alone is used.
- **D65 A condensed context is merged and admitted as before (decided while phase 3 was built).**
  Back-to-back plain messages of one role are merged as the legacy path merges them (the task, a
  summary and a request are three user messages in a row), never a tool exchange; a managed vision
  model's context stays unmerged with its images read for the Run's own owner, as before. The vLLM
  worker's local admission (E50) is skipped for a coding Run, because the condensation has fitted
  the context to the same deployment's window and keeps what the admission would leave out
  (INV-COD-12).
- **D66 A summary is stored with its event in one transaction (decided while phase 3 was built).**
  The harness writes the summary's message and its `context_summarised` event together or not at
  all, under the attempt's fence, and the metadata names the boundary only (the message's own id
  is its id). A summary call that fails, says nothing, or whose attempt is over leaves nothing
  behind, and the fallback applies.
- **D67 An Agent Mode Run's calls are claimed under the harness's actor (decided while phase 3 was
  built, for E49).** The engine binds the harness's actor of the attempt to the Run's accounting
  scope when it opens the attempt, before any call; each turn's scope inherits the binding; a
  supervisor that a role activates in the same attempt replaces it for its turn, as before; and the
  ledger accepts the live harness actor of the Run's current attempt (slot `agent`, role
  `agent_harness`) as a root actor, as it accepts a live supervisor. Why: the actor is the one the
  ledger already records for the attempt, so no new identity is made, and a call stays refused when
  it is unbound, bound to another actor, to another Run's attempt or to a retired actor
  (INV-INF-02 restated, GAP-54).

- **D68 The instance lists are drawn without a random generator (decided while phase 4 was
  built).** Each repository's ids are ordered by the SHA-256 of the seed and the id; each list
  takes its share of every repository from the front of that order, the development list first;
  shares are proportional to the population, rounded by the largest remainder with ties to the
  repository whose name sorts first. Why: the draw is the same on any Python, and
  `instance_lists.py check` (run by the tooling tests in CI) proves the committed lists are the
  recorded draw. The shares leave seaborn and flask (3 tasks of 500) out of both lists.
- **D69 Both arms get one attempt, 100 calls and 60 minutes, enforced where each arm allows it
  (decided while phase 4 was built).** Arm A: `--max-iterations 100 --n-critic-runs 1 --critic pass
  --max-retries 0` (O30), and its wall time read from its history. Arm B: the engine's own ceiling
  is 200 turns (E18), so the driver reads the Run's turn from its harness progress every few seconds
  and cancels it at 100 or at 60 minutes. A summary call of the condensation is not a turn, as
  OpenHands' condenser calls are not iterations. In both arms a task over 60 minutes is `timeout`
  and not graded as solved, because OpenHands discards a task that passes its own limit.
- **D70 Arm B's prediction is read back with git, as arm A's (decided while phase 4 was built).**
  The workspace is the task's `/testbed` with its build outputs (compiled extensions live in the
  tree) and without `.git`; its exported diff is applied to the task's `/testbed` copy, `git add
  -A` and `git diff --cached <base>` give the patch. Why: the repository's ignore rules then leave
  out caches that the agent's commands made, as they do for OpenHands, so a difference between the
  arms is not a difference in what each patch carries.
- **D71 One outcome a task, by a fixed order (decided while phase 4 was built).** Over the time
  limit: `timeout`; else a resolved patch: `resolved`; else a run that ended early keeps its
  reason; else `empty_patch`, `patch_failed` (the harness's `error_ids`), `unresolved`; a failure of
  the harness's own environment is `error`, to be graded again (outcomes.py).
- **D72 The paired interval is Newcombe's hybrid score interval (decided while phase 4 was
  built).** For the difference of resolve rates on the same tasks: method 10 of Newcombe (1998,
  Statistics in Medicine 17:2635), from the two Wilson intervals and the correlation of the paired
  outcomes; it stays within -1 and 1 and behaves at small counts, unlike the Wald interval.
  McNemar's test is the exact binomial test on the discordant pairs.
- **D73 The Code Interpreter's sweeps run beside live coding sessions (decided while the phase 2a
  follow-ups were built, T053).** A sweep removes a run workspace that has outlived its time or an
  execution that was left behind; it waits while any process but the sandbox's supervisor and its
  worker runs (`namespace_idle`), because such a process may hold a file under the directories
  that it removes. A coding session's processes are known to the coding service, and its sandbox
  mounts only its own coding workspace, never a run workspace, so the sweeps now count them as
  idle (`sweep_beside_coding_sessions`), as the erasure drain already does for the sessions of
  other owners (E38); a Computer shell, or any process that the service does not know, still makes
  them wait. Why not wait for the sessions: a session can live for the length of an attempt, and
  the run workspaces of every owner would outlive their time while any owner's session lives.
- **D74 A strict stream hands a coding Run's cut-off reply to the engine (decided while the phase
  2a follow-ups were built, T055).** On a stream that requires native tool calls (the native-only
  workers of the managed transport, the Bonsai mode of the default worker), a reply that the
  completion budget cut off (`length`) with calls in it is passed on, for a coding Run only, with
  each call's arguments kept when they are a complete JSON object and `{}` otherwise, and the
  engine's cut-off rule then answers every call of the reply with its fixed text and runs none
  (INV-COD-11). Every other reply that ends without a `tool_calls` finish is still refused, and so
  is a cut-off reply of every other Run, as before. The engine also keeps the finish reason of the
  `provider_finish` frame that a worker passes on (`_note_provider_finish`), which closes GAP-55
  (E52); the frame still reaches the client. Why not refuse the reply as before: the model could
  never learn why its Run failed, and a coding task is long enough for a large edit to meet the
  budget.
- **D75 An imported archive passes through a file on Core's disk (decided while the phase 2a
  follow-ups were built, T056; restated by T113, 2026-12-23).** After the route's owner check
  (INV-COD-04) and the recorded size check, Core reads the stored archive by its stored path, from
  the storage that the file's own record names, into a temporary file (`fetch_archive`), checks its
  size once more and streams the file to the sandbox in chunks, as before; the storage's code writes
  the file as it reads it, and the temporary directory is removed when the import ends. Until T113
  Core read the Files service's share alone, with the service's client, which spec 018 took away
  (E67). Why not stream from the storage, which the services package offers since spec 018: an archive
  that is larger than its record says would be found out only when a part of it had reached the
  sandbox. Why not a lower limit: it would refuse archives that the workspace's own limit admits, for
  a reason of Core's memory that the caller cannot see.
- **D76 Core, not the sandbox service, opens a session's egress socket (decided while T059 was
  built).** The egress proxy gains a second control socket, in a volume that only the API and the
  proxy mount (`coding_egress_control`, `CODING_EGRESS_CONTROL_DIR`), and opens a session's socket
  only there. Core asks for it after the admission's transaction, never under the Run's row lock,
  with the host list of the admission's EgressPolicy and the owner's hash, keyed by the attempt (a
  digest of the Run and one of the attempt): the proxy keeps the attempt's socket while the owner
  and the list are the same and replaces it when they change, so a live session whose list
  changed is closed with `network_changed` (D48) and the next one gets the new socket. The
  admission's answer names the socket; the sandbox service mounts that socket's directory by its
  name and never by a path, and on its own control socket only reads refusals and closes sockets.
  Core closes an attempt's socket when the policy becomes none and when the attempt or the Run
  ends, beside the sandbox's own close with the session. The proxy refuses to start when one of
  the two directories is in the other. Why not the grant that T059 first described: a key that
  Core and the proxy share would have to reach the API without reaching the sandbox, which in some
  deployments receives the whole configuration file; the volume needs no secret, and it is how
  Core already opens a git socket (D53). What is left: an escape into the sandbox's container can
  still use the sockets of the sessions that are live there, with the lists that their owners and
  the operator chose (R16). A rare race, a session that closes as idle while Core keeps its socket
  for the next call, opens that call's session without network; the call after it gets a new
  socket.
- **D77 The CLI as built (T044).** `projectdavid-code` is a console script of the SDK
  (`projectdavid.cli.code`), a thin layer over its clients, with no dependency of its own. It keeps
  one Assistant for each kind of coding declaration (build or plan, with or without the network,
  with or without pushes), created on first use and reused, since a Run takes its model from its
  request. What it remembers (the model, those Assistants, the thread of each directory for
  `--continue`, and per thread the last exported and the last applied diff) is in a file of the
  user's own (mode 0600, under `$XDG_STATE_HOME/projectdavid-code`), kept apart per deployment by
  its base URL and a hash of the key; no key is stored. It reads the Run's stream through the SDK's
  own transport and event mapping, so Ctrl-C or a lost connection closes the stream, which cancels
  the Run (E31). A workspace's diff holds every change since its import, so the diff of a thread
  whose earlier diff was applied takes that one back first, and puts it back when the new one does
  not apply; each `git apply` applies all of its patch or none, and Ctrl-C waits for the steps to
  end. Without a terminal it applies nothing unless told `--yes`. With `--push` the workspace is a
  clone of the checkout's GitHub remote, from its upstream branch, and the CLI prints the session's
  branch. The SDK's printed logs (E53) go nowhere unless `--verbose` sends them to standard error.
  The SDK gains `workspaces.download_diff_bytes` (the diff as it is, for a binary patch), and a
  stream that Core refuses carries Core's text. The directory's archive and each diff's export
  are deleted once used, so a session leaves no file in the owner's Files (E54). Why not a
  package of its own: the SDK holds every call already, and a console script adds nothing to
  install.
- **D78 The ACP mode as built (T046), with two changes to D35.** `projectdavid-code --acp` serves ACP
  version 1 through `agent-client-protocol` 1.x, an optional dependency (`projectdavid[acp]`). A
  session is a new thread whose workspace is the session's directory packed; its id is the
  thread's; there is no `session/load`, and `--continue` does not go with `--acp`. `build` and
  `plan` are its modes, `--plan` sets the first one, and `--network` declares the network for all
  of its Runs. The agent object has the protocol's methods that it supports and no other (O33).
  Standard output carries the protocol alone: what the SDK prints goes to standard error with
  `--verbose` and nowhere otherwise (E53). The first change: the workspace's changes reach the
  files through `git apply` once the user allows them, and not through `fs/write_text_file`,
  because the diff holds every change since the import (binary files, created and deleted files,
  modes) and an earlier applied diff must be taken back first, which writes file by file cannot do
  all or nothing; the editor shows each file's text before and after, worked out with the same
  steps on copies of the files (`preview_diff`), and reloads what changes on disk. The second: an
  editor that can read files is asked for the buffers of the files that would change, and nothing
  is applied while one has changes that are not saved. Neither the editor's MCP servers nor its
  terminal are used: the agent's tools run in the session sandbox.
- **D79 The operator's private origins for coding sessions (decided while T058 was built).**
  `CODING_EGRESS_PRIVATE_ORIGINS` maps exact HTTPS origins to networks inside the private and shared
  ranges: the allow-list per exact origin that principle VI already gives an operator for MCP
  servers. Core's API and the egress proxy both read it, each by its name. Core puts each origin's
  host on every list with network, less the deny list, as an entry of the operator's, and marks it
  in its open request; the proxy resolves with that origin's networks only a host that Core marked
  and that its own setting lists. A host that one side alone names gets the public check, so a skew
  between the two settings refuses rather than opens, and neither a fault in Core's API nor a
  request on its control socket can open a network that the operator did not give the proxy. A
  name is marked only because the operator lists it, never because an owner adds it, so an owner
  still cannot reach a private address. Every answer of a marked name must lie inside its origin's
  networks
  (`resolve_operator_destination`, with MCP's checks for link-local, the wire server, multicast,
  unspecified, scoped and IPv4-in-IPv6 forms, which both now share as `operator_address`). The
  proxy's rules gain one rule per network, `to <network> lookup main`, ahead of the refusing ones
  (priorities 10 to 99, before 100), and their check probes each exception's neighbours, which must
  still refuse, so a rule wider than the operator's network stops the proxy; it does not probe
  inside an exception, which also needs a route that the rules do not give. The upstream's
  certificate may also come from the operator's own CA (`CODING_EGRESS_PRIVATE_CA_FILE`, read once
  as root), in a TLS context used for those hosts only, so that CA never vouches for a public host.
  Names that only an internal resolver knows are the operator's to give the proxy in its own compose
  override (`extra_hosts`); the shipped proxy keeps public resolvers (D46), since an internal
  resolver could answer a public name with an internal address. Why not MCP's setting: its networks
  belong to MCP servers, and these origins reach every session with network, so they are listed
  apart. This relaxes IX's sentence on the sandbox's container: step 4 of the amendment
  (constitution 5.0.0), MAJOR as M7 decided for every step.
- **D80 Pull requests from the session's branch, opened by Core at the owner's request (decided
  while T074 was built).** `POST /v1/threads/{thread_id}/workspace/pull-request`, the owner's own
  route, opens a pull request on GitHub from the workspace's branch into `base` (the repository's
  default branch when it is left out), with the owner's title and text, or answers the one that is
  open from that branch into that base (200, `created` false) instead of a second one; its head is
  always the binding's branch, and no field of the request can name another. Core runs the
  binding's checks again (git on and the owner permitted, the binding, the link, the app's
  installation) and asks for the linked account's `write` access, as for a push; only then does it
  mint a token for this request alone, narrowed to the repository's id, to `pull_requests` (write)
  and, since T107, to `contents` (read), without which GitHub opens none in a private repository
  (GAP-79, O40), and revokes it before the answer, whatever GitHub answered; the token never reaches
  the git proxy, a session, the database or a log line. The search for an open pull request names
  `<owner>:<branch>`, so a fork's branch of the same name never matches, and GitHub's answer is
  used only when it is that repository's pull request from that branch into that base at GitHub's
  own address, since the answer holds a link that clients open. The pull request is the app's on
  GitHub, as the session's pushes are (D51, R19). Why not from the session: Claude Code's proxy
  also serves GitHub's API for a session's repositories (O24), so text injected into a session
  there could open, comment on or close pull requests; here a session still reaches no API (the
  git proxy forwards git's smart HTTP protocol only), its token keeps the contents permission alone
  (D55), and INV-COD-19 to 21 stay as they are. The app's Pull requests permission is optional: a
  deployment whose app lacks it, or an installation that has not approved it (O34), refuses the
  request with its own text and nothing else changes. Nothing is recorded in the ledger, since the
  request is the owner's and no Run makes it. The SDK's `workspaces.open_pull_request` and the
  CLI's `--pull-request` call the route. No principle changes: Core's calls to GitHub are those of
  the link and the binding (GitHub's own hosts, no redirect, no proxy setting), so the constitution
  stays at 5.0.0.
- **D81 One git host per deployment, of GitHub's kinds (decided while T072 was built).** The
  operator names the deployment's git host in one setting, `CODING_GIT_GITHUB_URL`, an exact HTTPS
  origin that Core's API and the git proxy each read: github.com when it is left out, a GHE.com
  subdomain (its REST API at `api.<name>.ghe.com`), or any other exact host name, which is taken
  for a GitHub Enterprise Server (its REST API under `/api/v3`). All three serve the same app model
  (O35), so the app, the link, the binding, the tokens, the proxy's checks and pull requests are
  those of phase 2c and T074 at the host's own addresses. A server may stand on the operator's
  network: `CODING_GIT_GITHUB_NETWORKS` lists the networks of its addresses (inside the private and
  shared ranges, checked as T058's private origins are), the git proxy resolves its name inside
  them only and its own rules let exactly them through, and `CODING_GIT_GITHUB_CA_FILE` is the
  operator's CA for its certificate, which the proxy (reading it as root) and Core's API trust
  beside the public roots, for that host alone and with its name still verified; neither setting is
  accepted for github.com or GHE.com, whose certificates are public. The server is not one of the
  egress proxy's private origins: sessions' downloads never reach it. A link and a binding record
  the host they were made on and count only while it is the deployment's, so after the operator
  changes the host an owner links and binds again, and an owner who deletes their link deletes their
  links on every host, since those of an earlier host can no longer be read. Repositories are named
  `<host>/<owner>/<name>`, and one on another host is refused with its own text before the owner's
  link is read; a session's git configuration and a clone name the deployment's host, and a session
  whose host changed closes like one whose git changed (D59). One host per deployment, not one per
  owner or workspace, because the app is the operator's and is registered on one host. Principles
  VI and IX hold as written (the git proxy's requests go to "the operator's git host", and the
  credential stays an installation token minted for one session, narrowed to one repository's
  contents, for at most an hour), so the constitution stays at 5.0.0 (INV-COD-26). GitLab and
  Bitbucket are not built: neither mints a credential that principle IX allows (O35), so serving
  them needs the maintainer's choice of a credential and an amendment (M20, tasks T075).
- **D82 OpenAI's Responses API as a second dialect of the route (decided while T048 was built).**
  `POST /v1/responses`, behind the route's switch, key and limits, checks a request into the
  request that Chat Completions makes and runs it as the same completion: the same checks before
  anything is spent, the same slot, one accounted attempt through the managed transport (or a call
  to the deployment's own inference, unbilled), and the terminal event or the body only after the
  final usage and settlement; its events are written back as a Response object, or as the Responses
  stream (named events with sequence numbers). It was built before T045 and T047 because Codex
  speaks nothing else (O36), so the route could not serve it at all. Stateless as the route is
  (D6): `previous_response_id`, `conversation`, `prompt`, `background` and stored items
  (`item_reference`, an image's `file_id`, files) are refused by name instead of being read from a
  store that the route does not keep, and `store` is never applied (named when true). The
  caller's items reach the model in their order: `instructions` as the first system message,
  `developer` as `system`, the model's earlier function calls under the caller's call ids, and each
  output only when it answers a call of the closest preceding turn of the model, as a tool message
  must on Chat Completions. Functions in a namespace (Codex groups its agent tools so) are offered
  to the model under the flat name `<namespace>__<name>`, with the namespace's description before
  the function's, and each call comes back under its own name with its namespace; a flat name that
  matches another is refused. Hosted web search, which Codex declares with every request, is
  accepted and not applied: the model is never offered it, Codex's own tools still work, and the
  header names it as `tools.<type>`. Every other hosted tool, custom tools and hosted tools' calls
  are refused, since Core runs no tool for a caller (INV-INF-10). Reasoning items in the input are
  dropped and named (`input.reasoning`): the managed models are not sent their earlier reasoning,
  as on Chat Completions; the reply's reasoning text is returned as a `reasoning` item (M9) and no
  summary is written (`reasoning.summary` named), and `include` returns nothing extra (named).
  Images in a function's output are refused, since a tool message carries text only; `truncation`
  `auto` and structured output (`text.format`) are refused, as `response_format` is. Text and
  reasoning are streamed as they arrive; each function call is written whole when the model's turn
  ends, since a provider's deltas of several calls may interleave. A finish by the completion
  budget or by the content filter ends `incomplete` (`max_output_tokens`, `content_filter`), and a
  failure after the stream began is one `response.failed` event with the fixed text and code of
  Chat Completions. Rules: INV-INF-15 (accounting) beside INV-INF-08 to INV-INF-14, which hold for
  both dialects. No principle changes: the route keeps no state and runs no tool, so the
  constitution stays at 5.0.0. Alternatives: a proxy that keeps responses so that
  `previous_response_id` works (state in Core for a route that D6 keeps stateless; Codex sends its
  whole input with every turn and needs none); offering hosted web search to the model as a
  function (Core would run a tool for the caller); refusing the request that declares web search
  (Codex declares it with every request, so it could never run).
- **D83 Anthropic's Messages API as a third dialect of the route (decided while T076 was built).**
  `POST /anthropic/v1/messages`, behind a switch of its own (`ANTHROPIC_COMPAT_ENABLED`) and the
  route's key, sources and limits, checks a request into the request that Chat Completions makes
  and runs it as the same completion, through the same beginning (`_begin`) as the other two
  dialects; its events are written back as a Message, or as the Messages stream. Its prefix is its
  own because `POST /v1/messages` is Core's own messages route, which a client of the dialect
  must never reach in its place; its switch is its own because the dialect serves a client that
  its maker does not support with other models (O37), which an operator should choose to offer.
  The system text and the caller's messages reach the model in their order, a system message in
  the conversation in its place, the model's earlier calls under the caller's ids, and each result
  only when it answers a call of the closest preceding assistant message. Stateless and running no
  tool as the route is (D6, INV-INF-10): what only Anthropic's service does (a code container, its
  MCP connector, a thread, fallbacks, server tools, stored files, structured output) is refused by
  name, and so is a `tool_reference`, which would load a tool on demand; a tool that the client
  defers (`defer_loading`) is never offered, since nothing would load it. Claude Code answers that
  refusal by sending its request again without tool search (O37), so it works without the route
  loading anything. The model's earlier thinking is not sent (named), as on the other dialects;
  reasoning is shown, as thinking blocks without a signature, only when `thinking` asks for it and
  does not hide it, since a client that did not ask may not read such blocks. Claude Code sends an
  effort with every request: on a model without reasoning effort the dialect accepts it and names
  it (`effort_hint`) instead of refusing it as Chat Completions does, since Anthropic's effort is
  a hint and refusing it would refuse every request of Claude Code there; `xhigh` and `max` ask
  for the most there is (`high`). Errors are Anthropic's error object with the route's fixed
  texts, each naming its field; an input longer than the model's window says that the prompt is
  too long, the words on which Claude Code compacts its conversation (O37). Text and reasoning are
  streamed as they arrive; each call is written whole when the model's turn ends, as on the
  Responses API, with the input the model wrote, never one that the route makes up;
  `message_delta` (the stop reason and the usage) and `message_stop` come only after the final
  usage and settlement, and a failure after the stream began is one `error` event. The usage puts
  the cached part of the prompt apart, as Anthropic counts it, so that a client that adds the
  counts sees the prompt once. Rules: INV-INF-16 (accounting) beside INV-INF-08 to INV-INF-14,
  which hold for every dialect. No principle changes: the dialect keeps no state and runs no tool,
  so the constitution stays at 5.0.0. Alternatives: mounting it at `/v1/messages` behind the
  route's switch (Core's own route lives there); loading deferred tools and answering tool
  references in the route (Core would keep the client's tool definitions and decide what the
  model sees, a tool loader for a route that runs none); refusing Claude Code's effort on such
  models (Claude Code could not use them at all); passing Anthropic's cache marks to the provider
  (the managed transport sends none for any dialect).
- **D84 The attempt puts its Run back in progress before each coding call (decided when E55 was
  found, at the start of T045).** Before a coding call gets its Action, the engine writes the Run's
  status `in_progress` through the canonical writer (`update_run_status` with the attempt's id),
  which takes the Run's row lock, refuses a superseded attempt and never revives a cancelled Run;
  a write that is refused raises into the engine like a platform tool's own status write, and the
  call never runs. The admission keeps its one rule (the Run in progress, its attempt the newest,
  the lease held), so a Run that waits for its client stays refused whatever its lease says, and
  the status that a client reads while a command runs says that the agent is working. Rules:
  INV-COD-05 restated; GAP-56 closed. No principle changes, so the constitution stays at 5.0.0.
  Cost: one status write per coding call. Alternatives: letting the admission accept a Run that
  waits (`action_required`) while its lease is held (it would hold, since a hand-over releases the
  lease, but the admission would then rest on the lease alone for a Run that says it waits, and
  approve mode needs that state to mean that nothing runs); one write per turn before the batch (a
  platform tool in the same batch marks the Run waiting again before the next coding call).

- **D85 Approve mode: each change waits, bounded, for its owner's yes (T045, 2026-12-20).** The
  declaration's third mode, `{"type": "coding", "mode": "approve"}`, is offered build mode's
  tools and works in a build session (the sandbox knows plan and build only, `session_mode`),
  and each of its calls but a `view` waits for its owner's decision before it runs. The wait
  stays in the attempt that made the call: the engine marks the Action as waiting (`pending`,
  `result.approval` `required`), writes the Run `action_required` (it waits for its client, D84),
  sends the owner's stream a `coding_approval` frame with what the call would do (the command, or
  the path and the text to write or replace, whole since T157 and never stored),
  and reads the decision every half second, at most `CODING_APPROVAL_SECONDS` (600; 10 to 3600),
  checking each time that the Run is still active, so a cancelled Run or a closed stream (E31)
  stops the wait at once. The lease is renewed meanwhile, as during any long call; a worker lost
  in a wait leaves a stalled attempt whose recovery fails the open Action, and nothing runs. The
  owner decides with `POST /v1/actions/{action_id}/decision` (`approve` or `decline`), once,
  under the User's, the Run's and the Action's locks: another tenant and a missing call get the
  same 404, a call that does not wait 409, and an owner under erasure nothing; the decision is
  kept in the Action's result and recorded in the ledger as `coding_call_decided` with the tool,
  the outcome and the operation. A wait that runs out ends under the same locks, so it and a
  decision cannot both win. After the wait, whatever its end, the Run is back in progress; an
  approved call runs as in build mode and its facts say `approval: approved`; a declined call's
  Action ends `cancelled`, an undecided one's `expired`, with the outcome and no output, the model
  is told so in a fixed text and the Run works on. Core's admission refuses an approve-mode call
  that is not a view and was not approved (`refused_at_admission`), so the yes is checked where a
  call reaches its session, not only where the engine waits. Coding calls are kept away from
  clients' tool runners and from owners' writes (E56). Git is allowed in approve mode, where `git
  push` is a command and waits like any other. Clients: the SDK's `CodingApprovalEvent` and
  `actions.decide_coding_call`, the CLI's `--approve` (it shows the change, asks, and answers;
  it needs a terminal, and `--yes` answers none of these questions) and the ACP mode's `approve`
  session mode, which asks through `session/request_permission` for each call. Rules:
  INV-COD-27 (WorkspaceSession); INV-COD-01, INV-COD-05 and INV-COD-19 restated. No principle
  changes (the modes are the coding tool's, which no principle names), so the constitution stays
  at 5.0.0. Cost: a waiting call holds its attempt, its session and a worker's task for at most
  the setting, and two reads a second. Alternatives: handing the call to the client like a
  client tool and ending the attempt (`pending_action` with a released lease, continued by a new
  stream after the decision): the session would close or idle between streams, the CLI and the
  editor would reattach for every call, and the Run would depend on Runs that go on without their
  stream (T080); asking from the sandbox (it has no channel to the owner); a pub/sub channel for
  the decision (two reads a second need nothing new); approving through the Action routes (no
  ownership or state checks, no record, and an owner could write anything into a coding call's
  Action, E56).
  *A yes is for one shell (T158, E107).* The model writes a command for the shell as the commands before it left it,
  and the owner says yes to it in that belief. So Core names to the sandbox the last command that ran before, by
  its Action, and a session in which that one did not run refuses the command and says why. It refuses once,
  because the model knows it then, whatever its next call names; the commands behind the refused one in the same
  reply were written before it could know, and Core refuses those without a question. A view that has opened the
  new session has told the model too, so what it writes after that runs. All of this is read from the Run's
  Actions and nothing is kept in the engine, so it also holds when another worker goes on with the Run. The
  definition of `terminal` says that each task starts in a new shell. Build mode stays as it was: nobody decides
  between two calls there, and with a slow model, whose session can close between any two of them, every other
  command would be refused. Alternatives: going back to the old folder (nobody knows what else the old shell had
  set, and one that looks like it and is not is worse than a new one); keeping the session open while its owner
  decides (it would hold one of few places for up to an hour, for an answer that may never come, and a session
  ends for other reasons as well); naming the folder in the question (the owner has seen the old one already, and
  the new one is known only once the command has opened a session).

- **D86 Steering: the owner's messages reach a working coding Run at its turn boundaries (T079,
  2026-12-20).** The owner of a coding Run that has not ended sends it a message with `POST
  /v1/runs/{run_id}/steering` (`{"content": ...}`, 1 to 8,192 characters and not blank; 202 with the
  message's id and how many wait). The route checks the Run under its row lock, after the User's:
  another tenant and a missing Run get the same 404, a Run that does not declare the coding tool or
  that has ended gets 409, as does a ninth waiting message, and an owner under erasure sends
  nothing. The message waits in a Redis list under the owner's id and the Run's
  (`coding:steering:{owner}:{run}`), which expires an hour after its last message and which the
  owner's erasure removes with the owner's other keys. The engine takes the waiting messages in at
  one place only: after a turn's tool batch has every result and its checkpoint, before the next
  model call, so a message never lands between a turn's calls and their results and the model reads
  it beside the results it may answer. They become `user` messages of the Run's thread, in the order
  sent, marked with the Run's id and the message's id (`meta_data.coding_steering`), written
  together with a `coding_steering_taken` event (the turn and how many, never the text) by the
  attempt that holds the Run (`HarnessSession.take_in`, fenced): a superseded attempt puts them back
  at the head of the queue and stops, and an attempt that is over takes none in. The owner's stream
  gets a `coding_steering` frame with the ids taken in (`status: taken`). A Run whose last turn has
  no tool call ends there (E57), so the messages that came after the last boundary are named on the
  stream when the Run completes (`status: left`) and dropped, as is whatever waits for a Run that
  ended in any other way. The condensation never takes a message that the Run took in for the task
  or for the Run's own request (INV-COD-12), which stay the messages that started the Run. Clients:
  the SDK's `runs.steer(run_id, content)` and `CodingSteeringEvent`, and the CLI, which sends what
  the developer types while the agent works and offers the messages that were left as the next
  prompt. Rules: PI-20 (`coding`, spanning runs, harness, ledger and identity). No principle
  changes, so the constitution stays at 5.0.0: the harness still adds no queue (principle X), since
  the waiting messages are the coding tool's own and the harness package only writes them and their
  event. Cost: one Redis read and delete at each turn boundary of a coding Run, and one at its end.
  Alternatives: writing the message into the thread at once (it could land between a turn's calls
  and their results, an order that the providers' chat formats refuse, or after the Run's last turn,
  where nothing reads it); a table for the queue (an ORM change, and nothing needs a message to
  outlive the hour); taking messages in before each model call (after a client tool's hand-over the
  exchange may still be open); continuing a completed Run with the messages that were left (E57);
  steering in the ACP mode (the protocol sends a prompt only after the last one ended, so a message
  typed meanwhile is the next prompt already).

- **D87 Every coding call that reaches outside the sandbox is safe to repeat (T082, 2026-12-20).**
  Each outside effect of the coding agent was checked for what a repeat after a crash or a retry
  does, whether the git proxy, Core, a client or the model repeats it. Safe as built: the egress
  proxy (downloads only: `GET`, `HEAD` and a git fetch's negotiation, which change nothing at their
  hosts, INV-COD-16); the app's installation tokens (a repeat mints another, narrowed, revoked when
  done and dead within the hour, and a revocation that finds none counts as done, INV-COD-23);
  account links (a state is used once, an owner has one link per host, and deleting a missing link
  changes nothing, INV-COD-22, INV-COD-26); a workspace from a repository (a clone with a read
  token, and a binding is replaced, never added); managed billing (one admission per attempt and
  one settlement, INV-INF-09, INV-INF-02, PI-03); a push as git makes it (each push says where the
  branch must be before it moves, the host refuses a stale one, and the proxy forwards only a
  creation or a fast-forward of the session's own branch, INV-COD-21); approve decisions (a second
  decision gets 409, and a call runs once, INV-COD-27); and steering (each message is new by
  design; the SDK repeats no request, and the CLI offers a message that the Run did not read
  rather than sending it again, PI-20). Changed:
  1. The git proxy sends a push once, on a connection opened for it (the one kept from git's
     discovery is closed first), and never sends it again. When no whole answer comes back (the
     connection drops, or the request's time or a bound runs out), the push is recorded as
     `failed`, its result unknown, never as refused or rejected, and git, while nothing of an
     answer has gone to it, is answered at once with its own report, `ng <ref> the host's answer
     was lost, so the push may have landed: fetch before pushing again`, so that its HTTP client
     does not send the push again. git's next push reads the branch from what the host advertises:
     a push that landed shows as up to date, and one that did not is sent as a new push. Rules:
     INV-COD-21 and INV-COD-24 restated; GAP-57 closed.
  2. The pull request route, after GitHub refuses the opening because one is open, or after
     GitHub's answer to the opening is lost (an error, a dropped connection, GitHub gone), looks
     again and answers the open pull request with `created` false; when the second look finds
     none, the refusal or the failure stands, and `created` is true only when GitHub answered this
     request's opening. Rules: INV-COD-25 restated; GAP-58 closed.
  3. The CLI and its ACP mode apply a diff to the user's checkout through a journal beside their
     record: the diff to apply is written first, the record of the diff applied before is set
     aside once that diff is taken back, and the journal becomes the record in one rename once the
     new diff is applied (a refused diff puts the earlier one and its record back). Before their
     next apply they settle what a crash left, from what the checkout holds (`git apply --check`,
     forward and reverse): the diff that the checkout holds counts as applied, the earlier one is
     the record again when the checkout still holds it, and neither counts when it holds neither;
     they say which. The CLI's approve-mode answer that goes to the Run as a message is sent before
     the call is declined. Proved by the SDK's tests (012: T015).
  No principle changes, so the constitution stays at 5.0.0. Cost: a new connection to the host for
  each push, one more look at GitHub after a refused or lost opening, and two renames for each
  applied diff. Alternatives: remembering a session's pushes in the proxy and refusing a repeat (a
  push that git sends after reading the host again is a new push, and the fix is not to send the
  old one again); an idempotency key on the pull request route (GitHub's one open pull request
  from a branch into a base is the key already, so looking again is enough); answering a push
  whose answer was lost with an HTTP error (git prints no text for an error to a push, only `RPC
  failed`, and the model would not know to look).

- **D88 Coding Runs that keep running when their stream closes (T080, 2026-12-20).** A Run whose
  stream closes is cancelled (E31), and clients rely on that to stop a Run, so the change is the
  owner's to ask for, per request: `keep_running` on `POST /v1/completions`,
  only with `stream` and only for a Run whose own snapshot declares the coding tool (422
  otherwise); 409 while a worker holds the Run's lease, and 503 when the buffer cannot be opened,
  and nothing runs then. The Run's attempt runs in a task of the API's process, apart from the
  request (`services/coding_frames.py`): the task holds the owner's account as active for erasure
  until it ends (E59), the owner's cancel stops it at the engine's next check from any process, and
  a stop of the process cancels it as it cancels a Run whose stream is open (`stop_all`, at
  shutdown, waiting up to 10 seconds for them all); a crash leaves the attempt to the harness's
  recovery, like any attempt whose worker was lost. Each frame is numbered (`id:
  <start in ms>-<n>`) and written to the Run's buffer, a Redis stream under the owner's id and the
  Run's (`coding:frames:{owner}:{run}`) in one transaction per frame: it holds the newest 8 MiB of
  frames, trimmed exactly, and a frame over 1 MiB as a note of its size; it expires an hour after
  its last frame and ten minutes after its end mark; a new stream of the Run replaces it (the start
  in its ids changes); the owner's erasure removes it with the owner's other keys. A write that
  fails or takes more than five seconds leaves a gap and never stops the Run. The request that
  started the Run gets every frame whole with its id from the task, until it falls more than 8 MiB
  behind, when it is let go with a `behind` note; closing it leaves the Run going. `GET
  /v1/runs/{run_id}/stream` lets the owner follow the buffer from any process, after the frame
  named by `after` or `Last-Event-ID`, or from its start (another tenant gets the missing Run's
  404, a Run without a buffer 404, an `after` that is no frame id 422). A follower is told how many
  of the frames it asked for are gone (`lost`, with the count, or without it when the id names a
  stream that was replaced), and, when the buffer was quiet for 15 seconds, why it brings nothing
  more: `worker_lost` when the attempt's lease stalled, `ended` when the attempt ended without the
  stream's end (seen twice), `gone` when the buffer expired or was replaced. Clients: the SDK's
  `keep_running` on the stream methods follows a lost connection again after the last frame read
  (five tries in a row, after 1 to 16 seconds, at once after `behind`), `follow_run_stream` and the
  synchronous `follow_chunks` and `follow_events` follow from any process, and `CodingStreamEvent`
  carries the notes; the CLI and its ACP mode stream with `keep_running` and cancel the Run
  themselves when their user stops it (Ctrl-C, `session/cancel`). Rules: PI-21 (`coding`, spanning
  runs, harness and identity); INV-HRN-06 and INV-COD-18 restated. No principle changes, so the
  constitution stays at 5.0.0: the harness adds no table, status, queue or process (principle X),
  since the task is the API process's own, as a managed call that outlives its caller is (PI-18),
  the buffer is the coding tool's, as steering's queue is (D86), and the harness package is
  unchanged; a cancel is still honoured from any process and is final. Cost: one Redis transaction
  per frame of such a Run and at most 8 MiB per Run for an hour; for each follower, a blocking read
  of at most 5 seconds at a time, and one look at the attempt's lease after 15 quiet seconds.
  Limit: two requests that ask in the same moment to keep running one Run both pass the lease
  check, which comes before the attempt takes the lease; the harness runs one attempt and refuses
  the other, but the later request's buffer replaces the earlier one's, so a follower may find the
  refused stream's end instead of the running attempt's frames, which the request that started
  that attempt still gets. The CLI and the ACP mode stream each Run once. Alternatives: keeping every coding Run going when its stream closes (a client that closes the
  stream to stop a Run, as the CLI and the ACP mode did, would leave it running); a queue of
  attempts with workers of their own (a new process, which principle X keeps out, and a hop for
  every frame); frames in a table (an ORM change, and INV-COD-18 keeps them out of tables); a
  publish and subscribe channel (a follower that was away would lose frames, and nothing would
  number them); rebuilding the stream from the thread (the thread holds what the model saw, not the
  live output, which is never stored); an unbounded buffer, or one per reader.
- **D89 Explorer sub-runs: read-only Runs of the same owner on the Run's workspace (T081,
  2026-12-20).** A question about the code can take a coding Run many searches, each paid for in its
  context. The Assistant declares explorers (`"explore": true` in the coding tool, a boolean;
  refused where `CODING_EXPLORERS` is 0 and beside a function named explore), and a Run whose own
  snapshot declares them is offered `explore`, with 1 to `CODING_EXPLORERS` (default 3, at most 8)
  tasks of at most 4000 characters. For each call the engine records one Action, creates one
  Assistant (the coding tool in plan mode with the Run's environment, in Agent Mode, with an
  explorer's instructions, marked so that its owner's list of Assistants leaves it out, as it leaves
  out research's ephemeral Assistants) and, for each task, a thread, the task as its message and a
  Run of the Run's owner with the request's model, whose engine-owned metadata `coding_explorer`
  names the Run, the call's Action and the explorer's number (INV-AUT-03 keeps it from clients).
  Each explorer runs through Core's own `POST /v1/completions` at `ASSISTANTS_BASE_URL`, the address
  that research delegation uses, streamed, with the owner's key and the Run's provider credential: a
  managed model sends none, a registered key goes by its id, and a key that the request carried goes
  as it came. So an explorer is admitted, billed, limited and recorded like any other Run of its
  owner, with an attempt and a lease of its own (E60). The explorers run in parallel, each for at
  most `CODING_EXPLORER_SECONDS` (default 600, 60 to 3600), and the engine passes on what they do as
  `coding_explore` frames of the owner's stream. Core's admission (`_admit_coding_call`) takes an
  explorer's call only while the Run is in progress and the call's Action is open, for a Run of the
  same owner that declares explorers in the same environment, and only when the explorer's own
  declaration is plan mode with no network, no git and no explorers; its answer names the Run's
  thread and the Run. The sandbox service gives the explorer a session of its own, keyed by its Run
  beside the workspace's, mounted read-only, with no network and no git whatever the answer says,
  counted under the Run in its owner's limit (`CODING_SESSIONS_PER_OWNER` now counts Runs) and at
  most 8 for one Run; the workspace is in use while any session mounts it. An explorer whose call is
  over has its session closed at its next call. The report is the explorer's last answer (what it
  said after its last call), its inline reasoning left out, cut to its share of a call's output (the
  cap divided by the number of explorers, at least 1000 characters); an explorer that did not
  complete is named with how it ended (`failed`, `timed_out`, `cancelled`, `unavailable`). When the
  call ends, the explorers that still work are cancelled, and when the Run's stream closes, all are,
  even one that is being created (E60); each explorer's thread is deleted once its Run has ended
  (the engine waits up to 10 seconds), and the Assistant once all have, while an explorer whose Run
  does not end in that time keeps them in place. The Action's arguments keep the number of tasks,
  its result the outcome, the duration and each explorer's Run id, outcome and report length; the
  ledger's `coding_explore_finished` keeps the outcome and how many explorers started and completed;
  no task is kept, and a report only in the answer that the model is told (INV-COD-10). An explore
  call of a Run that declares explorers is the engine's alone: kept out of the pending list for a
  client's tool runner and refused to its owner's writes (409); another Run's `explore` is its
  Assistant's own function, as before. The call needs no approval in approve mode, since its
  explorers change nothing. Clients: the SDK's `CodingExploreEvent`, the CLI's `--explore` with one
  line per step of an explorer, and the ACP mode (`--acp --explore`) with one `search` tool call per
  explore call. Rules: INV-COD-28 (`coding`, WorkspaceSession); INV-COD-01, INV-COD-05, INV-COD-10
  and INV-AUT-03 restated. No principle changes, so the constitution stays at 5.0.0: the harness
  adds no table, status, queue or process (principle X), since an explorer is an ordinary Run of its
  owner that the same engine runs through the same route, its binding is metadata of that Run, and
  its Assistant and thread are ordinary rows that the engine deletes; each explorer holds its own
  lease and is cancelled from any process like any Run. Cost: per explorer, one Run with its model
  calls, billed to its owner as any Run, one sandbox session and at most `CODING_EXPLORER_SECONDS`;
  per call, one Assistant and one thread per explorer for the call's duration. Alternatives:
  delegation's child Runs (no attempt of their own, so no coding call would be admitted, E60);
  explorers in the Run's own session (one shell, so no parallel search, and an explorer's calls
  could not be told apart from the Run's own writes); a copy of the workspace for each explorer
  (time and disk for each call, and a copy that goes stale as the Run writes); explorers that may
  write (two writers on one workspace, and the Run's diff would no longer be its own alone); and
  explorers that answer with their whole conversation (the Run's context would pay for every search
  that they made).
- **D90 Network credentials: an owner's secret for one host, added by the egress proxy (T047,
  2026-12-20).** A session with network reaches the listed hosts anonymously, so it cannot use a
  private package registry, a private repository other than its workspace's own or any API that
  wants a token. A secret in the session (an environment variable, a `.netrc`, a registry's
  settings) would belong to everything that runs there: a package's install script, a tool, an
  injected instruction. Claude Code's cloud sessions keep such a secret outside the VM and add it to
  requests for the hosts listed, after each request leaves (O13), and D90 does the same, made
  narrower for a service that any owner with credit can use. The owner stores one secret for each
  exact host name with `PUT /v1/coding/network-credentials/{host}` (and reads, lists and deletes
  them), as a bearer token, as basic credentials or as one header of their naming, at most
  `CODING_EGRESS_CREDENTIALS` of them (0 to 50; 0, the default, switches the feature off, and the
  owner must be permitted for network). It is a row of the credentials table (kind `network`, an id
  derived from the owner and the host, encrypted with the platform's key), never returned by a
  route, a client, a log line or a refusal (E61). The Assistant's declaration names hosts, never
  secrets: `"credentials": [hosts]`, at most 8 exact names, only with an allow-list, each on the
  session's list and none denied; the Run's snapshot carries it only when it names a host, so no
  other Run changes, and the session's policy names the hosts that are still on the list. Core's
  admission, after its transaction, reads and decrypts the owner's rows for those hosts (at most
  8), builds each one's header and hands them to the egress proxy in its `open` request, and to
  nobody else: the answer to the sandbox service is what it was. The proxy checks each entry again,
  holds it in memory for the session's life and, for a request that passed every check and arrived
  in the tunnel of that exact host, drops the session's own header of that name and adds the
  credential's, never to a refused request, a redirect's next host or another name; the session's
  own `Authorization` and `Proxy-Authorization` are refused as before, and a request is as
  read-only as before (downloads and a git fetch negotiation), so nothing can be uploaded or pushed
  with it. A replacement or a deletion tells the proxy to forget the host at once, the erasure's
  quarantine tells it to forget the owner, and the erasure's later step deletes the rows. The model
  is told which hosts carry the owner's credential, from the rows alone. Rules: INV-COD-29
  (`coding`, a new aggregate NetworkCredential) and INV-COD-30 (WorkspaceSession); INV-COD-01,
  INV-COD-14 and INV-COD-16 restated. Principle IX said that the proxy forwards "with no
  credential", so this relaxes it and is a MAJOR version, 6.0.0, as steps 1 to 4 were (M7, M21); V
  gains that the credential is released only to the egress proxy of the owner's session. Cost: per
  coding call with credentials, one query for at most 8 rows and at most 8 decryptions, and an
  `open` request of at most 8 entries (each header under 6 KB); per request, one comparison. The
  residual risks are R22. Alternatives: the secret in the session (rejected above); a secret
  that the operator holds for every owner (it
  crosses owners, so it is the operator's choice outside this design, and an operator's own private
  registry needs none in its own network, D79); the git proxy (it serves the session's own bound
  repository with a token minted for the session, D51, and holds no secret of an owner's); a secret
  in the Assistant's declaration (it would be read back by the Assistant's routes, snapshotted into
  every Run and listed); a wildcard host (a subdomain that anyone can create on a shared platform
  would get the secret: exact names only); tokens minted for each session as phase 2c does for
  GitHub (each host has its own way to mint one, so it is not general; an owner who wants a
  short-lived token stores a new one when it changes); and a credential that may write (the proxy
  does not upload, and a push has the git proxy's credential, D49).
- **D91 A cache of anonymous downloads in the egress proxy (T083, 2026-12-20).** Every session leaves
  from the platform's addresses, so a registry's limits for anonymous clients are shared by all
  sessions (R10; Maven Central answered one request with 429, O39), and two sessions of one owner
  that install the same project fetch the same files twice. T047 left "a caching mirror in a volume
  of its own" for this task. D91 builds the smaller thing that serves the purpose without a service,
  a volume or a new place that holds every owner's downloads together: a cache inside the egress
  proxy, in its memory, for one owner's sessions, off by default. The operator sets its size,
  `CODING_EGRESS_CACHE_MB` (whole megabytes, 0 to 4,096; 0, the default, keeps nothing; only the
  proxy reads it, and every compose file passes it on). A request is answered from it only when it
  is a `GET` with at most one `Accept` and one `Accept-Encoding` and none of `Authorization`,
  `Proxy-Authorization`, `Cache-Control`, `Pragma`, `Range` or a condition, for a host for which the
  session carries no credential of the owner's and which is not one of the operator's private
  origins; and only after every check of the tunnel and the request, the rate and the session's
  byte budget, at the place where the proxy would otherwise resolve the name, so that a hit
  asks no host and resolves nothing. The key is the owner's hash, the host, the request target and
  the two headers, so no owner is given what another's session downloaded or can tell by timing
  that it did (the web reader's cache is keyed by tenant too, INV-AUT-16). An answer is kept only
  when its host made it fit: a 200 with a lifetime of its own (`s-maxage`, else `max-age`, less its
  `Age`; one that is not named is not guessed), without `no-store`, `no-cache` or `private`, varying
  by nothing but `Accept`, `Accept-Encoding` and `Authorization` (E62), complete (a length, or
  chunked, and not cut) and no larger than an object, the smaller of 64 MiB and a quarter of the
  cache less 1 KiB. It is given for at most an hour, whatever its host says, with its `Age`, a
  `Content-Length` and a short list of the host's headers (type, encoding, language, disposition,
  `ETag`, `Last-Modified`, `Date`, `Expires`, `Cache-Control`, `Vary`), no cookie; and it counts
  against the session's bytes, so a session cannot read more through the cache than its bound
  allows, and is refused as the download would be once they are spent. The cache holds at most its
  size (answers that are still arriving, up to as much again), an owner's answers at most a quarter
  of it, the owner's oldest first and then the least recently used of all; answers that expired are
  swept at most once a minute when one is added; an owner's erasure drops the owner's answers (the
  `forget` that T047 added, without a host). Nothing is written to a file. Rules: INV-COD-31
  (WorkspaceSession, no new aggregate); INV-COD-16, INV-COD-17 and INV-COD-30 restated; no
  constitution change, since a hit sends nothing to any address and what it gives was fetched under
  the same checks for the same owner and host. Cost: per request one lookup in a dictionary; per
  kept answer one copy of its body in the proxy's memory; per hit no connection and no name
  resolution; per sweep one pass over the entries. What it does not do: share an answer between
  owners (M22); keep an answer for a host that carries a credential; revalidate (a stale answer is
  asked for again whole); answer a range or a `HEAD`; or outlive a restart. Alternatives: a mirror
  service of the operator's own in the proxy's network (a second service to run, patch and secure,
  outside the proxy's owner gates, bounds and log, which a session may already use as a private
  origin, D79); a cache in a volume (it survives a restart but is a copy on disk of what owners
  downloaded, which nothing deletes with an account without another path); a cache shared by every
  owner for the default list's hosts (M22); and refusing to keep any answer that sets a cookie
  (E62: it would keep nothing of npm's).
- **D92 What a deployment offers: one read-only route made of the rules themselves (T085,
  2026-12-21).** `GET /v1/coding/capabilities` answers, for the caller's owner, which parts of the
  coding tool a declaration may use and within which limits (contracts/capabilities.md). Each switch
  is the result of the function that refuses the declaration (`egress.policy.owner_permitted`, the
  credentials count, `coding_git.owner_permitted`, `coding_explore.explorers`), not a second table
  of the same facts, and the invariant's test proves each yes and each no against the real
  `declaration_refusal`; the limits are read by the names and with the defaults that the sandbox
  service reads them, and a test compares the two. It holds counts, names of switches and one
  address (the GitHub App's installation page on github.com), no secret, no private origin and
  nothing of another owner. Alternatives: a static document of the shipped defaults (it drifts from
  the operator's settings at once); asking the sandbox service (it knows nothing of an owner's
  lists, and Core must answer when it is down: `available` says so); one probe route for each
  feature (more calls for the same facts); and putting the facts in the Assistant routes' refusals
  only (a form still has to try to find out). Rule: INV-COD-32 (WorkspaceSession, no new
  aggregate).
- **D93 The sandbox's total of sessions and an owner's workspaces (T087, 2026-12-21).** Two settings
  with bounded defaults, as every setting of the sandbox has: `CODING_SESSIONS_TOTAL` (8) and
  `CODING_WORKSPACES_PER_OWNER` (10); a value that is no positive whole number stops the service
  at start-up, as the others do (and Core's answer then shows the default, D92). The total counts
  every live session, explorers' included, and the sessions being opened (a set that a start adds
  its key to before it awaits and removes when it ends, whatever way), so that no number of calls
  at once passes it; the refusal is a fixed text of its own, not the per-owner text, so that a model
  and a person can tell a full host from their own limit. An owner's workspaces are the
  `thread-` directories of their account, read and never followed (INV-COD-03); a staging directory
  and a link are not workspaces; a thread that already has one replaces it without counting as
  another. The count and the creation happen under one lock, so that two creations of one owner
  cannot both pass the limit; an import or a clone is refused when it starts and again when it
  lands (a workspace may have appeared meanwhile). The sandbox answers 429 and Core gives the owner
  its own fixed words on every route. The defaults are bounds and not a promise of capacity (8
  sessions of up to 2 GiB each is a ceiling, and twenty idle sessions took 577 MiB on a 4-vCPU
  guest, section 10): the operator sets them to the host.
  Alternatives: a limit that evicts the owner's oldest workspace (it deletes work without being
  asked); a bound only on disk (the volume is shared and a full volume breaks every owner's
  session); and a queue for a session (a call waits an unbounded time; the model can retry or
  say so). Rule: INV-COD-33.
- **D94 Erasure cancels the account's coding Runs (T086, 2026-12-21).** The quarantine asks the
  Run service to cancel each of the owner's Runs that has not ended and whose own snapshot declares
  the coding tool, as the owner's own cancel does, so that each attempt ends in the cancel's
  transaction and its sessions are closed once it commits (PI-16). Erasure still deletes nothing
  until every Run of the account has recorded its end and the sandbox has drained (PI-18), so the
  cancel shortens the wait from hours to the time that a worker takes to see its cancel and removes
  no check; a Run that cannot be cancelled now, or ended meanwhile, is left for the next attempt and
  the quarantine goes on; nothing of a failure but a fixed log line is kept. Other Runs of the
  account are not touched: their own bound is the existing wait. Alternative: cancel every Run of
  the account (a plain Run may be completing a billed call that PI-18 lets end). Rule: INV-COD-34.
- **D95 The policy of the billing service says Core's caps (T088, 2026-12-21).** The shipped
  policy's `output_token_ceiling` of each model equals Core's `completion_cap`, its
  `input_token_ceiling` is at least the model's context window, it names every public model of the
  catalogue and no model that Core does not know; a test reads it through the platform's own loader
  and the catalogue through Core's. A ceiling of a deployment's own (a policy file that an operator
  edits) is the operator's; the guard is of what the platform ships, so a change of a cap in Core
  that does not follow in the file fails in CI before a release. Rule: INV-INF-17 (accounting).
- **D96 The SDK yields frame ids when asked (T084, 2026-12-21).** `stream_inference_response(...,
  keep_running=True, with_ids=True)` and `follow_run_stream(..., with_ids=True)` yield
  `(frame_id, chunk)` instead of the chunk, so that a client that keeps its position can reattach
  after a drop with `after=<id>` as its own stream does; the default is unchanged, `with_ids`
  without `keep_running` is a `ValueError`, and the synchronous wrapper has the same argument.
  No invariant: the SDK's own tests prove it.

- **D97 What the model writes beside its calls is kept with them (T108, 2026-12-23).** The words go
  into the metadata of the message that holds the turn's calls, `{"coding_note": {"text": ...}}`, and
  the context of a coding Run gives them as that message's `content` beside its `tool_calls`, as the
  model wrote them. The stored content stays the JSON list of the calls alone: the readers of a
  thread (the formatter, the clients that show a Run) take such a message for calls because its whole
  content is that list. Only a message that the engine wrote for a Run (one
  with a `run_id`, which no client can set) has such words, so a client that sends the key says
  nothing to the model. A reply that is only an object or a fenced block is left out: models that
  write their calls as text leave the call itself there, and it would come back twice. The words
  count in the estimate of the context like any content; masking keeps them, since they are what the
  model has of an output that is masked, and a summary is given them. Alternatives: a message of its
  own before the calls (two messages for one turn, merged with the task for providers whose templates
  want the roles to alternate, and a new kind of message for every client to show); the words inside
  the list of calls (every reader would have to know). Only coding Runs: an ordinary Run's context is
  what GAP-53 leaves open, and is not changed here. Rule: INV-COD-35.
- **D98 A coding Run asks its model again after a fault that passes (T109, 2026-12-23).** The clients
  mark a fault that says nothing about the request (`clients/call_faults.py`), and the engine, which
  alone knows the Run, its budget and its cancel, asks again: at most three times in a row, after 1, 5
  and 20 seconds, which is enough for a stream that broke and for a short absence, and still tells an
  owner within half a minute that a provider stays away (since T149 only once in a row after an answer that
  had begun, D125). The turn stored nothing, so the next call has the
  same context; it is a turn of the budget, and a managed model's has its own attempt and admission,
  because the ledger's attempt is one call and an answer that broke off stays in it as what it was (a
  billing service may keep the amount it held for that attempt until it is reconciled, once for each
  try, as it did for the one before). Not asked again: every refusal, a whole answer whose usage
  cannot be billed (the next costs as much and may end the same), and an exception of Core's own.
  Arguments that are no JSON are asked for again rather than given back to the model as an error
  (O41): a strict stream refuses the whole answer before a call exists that could be answered.
  Alternatives: tries inside the transport (it does not see the Run's cancel or budget, and its caller
  may have been sent half an answer already); for every Run (an ordinary chat has its user in front of
  it, and nobody decided it for them). Until T116 the workers of a deployment's own models reported a failure
  to the client themselves and raised nothing. This record concluded that their Runs ended at the first fault;
  they were completed (E69, D104). Rule: INV-COD-36.
- **D99 The instructions name the environment's own folder (T110, 2026-12-23).** Core reads the
  `workspace_path` of the Run's environment from the setting that the sandbox reads; without one, or
  with a value that is no text, it is `/workspace`. Rule: INV-COD-01.
- **D100 A coding Run goes on at once, and what every call needs alike is made once (T111,
  2026-12-23).** The pause at the end of a turn is left out for a Run with the coding tool: every write
  of a turn is committed before that line. Every other Run keeps it, because nobody wrote down what it
  is for. The certificate authorities are read once in each process, Core's and the sandbox service's,
  by the function that `httpx` itself calls for a client that is given none
  (`httpx.create_ssl_context(trust_env=False)`), so a server is checked as strictly as before; a process
  sees a renewed bundle at its next start, as it does for every client that lives as long as the
  process. The hash of the service's own key is computed once
  ([001](../001-platform-baseline/research.md), D13). Alternatives: clients that live as long as the
  process (they would save the connections too, but who closes them and which event loop may use them
  would be new rules); fewer writes for each step (they are the Run's record and what a takeover
  reads). Rules: INV-COD-37, INV-IAM-12.
- **D101 A coding Run's clock stands still (T111, 2026-12-23).** The system message of each call names
  the time at which the Run began. Then a call's context begins with all that the call before it was
  sent, which is what the mask boundary that stays where it is was made for
  (contracts/context-condensation.md, section 3). A model that needs the present time has a terminal.
  Every other Run was told the time of each call as before, because one without a terminal has no other
  clock; D103 changed that the same day.
  Alternatives: the date without the time (a Run that works past midnight would change it, and a coding
  Run would know less than any other); the time at the end of the context (it would change the newest
  result for a fact that almost no step needs). What a cache saves is not measured here: AWS names none
  for the hosted model of the trials. Rules: INV-COD-37 and, since D103, INV-RUN-08.
- **D102 The model is told its steps, and the owner's number counts (T112, 2026-12-23).** The
  instruction block names the budget and says what ends a task; both stay the same for the whole Run, so
  a cache keeps them. From the middle of the budget on the newest result ends with the number of steps
  that are left. It is not stored, so the stored result stays the tool's answer (INV-COD-12). At first it
  was there for that call alone, so that no older number stood beside it; but a line that is taken back is
  a change in the middle of the next context, and D103 leaves it where it was. In the last quarter the
  line asks the model to bring its work to an end, and at the last step it says that no result would reach
  it. The budget is the Assistant's `max_turns` when the owner
  allows more than one, within the engine's 200; one is every Assistant's default and says that nobody
  chose, so it keeps the engine's number. This settles 014's T017 for coding Runs alone: for an ordinary
  chat the field stays advice. Alternatives: the number in the system message (it would change the first
  tokens of every call); a message of its own (the owner's words are `user` messages, and the newest one
  is the Run's request to the condensation); the number at every step (while most of the budget is left
  it decides nothing); no reminder, only a lower limit (it cuts a task off without a word). *The last step*: a
  model reads that line and calls a tool all the same (E101). What it calls there is not run, or a change would be
  made that nobody looks at, and the Run ends for its steps. Alternatives: a request that offers the tools and
  allows no call (built, tried on a real host and taken out again: E103); one without tools (the same loss); one
  step more for the reply (the owner's number would not be the limit any more); completed when the tests pass what
  is there (that it works does not say that all of the task is there, and "completed" says both). O42 speaks
  for it; whether a model solves more tasks or ends sooner with it in this harness is not measured, and
  needs runs with a real model. Rule: INV-COD-38.
- **D103 Contexts grow at their end, and a cache that all owners share is told them apart (T114,
  2026-12-23).** The maintainer asked for prompt caching. The hosts that have it need no switch (O43): what
  was missing were prompts that begin like the one before (E68). So one rule for every context, INV-RUN-08,
  built for the strictest host that was measured, the one that serves only a request that begins with the
  whole of an earlier one. Its parts:
  - *The clock* says one time for all the calls of a Run. On a host that may serve a prompt again it names
    the hour alone, since each message of a chat is a Run; elsewhere the second, since nothing is gained
    there by saying less. A Run that is taken up again an hour or more after it began (its client was away)
    is told the present, not yesterday. Alternatives: the time at the end of the context (it would have to
    stay there at each later call, stored, or every call would change the end of the one before); the date
    alone (it would serve a chat across the hours of a day too, but an entry lives half an hour, and
    questions about the time of day are common in a chat).
  - *A coding Run's line of steps left* stays at the result that first showed it. The engine stores the
    turn's step beside its calls, where it keeps the model's words (D97), and makes each line again from
    that number: a line that were stored could never be corrected, and a client could send one. The older
    numbers that now stand in the context are each in its place, before the reply that they were told.
  - *A cut* leaves out whole quarters of the budget. On a host that may serve a prompt again the start of a
    long chat then stays where it is for many calls; the price is up to a quarter less history. Elsewhere
    the cut stays exact. The list in Redis is trimmed by 50 messages for every host, because it does not
    know the model that will read it.
  - *The mark.* Each request to a host with a cache begins with a line made from its owner's id, in the one
    transport that every managed call passes (AWS's own remedy, O43). It stands in the system message and in
    the first tool's description, because which of the two a template prints first is not documented for
    each model. Alternatives: an account for each owner (there is one key for the deployment); the field
    `prompt_cache_key` (its meaning is a hint for routing, not a wall, and the cards of these models do not
    name it); a mark for each thread (an owner's next chat could not read what the last one stored).
  - *One flag* in the catalogue, `prompt_reuse`, decides the mark, the clock, the cuts and whether a report
    of cached tokens is settled, so that no model has one without the others.
  - *Written tokens* are shown to the callers of the compatible routes (GAP-90).
  Not built: explicit cache points. On Ergo they are taken in the system message and the tools alone, and a
  request has one mode, so a Run's growing history would lose its cache to win that of its instructions.
  What is left to win is the first call of a new chat. How Kimi treats them has to be measured first.
  What it saves was arithmetic from O43's prices when this was decided (contract, section 1); five real Runs
  on Ergo showed it the same day (O44). Rules: INV-RUN-08, INV-CNV-10, INV-INF-18, INV-COD-37, INV-COD-38 restated.
  Contract: [prompt-caching.md](../007-inference-accounting/contracts/prompt-caching.md) of 007.
- **D104 The finish reason is asked first, in one place, and the model is told when it was cut off (T116,
  2026-12-23).** A reply without a tool call is what ends a task, so before the engine believes one it has to
  know that the reply is whole. Every worker now asks the engine what a turn was before it saves anything
  (`_judge_turn`), and raises what fails. For a coding Run the finish reason decides first:
  - *A part of an answer is a call that failed.* What the provider withheld, gave up or broke off is asked for
    again as D98 says, on every worker, and a whole call in it is not run: nobody knows what else the reply
    would have said.
  - *A reply that reached its limit is not a failure of the call.* The model did what it does with the room
    that it had, so the same request would end the same way, and E69 shows that it did. It is told what
    happened and what to do. The message stands behind the whole of the call before, and stays there, so a
    prompt cache keeps what it has (D103); the engine stores the reason and the step, never the text, for the
    same reason as with the steps left.
  - *Three further tries, in one count with the calls that failed.* A model that is cut off four times in a
    row will not finish, and each reply costs up to its whole limit. The Run then says what its owner can
    change. There is no wait, because nothing has to pass. (Since T149 it is one further try, in one count
    with every other reply of no use: D125.)
  - *How a reply ended comes from who made it.* The clients hand over the server's own word, and the
    platform's model server its engine's. A stream that ended in order without a word is whole, because some
    servers send none and their Runs would never end.

  Alternatives: give the model its piece back and let it go on from there (the piece may be all reasoning,
  which most hosts do not take back, and a cut in the middle of a call can't be continued in every template);
  raise the limit for the next call (the owner or the model's catalogue sets it, and a model that thinks
  without end uses that too); store the message in the thread (its owner would read it as their own words, and
  a later Run would be told of it); keep the piece as the agent's message (the thread would show an answer
  that nobody finished). A chat and every other Run still end with a cut-off reply: there a person reads it
  and can ask for the rest.

  *The workers raise.* A worker that tells the client of its failure and then ends looks to the engine like a
  model that has answered. So no worker decides any more how a Run ends (INV-RUN-10 of
  [005](../005-run-execution/spec.md)), and PI-13 holds for all of them. This changes what a chat on these
  workers shows: a Run whose model could not be reached is `failed` now, as on the managed models.

  *Calls as text.* The context knows them by what the worker's own parser reads, and gives their results as
  the text protocol does (contracts/context-condensation.md, section 2). Alternative: store such calls with
  ids like the others (every reader of old threads would still have to know both forms).

  Whether a model finishes more tasks when it is told is not measured: that takes runs with a real model.
  Rules: INV-COD-39, with INV-COD-11, INV-COD-12, INV-COD-13, INV-COD-28 and INV-COD-36 to INV-COD-38 restated.
- **D105 An end has a name, and the terminal is read between the calls (T117, 2026-12-23).** Three rules
  close what E70 showed. *The end has a number.* The line that is typed for a command sets the command's
  number, the shell reports the end under it, and the helper takes no other end. The number is set inside
  the word that names the script (`. "${script:$((number=17,0))}"`), because a line of its own would change
  the `$?` that the command starts with. What the command left unread is dropped before the end is
  reported, and a line without a number reports nothing. *The helper listens between the calls.* So no
  command stops because nobody reads what it writes, its end and its time are known when it ends, and the
  next call is told both. *The model's own timeout counts.* The silent time ends only a call that gives
  none, as in OpenHands (O46): a silent test run that was given ten minutes is waited for, and the model
  does not spend a step on asking again. The refusal of a command says that it was not run, how long the
  other one has been running and what can be done. The shell's descriptor is now 198: scripts take the low
  ones for themselves, and bash gives those from 10 on to its own files.

  Alternatives: a new shell for each command (it loses the working directory, the variables and an
  activated environment, which the tool promises to keep); a mark on the terminal itself, as OpenHands'
  prompt has it (output could be taken for it by accident, and it stands in the output of nested programs);
  only looking for the end before a command is refused (it unblocks the terminal, but a command with much
  to say never ends); `reset` for the model at every doubt (it throws away the state and the result).
  Moving a slow command to the background while the next one runs is a feature of its own and not built
  here. What this gains in solved tasks or in time is not measured. Rule: INV-COD-40.
- **D106 The program decides whether the work is done, not the model (T118, T119, 2026-12-23).** The
  maintainer made it a requirement of the coding agent, and of no other Agent Mode Run for now, that work is
  proven by tests before a Run may end, and that the platform itself runs all of the project's existing tests
  for it. So the check hangs on the one place where a Run ends, the reply without a tool call, and nothing that
  the model says or leaves out can pass it by. *The command* comes from the owner, else from the project's own
  files as the thread found them. A model that could name it could name one that tests nothing. Only a project
  that declares none leaves it to the Run to declare one, in a file that the owner sees in the diff, and the
  result says so. *The outcome* is one of two: completed, with a line on what the tests showed, or failed with
  `Not verified` and the reason. *Whose work it is* does not matter. The first version held each Run to its own
  changes, and a play from end to end showed the way past it: a Run was refused, the owner wrote "continue", the
  model said "Done", and that Run had changed nothing and was completed. So work stays open until a check has
  passed it, whichever Run made it. What Core knows of a thread's Runs already, that only `completed` stands for a
  check that passed, says from which Run on it is open; a mark of its own in the workspace would be a second
  truth. A question after such a Run would otherwise cost all tests and a push into work that nobody asked for, so
  a result stands until something is done, and a Run that changed nothing is sent back once. *When*: at the reply
  that ends the Run, and once before, when the last quarter of the steps begins and the model reads anyway that it
  should come to an end. A model that goes on until its steps are used up never sends that reply, and one that
  sends it late cannot use the answer any more (E101). The suites of a large project take minutes, so what has
  passed is not tested again while the session says that the work is the same; what was not seen is no evidence,
  so files that the repository ignores and that the tests may read count as well. All tests print no details of what
  fails (2,000 failing tests of twelve frames each: 2.4 seconds instead of 19.3). Alternatives: a check after every
  change (minutes each time, and a half-done change always fails); one at every quarter (while most of the work is
  missing it says little); steps that are given back for a check that did not pass (the owner's number is a limit
  of cost); the check in the words of the instructions alone (the model runs what it thinks of). Alternatives to
  the check as a whole: a better
  worded habit (E71 shows what a habit is worth); a
  `finish` tool with a report (a model can call it with any words, and one that just replies has to be handled
  anyway); a judge model (it costs a call, can be talked round, and sees no more than the text); a status of its
  own for unproven work (the Run model of the platform has none, and every client would have to learn it).
  Replaced by D152.
- **D107 The tests run in the session, in a view of the workspace that is gone with them (T118,
  2026-12-23).** They need what the model's own commands need: the packages that it installed, the variables of its
  shell, its limits. So they run beside its shell, with no right more, each stage in namespaces of its own
  over an overlay (E72). By-products of the tests stay out of the owner's diff, a test cannot change the
  starting state or what the next stage sees, and the same place serves for the run on the starting state. The
  service gives the guest its limits, the digests of the state that the Run found and the owner's command, and
  takes back typed facts with bounds. Alternatives: a sandbox of its own for each check (none of what was
  installed is there, and it takes a second place of the owner's and the deployment's sessions); the workspace
  itself (caches, databases and reports would land in the diff, and the starting state could not be tested
  without undoing the work); a copy (a large tree is copied for each stage).
  Replaced by D152.
- **D108 What counts is the difference to the starting state (T118, T119, 2026-12-23).** A project's suite is
  rarely all green, so "all tests pass" would hold up honest work, and "the tests I looked at pass" would let
  bad work through. A test counts against the Run when it fails now and did not fail on the starting state. That
  state is only tested for what fails at the end: a run of the whole suite before the first edit would cost each
  task its time twice, also the ones that end up changing nothing. A failure is repeated by itself, up to two times,
  because some come and go; what then passes is told and does not count. *The same choice*: what a test shows can
  hang on those that run before it (E73). So what still fails is asked for by itself on the starting state too, and
  where it always fails there, the choice in which it had passed runs once more with the change. A failure counts
  when one choice fails with the change and passes without it. Weakened tests are the way around such a rule: a changed
  or removed test therefore also runs in its earlier version, and the earlier settings of the runner count. A
  task may ask for just that, so here the reply can give a reason, which the owner reads. The test of the change
  itself has to fail on the starting code, or it shows nothing; it may be one that the project had, for a task that
  asks to make it pass needs no other. *A later Run of the thread* is held against the state before its own work,
  or the work of the Run before it would answer for it (E73). That state is made by giving
  the later Run's own files back what they held. The thread's beginning is at hand; what the files held that
  earlier Runs had changed is kept by the service, within bounds, because digests alone leave three kinds of a
  second change to one file wrong (E73). A copy of the tree for each Run needs no bound and costs its size each
  time; the records of the calls do not say what a command of the terminal wrote. *What was not seen*: no conclusion is drawn from
  it, in either direction (E73). A test shows something when its runner said how it did; one that did not run is
  neither passed nor failed. So a new test counts when it was seen to pass on the work and to fail on the
  starting code, a failure is new when that test was seen without it there, and a repeated run excuses what
  passed in it. An exit code of 0 is not a runner's word (E103): one that always names a number and did not was
  ended by something else. Where the runner says nothing, because it breaks off as a whole, the files are run in halves
  until those that it can run have run; at most twenty such breaks, since each costs a start. *Memory*: the service
  ends a session that holds too much, and all that was installed in it is gone. The program stops the tests before
  that and runs them in parts, each of at most half as many files as the one that was too much. *Time*: the tests
  near the change run first, the whole suites last and with ten minutes together; when they do not end, the
  result says that only a part ran. *Tries*: the model gets five, since each one costs calls and minutes, and
  then the owner is told the truth. Alternatives: the whole suite before and after (above); each file in a run
  of its own from the start (a start of a large project's runner costs a second or more, and there are thousands
  of files); each failure three times or more on both sides (the slow ones take minutes each); a suite's memory left
  to the service (the model would install everything again, and not learn why); coverage or mutation of the changed lines (a runner of its own for each language, and many times
  the time); no way out for a changed test (tasks that change behaviour on purpose could never end).
  Replaced by D152.
- **D109 Work from the code, and a word after twelve steps without a change (T121, 2026-12-23).** In the two
  longest Runs of the records behind E71 the first change of a file came after three quarters of the task: the
  model looked for a finished fix in the history, on the disk and in installed packages. The instruction block now
  says how to work: from the code in front of you, with a small change early and a test that decides, with a short
  list of what must be true and a test for each point, with the near tests while working and the whole suite left
  to the platform. The history is named as a place worth reading when something worked before, because then it is.
  And a Run that may change files is told after twelve steps without a change, and after every twelve more, that
  none was seen, with both ways on: make one, or reply. Replayed over the stored Runs, the line would have come
  in both of the long ones and in none of the other six. It stands at the end of the newest result and stays there
  like the line of the steps, so a prompt cache keeps serving (D103). What it sees is what a command shows; it is
  advice, so a wrong guess costs a line of text. Alternatives: a limit on steps without a change (it would cut
  off a hard search); forbidding the history (regressions are found there); the same line for questions and
  reviews (they need no change, which the line says). What it gains in time or in solved tasks is not measured
  here.
- **D110 Core proves which calls may run together (T122, 2026-12-23).** Only what cannot matter to its
  neighbours may leave the order. Core reads each call and lets it join a group only when its form shows that it
  reads: a view, or a command of plain words with programs and options from a list; whatever it does not know
  runs alone, as before. The group shares an admission and a request, because eight locks of a Run at once would
  only wait for each other, and because a group that is admitted in part would have to be explained to the
  model. Each command gets a subshell of the session's shell and a terminal of its own, so that it finds the
  variables and functions that it would have found; the `cd` at its front is the one effect that a reader may have
  on the shell, and Core carries it on. The answers are held back until their turn, so a client, the thread and the
  next request see the order of the calls. *How many*: four as a default, since a session has two processors as a
  default, and at most eight. Alternatives: the model says which calls are safe (it can be wrong, and a text in
  the repository can talk it into it); a lock for each file that a command touches (nobody knows which these are
  before it runs); all calls at once in overlays whose writes are merged (two writers of a file have no right
  order); a session for each call (more sandboxes, and without the shell's state). What the proof takes for
  granted is written in the contract. The gain is small where a model's own time dominates (E74), and larger
  where commands wait. Rule: INV-COD-44.

  *Beside a command that still runs (T159, E108)* a group does what a single call does: the command goes on in
  the background with its shell, and the group runs at once in the new one. That it went there stands with the
  group's first call, whichever ends first; and since the command can end before that answer, what tells its end
  names it by its text and not by its number alone. Not chosen: to wait for such a group as long as for all of
  its calls together (up to eighty minutes, in which nobody would notice a guest that is lost), and to run the
  calls in turn for as long as the time lasts (the last ones would be refused for a reason that is not theirs).
- **D111 Node.js and pytest join the standard environment (T120, 2026-12-23).** The maintainer chose it: without
  a runtime no JavaScript project could end as anything but not verified. Both come from their publishers: Node.js
  from its official image, which the build copies, pytest from the package index with a fixed version. A project's
  own runner comes first where it has one. Alternatives: a download when it is needed (sessions have no network
  by default, and what was installed is gone with the session); Go, Rust or Java too (one to two gigabytes, for
  projects that an operator can give an environment of their own).
- **D112 A long output stays in the session, whole (T125, 2026-12-23).** The helper writes what an answer
  leaves out into a file of the session's own `/tmp`, from the output's first character, and the line
  between the head and the tail names it. The answer itself stays as it was, because the end of a build or
  a test run says most. A command that outlives its call and one in the background have such a file from
  the start, since nobody knows yet how much they will write. The bounds are shares of `/tmp`, an eighth in
  all and an eighth of that for one, so an operator who gives a session less gets smaller files and no new
  setting; the oldest file of a command that has ended makes room, and when there is none, the answer is
  what it was before. The mask of an old output goes on to name the file: a look into it costs a line, where
  running a suite again costs minutes.

  Alternatives: a higher cap (each character is sent again with every later call); a file in the workspace
  (it could reach a commit, and it changes the diff); a file that the platform keeps outside the session (a
  copy of the owner's data with a retention and an erasure of its own, for a text that is of use while the
  Run works); a tool that pages through an output (`grep` and `file_editor` do it already, and a model knows
  them); only a short preview, as Claude Code gives (every long output would cost a second call). Rule:
  INV-COD-45.
- **D113 A second command takes the first one's place, not its turn (T126, 2026-12-23).** Three choices.
  *The shell goes with the command.* A command that still runs when the next one comes keeps the shell that
  runs it, and the terminal gets a new one that begins as the old one was before that command. For that the
  shell writes down its folder, variables, functions, aliases and options after each command, which takes it
  about a millisecond. Nothing is taken from a running process, and what a command changes in the
  background stays there, so two commands never write one state. *The model has numbers, and one tool.* A
  second tool for the background would double what every call is sent of definitions and leave the model to
  choose; so `background` starts, `background_id` names, and waiting, typing and stopping are what they are for
  the terminal's own command. *The end is told, not asked for.* It stands in the next answer of either tool,
  once, with its own exit code; so a test run that failed in the background is not forgotten, and
  the client can close the card of the call that started it.

  The bounds are the session's: its memory, processes, CPU time and life are shared by all, and four commands
  are the most, fixed, because one owner's session has to fit beside others. Moving happens when the next
  command comes, and not when the call's time is up: until then the model can go on to wait for it, as
  before, and pays for no new shell.

  Alternatives: leaving it to `&`, `nohup` and `jobs` (E77: the end and the output are nobody's, and a model has
  to know which descriptors to close); a terminal multiplexer in the environment (a program more in every
  image, whose screen the model would have to read); refusing until the command ends (what T117 left);
  commands that outlive their session (a session is one attempt's, principle X, and nobody would be there to
  stop them). Rule: INV-COD-46.

  *A number needs its name, and the way to use it (T153, E102).* The line of what still runs names each
  command by its text, cut short, because it is read many calls after the number was given; and the answer
  that gives the number says how to wait for the end in one call and how to stop it. Not chosen: to stop a
  command at the time that its call was given (a build that needs a minute more would be lost, and the model
  is told that it goes on), and to refuse a command that runs already (the second may be meant). Whether a
  model now waits and stops as it should is not measured.
- **D114 The model says what a call is for, and nobody has to believe it (T127, 2026-12-23).** `note` is the
  first field of both tools and required by their definitions, because a field that is only offered is
  filled in one task and left out in the next (E78), and because most models write a call's fields in the
  order of the definition, so the words come before the command that they are about. A call without it runs:
  a check of ours must not cost the model a step. The note stays in the call, so the model reads it again in
  its later calls, also when the call's output has been masked. It is shown beside what the call does and
  never in its place, above all where the owner decides: a harmless word must not stand for a harmful
  command. Whether it helps the model find its way is not measured. Rule: INV-COD-47.
- **D115 The repository's file is data that the model may follow (T128, 2026-12-23).** *Where it is read:* by
  the helper, in the guest, because the host opens no path of the tree (INV-COD-03), and when a session opens,
  because the file may have changed since the thread's last Run. *Where it is kept:* with the result of the call
  that opened the session, in the message's metadata. As a message of its own it would be the user's to the
  model and to whoever reads the thread, and it would become the Run's request (INV-COD-12). *How it is
  sent:* as a user's message behind that result, between tags, with a line that says whose words these are
  and what they cannot change. In the system message it would stand above the owner's own instructions, and
  a text that changes would begin every context anew (INV-COD-37). *What is left out:* what a person who
  reads the page does not see (O50), so that whoever reviews the file has read what the model is told.

  What it can do is bounded outside the model: no mode, network, credential, branch or approval is read from a
  context. The words that tell the model so are a help and no wall (R5).

  Alternatives: a line in the instructions that says to read the file (one more step in every task, and a
  model that forgets); only files that the owner marked as trusted (most repositories would go without, for a
  text that the model reads anyway when it opens the file); every such file of the tree (their folders may
  never matter to the task; the text says to look for them). Rule: INV-COD-48.
- **D116 What waits for a yes is shown whole (T129, 2026-12-23).** The command line client and the editor mode
  show a call by what it does: its command, whether it starts in the background, which command there it is
  about, and the command that comes with a new shell (E80). The client's question says what a yes does (`Run
  it?`, `Type it?`, `Stop it?`, `Reset it?`, `Wait for it?`), and the note stands above the call as the
  model's word. A client of someone else's reads the same in the frame, and the contract says what it owes the
  owner ([clients-and-self-hosting.md](contracts/clients-and-self-hosting.md), section 3). Alternative: a
  text for each call from Core (every client would show the same words, and none could show them in its own
  way or language; the fields say all of it).
  *Whole means every line (T157, E106).* The client had cut a long change and said how many lines were missing,
  which tells a user that there is more and gives them no way to read it. It shows all of them now, and its
  question says how many there are: a terminal scrolls back, a transcript in a file keeps them, and who does not
  want to read that much answers n. What nobody would see is written out, because a yes is worth as much as its
  giver can see. Core cuts nothing that waits for a yes. A frame has to end somewhere, so a text over 30,000
  characters, the length that an output may have by default, is asked about by nobody and not run, and the model is
  told to do it in parts, which it can. That limit, and that nothing runs on a yes for what was not shown, are a
  choice of the build (2026-12-24), which the maintainer has not been asked about yet; another one changes a number
  and a text. Alternatives: a field that says that a text was cut (the owner would be
  asked all the same, about something that they cannot see); a pager (it takes the terminal away from the messages
  that the user can send meanwhile, and there is none where the output goes to a file); summing a long text up (a
  summary is not what the yes runs).
- **D117 A request goes on for what it is, not for what it is not (T131, 2026-12-23).** INV-COD-16 says
  that a session's requests are downloads. The first build asked what must not pass, and a list of
  what must not pass is as whole as the knowledge of whoever writes it: every host names its headers
  and its paths as it likes. What a download is, on the other hand, is known, because the clients that
  sessions use are known (E81). So the proxy now asks for that.
  - *A body is git's fetch.* It goes to a repository that its host has just offered to the session, on
    a path that every host reads alike, and it says and is a negotiation. The proxy does not guess from
    an address that a host speaks git; it saw the host say so, in the answer to git's own question,
    which a client asks before every fetch and which costs no request more.
  - *Headers are listed, not forbidden.* Those that a download uses go on, everything else is left
    out. It is left out without a word, because a client that adds a header of its own (a trace id, a
    referrer) still gets its file. A credential is the exception: whoever sent one has to know that it
    went nowhere, so the usual names are refused in the words that say so.
  - *A client is named, a machine is not.* `User-Agent` keeps its first name and number. A registry
    needs no more to answer, and what comes behind says things about the platform and the session.
  - *One form is read and sent (T160, the same day).* A request can name its target in more than one form.
    The proxy makes one of them before it asks anything, and what it asked is what it sends.

  The git proxy did not change: it writes the request to its host itself, for the session's own
  repository, and takes from the guest's headers git's name and protocol version alone
  ([git-push.md](contracts/git-push.md), section 5).

  Alternatives: a longer list of what is refused (never whole, for the reason above); no request with a
  body at all, or clones only through the git proxy (a session could no longer clone a public
  repository, which is half of what its network is for, and the git proxy needs a linked account);
  reading git's lines to the end, object by object (the first line, the framing and the bounds say that
  it is a negotiation, and what its lines name can still be anything, R8); refusing an unknown header
  (a client's harmless one would cost the download, and the model would look for the fault in the wrong
  place). Rule: INV-COD-16 restated, with INV-COD-30 and INV-COD-31. Contract:
  [egress-and-abuse.md](contracts/egress-and-abuse.md), section 3.

- **D118 The command has its own start (T132, 2026-12-23).** The settings of a program that works in
  other people's repositories are its user's (INV-SDK-01). The SDK reads a `.env` file when it is
  imported, for programs that rely on it (E82), and Python imports a package before any module in it,
  so nothing inside of the SDK's package can come first. `projectdavid-code` therefore starts in a
  small package beside it, which replaces `load_dotenv` for its own process and then imports the SDK:
  that covers the SDK, `projectdavid_common` in every released version, and any module added later.
  `python -m projectdavid.cli.code` would start on the inside, so it says how to start the command
  and ends. Alternatives: stop reading the file for everybody (it changes what a library's users
  have today, which is a decision of its own); `PYTHON_DOTENV_DISABLED` (only newer versions of
  python-dotenv know it, and the command's children would inherit it); put the environment back
  after the import (what other modules had read by then would stay). Contract:
  [clients-and-self-hosting.md](contracts/clients-and-self-hosting.md), section 5.

- **D119 What the calls to a model promise holds at their edges too (T133, 2026-12-23).** Each point is a
  sentence of a contract that a case at its edge did not keep (E83).
  - *A reply ends as its finish reason says (T133).* The tags in GPT-OSS's text are that host's way of
    writing two fields. A reply that the limit cut off inside of them is not damaged, it is short, like any
    other that was cut off. So only one that calls itself whole is held to having closed them.
  - *A summary is a call to a model like the others (T134).* What a managed model is asked for comes from the
    registry, which the transport checks it against; a method that each worker has to bring was forgotten
    once. A failed call for a summary is asked for again once, for a fault that passes; the second failure
    costs the task its oldest exchanges, which it would lose in any case, but once and not at each step.
  - *Credit is held for what may have to be paid (T135).* The hold of a call that was denied, or that never
    left, stands for nothing. Every other failure keeps it: to give it back where the provider did serve the
    call would be paid by the operator, and to settle it needs a usage that nobody has.
  - *A cancel ends what the Run started (T136).* Its explorers are Runs of their own, which a cancel of the
    Run does not name. The call that waits for them asks after the Run each second, like the wait for an
    approval, instead of teaching the cancel route what a coding call may have started.
  - *A reply is written, or its request is refused (T137).* What a caller sends is refused before the call when
    no reply could repeat it, in every dialect, though only the Responses API repeats anything: a provider could
    not read it either. 200 levels are far beyond any tool's schema and leave room for the calls that write the
    reply. What a model says is not refused: UTF-8 has no bytes for half of a pair, JSON has an escape for it.
  - *Reasoning that comes back is left out and named (T138).* It is what the other two dialects do, and what the
    model would have read is unchanged for every client that did not send it.
  - *Core's own bound stays, and whoever meets it is told (T139).* How much Core sends a vision model decides what
    one call can cost, so raising it is a decision of its own. A coding Run is measured in the unit of the bound,
    in which the two cannot disagree. The list names it in a field beside the window: the window is the model's own.
- **D120 One way for all that a coding Run asks (T141, 2026-12-23).** A search, a page and a server's tool go
  through the call that a command goes through: a frame before it, the owner's yes, an Action with the
  facts, a frame with the end (E84). The tools stay what they are, with their gate, their outbound policy,
  their session with a server and their bill: the call hands them a place to leave their answer, in place
  of the thread, and takes it on from there. So there is one place that shows, asks and records, and no
  second loop. *What waits.* In approve mode all that sends something out does; to read on in a page that is
  open sends nothing. In plan mode a server's tool waits too: the mode promises that nothing changes, the
  session's mount keeps that promise for the workspace, and nothing keeps it for a server.

  Alternatives: refusing a server's tools in plan mode (looking into an issue tracker is a good reason to
  plan with one); asking by what a tool says of itself (O51: it is the server's word); asking in build mode
  too (its owner chose not to be asked, and a question that comes always is answered always); a switch of
  its own in the declaration (two switches for one thing, and an Assistant that has one of them on would stop
  working). Rule: INV-COD-50.
- **D121 The marks are part of the message (T142, 2026-12-23).** What came back is stored between its tags, so no
  reader of the thread can lose them: a later Run, a condensation, a worker of another model. The id is made
  for each answer, because a text that knew it could write the end of itself. The tags stand around the text
  and not in it: a coding model copies what it reads, and a text with a sign in place of every space, as one
  kind of marking wants it (O51), would put that sign into its code. What a person is shown is the text alone,
  by a place that the engine keeps beside the message and that no client writes.

  The marks are a help and no wall, and the texts say so to the model, to the owner and in the rule. What
  the Run may do is decided where nobody reads a text (R24).

  Alternatives: a second model that reads the page and gives a summary, as Claude Code does (a call more for
  each page, on the owner's bill, and exact code and versions get lost in it); a filter that looks for
  attacks (O51: broken like the others, and a guide on this very subject would be refused); a message of its
  own role (providers know none for it). Rule: INV-COD-49.
- **D122 A page opens where somebody else named it (T143, 2026-12-23).** The rule of O51, one step narrower: what
  the session's commands print does not count, because the model writes the commands. Nor does the model's
  spelling: the page is opened as it was written where it was found, because the capitals of a host name,
  escapes and a fragment are room enough for a message. What counts is read from the thread each time, by
  who wrote a message, and not kept in a list of its own that two workers would have to share. A search that
  repeats the words that it was asked names no address with them.

  Alternatives: a list of hosts, as the session's network has (nobody knows the documentation's hosts before
  the task, and an owner would allow all of them); letting every address through and bounding its length (a
  few hundred characters are a key); no page reader at all in a coding Run (what a search shows is too short
  to work from). Rule: INV-COD-51.
- **D123 A client shows what a yes would send (T144, 2026-12-23).** The SDK's events carry the words, the address,
  the server, its tool and its arguments. The command line client and the editor mode say them in their line
  and their question, a server's arguments in full when they do not fit into the line. Neither gives its own
  Assistants such tools: that is not decided here. An older client shows a call without words and asks its
  old question, so a deployment updates its clients with Core.
- **D124 The log says that a call was made, not what it was about (T145, 2026-12-23).** For every Run, because a
  search says more about its user than most of what the log holds. The lines keep the Run, the tool and
  numbers, which is what an operator looks for. The HTTP library's own line is held back while such a
  request runs, and not switched off: for the platform's other requests it is of use. An MCP server is named by
  its origin, which says which server did not answer, and not by the address, in which its owner can have put a
  key. A research worker's notes and its report name the pages that they are from, so their lines say how long
  they are. Rule: INV-TOL-06.
- **D125 One more reply in a row, whatever was wrong with the last one (T149, 2026-12-23).** The maintainer's
  decision. A call that fails before anything of an answer has come costs nothing, and an outage can outlast
  one try, so such a call is still made up to three times more. A reply that came is paid for by whoever pays
  for the Run, whether it is of use or not, and four of them for one step were more than anybody should pay
  for a fault that is not their own. So the Run asks for one more and then ends with the reason of the last.
  - *What counts as a reply.* An answer whose first frame has come, unless that frame is itself the report of
    an error. A whole one whose settlement failed, because it was given and may be charged. A cut-off one with
    a call in it, because it costs up to its whole limit like one without; until then nothing but the budget
    bounded how often a model could be told to work in smaller steps. And an empty one, which had this limit
    already (PI-13).
  - *One count for all of them.* With one count for each sort, two sorts in turn would be paid for twice as
    often.
  - *A count of its own for the calls that nothing came of.* A provider that is away between two broken
    answers must neither use up the one try nor give it back. In a row there are at most four further calls,
    and one of them is paid for.
  - *What it costs.* A model that is cut off twice in a row ends its task, where it had two tries more. In the
    230 calls of O44 eight replies were cut off, all in the model's reasoning and no two in a row, and the
    next one was of use each time, although the model had not yet been told why (T116). How often a second
    message helps a model that did not follow the first is not measured.

  Alternatives: three tries, as before; none (GAP-81: about one answer in 120 broke off, and a task makes
  fifty calls or more); one try for each sort. Every other Run keeps what it had: one more after an empty
  reply and none after a failure. Rules: INV-COD-36, INV-COD-39, INV-COD-11 and PI-13, restated.
- **D126 A call that nobody can read is asked for again (T150, 2026-12-23).** D104 says that a reply which was cut
  off is no end of the task. Neither is one with a broken call, and its model was not even told (E89).
  - *Count, then compare.* The reader of the stream sees every call that a reply began, and the worker knows the
    calls that it can use. Neither knows alone that one is missing, because some workers take what the reader
    found and others read the text again, more strictly. So the reader hands on a number, and the engine
    compares. A call that came twice, as data and in the text, counts once, as a worker runs it once.
  - *Told what was wrong.* A model that writes line breaks as they stand in a file would write the same again. The
    message says how a line break, a quotation mark and a backslash stand in JSON.
  - *On every kind of model.* A managed model's stream, and the default worker's native mode, take calls as data
    alone and refuse the reply as a whole. It was asked for again like one that broke off, after a second and
    without a word. Now that only one more reply in a row is asked for (D125), its model is told as well, at once.
  - *None of the reply's calls runs.* One that comes behind the lost one may build on it, and the model would be told of
    results in an order that it did not write.
  - *Forms of a model's own.* Core does not read them, because the server that knows the model can, and tells the
    model again which form is asked for. Only a reply that ends with such a call counts: an agent works on the code
    of agents too, and a summary may show a call and go on. A reply ends with a call when nothing but the call
    follows its mark: its values, its tags, the marks of a code block, a name. More words, and the reply only
    speaks of it, whatever it ends with.

  Alternatives: mending the JSON (what a command was to be is the model's to say, and a wrong guess is run); an
  answer that says what is wrong, as for a call with a bad argument (it must name the call it answers, and
  there is none that can be stored); asking again without a word (the model would not know why). Every other Run ends
  with such a reply, as before: a person reads it. What stays: a reply that shows a call as its very last words
  is asked for once more. Rule: INV-COD-39, restated.
- **D127 The words of a managed model are read for calls too, to count them (T156, 2026-12-23).** Its host makes
  data of its model's calls, and Core runs what came as data and nothing else (E109). That stays: words may show
  an example. But a reply that ends with a call which nobody ran is no end of the task, and that can be seen in
  its words with the rule of D126: the reply ends with it. So the words of these models are looked at like any
  other's; the model is told, and asked once more. A call that came as data and stands in the words too is one call.

  Alternatives: running it (what a host did not take for a call may be none, and a guess would be run); looking for
  the forms of the managed models only (which form a model falls into is not known beforehand).

- **D128 What a call is sent of one exchange has a limit (T154, 2026-12-23).** The newest exchange has to stay,
  because a model that is not shown a result asks for it again. All of it need not stay (E104).
  - *Half of the budget, then a quarter.* The other half holds what came before, so a model that reads a large
    result still knows what it was looking for. Where the task and the system message take much, the share is
    smaller, or the next step would find no room.
  - *The same in every call.* The limit follows what always stays, not how full the context is, and holds for
    every exchange. If only the newest one were cut, or each call cut as much as it had to, the same result would read
    differently in the next call, and the whole conversation behind it would be paid for as new (D103).
  - *The longest first, start and end.* What a short command said beside a large file stays whole. Of a file the
    beginning says most and of a command the end, so both stay, as the session itself does it, and one line says
    how much is missing and where the whole of it is. The model can look there or ask for less at once.
  - *Results before calls.* What a file was given stands in the workspace; what a command said stands nowhere else.
    So the long texts of the calls make room only where the results would have none.
  - *The end that stays begins with the Run.* What an earlier Run left is in the thread, and a summary or a
    boundary can cover it. So a thread that could not go on goes on with its owner's next message.

  Alternatives: a smaller cap in the session (it does not know the model, and one reply may hold many calls); to
  leave the newest exchange out (the model would make the same calls again); to refuse the calls that
  would not fit (they have run by then); a summary of the results (a paid call for what a line can say);
  a limit for each result alone (it would cut a single long one while there is room). Rule: INV-COD-12,
  restated.
- **D129 Memory and workspace are looked at apart (T162, 2026-12-23).** Reading how much a sandbox holds costs a
  millisecond, and a walk through a workspace of 100,000 files a good part of a second. One interval for both
  meant that the cheap look waited for the dear one. So each has its own, and they do not wait for each other. A
  transfer has a watchdog of the memory alone, for its tree is bounded by the guest's own size limit; it is
  refused with the code of an archive that is too large, which every client knows, and what it had made is removed
  as after any other refusal. Alternatives: a limit of the address space (Node.js reserves more than a session may
  hold); cgroups (`SANDBOX_GVISOR_CGROUPS`, which need a delegated cgroup that a container does not have by default).
- **D130 A summary is paid for when as much has come as the last one made room for (T155, 2026-12-24).** What
  calls for the next one is the work that came, not how full the context is: a task that takes half of the
  budget fills it at every step (E105).
  - *Grow, then mask, then summarise.* A context may grow from the start of condensation to the whole budget,
    which costs nothing and leaves the prompt cache what it had. Then old outputs go, the last ten steps' too: the
    model can ask for one again, and an exchange that is left out is gone with its call. Only long commands,
    which masking leaves whole, buy a summary early, and not before a tenth of the budget has come.
  - *The end that stays makes the room.* A quarter of the budget beside a long task leaves less than what the
    next summary waits for, so as many of the newest exchanges stay as leave it.
  - *Nothing is missing in all of them.* What had to be left out before a summary was due stands in the next one.
  - *One count for every paid call that brought nothing.* D125 allows one further paid reply in a row. A summary
    that was cut off is paid for like a reply, so it takes that one: room is made without a call, and a reply
    of no use right behind it ends the Run. This was chosen when the work was planned; the maintainer, whose
    decision D125 is, has not been asked about summaries.
  - *What it costs.* On a model that may write 2,048 tokens, its reasoning among them, a cut-off summary and a
    cut-off reply in a row are likelier than two replies, and end the Run where it had one more try. How often
    that happens with a real model is not measured. The number of words now follows the limit.

  Alternatives: a higher start of condensation (a longer task passes it as well); a summary of the task (the one
  thing that must stay in its owner's words); a second try for a summary that was cut off, a tenth of the budget later
  (it kept more of the history for a while, and was one paid call more); masking the newest result too (the
  model would ask for it again at once). Rules: INV-COD-12, INV-COD-13 and INV-COD-36, restated.
- **D131 A Run without a try left says what its last call met (T164, 2026-12-23).** The cause of the last fault is what
  an owner can act on, and it is the same wherever the Run stood, so the last step has no words of its own but for a
  model that still calls a tool there. The classes of `call_faults.py` tell a fault of the billing service from one of
  the provider where the call is made, because the client gives both to the engine as a fault that passes. Such a
  Run buys nothing again at its last step. A whole reply whose settlement failed is used, not asked for again (D134).
- **D132 A server's word for the end of a reply is one of Core's, and one that nobody knows ends a whole reply (T165,
  2026-12-23).** The words are translated in one place, where the reader of a stream takes them, so every worker
  and the managed transport say the same. An unknown one is not taken for a broken reply: a server that has a word
  of its own for a normal end could then not serve a coding Run at all, and its owner would pay for two replies
  to hear of it. The managed transport refuses such a word as before, for its hosts are known. A model that
  declines in the `refusal` field has given no reply that could end a task; it counts as one that was withheld,
  whose words name what an owner can do. Alternatives: a table in the deployment's settings (nobody would
  look for it before the first half of a reply had ended a task); to show the words of the `refusal` field as the
  reply (right for a chat, and left for one, because this change is for coding Runs alone).
- **D133 A call that its provider failed before a reply gives its hold back (T166, 2026-12-23).** A server error
  before any reply is taken for a call that was not served, and its hold is released at once, like a 429 or a
  connection that was never made (GAP-112, GAP-133). The provider may charge for such a call nevertheless; the
  operator bears that, rather than an owner's credit staying held for a call that returned nothing. A 408, a refusal
  in other words and a connection that broke after the request had gone out keep the hold: a reply may have been made.
  Rule: INV-INF-09, restated.
- **D134 A whole reply whose settlement failed is used, and settled later (T166, 2026-12-23).** The reply and its
  final usage are on record before settlement is asked for. When the billing service does not acknowledge it, the
  reply goes to its reader and a Run goes on with it; the hold stays, and the billing service settles it from the
  record. So nothing is bought twice, and a Run does not end for a billing service that is restarting (GAP-134).
  This changes D125 and D131: such a reply is no longer one of no use, and `billing_away` is left to a refused
  admission. Alternatives: to ask again for the settlement while the reply waits (the billing service may have
  taken it already, and its answer may stay away for longer than a reader waits). Rules: INV-INF-09 and
  INV-COD-36, restated.

- **D135 A diff leaves out what git would leave out of a commit (T167, 2026-12-24).** A new file that the tree's
  `.gitignore` files match is no part of the diff; git is asked, with an empty repository of the sandbox's own, so
  that rules in subfolders and negations mean what they mean to git (E114). What the workspace began with is compared
  whatever is ignored, so that a rule never hides a change to it, and a `.gitignore` in a folder of it is shown even
  where it names itself. Where git does not answer, every file is shown. A new file that a rule hides is in the
  workspace and not in the diff, as it would not be in a commit either. The archive stays whole. Alternatives: to
  filter in each client (every one would have to), and a fixed list of folder names (wrong for a project that keeps
  such a folder). Rule: INV-COD-03, restated (GAP-135).

- **D136 What a check saw is said, and a fault of the platform's own is not the model's to answer (T168,
  2026-12-24).** The line below the reply begins with `Checked by the platform` only where every test that ran was
  counted and none was left out; with `Checked in part by the platform` where only a part ran; with `Run by the
  platform` where the command ended well and counted none, which is taken at its word as before (E115). The frame
  that ends the Run says the same in `checked`, for a client that wants to show it. A check that the platform could
  not carry out, the tests not started or their result not heard, is run once more after five seconds without the
  model being asked, and where that fails too the Run ends with the reason code `check_unavailable`. A call that is
  run again after its outcome was lost is what the constitution forbade: it has that one exception now (7.0.0),
  because the check starts from the same files each time and nothing that it writes stays. Alternatives: to leave a
  command that counts nothing unverified (a project with its own runner could never pass), and to go on sending the
  model back after a fault that no reply can change. Rules: INV-COD-41 restated. Replaced by D151, then D152.

- **D137 The default list holds only hosts that serve what was published to them (T169, 2026-12-24).** Go's module
  proxy and checksum database were on it (M4, 2026-12-17) and are left off now: an owner or the operator who works
  with Go adds them by name, and decides so knowingly. The sandbox image carries no Go toolchain. Alternative: to
  keep them for every session with network, so that Go projects in other images work without a setting; not taken.
  Rules: INV-COD-15 restated (GAP-136).

- **D138 The coding tool and deep research are not switched on together (T171, 2026-12-24).** Deep research hands
  work to workers of its own, and the coding tool's rules, its modes and what a Run asks outside its session, hold
  for the Run that declares it. So an Assistant cannot be saved with both, and one that was stored with both before
  starts no Run while it has both. Alternative: to hold those workers to the rules of the coding Run, which needs a
  design of what a worker may do in each mode; not taken for the pilot. Rules: INV-COD-01 restated (GAP-137).

- **D141 A yes is for the shell, not only for the session (T183, 2026-12-24, E118).** Core names the session by
  the last command that ran; what a session holds can change under that name. So the sandbox marks a call that its
  owner said yes to, and its guest types it only in a shell that the model has been told of: none that a command
  still holds, none that the check has moved on from, none that came after an exit that no answer has said. A
  command that another still holds the shell for moves it to the background and is not run, so that the answer says
  how the new shell stands and the model's next command runs there; the same answer says it once. Core keeps, on
  the Action, that an answer told of a new shell, and refuses without a question what stands behind it in the same
  reply, which the model wrote before it could know. Build mode stays as it was: nobody decides between two calls
  there, and the tool's description says that another command moves a running one to the background. The same
  check holds the background to what the requirement says, one command more than its limit at most (T184): a check
  that finds no room leaves the command where it is and reads the variables for the tests from a shell like it.
  Alternatives: asking with the folder that the command would run in (nobody knows the folder of a shell before it
  is there, and a variable that the command set would be lost unseen); refusing every command that follows one that
  has not ended (a server started by hand would end every command of the Run). Rules: INV-COD-27 and INV-COD-46
  restated (GAP-140). What it says of the platform's check (none that the check has moved on from; the
  check's reading of the variables) went with T233 (D152).
- **D142 Once the task's own tests or tests near its change have run, a long suite is not waited for (T213, 2026-12-25, E123).** One run of
  a whole suite then gets 120 seconds (`AFTER_NEAR_SECONDS`), and the reply says where the rest did not run. A command
  of another runner than pytest and Node's own runs only as a whole: cut short it would show no test, and its Run
  could never be verified, so it keeps the whole time. `CODING_CHECK_SECONDS` stays the time of all of them together.
  The price: where the change broke a test far from it, that test can stand behind the cut.
  Replaced by D152.
- **D143 A coding Run may take 500 steps (T214, 2026-12-25).** The engine's 200 stays for other Runs. A
  coding Run gets 500 where its Assistant names no number, and never more; an Assistant that names fewer
  keeps them. Tasks in large repositories use up a hundred steps. The price: a task that goes in circles
  can make up to 500 model calls before it ends, each held and billed like any other.
- **D144 The repository's skills are read as its guide is (T215, T216, 2026-12-25, E124).** The guest reads them when a
  session opens, their list comes to the model behind the first result and stays in every context, and
  `invoke_skill` reads one through the session as a view does. Both layouts are read, `.claude/skills` first, so a
  repository that has skills for another agent has them here. The names stand in the context and not in the tool's
  definition, so the definitions are the same for every Run and a prompt cache serves them. Nothing in a SKILL.md is
  run or substituted, and fields that would widen rights, such as `allowed-tools`, are not read. Alternatives: the
  list in the system message (it would need a session before the first call, and a changed file would change the
  cached start of every later context); one tool for each skill (the definitions would change with the repository,
  and a skill could shadow a tool); no tool, so that the model reads a file it happens to find (it would not know
  that there are any).
- **D145 The task list is Core's own (T217, T218, 2026-12-25, E125).** It needs no session and no approval, `plan`
  writes the whole list (the shape that models are trained on), and it is kept with the call's result, in the
  message's metadata: no table, and it is deleted with the thread. The client gets a frame with the list in place of
  a call and a result, so that it shows a list and not a call. Where open steps go eight turns without an update the
  newest result says so, and a summary does not lose the list. In a run with a managed model a task of three parts
  was done with no list at all on the word of the instructions alone, so a Run that has written none after three
  turns is asked for one at the newest result. Alternatives: one call for each change of a task
  (more calls, and more for an open-weight model to get wrong); a table of its own (a migration, and one more thing
  to delete on erasure).
- **D146 A task that goes in circles is stopped, and no limit of time or money is set (T219 to T221, 2026-12-25,
  E126).** What makes a stuck task costly is that its calls go on, so the Run is stopped for what its calls bring,
  not for how long or how dear it is: long work that moves on runs as long as its steps allow (D143). A call is
  judged with its result, and only while the model can still read the earlier one, so asking again for what was
  masked or summarised is new. A change of a file that was not made before makes everything new again, so editing
  and testing goes on for ever while each edit is another one, and an edit made and taken back over and over does
  not. Reading a command that still runs is not a circle: a test run of an hour is waited for with the same empty
  call, so waits count apart and only forty that bring no new line end a Run, which at the thirty seconds after
  which a call returns for silence is twenty minutes without a line of output. The same line printed again is
  none: a shell loop that prints one line for ever is waited for like any other command. The check is made where the context is built,
  from the thread's messages alone, so it holds for a Run that another worker takes over. A call is what it does:
  the note beside it, its timeout and a `sleep` in it are left out, for a real model wrote a new note each time and
  napped for changing lengths, and a change of its task list counts neither way. It does not stop a model
  that tries ever new things that fail; the steps (D143) and the owner's cancel do. Alternatives: a limit of time
  or of money for a Run (it ends long work that goes well); comparing what the model says beside its calls (the
  words differ while the work does not); counting failures alone (a loop of calls that succeed costs the same).
- **D147 The change is read once before the tests (T222, T227, 2026-12-25, E127).** A call of the Run's model that
  has seen nothing of the Run reads what the owner asked for and the change, and names at most three faults; the platform
  names the new files that look like leftovers; both reach the model in a message of the platform's, and the Run goes on.
  Before the tests and not after them, so that putting a fault right costs no second run of the tests; once in a Run, so
  that none goes in circles over opinions; and without a try of the check, for a reading proves nothing: only the tests
  say whether the work holds. Not where only documents changed, where the Run changed nothing itself or with fewer than
  eight steps left: with fewer, a finding could use up the Run before its tests had run, and a finished change would
  end as not verified. The Run's own model and no other, so that no further model has to be configured, priced or sent
  the owner's code. `CODING_REVIEW` off switches it. Alternatives: a reviewing Run with tools (dearer, and it would need
  the workspace and its approvals); a question to the Run's own context (it would defend its work); after the tests (a
  fix would cost another run of them); nothing (leftovers and unhandled cases reach the owner). The price: one call more
  in a Run that changed code, and a step or two where something is found; a fault that it names may be none, which the
  model may say. A model that reasons at length may spend the whole output of the call on a change in which it finds
  nothing: such a reading says nothing, and costs no more than one reply's limit. Runs with a real model and a check of
  these rules by a fresh agent on another model changed what the first version did: what the repository ignores and
  what tools write is not read, after a first run took compiled files that a test run had rewritten for leftovers; a
  verdict of `PASS` anywhere counts, after replies that listed what they had looked at; the leftover rules name a
  root's code only where a project keeps all its code in folders, after `router.go` beside `server.go`, `cache.js` beside
  `index.js` and a `tsconfig.json` would have been named; the reply that the owner's newest message answers is sent, so
  that a "yes" has its question; and what the provider counts for the reading no longer corrects the estimate of the
  Run's next context (INV-COD-12), which a short reading would have set far too low. Rule: INV-COD-55, INV-COD-41
  restated. Off unless the operator switches it on since D153. Since D152 no test run of the platform's
  follows it.
- **D148 A long Run's context is condensed well under a large window (T223, 2026-12-25, E127).** To at most
  `CODING_CONDENSE_WINDOW` tokens, 400,000 by default, as Claude Code does with its models of a million tokens: past 0.8
  of that size old outputs are masked and, where that is not enough, the middle is summarised, towards 0.5 of it. Never
  under twice what no step can leave out, so that condensing still makes room. The model's own budget stays the most that
  a call may be sent. The operator may lower it to 100,000 and no further: in a run with a real model at 40,000, the
  files that the task needs did not fit together, and the model read them again after every summary, for 135
  calls without a change. The check for a Run that goes in circles (INV-COD-54) does not end that, by its own rule: a
  result that a summary took away is not before the model, so asking for it again is new. Alternative: no such size
  (a long Run on such a model sends up to about 700,000 tokens with every call before anything is condensed). The
  price: a Run that goes that far pays a summary call, and its provider's cache reads the new beginning once; an
  operator with a use for longer contexts raises the number, and one who wants calls under 100,000 tokens cannot
  have them.
- **D149 A summary keeps what a long task needs, and the files are not left to it (T224, 2026-12-25, E127).** The
  instruction asks for each requirement with its state, the files with their functions and classes, the latest failing
  tests by name, what did not work and the next step; and the platform adds the files that the editor was asked to
  change, read from the calls, which no model's words can lose or make up. Alternative: trust the summary (a file that it
  leaves out is forgotten). The summary is told what the owner asked for: the task stays in the context, so what it
  summarises does not hold it, and a first run with a real model and a small working size had summaries say that the
  task was unknown, the model go looking for it and the Run end out of steps. The list is bounded, the newest files in 2,000 characters of names with the number of the
  earlier ones, and the room that a summary makes counts it. The price: a few hundred tokens at most behind each
  summary; files that only commands of the shell changed are not in that list.
- **D150 What every later call pays for, and two habits (T225, T226, 2026-12-25, E127).** The blanks before a share at
  the end of a line become one: pytest puts it at the right end of the terminal's width. Only there, so that nothing else
  changes, also where the terminal is read in pieces. And the model is told to look through its changes before it says
  that it is done, to delete scratch files, to run the project's linter and its formatter only on files that followed it
  (a formatter run over an old file rewrites lines that the task did not touch): a sentence and not a check, for the
  platform cannot tell every project's style, and the reading names leftovers in any case. Alternative: linters that the
  platform runs (worth doing next, and a change of the sandbox's image).
- **D151 The check of a coding Run's work informs and decides nothing (T228 to T232, 2026-12-25, E128).** Before a
  reply ends a Run, the platform runs the tests near the change and says below the reply what they showed; no Run fails
  for it, and no work is checked before a reply says that it is done. The one thing that sends a model back is a test
  that passed before and fails now, once: that is news that the model lacks and can act on. A test sees only what it
  asks for, so a condition built on tests proves less than it says, while a demand for more proof costs time and can
  move a model away from a right change. Alternatives: the whole suites as information only (they took most of the
  check's time); a setting that makes the tests a condition again (not asked for). The price: a change that breaks a
  test far from it is not seen by the platform, and the line below the reply says that only a part of the tests ran.
  The sandbox can still run every test; the platform's request decides.
  Replaced by D152.
- **D152 The platform runs no tests before a coding Run ends (T233, 2026-12-26, E129).** The model runs the tests near
  its change itself and says what it ran (INV-COD-43). The platform looks at what was changed, has the change read once
  (INV-COD-55) and names below the reply the new files that a download would leave out (INV-COD-41). A run of tests that
  decides nothing, and that in the recorded runs told the model nothing that it did not find itself, cost time, model
  calls and much machinery. Alternatives: keep the run of the tests near the change as information (D151; E129 is why
  not); run the whole suites as information (slower still); a setting for owners who want the platform's run (not asked
  for). The price: what tests show is told by the model alone, which can claim more than it ran; the calls that the
  client's stream and the thread show say what it did run.
- **D153 A coding Run's change is read only where the operator switches that on (T236, 2026-12-26, E130).** With
  `CODING_REVIEW` set to `1`, `true`, `on` or `yes` a change is read as INV-COD-55 says. Unset, or set to anything
  else, no change is read, and the new files that look like leftovers, which reach the model in the same message, are
  not named to it either. The maintainer's choice: a call that its owner pays for is not made by default while it has
  not shown that it earns its cost. Alternatives: keep it on (T222; E130 is why not); take it out (the switch keeps it
  for an operator who wants it, and it can be measured again). The price: a fault that a fresh look would have named
  goes unnamed by the platform, and a file that the model left behind by mistake is not pointed out to it.
- **D154 A host learns which download it is, in the proxy's own words (T255, 2026-12-31, E133).** D117 let through the
  headers that a download uses, as the client wrote them, and D137 took Go's two hosts off the default list. Both
  settled which hosts and which headers; neither said what a host may do with what it is told. Some hand it on: they
  publish records of their downloads, or they ask another host for whoever asks them. So the proxy now writes these
  parts itself. The client is named from a fixed list, without a version, which no host asked for (E133); a range is one
  plain range; a host that publishes records gets no range and the address in one spelling; and Go's services are asked
  for what they hold, which their own protocol has an address for. An owner who works with Go adds the two hosts as
  before, and the rule holds for them wherever they are listed, so nothing depends any more on a list being right.
  Alternatives: to leave the registries off the default list (a session's network is mostly for them); to fill a cache of
  the platform's own from every registry (a service of its own, and it would ask the same hosts); to refuse a range or an
  unknown client instead of leaving it out (it would cost the download, and the model would look for the fault in the
  wrong place); to let Go's checksum database be asked for every module (it asks the module's host for one that it does
  not know). The price: a download from PyPI that was cut off begins again; a client that is not on the list is not
  known to the host by its name; a module that Go's mirror does not hold comes from its own host or not at all. What
  stays is R8: which public files a session asks for, and when. Rules: INV-COD-60 is new, INV-COD-16 restated
  (GAP-266). A second reading (2027-01-01) added two things. A host with records gets no query: whether its records
  hold one is not said anywhere (E133), and none of its files needs one. And `go` asks the mirror for the checksum
  database before it asks the database itself; only "not found" sends it there (E133), so the proxy gives that answer
  and passes nothing on.
- **D155 The lists are the host's answer of the moment, for what the owner could type anyway (T256, 2027-01-01, E134).**
  A client had to ask its user for `<owner>/<name>` and a branch, though the user had installed the app on exactly one
  repository. Core knows the link and holds the app's key, so it asks the host and hands the answer on. What may be shown
  follows from who asks: the operator's app sees every repository of every account that installed it, and its token says
  nothing of the person. Of the linked account's own installation everything is that account's, so it is listed once the
  host names the account by its id. Of an organisation's or another person's installation each repository is asked about
  for the linked account, and one that anybody can read is left out, because that the app is installed on it is that
  account's affair. An account of which nothing is left reads like one without the app. The organisations are those that
  the account shows in public; a membership that it hides needs the name once, which the route takes (`account`). The
  choice itself is checked again when the workspace is made (INV-COD-22), so a list that is a minute old opens nothing.
  Alternatives: to ask with a token of the user (Core deletes it as soon as the account is read, INV-COD-22, and keeping
  one would be the widest credential of all); to take the repositories from the installation's events (a webhook and a
  table that names private repositories, which would have to follow every change of a right); to keep a list for some
  minutes (names of private repositories in Redis, for a call that is made once for a task). The price: a token that is
  not narrowed to one repository, the only one; it reads metadata alone, and the same request revokes it. An
  organisation with many repositories costs a request for each of the 100 that were pushed to last. Rules: INV-COD-61 is
  new, INV-COD-23 restated.
- **D156 Lists use half of the host's hour (T258, 2027-01-01, E135).** The host counts what is asked with an installation's
  tokens for that installation, and whoever knows an account's name can ask for its list: the account's own clones, pushes
  and pull requests spend the same hour. So a list asks no more once half of it is gone, read from the host's own answers.
  Alternatives: a count of Core's own for each installation (it would have to guess the host's limit, which differs by
  plan, and would not see what else is asked); fewer checks for a list (an organisation's list would then miss most of it);
  no list of another account at all (the case that most people with a company need). The price: each process learns of the
  half by itself, so several of them can pass it by a list each; and while it is gone, a name has to be typed.

## 5. Relation to each bounded context

| Context (spec) | What the design uses | What changes when it is built |
|---|---|---|
| identity (002) | the key check, expiry, the erasure fence | INV-IAM-10: a bearer on the two route groups (phase 1); erasure deletes the owner's git link and revokes the tokens of the owner's sessions (phase 2c), removes the owner's waiting steering messages (T079), and the buffers of the owner's coding Runs that keep running (T080), which hold the owner as active until they end; the quarantine tells the egress proxy to forget the owner's network credentials, and the later step deletes them with the owner's other credentials (T047); the same forget drops the owner's kept downloads (T083) |
| conversation (003) | threads and messages | the workspace hangs off a thread; a summary is a message (phases 2, 3); a workspace's repository binding is deleted with its thread (phase 2c); the owner's messages that a working coding Run takes in are `user` messages of its thread, marked with the Run (T079) |
| agent (004) | the Assistant's tools and Agent Mode | the `coding` tool type with its mode (phase 2); a third mode, `approve` (T045) |
| runs (005) | the Run, its snapshot, the Action lifecycle | coding calls are Actions; PG-01 is registered here (phase 3); a coding call that waits for its owner's decision, the decision route, and coding calls kept out of the pending list and the owner's Action writes (T045); the steering route, whose messages a coding Run takes in at its turn boundaries (T079); a coding Run that keeps running when its stream closes, and the route that follows its stream (T080); explorers, Runs of the same owner that an explore call starts and binds by metadata that only the engine writes, and explore calls kept out of the pending list and the owner's Action writes (T081) |
| ledger (006) | attempts, actors, events | content-free events for sessions and condensations (phases 2, 3); `coding_push_finished` (phase 2c); `coding_call_decided` (T045); `coding_steering_taken` (T079); `coding_explore_finished` (T081) |
| accounting (007) | accounted attempts, the managed transport | INV-INF-08 to 14, a context window per model, the route's sources and the model limits map (phase 1); summary calls are accounted (phase 3); INV-INF-15, the Responses API on the route (T048); INV-INF-16, the Anthropic Messages API on the route (T076) |
| tooling (009) | the platform tool gate; the outbound network policy (principle VI) | two platform function names (phase 2a); the egress proxy applies the outbound policy to a session's requests (phase 2b) and adds the owner's credential for a listed host's requests (T047), and the git proxy applies it to the git host (phase 2c) |
| training (010) | base models, fine-tuned models and their vLLM deployments | the deployment's own open models become the route's `local` source; INV-TRN-03 adds the owner check on fine-tuned models, closing PG-02 (phase 1) |
| distribution (011) | the platform CLI that installs and runs a deployment (`packages/platform`) | the coding settings in the env example and the workspaces' volume (phase 2a); the egress proxy service, its network and its volumes (phase 2b); the git proxy service, its network, its two volumes and the API's files of the operator's app (phase 2c); `CODING_EGRESS_CREDENTIALS` in the env example (T047); `CODING_EGRESS_CACHE_MB` in the env example and in the proxy's environment in every compose file (T083) |
| sdk (012) | the client and its typed stream events | the `workspaces` client and four coding events (phase 2a); the link methods, `create_from_repository` and `pushes` (phase 2c); the CLI and its ACP mode (T044, T046); `CodingApprovalEvent`, `actions.decide_coding_call` and approve mode in the CLI and its ACP mode (T045); `runs.steer`, `CodingSteeringEvent` and steering in the CLI (T079); `keep_running`, `follow_run_stream` and `CodingStreamEvent`, and the CLI and its ACP mode following a lost stream and cancelling the Run themselves (T080); `CodingExploreEvent`, and explorers in the CLI and its ACP mode (T081); `network_credentials`, and `--allow-host` and `--credential` in the CLI and its ACP mode (T047) |
| sandbox (013) | the isolation seam, gVisor, limits, admission; since 2026-12-18 the computer shell runs through the same seam with no network (INV-SBX-10) and the sandbox container reaches only the API (INV-SBX-11) | a session launch kind with a terminal, beside the computer shell's (which has none), environment images, admission by attempt, a CPU-time budget (phase 2a); the session's egress socket (phase 2b), which the computer shell may share later (013 T028); the session's git socket and the clone of a repository in a one-off sandbox (phase 2c); an explorer's read-only session of its own on its Run's workspace, counted under that Run (T081); no change for network credentials, which the admission's answer never names (T047), nor for the egress proxy's cache of anonymous downloads, which lives in the proxy's memory (T083) |
| harness (014) | the attempt, the fence, no replay, the record | sessions closed with their attempt; PI-16 (phase 2); the owner's messages written by the attempt that holds the Run, with their record; PI-20 (T079); a coding Run streamed to keep running is not cancelled when its stream closes (INV-HRN-06 restated, PI-21, T080) |
| authority (015, in review) | the registry of routed tools, read-only keys | the coding names join the registry; read-only keys refused by completions; the engine-owned metadata key `coding_explorer` (INV-AUT-03 restated, T081); the routes of network credentials refuse a read-only key (INV-AUT-11, T047) |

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
- For phase 2c, read and not measured (2026-12-19): GitHub narrows an installation token to one
  repository and the `contents` permission and refuses an app's push of a workflow file without
  the `workflows` permission (O25); git honours the push advertisement that the git proxy rewrites
  (O26); and a session can hold its git socket beside its egress socket. Phase 2c measures them with
  a test app and a test repository before git is offered (tasks T071).
- For T047, read and not run (2026-12-20): pip, npm and git send the credentials of their own
  settings to a registry as a header on each request (O38), so a proxy that adds the header gives
  them the answer that they would have had; a registry that wants a form that bearer and basic do
  not write takes kind `header`. No private registry was at hand, so the proxy is proven against a
  local upstream over TLS, and the first use on a real private registry is the owner's.

- The order of the later phases (M13) was chosen without a sign-off, on 2026-12-20: approve mode
  first (T045, built), then steering (T079, built), coding Runs that go on when their stream
  closes (T080, built) and explorer sub-runs (T081, built). Approve mode came first because it needs nothing of
  the others, and steering before Runs that go on without their stream because both clients
  already hold a stream open for the whole Run.

## 7. Left to the maintainer

The review of this design on 2026-12-17 approved it and its phased plan. It accepted M2, M3, the
open parts of M4, M7, M10 and M14 as proposed, the maintainer took on the data of M8, and it
confirmed M15 and M16. M1, M5, M6, M9 and M11 to M13 stay open, each with its proposal,
M17 was added while phase 1 was built, M18 and M19 with the design of phase 2c on 2026-12-19,
M20 while the operator's git host was built the same day (T072), and M21 while the network
credentials were built on 2026-12-20 (T047).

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
- **M11** Whether ordinary Runs adopt the condensation, which would close PG-01 (GAP-53) for all
  Runs.
- **M12** Which environment images are allow-listed (proposed: the coding toolset image; SWE-bench
  instance images only in the evaluation deployment).
- **M13** The order of the later phases: approve mode, explorer sub-runs, steering, and coding Runs
  that go on when their stream closes (E31). Approve mode was built on 2026-12-20 (T045, D85),
  steering the same day (T079, D86), and coding Runs that go on when their stream closes too (T080,
  D88), and explorer sub-runs last (T081, D89): every later phase is built, so nothing of M13 is
  left to decide.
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
- **M18** The credential for pushes (phase 2c). Proposed: installation tokens of the operator's
  GitHub App, minted for each session and narrowed to one repository's contents (D51). Alternative:
  a user access token of the owner's linked account, as Claude Code's sessions use for a person
  (O24) and as GitHub advises for an action taken for a user (O25): it carries the owner's own
  identity and the organisation's rules for people, but it cannot be narrowed to one repository,
  lives 8 hours, and needs a refresh token kept for 6 months, so Core would store a long-lived
  secret for every linked owner. Built as proposed by the phase 2c pull
  request on 2026-12-19; the maintainer may still choose the alternative.
- **M19** Forced updates of a session's own branch (phase 2c). Proposed: refused; a push only
  creates or fast-forwards the branch, proved from its pack and the host's answer (D54).
  Alternative: allowed, as Claude Code allows any branch update (O24): simpler, with no pack reader
  in the proxy, and an agent may amend or rebase its own commits; but a forced push can discard
  commits that a person added to the branch. Built as proposed by the phase 2c pull request on 2026-12-19;
  the maintainer may still choose the alternative.
- **M20** Pushes to GitLab and Bitbucket (tasks T075). Principle IX lets a session's git credential
  be only one that the platform mints for that session, narrowed to the repository and its
  contents, for at most an hour, and neither host mints such a token for an app (O35). Proposed:
  not served; GitHub's three kinds of host are (D81). Alternatives: a GitLab project access token
  that Core creates for each binding with an operator's personal access token and deletes when the
  binding ends (narrowed to one project, but expiring on a date, never within the hour, and created
  with a personal access token that can do far more), or the owner's own OAuth token (two hours,
  refreshed, every project the owner can reach). Either needs principle IX amended (MAJOR), a link and tokens of each host's
  own, and the git proxy's checks for each host's paths.
- **M21** The credential that the egress proxy adds (tasks T047). Proposed, and built on 2026-12-20: the
  owner stores one secret for each exact host, encrypted and write-only; the operator's setting is
  off by default; the proxy adds one header to the downloads of the tunnel's own host; and principle
  IX says so, a MAJOR version (6.0.0). Alternatives: no secret in the platform, so that a private
  registry is served only through the operator's private origins (T058), which need no secret in the
  operator's own network, or by uploading what the session needs with the workspace; or secrets that
  the operator holds for all owners, as a service account. Built as proposed by the pull request on
  2026-12-20; the maintainer may still choose another.
- **M22** The cache of anonymous downloads (tasks T083). Proposed, and built on 2026-12-20: one
  owner's answers for that owner's sessions, in the proxy's memory, off by default, with no
  constitution change. Alternatives: one cache shared by every owner for the hosts of the operator's
  default list, which would lower the platform's load on the registries most (R10) at the price of
  letting one owner tell by timing that another downloaded something and, if an answer were wrong or
  poisoned, giving it to every owner (the web reader's cache is per tenant, INV-AUT-16); a
  persistent cache in a volume, which survives a restart and is a copy on disk that an erasure must
  also reach; and a mirror service of the operator's own, which D79's private origins already let a
  session use. The answer changes the key, the bounds and the erasure, not the checks. Built as
  proposed by the pull request on 2026-12-20; the maintainer may still choose another.

Decided on 2026-12-21. The maintainer asked that every question still open be decided by the
people who build ("about all remaining decisions you decide autonomously"); each decision below
is reversible by a later one and was taken with its proposal above:

- **M1** No. A tenant's provider key does not use the route, on the hosted platform or elsewhere:
  the route accepts no provider credential in a request (INV-INF-08), a tenant who wants a
  provider of their own uses their own provider keys on Core's Run path, and nothing here holds a
  key of theirs for the route. T077 is closed as decided and not built.
- **M5** As proposed and as built: 72 hours after the last session closes, and 1 GiB for one
  workspace, plus the owner's bound of workspaces (D93).
- **M6** The defaults are confirmed by the measurement of section 10 and extended with the two
  bounds of D93: two sessions per owner, eight in all, ten workspaces for an owner; the operator
  sizes them to the host.
- **M9** As built: reasoning text is forwarded as `reasoning_content` behind its one constant.
- **M11** Not in this work. Ordinary Runs keep their present behaviour, and GAP-53 stays the one
  open gap, as a recorded decision to take on its own: condensing every Run changes the context of
  runs that no one asked about.
- **M12** As proposed: the coding toolset image only; the evaluation's instance images only in the
  evaluation deployment.
- **M16** No VS Code extension now. The ACP mode serves the editors that speak it, and the
  capabilities route (D92) and the frame ids (D96) are what a client of its own needs. T049 is
  closed as decided and not built.
- **M17** As proposed, with nothing to build: the route accounts the deployment's own models as
  the Run path does, which records nothing, until the accounting scope covers them.
- **M18, M19, M21, M22** As built.
- **M20** Not served. GitLab and Bitbucket mint no token that principle IX allows (O35); T075 is
  closed as decided and not built.

Decided by the maintainer on 2026-12-23:

- **M23** The model for coding is Ergo 1.0, in place of Qwen3 Coder Next. Each call of a coding Run
  sends the whole conversation again; Ergo's host serves the part that it has seen from its prompt
  cache, and the host of Qwen3 Coder Next keeps no prompts, so every call pays for all of it
  ([prompt caching](../007-inference-accounting/contracts/prompt-caching.md), section 3). Core refuses
  no model for it: the examples of a coding Run name Ergo 1.0, and a caller may name another.
- **M24** Web search and MCP servers for a coding Run (tasks T141 to T146). An owner may give them to an
  Assistant that declares the coding tool; both are off until the owner does. Whoever follows the Run sees
  each call, live and later, and what comes back is marked as others' words. What the marks cannot do is
  written down (R24).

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
  fetched page can contain text that tries to steer the model. The session has no credential,
  edits stay in the workspace, and the owner receives a diff to review, or, with git (phase 2c),
  commits on the session's own branch of the bound repository, created or fast-forwarded only,
  which the owner reviews before merging. With network on, such text cannot add a host (the list is
  the Run's snapshot), upload, push through the egress proxy or send a credential
  (contracts/egress-and-abuse.md, section 6; contracts/git-push.md, section 7). Since T128 one such text,
  the repository's `AGENTS.md` or `CLAUDE.md`, reaches the model in every coding Run on it, where before
  the model had to open it. It is told as the repository's words, without what a reader of the page cannot
  see, and nothing that decides reads it. What is left: a model may still follow bad advice within what
  it may do, such as a wrong test command, a worse change or a commit message, and with git it pushes to
  its own branch. An owner who works on a repository whose authors they do not trust uses plan or approve
  mode, keeps the network off and reads the diff.
- **R6 Cost of long Runs.** A coding Run can make hundreds of calls. The turn budget (since T112 the
  one that the Assistant's owner set, if they set one), the condensation, the completion cap and
  admission before every call bound it; the evaluation reports cost per resolved task.
- **R7 Spec 015 is not merged.** Where the coding tools join the authority layer depends on which
  lands first (spec.md, Assumptions).
- **R8 A channel out through listed hosts.** A download's URL can carry data, and a host on which an
  attacker can read request records (the access logs of a site or bucket they own, the records of a
  token they supplied) receives it. Mitigations: network off by default, a default list without such
  hosts, exact names for owners, credentials refused, no header but those of a download and no body but
  a git fetch's (T131, D117), the client, the range and, where records are published, the address in words of the
  proxy's own (T255, D154), request and byte bounds. What remains: low
  bandwidth, in an address or in the object names of a fetch, through hosts that the operator or the
  owner chose to list.
- **R9 The proxy is a shared point of trust.** It sees every session's requests in the clear and
  holds the CA key. Mitigations: its own container with no route to the platform, the key only
  there, no content logged or stored, one socket per session, and no network at all when it fails.
  A stolen key lets an attacker impersonate hosts to the platform's own guests only, and is rotated.
- **R10 Shared addresses.** Every session leaves from the platform's addresses, so an upstream's
  limits for anonymous clients are shared by all sessions, and one owner's abuse touches the
  reputation of all. Mitigations: per-session bounds, sessions per owner, the log for abuse reports,
  the owner gates; since T047 the proxy adds the owner's credentials (D90), and since T083 it can
  keep an owner's anonymous downloads for that owner's later sessions (D91), which saves the
  registries the repeats of one owner and nothing across owners (M22).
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
  since T080 a coding Run streamed with `keep_running` goes on, and its owner follows its stream
  again from its buffer; the CLI and its ACP mode use it, and cancel the Run themselves when their
  user stops it (D88).
- **R15 ACP is young.** v2 is in preview (O15) and VS Code's support comes from community extensions
  (O16). Mitigations: the ACP mode pins v1 through the protocol's own SDK and is a thin layer over
  the CLI, so a protocol change touches that layer only; the CLI and the SDK do not depend on it.
  As built (T046): `agent-client-protocol>=1.1.0,<2`, only in the `acp` extra (D78).
- **R16 A sandbox escape chooses the proxy's hosts.** Until T059, the sandbox service opened each
  session's socket, with the host list that Core's admission gave it, on the proxy's control socket;
  a process that escaped into the sandbox's container could open one for hosts of its choosing. It
  still got only HTTPS downloads from public addresses, within bounds, each logged, and reached
  nothing of the platform through the proxy, but it could carry data out in download URLs (R8).
  Mitigated on 2026-12-19 (tasks T059, D76): only Core opens a socket, for a Run's admitted list,
  on a control socket that the sandbox's container does not mount. What remains: such a process
  can use the sockets of the sessions that are live in that container, with their owners' lists,
  within their bounds; the first wall (gVisor) and the container's own limits stand before it.
- **R17 Pushed code runs in the repository's automation (phase 2c).** A workflow that runs on a push
  to any branch runs the agent's commits, so a change that injected text made to a test or a build
  script runs with the secrets that the workflow is given. Mitigations: no `workflows` permission
  (D55), a branch prefix that owners can leave out of such workflows or protect with rulesets, the
  owner gates, the record of every push, and the advice in quickstart.md. What remains: an owner
  whose push workflows hand secrets to every branch.
- **R18 The git proxy is a shared point of trust (phase 2c).** It holds the live tokens of the
  sessions it serves and parses packs that guests made. Mitigations: tokens narrowed, short and
  revoked at close; the pack reader bounded; no privilege and no route to the platform; nothing
  stored. What remains: a flaw in the reader exposes the live tokens, each for one repository's
  contents and for less than an hour.
- **R19 Pushes are the app's (phase 2c).** GitHub shows the operator's app as the pusher; rules that
  bind a person's own credentials, such as an organisation's single sign-on authorisation of
  personal tokens, do not bind the app; and GitHub's limits for an installation are shared by every
  session that writes to repositories of that installation. Mitigations: the linked account's
  access is checked before every token, the prefix that rules can name, the bounds, and an
  organisation's own choice to install the app. What remains: an organisation that relies on rules
  for people should not install the app, or should restrict it with rulesets.
- **R20 A sandbox escape reaches the git sockets of live sessions (phase 2c).** A process that
  escaped into the sandbox service's container can connect to the git sockets of the sessions alive
  at that moment, each serving one repository and one branch, fast-forward only, within bounds.
  Mitigations: gVisor first; no token and no control socket in that container (D53); the log. What
  remains: fast-forward commits on those branches, which their owners review before merging, beside
  the workspaces that such an escape could already read.
- **R21 Link confusion (phase 2c).** A sign-in that one owner started and another person completed
  in their browser would link the second person's GitHub account to the first owner's account. The
  same holds for a code that leaked from one person's sign-in and is sent with another owner's state
  (an injected code). Mitigations: the state belongs to the owner who started it, is used once and
  expires, the completion needs that owner's own key, and the code is exchanged with that state's
  PKCE verifier, which a code issued for another sign-in does not match (contracts/git-push.md,
  section 2). What remains: an owner who completes a link in a client that someone else controls.
- **R22 A credential used against its owner (T047).** The proxy adds the owner's credential to every
  download from its host, so whatever that host does with an authenticated request, the session can
  cause. A host that reflects the request's headers in a response shows the credential to the
  session, and so to the model, and an injected instruction could carry it to a listed host in a
  URL (R8). A `GET` that the host treats as a change acts with the owner's rights. A compromise of
  the proxy exposes the credentials of the sessions that are live in it. A replacement or deletion
  that races an admission lets the old value reach the proxy for one more call. Mitigations: exact
  names only (no credential for a wildcard, so a subdomain that anyone can create gets none), the
  Run names its hosts, the owner stores the secret and the operator's switch is off by default; one
  header on downloads only, with nothing uploaded or pushed; the session cannot set `Authorization`;
  a redirect carries none; the log says that a request carried a credential and never what it was;
  the credentials exist in the proxy's memory only, for a session's life (at most four hours), and
  the proxy has no route to Core's database or its key; and a replacement or deletion reaches live
  sessions at once. What remains: the host's own behaviour. The owner stores a token that opens
  what the session needs and no more (read-only, one project), names only hosts that they trust
  with it and rotates it by storing a new one.
- **R23 A cache that is stale or too large (T083).** The cache can give an answer that its host has
  since replaced, for as long as the lifetime that the host named, at most an hour: a package that
  was yanked or a file that was fixed in that hour is still given to the owner's other sessions.
  It holds memory in the proxy's container: the setting counts what the cache holds (bodies and 1
  KiB for each answer) and answers that are still arriving hold up to as much again, so the
  container needs about twice the setting beside the proxy's own use, and a proxy that its
  container's limit kills takes every session's network with it. A host that the owner listed can
  put a wrong answer in the owner's own cache, since it is the host that answers; only the owner's
  sessions are given it, and no other owner's cache holds it. It lowers the platform's load on a
  registry only for the downloads that one owner repeats, since owners share nothing (M22).
  Mitigations: the lifetimes are the hosts' own and an hour at most, an answer with no lifetime,
  `no-store`, `no-cache` or `private` is never kept, the owner is in the key, a hit passes every
  check and counts its bytes, the size is the operator's and is off by default. What remains: an
  answer that is stale for up to an hour; the container's size, which the operator sets from the
  setting; and the registries' view of the platform's addresses across owners.
- **R24 Private code, others' words and a way out in one Run (T141).** An owner who gives a coding Assistant
  the web tools or an MCP server puts the three together: the model reads the owner's code, reads what
  strangers wrote, and can send something out. A text that convinces the model can use all that the Run may
  do. Mitigations: none of these tools is on until the owner switches it on; the marks (D121); addresses that
  the model cannot make up (D122) and searches of at most 400 characters; the owner's yes in approve mode
  before anything leaves, with all of it to read; a push to the session's own branch alone; no log of what
  was asked. What remains in build mode, where nobody is asked: code in the words of a search; a few bits in the
  choice of a known page; bad work on the session's branch, which a workflow for every branch runs (R17); and
  whatever the credential of an attached server allows, a write to the git host too, past the git proxy.
  No admission of the sandbox stands behind the engine's wait for such a call, as it does for a command. The
  descriptions of a server's tools reach the model unmarked, a summary retells in words of its own, and the
  reports of deep research carry no mark. Nor does what comes another way: a page that a command prints, or a
  file, one that the model wrote itself among them, so a text that convinced it once can stand in the workspace
  for the next Run until the owner sees it in the diff. Where an owner has switched deep research on beside the
  coding tool, its workers are a way out past all of this: past the yes, the known addresses and the length of a
  search. The advice for an owner stands in [coding-tools.md](contracts/coding-tools.md), section 13.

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
  an adapter later (D3). Added as that adapter on 2026-12-19 (D82).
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
- **Pushing through the egress proxy, with a credential that it adds for the git host** (like
  Claude Code's network secrets, O13): one proxy instead of two, but the egress proxy would hold a
  credential beside every session's traffic, and its rule that no credential passes (INV-COD-16)
  would end. Rejected for D50. Since T047 the proxy does add the owner's own credential to downloads
  (D90), which are read-only by protocol; a push still has only the git proxy's credential.
- **The secret in the session's own settings** (a `.netrc`, a registry's configuration, an
  environment variable): the tools would need no proxy support, but everything that runs in the
  session would hold the secret, and an injected instruction could read it and carry it out in a
  URL to a listed host (R8). Rejected for D90.
- **The owner's user access token** (M18): the owner's own identity on GitHub, as GitHub advises for
  actions taken for a user (O25), but a token that cannot be narrowed to one repository and a
  refresh token that Core would keep for months. Not chosen (D51).
- **A fine-grained personal access token from the owner**: it works with any host that has such
  tokens, but it is a long-lived secret that the platform would store for each owner, scoped by the
  owner (often wider than one repository), and its expiry is the owner's choice. Left for the hosts
  other than GitHub (D58).
- **Deploy keys over SSH**: one key per repository, write access to every branch and tag, no expiry,
  and git over SSH, which the platform does not offer. Rejected.
- **Core pushes on the owner's command** (an export to a branch, made through the host's API from
  the workspace's diff): no git socket in a session, but the agent can neither fetch, merge nor see
  the branch it works on, and the commits that the agent made are lost in one commit made through
  the API. Kept as a possible export format; not chosen for pushes.
- **Any branch, and forced updates, as Claude Code allows** (O24, M19): fewer refusals and no pack
  reader, but a push could update a branch that people use or discard their commits. Not chosen
  (D54).
- **The repository in the Assistant's declaration**: rejected for D52.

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

## 12. What changed without Spec Kit, read on 2026-12-26 (from dev at `e0e16e4`)

Two commits of 2026-12-25 and 2026-12-26 changed what coding Runs run on, outside this feature's
tasks. What they mean here:

- **E131** (commit 421067f, reasoning effort; read and probed 2026-12-26) The registry lists the values that
  a model takes only for Kimi K3 and K3.1 (`none`, `low`, `medium`, `high`, `xhigh`, `max`); Ergo and
  GPT-OSS name a default (`medium`) and no list; the Qwen models take no effort. The route accepts all six
  values and refuses a value only where a list exists, so it sends `none`, `xhigh` or `max` to Ergo and
  GPT-OSS when asked (probed with the route's own translation: not refused; how the hosts answer was not
  tried). The Run route refuses a request's effort for every model without a list, `low`, `medium` and `high`
  too. The summary call, the reading of a change and the explorers' Runs use the registry's default. The
  Messages dialect sends `xhigh` and `max` as `high`, also to Kimi, which lists them. FR-113, FR-114; tasks
  T237.
- **E132** (commit cb56896, completion budgets and error codes; read 2026-12-26) A managed worker whose call
  names no budget now asks for the model's completion cap: Ergo 131,072 (before: 8,192), GPT-OSS 16,000
  (before: 8,192), the Qwen models their caps (before: 2,048), Kimi K3 and K3.1 as before (2,048). A coding
  Run already asked for the cap (FR-021), so its calls and holds are unchanged. The error frame of a stream
  that a provider's error ends carries a `code` derived from that error's text
  (`utilities/safe_errors.terminal_error_code`); the coding endings `reply_cut_off`, `context_exhausted` and
  `looping` carry none.

## 13. What the registries need and what they keep (read and tried on 2026-12-31)

- **E133** What a registry needs to know of a client, and what it does with it.
  - *No version is needed.* `pypi.org`, `registry.npmjs.org`, `registry.yarnpkg.com`, `index.crates.io`,
    `static.crates.io`, `crates.io`, `repo.maven.apache.org`, `rubygems.org`, `index.rubygems.org`,
    `raw.githubusercontent.com`, `gitlab.com` and `bitbucket.org` answered a client that gives its name alone like one that
    gives its version too. git cloned from GitHub and GitLab as `git/2`, in protocol versions 0 and 2.
    `repo1.maven.org` answered 429 with and without a version, to the address that was used for the trial.
  - *PyPI's records* are described in the
    [Python Packaging User Guide](https://packaging.python.org/guides/analyzing-pypi-package-downloads/), and the code
    that makes them is public (`pypi/linehaul-cloud-function`).
  - *Go's mirror* has an address for what it holds, `/cached-only` ([proxy.golang.org](https://proxy.golang.org/)): an
    unknown module gets a 404 there. It sends the zip of a large module on to `storage.googleapis.com`. The checksum
    database has no such address, and looks an unknown module up at the module's own host. `go` asks it only for a
    module that it has just been given ([module reference](https://go.dev/ref/mod#checksum-database)). The mirror passes
    the database on as well, under `/sumdb/sum.golang.org/`. `go` asks for `…/supported` there first and turns to the
    database itself after a 404 or a 410; any other answer ends the download (1.27.5 tried).
  - *`go` names itself* `GoCommand/1` or `Go-http-client/1.1`, by its version (1.27.5 tried).
  - *A query.* Neither the guide nor the published code of PyPI's records says whether the query of an address is in the
    logs that they are made from. The address of a package's page or of a file has none.

## 14. What GitHub answers a list (read on 2027-01-01)

- **E134** From GitHub's published description of its REST API (`@octokit/openapi-types` 30.0.0); not asked of a real app.
  - *Where the app is installed.* `GET /users/{login}/installation` and `GET /orgs/{login}/installation` answer the app's
    own token with the installation, its account (with its id) and when it was suspended, or 404.
  - *A token for a list.* A token that is minted without repositories reaches all those of its installation;
    `permissions` narrows what it may do there. `GET /installation/repositories` takes no other kind of token and answers
    in pages of at most 100 with `total_count`. One repository is described in some 6 KB, so Core asks for 50 at a time.
  - *The person.* `GET /repos/{owner}/{name}/collaborators/{login}/permission` says `admin`, `write`, `read` or `none`
    for one account, whose id it names. `GET /users/{login}/orgs` names the memberships that the account shows in public.
  - *Branches.* `GET /repos/{owner}/{name}/branches` needs the right to read the contents, and gives names without an
    order that could be relied on, in pages of at most 100.
- **E135** What GitHub takes in an hour, from its documentation (`docs.github.com`, "Rate limits for the REST API" and "Rate
  limits for GitHub Apps", read through a search on 2027-01-01); not tried on a real app.
  - *The tokens of one installation* share 5,000 requests an hour, more with the number of its people and repositories, up to
    12,500, and 15,000 on GitHub Enterprise Cloud. Every answer says the limit, what is left of it and when it is counted
    anew (`x-ratelimit-limit`, `-remaining`, `-reset`).
  - *Too much* is answered with 403 or 429: with `x-ratelimit-remaining: 0` at the end of the hour's number, and for too much
    at once with `retry-after` or with the words alone. A 403 is also the answer about a right.
  - *`GET /users/{login}/orgs`* needs no token and names public memberships alone. Without a token GitHub takes 60 requests
    an hour from one address.
