# Contract: prompt caching

Built on 2026-12-23 (016: T114, research E68, O43, O44 and D103). Rules: INV-RUN-08 (what a Run sends grows
at its end), INV-CNV-10 (the history that Redis holds), INV-INF-18 (one cache for all owners, and what
it serves and stores is counted), INV-COD-37 and INV-COD-38 (coding Runs)
([invariants.md](invariants.md), [005](../../005-run-execution/contracts/invariants.md),
[003](../../003-conversation/contracts/invariants.md),
[016](../../016-coding-agent/contracts/invariants.md)). Gaps closed with it: GAP-87 to GAP-90, and GAP-175
since.

## 1. Why it matters

A model has no memory between two calls. Each call of a Run sends the whole conversation again: the
instructions, the tools, every message, every tool result so far. A coding task of a hundred steps
sends its first tool result ninety-nine times.

A host with a prompt cache keeps what it computed for the beginning of a prompt. When the next prompt
begins with the same text, the host goes on from there and charges a small part of the input price for
that part. Two things follow:

- **The saving is large.** Take a hundred calls whose prompt begins at 5,000 tokens and grows by 550
  each time: 3.2 million input tokens, of which 60,000 are new. At the list prices that AWS shows on
  2026-12-23 ([pricing](https://aws.amazon.com/bedrock/pricing/)):

  | Model | Input | Written to the cache | Read from it | The 100 calls, nothing reused | The 100 calls, all reused |
  |---|---|---|---|---|---|
  | Ergo 1.0 | $1.00 per million | $1.25 | $0.03 | $4.03 | $0.17 |
  | Kimi K3.1 | $4.00 | $5.00 | $0.20 | $16.11 | $0.93 |
  | Kimi K3 | $3.00 | $3.75 | $0.30 | $12.08 | $1.17 |

- **A cache that never serves is not free.** These hosts store every prompt without being asked and
  charge a quarter more for what they store. A context that changes at its beginning pays that at every
  call and gets nothing for it: the "nothing reused" column is above the plain input price.

So the platform's part is not to turn something on. It is to build prompts that begin like the one
before.

## 2. What a host reuses

A cache compares from the first token on and stops at the first difference. Everything after a change
is computed, charged and stored again, however much of it is the same.

Ergo 1.0 asks for more than a common beginning. Measured on 2026-12-23 with 38 small calls (research
O43): **a request was served from an earlier one only when it began with the whole of it**, and then all
but the earlier one's last four tokens were read.

| The next request | Read from the cache |
|---|---|
| a chat with one more question and answer | the whole request before |
| an agent's loop with one more call and result | the whole request before |
| the same loop, where each request ended with a line that the next one left out | only the first request, at every call |
| the same long system message, another question | nothing |
| the same tools, another system message | nothing |
| the same text under a clock that had moved by a second | nothing |
| the whole request again after 53 minutes without use | nothing |

AWS documents the same rule for OpenAI's hosted models ("a request reads the cache only if it starts
with an entire earlier request",
[prompt caching](https://docs.aws.amazon.com/bedrock/latest/userguide/prompt-caching.html)); for some
open models it shows a shared system message being read as well
([open-weight models](https://aws.amazon.com/blogs/machine-learning/use-prompt-caching-with-open-weight-models-on-amazon-bedrock/)).
Core builds for the strict rule, which serves both: **a context may only grow at its end.**

The two Kimi models are of that second kind. Measured on 2026-12-30 with 20 small calls (research O52): the
next request of a conversation read all of the one before but its last seven tokens, and on K3.1 a request
that parted from an earlier one at the clock, behind its instructions, still read those.

What a request names decides more there. With a cache point behind the instructions it asks for the explicit
mode, in which the host keeps what stands before a point and no more. The same conversation of five calls on
Kimi K3.1, in tokens:

| | Call 1 | Call 2 | Call 3 | Call 4 | Call 5 |
|---|---|---|---|---|---|
| Nothing named: sent | 1,793 | 3,338 | 4,883 | 6,428 | 7,973 |
| read from the cache | 0 | 1,786 | 3,331 | 4,876 | 6,421 |
| charged as plain input | 7 | 7 | 7 | 7 | 7 |
| One point, behind the instructions: sent | 1,872 | 3,417 | 4,962 | 6,507 | 8,052 |
| read from the cache | 0 | 1,784 | 1,784 | 1,784 | 1,784 |
| charged as plain input | 88 | 1,633 | 3,178 | 4,723 | 6,268 |

What is neither read nor plain was written. Kimi K3 gave the same to a token or two. At the list prices of
section 1 the point makes the input of these five calls cost 1.7 times as much, and by arithmetic that of the same
conversation with thirty calls more than seven times. It saves only where nothing goes on from a request: one question
about a long document costs about a fifth less with it, because the document is not stored.

Real coding Runs are served by the same rule. Five tasks of a public benchmark on Ergo 1.0 made 230 calls
with 17.1 million input tokens, of which 98% were read from the cache: every call that began with the whole
of the one before it read all but its last four tokens (research O44).

A cache is best effort: a hit is never promised. A prompt shorter than the least length that the host
names is not stored (1,024 tokens for Ergo, 256 for Kimi), and an entry is kept for 30 minutes or more
after its last use.

## 3. The managed models

`BedrockModel.prompt_reuse` in `clients/bedrock_models.py` says of each managed model whether its host
may serve the start of a prompt again. It decides three things together: the owner's mark (section 5),
a clock by the hour with cuts in steps (section 4), and whether a report of cached tokens is settled
(section 6).

| Model | `prompt_reuse` | What is known | Does it save money |
|---|---|---|---|
| Ergo 1.0 (`global`, `us`) | yes | implicit and explicit caching, a price for reads and one for writes ([card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-amazon-ergo-1-0.html)) | yes |
| Kimi K3.1 | yes | the same ([card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-moonshot-ai-kimi-k3-1-highspeed.html)) | yes |
| Kimi K3 | yes | the same ([card](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-moonshot-ai-kimi-k3.html)) | yes |
| GPT-OSS 120B and 20B | yes | no caching on the card ([120B](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-openai-gpt-oss-120b.html)) and no price for it, but Core settles a call whose usage reports cached tokens, so its requests are marked | no: the billing service charges a cached token like any other |
| Qwen3 Coder Next, Qwen3 Next, Qwen3 VL | no | no caching on the card ([Coder Next](https://docs.aws.amazon.com/bedrock/latest/userguide/model-card-qwen-qwen3-coder-next.html)), and no price for it | no: every call pays for its whole prompt |

That Qwen3 Coder Next is a coding model does not help it here. A prompt cache is a service of the host,
not a property of the model: other hosts sell the same weights with a price for cached input, and this one
does not. Nothing in Core can change that. On such a host a coding Run saves by sending fewer tokens
(condensation, [016](../../016-coding-agent/contracts/context-condensation.md)) or by using another model.

A new model starts without the flag. Set it when the host's documentation names a cache, or its usage has
reported one, and not before the billing service has a price for cached and for written tokens. A model
without the flag fails closed: a call whose usage reports cached tokens is not settled, so a host that
turns a cache on is noticed at the first such call and not charged wrongly.

## 4. How Core keeps the beginning (INV-RUN-08)

| What | Rule | Hosts |
|---|---|---|
| The clock, the last line of the system message | one time for all the calls of a Run: when the Run began, or the present when the Run is taken up again an hour or more after that (a Run that waited for its client, say) | all |
| What the clock says | the hour alone (`2026-06-01, between 09:00 and 10:00 UTC`), because each message of a chat is a Run of its own and would otherwise end its system message with another second | `prompt_reuse` |
| | the second, as before | all others |
| A history over its budget | cut by whole quarters of the budget, so the start stays until a quarter has been added again; nothing of the newest request or the newest tool exchange that a cut to fit would have kept is left out, and the first message kept is never a result whose call is gone | `prompt_reuse` |
| | cut to fit at each call, as before | all others |
| The history that Redis holds | at most 200 messages; the oldest 50 go at once when there would be more | all |
| A coding Run's line of steps left | stays at the end of the result that first showed it ([016](../../016-coding-agent/contracts/coding-tools.md), section 6) | all |
| What a coding Run's model is told of a reply that was cut off | stands behind the whole of the call before, and stays there in the Run's later calls (the same section) | all |

Core 1.85.0 put the clock behind the instructions and the tools, so that a clock that moves changes
nothing before it. The final call of a research Run on Kimi is told no time.

**No request names a cache point**, so that a host keeps each one whole. Kimi's worker named one behind the
instructions by default from 2026-12-26 to 2026-12-30, and gave the start of the Run, to the second, in place of the
clock: each call of a Run then paid in full for all that had been said and done before it (GAP-175, section 2). A
deployment that wants that mode sets `BEDROCK_KIMI_EXPLICIT_PROMPT_CACHE=true`. Its Kimi requests then ask for the
explicit mode, with the owner's mark (section 5), the tools and the instructions before the point and the start of
the Run behind it; a research Run's final call, and a context that does not begin with a system message that holds
text, name none.

The managed vision models (Kimi, Qwen3 VL) are never cut: their context is whole, and a request that does
not fit is refused before it is admitted.

One clock for a Run also helps the calls that go out with an owner's own provider key and those to a
deployment's own model servers, where such a host keeps a prompt cache of its own.

Two costs were accepted on `prompt_reuse` hosts. The model is told the hour and not the minute. And a chat
that has filled its budget is sent between three quarters of it and all of it, where it was sent all of it.

## 5. One cache, many owners (INV-INF-18)

A host keeps its cache apart by account ("Cache entries are scoped to individual AWS accounts and AWS
Regions",
[AWS](https://aws.amazon.com/blogs/machine-learning/optimizing-cost-and-latency-with-amazon-bedrock-prompt-caching/)).
Every owner of a deployment reaches a managed model through the operator's one account, so without more
they would share one cache. No text could be read out of it, but an owner who sent a text could tell from
`cached_tokens`, or from the time that the answer took, that somebody else had sent it shortly before.

Every request to a `prompt_reuse` model therefore begins with a line that is its owner's alone, which is
the remedy that AWS describes for tenants in one account:

```text
[cache mark 3f9c0a17d2b84e65: not part of the task]
```

- The mark is the first 64 bits of a SHA-256 digest of the owner's id under a fixed prefix. It is the
  same in every request of the owner and tells the provider nobody's id. It is no secret and proves
  nothing: a caller who writes another owner's mark sends it behind their own.
- It stands at the head of the system message (made when the request has none; in the first of its parts
  where it has parts) and at the head of the first tool's description. Which of the two a model's template prints first is not documented for every
  model, and no text of a caller may come before both.
- One place adds it, `prompt_cache.mark_request`, called by the managed transport
  (`AsyncUnifiedInferenceClient`) before the request is checked against the model's window and before
  anything is claimed. Runs, the call that writes a summary and the three compatible routes all pass
  there. A request without an owner is not sent.
- A model without `prompt_reuse` is sent what Core wrote, unmarked.

An owner's own chats and Runs do share entries with one another, on purpose.

## 6. Accounting

- **Settlement.** The attempt records the input tokens and, of them, those read from the cache and those
  written to it, as the host reports them, and the billing service is given all three. Ergo and Kimi must
  report both or the call is not settled. A report of cached or written tokens for a model without
  `prompt_reuse`, and of written tokens for GPT-OSS, is not settled either: no price was agreed for it.
  Core holds no price; what each kind of token costs is the billing service's to say.
- **What a caller sees.** Each compatible route shows both numbers where its dialect has a place:

  | Route | Read | Written |
  |---|---|---|
  | `POST /v1/chat/completions` | `usage.prompt_tokens_details.cached_tokens` | `usage.prompt_tokens_details.cache_write_tokens`, when the host reports it |
  | `POST /v1/responses` | `usage.input_tokens_details.cached_tokens` | `usage.input_tokens_details.cache_write_tokens`, when the host reports it |
  | `POST /anthropic/v1/messages` | `usage.cache_read_input_tokens` | `usage.cache_creation_input_tokens`; `input_tokens` holds neither, as Anthropic counts |

- **What a caller may send.** `prompt_cache_key`, `prompt_cache_retention` and `cache_control` are accepted,
  have no effect and are never forwarded (GAP-52): how the shared account caches is not a caller's choice.

## 7. What still begins anew

After each of these a host serves nothing of the next call, or only an older part of it. Each costs one
call's price, and the calls that follow are served again.

- The first call of a conversation, and the first after its entry has gone (after 30 minutes or more
  without use).
- The next hour, for the first call of the next Run (a Run keeps its clock). Kimi's host still reads what
  stands before the clock (section 2).
- A cut of the history: by a quarter of the budget, or by 50 messages of the list in Redis.
- A thread of more than 200 messages: the first call of each Run is sent the end of the thread that Redis
  holds, and its later calls the whole thread as far as the budget goes, so the second call begins anew.
- Condensation of a coding Run's context: a step of masking, a summary, a cut
  ([016](../../016-coding-agent/contracts/context-condensation.md)). Each keeps its result for the calls
  that follow.
- A later coding Run of a thread, which is told nothing of an earlier Run's steps: it goes on from the
  earlier Run's last call before the first such line.
- An Assistant whose instructions, model or tools change, and a Run with instructions of its own.
- A message that follows a Run without a reply: two messages of one role in a row are merged into one, so
  only what came before them is served.
- The second of two replies in a row that were cut off, in a coding Run: what the model is told of each is a
  message, and the two are merged into one in the same way, so only what came before them is served. The
  managed vision models take both as they are.
- A research Run's last call, which writes the report, and a call that reminds a research role of its
  protocol.

## 8. Not built

- **Explicit cache points for Ergo** (`prompt_cache_options`, `prompt_cache_breakpoint`; what Kimi's cost is in
  section 2). On Ergo they are taken on the system message and the tools only, so an agent's growing loop
  needs the implicit mode all the same, and one request has one mode. They could let the first call of a new
  chat read the instructions of the owner's other chats. That is a small part of a long Run's cost, and it
  has to be measured against a live host first.
- **A mark for a deployment's own model servers.** A server that the operator runs (vLLM, Ollama) may
  reuse the start of a prompt too, and all owners of the deployment share it. Nobody is charged for it and
  no route shows it (a local reply has no counts), but the time to the first token could tell what the mark
  hides on a managed host. This was not examined. An operator whose owners must not learn it of one another
  turns that reuse off on the server.

## 9. How to see that it works

- In a reply of a compatible route: from the second call on `cached_tokens` is close to the
  `prompt_tokens` of the call before.
- In the ledger: `cached_input_tokens` of the Run's attempts, beside `input_tokens`.
- On the host: Bedrock's `CacheReadInputTokenCount` and `CacheWriteInputTokenCount` metrics. Writes
  without reads mean that contexts begin anew.
- In the suite: `tests/invariants/test_prompt_cache.py` and
  `test_coding_model_calls.py::test_each_call_begins_with_all_that_the_call_before_it_was_sent` compare
  every request with the one before it, through the real engine, workers and transport.
