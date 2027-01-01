# Data model: Agent configuration

Reverse-engineered from `packages/orm` (`models.py`), `packages/common`
(`assistants_schema.py`), Core's `assistants_service.py` and `mcp_tool_config.py`. Invariant ids
refer to [contracts/invariants.md](contracts/invariants.md).

## Aggregates

### Assistant (root)

| Field | Meaning | Rule |
|---|---|---|
| `id` | client-chosen or server-assigned | unique; ids starting with `asst_playground_` are reserved (INV-AGT-03) |
| `owner_id` | the creator | only the owner reads, changes, shares or deletes (INV-AGT-01); one without an owner (from before the column, where the owner was not certain) is managed by nobody, and an erasure deletes the account's assistants |
| shares (`user_assistants`) | users the owner shared it with | use, never management (INV-AGT-01) |
| `is_protected` | the owner's playground assistants, one for the chat and one for coding tasks | only with one of the owner's two derived ids and the protected key (INV-AGT-02) |
| `deleted_at` | soft deletion | a soft-deleted assistant answers 404 everywhere (INV-AGT-01) |
| `max_tokens` | cap on one model turn, hidden reasoning included; SQL NULL is Auto (the provider's own limit) | the playground assistant starts on Auto; an explicit Auto is stored as NULL, never as the column default of 2048; a cap the owner sets is kept (INV-AGT-05) |
| `tool_configs`, `tool_resources` | ordinary tools and resources | replaced by generic updates |
| `name`, `description`, `model`, `instructions`, generation settings, agent mode flags, `meta_data` | configuration | owner-editable |
| `model` (from dev at e0e16e4) | the model of its Runs | a managed model is stored as its internal route (`bedrock/...`) and published as its public id (`projectdavid/...`); either form is accepted; other ids are kept as sent |
| `reasoning_effort` (from dev at e0e16e4; column added by migration `c91d4f2a7e03`, also on `runs`) | default effort of its Runs | only a value that the model supports (today Kimi K3 and K3.1), else 422; null clears it |
| `top_p`, `temperature`, `response_format`, `max_turns`, `name`, flags, `model`, `tools`, `users`, `vector_stores` | required by the read model or by every Run | an explicit null in an update answers 422 and stores nothing; a row that holds one from before is read with the default (INV-AGT-06) |

No assistant has a webhook: the schemas have no such fields, and a value sent by an older
schema answers 422 (INV-AGT-07). There is no link between an assistant and a vector store:
`AssistantRead.vector_stores` is empty, and a non-empty list in an update answers 422. A Run stores only the instructions that it was given
(`Run.instructions` is empty otherwise), and the engine takes the Assistant's when they are
empty or blank (from dev at e0e16e4).

**Configuration cache** (a copy, `assistant:<id>:config` in Redis, `cache/assistant_cache.py`):
what the workers need of the row, for `REDIS_ASSISTANT_TTL_SECONDS` (300); removed by an update
after its commit, by a deletion before it, and by an erasure.

**AssistantMcpTool** (entity inside Assistant, table `assistant_mcp_tools`): `registration_id`,
`remote_name`, `canonical_id`, `provider_name`, `enabled`. Created and removed only through the
MCP management API; `merge_user_tools_preserving_managed` keeps them intact through a generic
update (INV-AGT-04).

### Playground id (value)

`playground_assistant_id(user_id) = "asst_playground_" + sha256(user_id)[:48]` for the chat, and
`"asst_playground_" + sha256("coding\n" + user_id)[:48]` for the coding tasks. A protected
assistant of a user must carry exactly one of these two ids; any other protected assistant answers
404 on the protected path (INV-AGT-02). Bootstrapping (`POST /v1/assistants/playground/bootstrap`,
with `kind: "chat"`, which is the default, or `"coding"`) returns the existing playground
assistant of that kind when there is one, and creates a new one on Auto max tokens (INV-AGT-05),
without instructions and tools. What an assistant for coding tasks may do is its definition, which
the protected key writes with an ordinary update: the same checks judge it as for any assistant
(what the deployment and the owner allow, [016](../016-coding-agent-workbench/spec.md)).

## Relationships to other contexts

| Context | Relationship |
|---|---|
| Identity and access ([002](../002-identity-access/spec.md)) | Upstream: owner, protected keys, erasure fence (INV-IAM-04, on every write); erasure deletes the account's assistants, shared or not, and empties the tool declarations that other accounts' Runs had copied from them |
| Tool integration ([009](../009-tool-integration/spec.md)) | Upstream: MCP registrations manage the assistant's MCP tools |
| Run execution ([005](../005-run-execution/spec.md)) | Downstream: runs execute an assistant the run owner may access |
| Knowledge ([008](../008-knowledge/spec.md)) | `tool_resources` may name vector stores; retrieval is authorised against the run owner there |

## State and lifecycle

created -> configured by the owner (and, for MCP tools, by MCP management) -> soft-deleted
(`deleted_at`) or permanently deleted by the owner. The playground assistants are created by
bootstrap and are never deleted through ordinary user APIs. Shares are added and removed by the
owner (`POST`, `DELETE /v1/users/{user}/assistants/{id}`) and go with the user they name.
