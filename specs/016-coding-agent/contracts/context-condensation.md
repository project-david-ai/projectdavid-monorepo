# Contract: context condensation for coding Runs (phase 3)

Proposed; nothing here exists yet. It replaces the legacy truncation (research E17) for Runs whose
snapshot declares the coding tool; every other Run keeps the legacy truncation, whose faults are the
proposed gap PG-01. Rules: INV-COD-12 and INV-COD-13
([proposed-invariants.md](proposed-invariants.md)). Evidence: masking old observations matches LLM
summarisation at half the cost of keeping everything, and a hybrid saves more (research O5);
OpenHands keeps a head and a tail and summarises the middle (research O1).

## 1. Budget

- `W`: the model's context window: from the managed registry (research D10), or for another model
  from its deployment's record or the operator's `MODEL_LIMITS` (research D32, E33); a model with
  none of these gets
  `CODING_DEFAULT_CONTEXT_WINDOW` (32,768 tokens), so that a self-hosted model is condensed too
  ([clients-and-self-hosting.md](clients-and-self-hosting.md), section 4).
- `C`: the completion budget of the call.
- `m`: a margin, the larger of 1,024 tokens and 2% of `W`.
- Input budget `B = W - C - m`. For Qwen3 Coder Next (`W` 262,144, `C` 16,384) `B` is 240,517.
- Measured size `M`: the prompt size the provider reported for the Run's previous call, corrected by
  an estimate of what was added or removed since (characters divided by 3, rounded up, which
  overestimates code); for a Run's first call, the estimate of the whole context. Core has no local
  tokenizer for the managed models, so it does not count tokens itself.
- Condensation starts when `M` exceeds `CODING_CONDENSE_AT` times `B` (0.8, about 192,000 tokens in
  the example) and aims at `CODING_CONDENSE_TARGET` times `B` (0.5, about 120,000).

## 2. What always stays (INV-COD-12)

- The system message, built afresh for each call as today.
- The thread's first user message (the original task) and the user message that started this Run.
- Every tool exchange whole: an assistant message with tool calls together with every tool message
  that answers it, or none of them.
- The newest exchanges (the tail).
- Every stored message, unchanged: condensation changes what a call sees, never the thread.

Files and folders reach a coding Run through its workspace, not by being pasted into the context: a
folder is uploaded as an archive and imported ([workspace-session.md](workspace-session.md),
section 2), and the model reads what it needs with `file_editor view`, `rg` or the shell, in ranges
when a file is large. What it reads becomes a tool result, part of the context like any other
observation. Masking hides an old read from later calls, never the file: the file stays in the
workspace and the model can read it again. A file pasted into a user message is part of that
message, and is kept or summarised with it.

## 3. Step 1: masking (no model call)

- When condensation starts, the mask boundary moves to the last message before the newest
  `CODING_KEEP_RECENT_EXCHANGES` (10) exchanges.
- Up to the boundary, each tool result's content is shown as
  `[output of <tool name> omitted: <n> characters]`, and each `file_editor` argument value
  (`file_text`, `old_str`, `new_str`) longer than 500 characters is shown as
  `[omitted: <n> characters]` inside valid JSON. The calls themselves stay, so every exchange stays
  whole.
- The boundary is recorded (`context_masked`) and stays where it is until condensation starts
  again, so every worker (also after a takeover) builds the same context and the provider's prompt
  cache keeps its prefix.
- If `M` is within the target after masking, nothing else is done.

## 4. Step 2: a summary (one accounted call)

- The head is section 2's first two items; the tail is the newest whole exchanges whose estimated
  size is at most a quarter of `B`; the middle is everything between them, in its masked form, with
  the previous trusted summary if there is one.
- The summary is made by one call to the Run's model for the Run's owner, an accounted attempt
  linked to the Run and billed like every call of the Run, with no tools, at most
  `CODING_SUMMARY_MAX_TOKENS` (4,096) completion tokens and the instruction of section 5.
- It is stored as a message of the thread, role `user`, starting with the fixed line
  `Summary of the earlier part of this conversation (made by the platform):`, with the metadata
  `{"condensation": {"id": <id>, "boundary_message_id": <id>}}`. The metadata key `condensation` is
  reserved for the engine: a client that sends it is refused with 422.
- It is recorded (`context_summarised`) with the message id, the boundary, the token sizes, the
  usage attempt and the SHA-256 of the content as the event's evidence digest.
- A context then holds the head, the summary, and the messages after the summary's boundary (masked
  where the mask boundary lies after it).

### Trust (INV-COD-13)

The context builder uses the newest summary message of the thread whose id and digest match a
`context_summarised` event of an attempt of a Run on this thread with the same owner. Any other
message, whatever its metadata or text, is an ordinary message and hides nothing.

## 5. The summary instruction (fixed text)

> Summarise the conversation so far for the agent that will continue this task. Keep: the user's
> goal and constraints; the decisions made and why; every file created, changed or deleted, and
> what changed in it; the commands that mattered and their results; the errors met and whether they
> were fixed; what remains to be done and the next step. Do not invent anything. Write plainly, in
> at most 1,500 words.

## 6. Fallback and the explicit end

- If the summary call fails (the provider, the billing service or a cancellation), the oldest whole
  exchanges after the head are left out until `M` is within `B`, never the head and never part of an
  exchange; this is recorded (`context_truncated`) like a mask boundary.
- If the head, the Run's request and the newest exchange alone do not fit in `B`, no call is made:
  the Run ends as failed with the fixed text `The conversation no longer fits the model's context.`
  and the reason code `context_exhausted` (an `agent_run_failed` of spec 014).

## 7. Costs

- Masking costs nothing and is deterministic.
- Each summary costs one call, billed to the owner; its tokens are in its event and in the usage
  ledger. After a summary the context is near the target, so the next one comes only after the
  history has grown by about 30% of `B` again.
- The phase 4 evaluation reports the number of condensations of each kind per task.
