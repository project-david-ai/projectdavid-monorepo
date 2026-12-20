# Proposed invariants and gap: coding agent

**Phase 1 is catalogued (2026-12-17); each later phase was catalogued when it was built.** The phase 1
rules are in `tests/invariants/invariants.yaml` under the ids proposed here, with their proofs in
`tests/invariants/test_openai_compat.py` and their required mutants, and their texts as catalogued
are in the generated contracts of `identity`
([002](../../002-identity-access/contracts/invariants.md)), `accounting`
([007](../../007-inference-accounting/contracts/invariants.md)) and `training`
([010](../../010-training/contracts/invariants.md)); the table below keeps the proposals. The
catalogued INV-INF-13 differs in one point: a local call is accounted as the Run path accounts it,
which records no usage attempt today (research E35, M17). PG-02 is catalogued as GAP-45, closed.
INV-INF-14 (a managed call runs to its end whoever stops reading it, research D38) was added on
2026-12-18 while phase 1 was built, and the catalogued INV-INF-09 says that a caller who leaves
does not cut the call short. INV-INF-15 (OpenAI's Responses API as the route's second dialect,
research D82) was added on 2026-12-19 with tasks T048; it was not proposed here, nor INV-INF-16
(Anthropic's Messages API as its third dialect, research D83), added on 2026-12-20 with tasks
T076.
**Phase 2a is catalogued (2026-12-19).** INV-COD-01 to 11, INV-COD-18 and PI-16 are in the context
`coding` under the ids proposed here (research D40), with their proofs in
`tests/invariants/test_coding_agent.py` and their required mutants; their texts as catalogued are in
the generated [invariants.md](invariants.md) of the context, and INV-AUT-01 and INV-AUT-02 of spec
015 now name the coding tool's two functions. **Phase 2b is catalogued (2026-12-19).** INV-COD-14
to 17 are in the context `coding` under the ids proposed here, with their proofs in
`tests/invariants/test_coding_egress.py` (INV-COD-17 also on the session events proof of
`test_coding_agent.py`) and their required mutants; INV-COD-01 and INV-COD-02 were restated for the
network. The catalogued INV-COD-15 differed in one point: the operator's private origins were not
offered to the proxy yet, so it refused every private address; tasks T058 offered them on
2026-12-19 and restated INV-COD-15 as proposed here ("or the operator's private list for that exact
origin"), with Core's marks and the proxy's own setting both needed (research D79); INV-COD-14 also says
where the proxy runs (its own network, a volume that only it and the sandbox mount, its own
settings, no privilege once it serves) and INV-COD-17 that an operator can set only other positive
bounds and that the model reads which hosts were refused. **Phase 2c is catalogued (2026-12-19).**
INV-COD-19 to 24, for pushes from coding sessions through the platform's git proxy
([git-push.md](git-push.md)), are in the context `coding` under the ids proposed with its design,
with their proofs in `tests/invariants/test_coding_git.py` and their required mutants, and the phase
restated INV-COD-01, 02, 04, 14 and 16 as proposed. The catalogued rules say more than the
proposals in a few points, each found while building: a session has git only when its workspace is
the bound repository's clone, read at each admission, and says so when it has none (19); the
proxy's listeners and its place in every compose file are part of 19; it builds the request's path
from the grant and passes no cookie or credential challenge back (20); a push asks the host at most
eight questions, and the advertisement offers neither deletions nor push options (21); a link holds
no token, because the sign-in's user token is deleted once the account is read (22); the access
check uses a token that is revoked at once, a token wider than asked is revoked unused, the proxy
uses a token for an hour at most (research D60), a token is kept until it expires while GitHub
cannot be reached, and GitHub is reached on its own hosts only, with no redirect and no proxy
setting (23); and an operator can set only other positive bounds (24). **Phase 3 is catalogued
(2026-12-19).** INV-COD-12 and 13 are in the context `coding` under the ids proposed here, with
their proofs in `tests/invariants/test_coding_condensation.py` and their required mutants, and PG-01
is catalogued as GAP-53 of `runs`, open, under the new process invariant PI-19 (every context that a
Run sends keeps the task, the request and whole exchanges), with a strict expected failure for
ordinary Runs. The catalogued rules say more than the proposals in a few points, each found while
building: the window of a deployment's own model comes from its deployment's record before
`MODEL_LIMITS`, settings that could break a context are refused, the newest exchange and what
follows it always stay, and no worker cuts the context again (12); a summary is trusted only when
its event belongs to a Run of the same thread and owner and its boundary is a message before it,
the summary call goes where the Run's calls go, with no tools, and is accounted wherever they are,
and the exhaustion is checked before any call, also when a worker reports it as a frame (13).
Building phase 3 also restated INV-INF-02 of `accounting` (the harness's actor is bound to an
Agent Mode Run's accounting), which closed GAP-54 (research E49, D67). With phase 3 every rule and
gap proposed here is catalogued; this file stays as the record of the proposals, and the generated
contract of each context is the authority.

## Phase 1: the route

| Id | Context | Aggregate | Rule |
|---|---|---|---|
| INV-IAM-10 | identity | ApiKey | A key sent as `Authorization: Bearer` is accepted only on the OpenAI-compatible routes and is verified by the one key check (hash, expiry, erasure fence); a key sent in both headers must be the same key; every refusal is one fixed text. |
| INV-INF-08 | accounting | InferenceUsageAttempt | With its default source the OpenAI-compatible route serves only managed models that are public or commissioned for the owner (INV-INF-13 adds the operator's other sources); it accepts no provider credential in a request; a model that is unknown, private, outside the sources turned on or unavailable is answered `model_not_found` without saying which. |
| INV-INF-09 | accounting | InferenceUsageAttempt | Each completion of a managed model through the route is exactly one accounted attempt of the key's owner through the managed transport; nothing is dispatched without admission; `[DONE]` or the non-streamed body is sent only after settlement, and never when the final usage is missing. |
| INV-INF-10 | accounting | InferenceUsageAttempt | The route is stateless and runs nothing: it creates no Thread, Message, Run or Action, executes no tool (calls are returned to the caller), and stores or logs no text of the request or the reply. |
| INV-INF-11 | accounting | InferenceUsageAttempt | The route refuses unknown parameters and parameters it cannot honour, naming them; it names in a header every parameter it accepts without applying; every error is an OpenAI error object with a fixed text, and no provider text or internal detail reaches the caller. |
| INV-INF-12 | accounting | InferenceUsageAttempt | Body size, message and tool counts, the completion budget (at most the model's cap) and the owner's completions in flight are checked before the attempt is claimed; a request refused by any of them spends nothing. |
| INV-INF-13 | accounting | InferenceUsageAttempt | The route serves the deployment's own open models only when the operator turns on `local`: base models with an active deployment, fine-tuned models with an active deployment (to their owner only, INV-TRN-03), and models of the deployment's own servers that `MODEL_LIMITS` lists; such a call goes only to the deployment's own inference, never to an address the caller names, is a usage attempt of the key's owner and never reaches the managed billing service; no provider key is ever a source of the route. |
| INV-TRN-03 | training | FineTunedModel | A fine-tuned model is resolved for inference only for its owner, on the Run path, in the stateless mode and on the route; for another owner it is answered like an unknown model. Closes PG-02. |

Planned proofs (`tests/invariants/test_openai_compat.py`, offline, over the transport's scripted
provider and billing doubles): both headers on the new routes and on an unrelated route; erased,
expired and unknown keys give the same body; private and unknown models give the same body; a
provider credential in the body is refused; the seven outcomes of
[chat-completions.md](chat-completions.md) section 4 give their counts; canary text from a request
and a reply never appears in the captured logs or in any table; each refused parameter is named.
For the local source (13): with the default source no local model is listed or served; with
`local` on, an active base deployment is listed and served for every owner, an inactive one is not,
and a model of the deployment's own server is listed only when `MODEL_LIMITS` names it; no local
call reaches the billing double; a provider's model is `model_not_found` whatever the sources. For
INV-TRN-03, over a scripted registry: another owner's fine-tuned model is refused on the route, on
the Run path and in the stateless mode, and its owner's is served.

Required mutants (examples): accept a bearer on `GET /v1/threads/{id}`; skip the erasure fence for a
bearer key; serve a private model; send `[DONE]` before settlement; send `[DONE]` without final
usage; drop an unknown parameter instead of refusing it; forward the provider's error text; take
the in-flight slot after the claim; serve a local model with the default source; list an inactive
deployment; send a local call to the billing service; serve a provider's model with the owner's
key; drop the owner filter from the resolver's fine-tuned match.

## Phases 2a, 2b and 3: the context `coding`

| Id | Aggregate | Phase | Rule |
|---|---|---|---|
| INV-COD-01 | WorkspaceSession | 2a | Coding tools are offered and executed only for an Agent Mode Run whose snapshot declares the coding tool with an explicit mode; no request switches them on or widens the mode; a Run without the declaration is unchanged; a request that drives a coding Run with a chat-only route is refused with a fixed text. |
| INV-COD-02 | WorkspaceSession | 2a | Every coding command and file operation executes in a session sandbox of the runtime that separates tenants and hides the host, with no network of its own (only the egress path of INV-COD-14, when its Run turns network on), no platform credential and bounded resources; a session that cannot start refuses the call and nothing runs under another runtime or the legacy shell path. |
| INV-COD-03 | CodingWorkspace | 2a | File operations act only under the workspace's mount path, resolved inside the guest; the host never opens a path that the guest controls (import, edit, search and diff run in a sandbox); the baseline and the undo history are out of the guest's reach or read-only for it. |
| INV-COD-04 | CodingWorkspace | 2a | A workspace belongs to its thread's owner; only a Run of that owner on that thread uses it; its routes answer a foreign thread like a missing one; it is deleted at the end of its retention, by its owner, with its thread, and by its owner's erasure, after which no session is admitted. |
| INV-COD-05 | WorkspaceSession | 2a | A workspace has at most one live session; a session belongs to one attempt of one Run; a call is admitted only while its attempt is the Run's current attempt, checked under the Run's row lock; a newer attempt's first call closes the older session first; a superseded attempt's call executes nothing. |
| INV-COD-06 | WorkspaceSession | 2a | Every shell call returns within its timeout; output to the model is capped with its head and tail kept and the omission marked; a session is bounded in idle time, lifetime, memory, processes, files, disk and CPU time (measured on the host), and closes when a bound is passed. |
| INV-COD-07 | WorkspaceSession | 2a | A coding call whose outcome is unknown when its worker is lost is never executed again; each editor change is atomic (the file is its old or its new content) and can be undone once. |
| INV-COD-08 | WorkspaceSession | 2a | `str_replace` changes a file only when its text occurs exactly once; `create` never overwrites; `insert` names a line that exists; every refusal is a fixed text. |
| INV-COD-09 | WorkspaceSession | 2a | In plan mode the workspace is mounted read-only and the editor offers `view` only; the mode is the Run's snapshot and nothing widens it. |
| INV-COD-10 | WorkspaceSession | 2a | Every coding call is an Action of the Run, recorded by the harness with the tool, the operation, the outcome, the exit code, sizes and durations, and never a command, a path, file content, output or an error text. |
| INV-COD-11 | WorkspaceSession | 2a | A tool call in a reply that ended because of its completion budget is not executed; the model receives a fixed text. |
| INV-COD-12 | ContextCondensation | 3 | Every context sent for a coding Run keeps the system message, the thread's first user message, the Run's own request and every tool exchange whole; condensation never edits or deletes a stored message. |
| INV-COD-13 | ContextCondensation | 3 | A summary is used only when an engine ledger event records its message and a matching digest; each summary call is an accounted attempt of the Run's owner; when the system message, the request and the newest exchange do not fit, the Run ends with a fixed text and `context_exhausted` and no call is sent. |
| INV-COD-14 | WorkspaceSession | 2b | A session has network only when its Run's snapshot declares the allow-list level, the operator's switch is on and the owner is permitted; its only path out is then the platform's egress proxy, through a socket made for that session and mounted alone; the guest has no network interface but loopback and no resolver of its own; when the proxy stops or the session closes, it has no network at all. |
| INV-COD-15 | WorkspaceSession | 2b | The proxy forwards a request only to a host name on the session's list (the operator's default list less its deny list, plus at most 20 exact names of the owner from the Run's snapshot), checked before the name is resolved; never to an IP literal; over HTTPS on port 443 only; and only when every address of the name passes principle VI's policy (or the operator's private list for that exact origin), pinned for the session. |
| INV-COD-16 | WorkspaceSession | 2b | Requests through the proxy are downloads: `GET` and `HEAD`, and `POST` only for a git fetch negotiation with a bounded body; a push, any other method or body, a protocol upgrade, a `Host` that differs from the tunnel's name and a credential header from the guest are refused; the proxy adds no credential. |
| INV-COD-17 | WorkspaceSession | 2b | A session's requests per minute, open connections, bytes each way and time per request are bounded by default, and passing a bound refuses the request; each proxied request is logged with the session, the owner's hash, the host, the method, the status and the sizes, never a path, a query, a header value or a body; the session's closing event holds its totals and its CPU seconds. |
| INV-COD-18 | WorkspaceSession | 2a | The coding frames of a Run's stream (`coding_call`, `coding_output`, `coding_edit`, `coding_result`) go only to the stream of the request that drives the Run, carry output and diffs capped like the model's view, and are never stored or logged; the record of a coding call stays what INV-COD-10 allows. |

| Id | Spans | Phase | Rule |
|---|---|---|---|
| PI-16 | coding, harness, sandbox | 2a | A coding command runs only while its Run's attempt is current, inside the sandbox made for that attempt, and has no effect after the attempt ends. |

Planned proofs: `tests/invariants/test_coding_agent.py` runs the real engine over a scripted model
(as spec 014's proofs do) with the session layer replaced by a recording double for the offline
rules (01, 04, 05, 07 to 13, 18, PI-16; for 18, the four frames of each call arrive in order and
capped, and a canary in a command's output and in an edit reaches the stream and no table, ledger
event or log line); the real-runtime suite (`apps/core/tests/sandbox_isolation/`,
CI job `image`) runs the isolation probes of spec 013 inside a coding session, a link that leads out
of the workspace, the read-only mount of plan mode and the limits (02, 03, 06, 09). A takeover test
runs two attempts against one session; a condensation test replays a scripted 300-turn transcript
through the context builder with a small window. For phase 2b, `tests/invariants/test_coding_egress.py`
runs the proxy's decision over a table of requests with a scripted resolver (15, 16, 17: every check
of [egress-and-abuse.md](egress-and-abuse.md), section 3, every bound of section 4, and a counting
resolver that shows that a name off the list is never resolved); the real-runtime suite runs the
network probes of its section 8 inside a session with network on, and checks that a session without
network has no socket (14).

Required mutants (examples): offer the tools without Agent Mode; default the mode to `build`; run
a coding Run on a chat-only route as plain chat; fall
back to the legacy shell when gVisor fails; resolve an editor path on the host; skip the attempt
check at admission; keep the old session after a takeover; replay an unknown-outcome call; write
the edited file in place; accept a `str_replace` with two matches; mount the workspace writable in
plan mode; record the command text; execute a cut-off call; drop the first user message; split a
tool exchange; trust a summary without its event; send a context over budget instead of ending
the Run; log a `coding_output` frame; store a `coding_edit` diff in the Action; send output to the
stream uncapped. For phase 2b: resolve a name before checking the list; accept an IP literal; forward plain
HTTP; skip principle VI's check for a host the owner added; drop the pin; allow a `POST` to
`git-receive-pack`; forward an `Authorization` header; skip the `Host` check; mount the socket into
a session without network; start a session with network on gVisor's own network stack instead of
`--network=none`; log the request's path; drop the byte bound.

## Proposed gaps

| Id | Context | Severity | Gap |
|---|---|---|---|
| PG-01 | runs (005) | medium | The legacy truncation (`ConversationTruncator`, called from `_set_up_context_window`) drops the oldest non-system messages first, so the task goes first; counts message text only (tool calls and their arguments are not counted); may cut through a tool exchange (its own comment says so); and, for a Qwen worker given no settings, truncates at 128,000 tokens times 0.8 counted with the tokenizer of another model when one is available locally, whatever the model's window. Research E17. |
| PG-02 | training (010) | medium | Core's inference path resolves a fine-tuned model by its id alone: the resolver matches the deployment by `fine_tuned_model_id`, and the inference path never reads the model's owner (Core's API names the fine-tuned models only in account erasure; the owner checks are in the training service's routes). Where owners share a deployment with training, one owner's Run can use another owner's fine-tuned model whose id it has. Research E34. |

Phase 1 closes PG-02 with INV-TRN-03: the owner check is added once, to the resolver that the
route, the Run path and the stateless mode share (research D37), and the gap is catalogued as
closed in `training`.

Phase 3 closes PG-01 for coding Runs. It is catalogued as GAP-53, an open gap of `runs` under
PI-19, with a strict expected failure for ordinary Runs, until the maintainer decides whether they
adopt the condensation (research M11).
