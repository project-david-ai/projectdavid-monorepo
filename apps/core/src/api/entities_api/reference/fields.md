# Everywhere

- `action_id`: The id of the action. Example: `"act_abc123"`
- `after`: The id of the last one that you have. The answer goes on behind it. Example: `null`
- `agent_mode`: Whether Runs are executed in Agent Mode: every step is recorded, so that
  [their progress](#get-an-agent-s-progress) can be read and they go on when a worker is lost. Coding needs it.
- `assistant_id`: The id of the assistant. Example: `"asst_abc123"`
- `attempt_id`: The id of the call of a model. Example: `"4f1b2c6e0a7d4f1b9c3e5d2a8b6f7c01"`
- `cache_write_input_tokens`: Input tokens that the provider wrote to its cache. Example: `0`
- `cached_input_tokens`: Input tokens that the provider read from its cache. Example: `1024`
- `cancelled_at`: When it was cancelled, in seconds since 1970. Example: `null`
- `completed_at`: When it was completed, in seconds since 1970. Example: `1798790412`
- `created_at`: When it was made, in seconds since 1970. Example: `1798790400`
- `data`: The entries of this page.
- `decision_telemetry`: Whether the model records why it chose a tool, and how sure it was. The record is the
  `decision` of the [action](#get-an-action).
- `deep_research`: Whether the assistant works as the head of a research: it makes a plan, gives parts of it to workers
  of its own and writes the report. Only some models take it.
- `default_branch`: The repository's default branch. Example: `"main"`
- `deleted`: Whether it is gone. Example: `true`
- `description`: What it is for, in a few words. Example: `"Answers questions with sources."`
- `email`: The email address of the account. Example: `"ada@example.com"`
- `email_verified`: Whether the address is known to belong to the person. Example: `true`
- `enabled`: Whether it can be used. Example: `true`
- `end_us`: Calls that were made before this time, in microseconds since 1970. Example: `1798848000000000`
- `engineer`: The role of a network engineer, kept for assistants of earlier releases. Its tools are no longer part of the
  platform: leave it `false`.
- `failed_at`: When it failed, in seconds since 1970. Example: `null`
- `family_name`: The person's last name. Example: `"Lovelace"`
- `file_id`: The id of the file. Example: `"file_abc123"`
- `full_name`: The person's whole name. Example: `"Ada Lovelace"`
- `function_args`: The arguments that the model gave, as an object. Example: `{"city": "Paris"}`
- `given_name`: The person's first name. Example: `"Ada"`
- `has_more`: Whether there is a page after this one.
- `host`: The host, as it stands in an address. Example: `"github.com"`
- `in_flight_attempts`: How many calls are still going. Example: `0`
- `incomplete_details`: Why it ended before its end. Example: `null`
- `input_tokens`: Tokens that the model read. Example: `2048`
- `instructions`: What the model is told before the conversation: its task, its manner and its limits. Example:
  `"Answer in short paragraphs and name your sources."`
- `key_name`: Your name for the key. Example: `"Production"`
- `key_prefix`: The first eight characters of the key, which name it and open nothing. Example: `"ea_Ab3dE"`
- `last_error`: Why it failed, in words for a person. Example: `null`
- `last_id`: The id of the last entry on this page: the `after` of the next. Example: `null`
- `last_used_at`: When it was used last, in UTC. Example: `"2027-01-01T08:30:00"`
- `limit`: How many entries a page holds at most. Example: `20`
- `max_completion_tokens`: The most tokens that the model may write in one call. Example: `null`
- `max_prompt_tokens`: Not used. Example: `null`
- `max_tokens`: The most tokens that the model may write in one call. `null` leaves it to the platform.
  Example: `4096`
- `max_turns`: The most calls of the model that a coding Run may make, 500 at most. With `1` it gets all 500. Runs
  without coding have a limit of the platform's own. Example: `1`
- `message_id`: The id of the message. Example: `"message_abc123"`
- `meta_data`: Names and values of your own, kept as they are. Example: `{"project": "demo"}`
- `model`: The name of the [model](#list-models). Example: `"projectdavid/ergo-1.0"`
- `next_cursor`: The `cursor` or `after` of the next page. `null` on the last one. Example: `null`
- `object`: What kind of thing this is. Example: `"object"`
- `order`: `asc` for the oldest first, `desc` for the newest first.
- `output_tokens`: Tokens that the model wrote, its reasoning with them. Example: `256`
- `owner_id`: The id of the account that it belongs to. Example: `"user_abc123"`
- `parallel_tool_calls`: Whether the model may ask for several tools at once. Example: `true`
- `picture_url`: The address of the person's picture. Example: `null`
- `provider`: The provider of the model. Example: `"together"`
- `provider_key_id`: The id of a [provider key](#register-a-provider-key) of yours, with which the model is called.
  Example: `"pkey_abc123"`
- `reasoning_effort`: How long the model thinks before it answers. A model refuses a level that it does not have;
  `null` takes its own. Example: `null`
- `reasoning_output_tokens`: The part of `output_tokens` that was reasoning. Example: `64`
- `repository`: The repository, as host, owner and name. Example: `"github.com/acme/shop"`
- `required_action`: Always `null`. The calls that wait for you are its [actions](#list-pending-actions).
  Example: `null`
- `run_id`: The id of the Run. Example: `"run_abc123"`
- `scratchpad_id`: The id of the scratchpad. Example: `"scratchpad_abc123"`
- `server_id`: The id of the MCP server at Project David. Example: `"mcpreg_abc123"`
- `start_us`: Calls that were made from this time on, in microseconds since 1970. Example: `1798761600000000`
- `started_at`: When it began, in seconds since 1970. Example: `1798790401`
- `store_id`: The id of the vector store. Example: `"vect_abc123"`
- `target_user_id`: The id of the account that you look after. Example: `"user_abc123"`
- `temperature`: How freely the model chooses its words: lower is stricter. Managed models take 0 to 1. Change this
  or `top_p`, not both. Example: `1.0`
- `thread_id`: The id of the thread. Example: `"thread_abc123"`
- `timeout_seconds`: How many seconds a call of the server may take. Example: `30.0`
- `tool_call_id`: The id that the model gave to its call of a tool. Example: `"call_abc123"`
- `tool_name`: The name of the tool. Example: `"get_weather"`
- `top_p`: The model chooses among the likeliest words that together have this probability. Change this or
  `temperature`, not both. Example: `1.0`
- `total_tokens`: Input and output together. Example: `2304`
- `truncation_strategy`: What becomes of a conversation that is too long for the model: the platform leaves out its
  oldest messages. Example: `"auto"`
- `unavailable_attempts`: How many calls ended without a count that can be used. Example: `0`
- `updated_at`: When it was last changed, in UTC. Example: `"2027-01-01T08:00:00"`
- `user_id`: The id of the account. Example: `"user_abc123"`
- `vector_store_id`: The id of the vector store. Example: `"vect_abc123"`
- `web_access`: Whether the assistant may search the web and read pages, like the tool `web_search`.

# AssistantCreate

- `id`: An id of your choice. Without it the platform makes one. Example: `null`
- `name`: The name of the assistant.
- `max_turns`: The most calls of the model that a coding Run may make, 500 at most. Left at `1` it gets all 500. Runs
  without coding have a limit of the platform's own.
- `response_format`: Kept with the assistant. Its Runs answer in text. Example: `"auto"`
- `tool_resources`: What the tools work with. `file_search` takes the `vector_store_ids` of the stores to search.
  Example: `{"file_search": {"vector_store_ids": ["vect_abc123"]}}`
- `tools`: What the assistant may use. A tool of the platform is `{"type": …}` with `web_search`, `file_search`,
  `code_interpreter`, `computer`, `scratchpad`, `memory` or `coding`. A `function` is your own: its name, what it does
  and its parameters as a JSON schema. Example: `[{"type": "web_search"}]`

# AssistantRead

- `id`: The id of the assistant. Example: `"asst_abc123"`
- `name`: The name of the assistant. Example: `"Research assistant"`
- `object`: Always `assistant`. Example: `"assistant"`
- `response_format`: Kept with the assistant. Its Runs answer in text. Example: `"auto"`
- `tool_resources`: What the tools work with: `file_search` has the `vector_store_ids` of the stores to search.
  Example: `null`
- `tools`: What the assistant may use, the tools of [MCP servers](#mcp-servers) among them. Example:
  `[{"type": "web_search"}]`
- `user_id`: Not used: `owner_id` names the account. Example: `null`
- `vector_stores`: Not used: the stores stand in `tool_resources`. Example: `[]`

# AssistantUpdate

- `description`: What it is for, in a few words. `null` empties it.
- `instructions`: What the model is told before the conversation: its task, its manner and its limits. `null` empties
  them. Example: `"Answer in one paragraph."`
- `max_tokens`: The most tokens that the model may write in one call. `null` leaves it to the platform.
- `meta_data`: Names and values of your own, in place of those that stood there.
- `name`: The name of the assistant.
- `response_format`: Kept with the assistant. Its Runs answer in text. Example: `"auto"`
- `tool_resources`: What the tools work with, in place of what stood there.
- `tools`: What the assistant may use, in place of what stood there. The tools of MCP servers stay.
- `users`: The ids of the accounts that the assistant is shared with, in place of those before. An empty list shares it
  with nobody.
- `vector_stores`: Not used: put the ids of the stores into `tool_resources`.

# AssistantSummary

- `coding`: Whether the assistant has the coding tool.
- `id`: The id of the assistant. Example: `"asst_abc123"`
- `name`: The name of the assistant. Example: `"Research assistant"`

# SummaryPage

- `items`: The assistants of this page.

# GET /v1/assistants/summaries

- `assistant_id`: Only the assistant with this id.
- `cursor`: The `next_cursor` of the page before.
- `include_playground`: Whether the Playground's own assistants are in the list.
- `include_playground_coding`: Whether the Playground's assistant for coding is in the list too. Only the operator's
  own keys see it.
- `mode`: Only assistants in Agent Mode (`autonomous`), or only the others (`standard`).
- `model`: Only assistants with this model.
- `name_prefix`: Only assistants whose name begins with these characters.

# DELETE /v1/assistants/{assistant_id}

- `permanent`: Whether it is destroyed at once. Otherwise it is hidden, and its Runs stay readable.

# ThreadCreate

- `participant_ids`: The ids of the accounts that may read the thread and write in it beside you.

# ThreadUpdate

- `meta_data`: Names and values of your own. Those with a new name are added, those with a known one replaced.
- `participant_ids`: The ids of the accounts that take part, in place of those before. You stay in it always.
- `tool_resources`: Kept with the thread. Runs take theirs from the assistant or from their own.

# ThreadRead

- `id`: The id of the thread. Example: `"thread_abc123"`
- `materialized`: Whether somebody has written in the thread. Only the list of your threads says it. Example:
  `null`
- `object`: Always `thread`. Example: `"thread"`
- `tool_resources`: Kept with the thread. Runs take theirs from the assistant or from their own. Example: `{}`
- `meta_data`: Names and values of your own, kept as they are. Example:
  `{"title": "Trip to Paris", "end_user": "ann"}`

# ThreadReadDetailed

- `id`: The id of the thread. Example: `"thread_abc123"`
- `materialized`: Whether somebody has written in the thread. Only the list of your threads says it. Example:
  `null`
- `object`: Always `thread`. Example: `"thread"`
- `participants`: The accounts that take part, yours among them.
- `tool_resources`: Kept with the thread. Runs take theirs from the assistant or from their own. Example: `{}`
- `meta_data`: Names and values of your own, kept as they are. Example:
  `{"title": "Trip to Paris", "end_user": "ann"}`

# ThreadDeleted

- `id`: The id of the thread. Example: `"thread_abc123"`
- `object`: Always `thread.deleted`. Example: `"thread.deleted"`

# UserBase

- `id`: The id of the account. Example: `"user_abc123"`

# GET /v1/threads/user/{user_id}

- `include_shared`: Whether threads of others in which you take part are in the list too.
- `user_id`: The id of your account. Example: `"user_abc123"`

# GET /v1/threads/user/{user_id}/records

- `include_shared`: Whether threads of others in which you take part are in the list too.
- `user_id`: The id of your account. Example: `"user_abc123"`

# MessageCreate

- `assistant_id`: The id of the assistant that the message is for. Example: `"asst_abc123"`
- `attachments`: Pictures to look at, each as `{"type": "image", "file_id": …}` with a [file](#upload-a-file) of yours.
  The model has to be one that can see.
- `content`: The text of the message. Example: `"What should I see in Paris in one day?"`
- `is_last_chunk`: Not used.
- `role`: Who speaks: `user`, `assistant`, `system`, `tool` or `platform`. Example: `"user"`
- `sender_id`: Not used: the sender is the account of the key.
- `tool_call_id`: For the answer of a tool: the id that the model gave to its call.
- `tool_id`: For the answer of a tool: the id of the [action](#get-an-action).

# MessageRead

- `assistant_id`: The id of the assistant that wrote it or that it was for. Example: `"asst_abc123"`
- `attachments`: The pictures and files of the message. Example: `[]`
- `completed_at`: When an answer was whole, in seconds since 1970. Example: `null`
- `content`: The text of the message. Example: `"What should I see in Paris in one day?"`
- `id`: The id of the message. Example: `"message_abc123"`
- `incomplete_at`: Not used. Example: `null`
- `incomplete_details`: Not used. Example: `null`
- `object`: Always `message`. Example: `"message"`
- `role`: Who speaks: `user`, `assistant`, `system`, `tool` or `platform`. Example: `"user"`
- `run_id`: The id of the Run that wrote it. Example: `null`
- `sender_id`: The id of the account that sent it. Example: `"user_abc123"`
- `status`: Not used. Example: `null`
- `tool_call_id`: For the answer of a tool: the id that the model gave to its call. Example: `null`
- `tool_id`: For the answer of a tool: the id of the action. Example: `null`
- `meta_data`: Names and values of your own, kept as they are. Example: `{}`

# MessagesList

- `first_id`: The id of the first message on this page. Example: `"message_abc123"`
- `last_id`: The id of the last message on this page: the `after` of the next. Example: `"message_abc123"`
- `object`: Always `list`. Example: `"list"`

# MessageDeleted

- `id`: The id of the message. Example: `"message_abc123"`
- `object`: Always `thread.message.deleted`. Example: `"thread.message.deleted"`

# GET /v1/threads/{thread_id}/formatted_messages

- `limit`: How many of the newest messages to give at most. Example: `10000`

# RunCreate

- `cancelled_at`: Not used: the platform keeps the times itself.
- `completed_at`: Not used: the platform keeps the times itself.
- `created_at`: Not used: the platform keeps the times itself.
- `expires_at`: Not used: the platform keeps the times itself.
- `failed_at`: Not used: the platform keeps the times itself.
- `id`: Not used: the platform makes the id.
- `incomplete_details`: Not used.
- `instructions`: What the model is told, in place of the assistant's instructions, for this Run alone.
- `last_error`: Not used.
- `max_completion_tokens`: The most tokens that the model may write in one call. `null` takes the assistant's
  `max_tokens`.
- `model`: The name of a [model](#list-models) for this Run. `null` takes the assistant's.
- `object`: Not used.
- `parallel_tool_calls`: Not used.
- `required_action`: Not used.
- `response_format`: The form of the answer: `text` or `auto`.
- `started_at`: Not used: the platform keeps the times itself.
- `status`: Not used: a new Run is `queued`.
- `temperature`: How freely the model chooses its words, for this Run. `1.0` takes the assistant's. Managed models take
  0 to 1.
- `thread_id`: The id of the thread that the Run answers in. Example: `"thread_abc123"`
- `tool_choice`: `none` or `auto`: the model decides which of the assistant's tools it uses.
- `tool_resources`: The `vector_store_ids` that `file_search` searches in this Run, in place of the assistant's.
- `top_p`: The model chooses among the likeliest words that together have this probability. `1.0` takes the assistant's.
- `truncation_strategy`: Only `auto`: of a conversation that is too long for the model, the oldest messages are left
  out.
- `usage`: Not used: the platform counts.
- `user_id`: Not used: the Run belongs to the account of the key.

# Run

- `current_turn`: How many calls of the model the Run has made. Example: `1`
- `expires_at`: One hour after the Run was made, in seconds since 1970. Nothing ends the Run at this time. Example:
  `1798794000`
- `id`: The id of the Run. Example: `"run_abc123"`
- `instructions`: What the model was told for this Run in place of the assistant's instructions; empty when
  nothing was sent. Example: `""`
- `object`: Always `thread.run`. Example: `"thread.run"`
- `status`: `queued`, `in_progress`, `action_required` while it waits for a function of yours, and in the end
  `completed`, `failed`, `cancelled` or `expired`. Example: `"completed"`
- `response_format`: The form of the answer. Example: `"text"`
- `tool_choice`: Always `auto`. Example: `"auto"`
- `tool_resources`: What the tools work with. Example: `{}`
- `tools`: The tools of the assistant when the Run began. Example: `[{"type": "web_search"}]`
- `usage`: What the Run used, its delegated work with it. `null` where it isn't counted. Example: `null`

# RunReadDetailed

- `actions`: Always empty. The calls of tools are its [actions](#list-actions-by-status). Example: `[]`
- `completed_at`: When it was completed, in seconds since 1970. Example: `1798790412`
- `current_turn`: How many calls of the model the Run has made. Example: `1`
- `expires_at`: One hour after the Run was made, in seconds since 1970. Nothing ends the Run at this time. Example:
  `1798794000`
- `id`: The id of the Run. Example: `"run_abc123"`
- `instructions`: What the model was told for this Run in place of the assistant's instructions; empty when
  nothing was sent. Example: `""`
- `object`: Always `thread.run`. Example: `"thread.run"`
- `response_format`: The form of the answer. Example: `"text"`
- `status`: `queued`, `in_progress`, `action_required` while it waits for a function of yours, and in the end
  `completed`, `failed`, `cancelled` or `expired`. Example: `"completed"`
- `tool_choice`: Always `auto`. Example: `"auto"`
- `tool_resources`: What the tools work with. Example: `{}`
- `tools`: The tools of the assistant when the Run began. Example: `[{"type": "web_search"}]`
- `usage`: What the Run used, its delegated work with it. `null` where it isn't counted. Example: `null`

# RunListResponse

- `first_id`: The id of the first Run on this page. Example: `"run_abc123"`
- `last_id`: The id of the last Run on this page: the `after` of the next. Example: `"run_abc123"`
- `object`: Always `list`.

# RunStatusUpdate

- `status`: The new state. A Run that has ended keeps its own. Example: `"cancelled"`

# SteeringMessage

- `content`: What you want to say to the model while it works. Example:
  `"Leave the tests alone, please."`

# CodingDecision

- `decision`: `approve` lets the step go on, `decline` tells the model that it may not. Example: `"approve"`

# GET /v1/runs

- `status`: Only Runs in this state.
- `thread_id`: Only Runs of this thread.

# GET /v1/runs/{run_id}/stream

- `Last-Event-ID`: The `id` of the last frame that you have. A browser's `EventSource` sends it by itself.
- `after`: The `id` of the last frame that you have. The stream goes on behind it.

# RunUsageSummary

- `attempt_count`: How many calls of a model there were. Example: `1`
- `coverage_scope`: Only calls that the platform recorded are counted.
- `delegated`: What the work that the Run gave to others used.
- `direct`: What the Run itself used.
- `estimated`: What the platform estimated, where the provider gave no count.
- `provider_reported`: What the providers reported.
- `scope`: The Run with the work that it gave to others.

# RunUsageBreakdown

- `attempt_count`: How many calls of a model there were. Example: `1`
- `estimated`: What the platform estimated, where the provider gave no count.
- `provider_reported`: What the providers reported.

# RunUsageMeasurement

- `attempt_count`: How many calls of a model are counted here. Example: `1`
- `coverage`: How many of the calls gave each of the counts.

# RunTokenFieldCoverage

- `cache_write_input_tokens`: The calls that gave this count.
- `cached_input_tokens`: The calls that gave this count.
- `input_tokens`: The calls that gave this count.
- `output_tokens`: The calls that gave this count.
- `reasoning_output_tokens`: The calls that gave this count.
- `total_tokens`: The calls that gave this count.

# RunTokenCoverage

- `final_attempts`: How many calls gave the count as their last word. Example: `1`
- `observed_attempts`: How many calls gave the count. Example: `1`
- `unknown_attempts`: How many calls did not. Example: `0`

# StatefulCompletionRequest

- `api_key`: Your key at the model's provider, for this call alone. [Store it](#register-a-provider-key) and send
  `provider_key_id` instead. A [managed model](#list-models) needs none and refuses it.
- `content`: The text that the Run answers. Without it the message with `message_id` is read. Example:
  `"What changed in the 2026 rules?"`
- `keep_running`: Whether a coding Run goes on when your connection ends. Read it again at
  [its stream](#follow-a-coding-run-s-stream).
- `message_id`: The id of the message that the Run answers. Example: `"message_abc123"`
- `meta_data`: Names and values of your own.
- `model`: The name of the [model](#list-models). Example: `"projectdavid/ergo-1.0"`
- `provider_key_id`: The id of a [provider key](#register-a-provider-key) of yours. A managed model needs none and refuses
  it.
- `stateless`: `false` for the answer of a Run.
- `stream`: Whether the answer comes as server-sent events while it is written.

# StatelessCompletionRequest

- `api_key`: Your key at the model's provider, for this call alone. [Store it](#register-a-provider-key) and send
  `provider_key_id` instead. A managed model needs none and refuses it.
- `max_tokens`: The most tokens that the model may write.
- `messages`: The conversation. Give this or `prompt`.
- `prompt`: One question. Give this or `messages`.
- `provider_key_id`: The id of a provider key of yours. A managed model needs none and refuses it.
- `stateless`: `true` for one reply without a thread.
- `stream`: The reply comes whole.
- `temperature`: How freely the model chooses its words: lower is stricter.
- `top_p`: The model chooses among the likeliest words that together have this probability.

# StatelessCompletionMessage

- `content`: The text of the message. Example: `"Name three uses of a brick."`
- `role`: Who speaks. Example: `"user"`

# ActionCreate

- `decision`: Why the model chose the tool, as an object of your own. A `confidence` in it becomes the action's
  `confidence_score`.
- `expires_at`: Until when the call waits for its answer.
- `id`: Not used: the platform makes the id.
- `status`: The state that it begins with.
- `turn_index`: In which call of the model it was asked for, counted from 0.

# ActionRead

- `confidence_score`: How sure the model said it was, from 0 to 1. Example: `null`
- `decision`: Why the model chose the tool, where the assistant records it. Example: `null`
- `expires_at`: Until when the call waits for its answer. Example: `null`
- `id`: The id of the action. Example: `"act_abc123"`
- `is_processed`: Whether its result is there. Example: `true`
- `processed_at`: When its result came. Example: `"2027-01-01T08:00:06"`
- `result`: What the tool answered, where it was kept as an object. Example:
  `{"city": "Paris", "celsius": 18}`
- `status`: `pending`, `processing`, `completed`, `failed`, `expired`, `cancelled` or `retrying`. Example: `"completed"`
- `tool_id`: Not used. Example: `null`
- `triggered_at`: When the model asked for it. Example: `"2027-01-01T08:00:05"`
- `turn_index`: In which call of the model it was asked for. Example: `0`

# ActionUpdate

- `result`: What the tool answered, as an object. Example: `{"temperature": "18 °C"}`
- `status`: The new state. `completed` ends the action. Example: `"completed"`

# GET /v1/runs/{run_id}/actions/status

- `status`: Only actions in this state.

# McpServerRegistrationCreate

- `auth`: How Project David proves itself to the server.
- `name`: Your name for the server. Example: `"Issue tracker"`
- `transport`: The way of speaking with the server: Streamable HTTP.
- `url`: The address of the server's MCP endpoint. Example: `"https://mcp.example.com/mcp"`

# McpServerAuth

- `token`: The token for `bearer`. It is stored encrypted and never shown again.
- `type`: `none`, or `bearer` for a token in the `Authorization` header. For a server where you
  [sign in](#start-a-sign-in-to-an-mcp-server), `none`.

# PUT /v1/mcp/servers/{server_id}/credential

- `token`: The new token. It is stored encrypted and never shown again. Example: `"the-new-token"`
- `type`: Always `bearer`. Example: `"bearer"`

# McpServerRegistrationRead

- `auth_type`: How Project David proves itself to the server. The token is never shown. Example: `"bearer"`
- `created_at`: When it was added, in UTC. Example: `"2027-01-01T08:00:00"`
- `id`: The id of the server at Project David. Example: `"mcpreg_abc123"`
- `name`: Your name for the server. Example: `"Issue tracker"`
- `transport`: The way of speaking with the server: Streamable HTTP.
- `url`: The address of the server's MCP endpoint. Example: `"https://mcp.example.com/mcp"`

# McpServerRegistrationUpdate

- `enabled`: Whether assistants can use the server. `false` keeps it and its tools, and stops every call.
- `name`: Your name for the server.

# McpToolDiscoveryPageRead

- `tools`: The tools that the server offers.

# McpDiscoveredToolRead

- `canonical_id`: The tool's lasting name at Project David: the server's id and the tool's own name. Example:
  `"mcp:mcpreg_abc123:search_issues"`
- `definition`: The function as the model sees it: its name, what it does and its parameters. Example:
  `{"type": "function", "function": {"name": "Issue_tracker__search_issues", "parameters": {"type": "object"}}}`
- `provider_name`: The name by which the model calls the tool. Example: `"Issue_tracker__search_issues"`
- `remote_name`: The tool's name at its server. Example: `"search_issues"`

# AssistantMcpToolsAttach

- `tools`: The names of the tools, as the server calls them (`remote_name`). Example: `["search_issues"]`

# AssistantMcpToolsDetach

- `tools`: The names of the tools, as the server calls them (`remote_name`). Example: `["search_issues"]`

# AssistantMcpToolRead

- `canonical_id`: The tool's lasting name at Project David: the server's id and the tool's own name. Example:
  `"mcp:mcpreg_abc123:search_issues"`
- `created_at`: When the assistant got it, in UTC. Example: `"2027-01-01T08:00:00"`
- `id`: The id of this tool at this assistant. Example: `"mcptool_abc123"`
- `provider_name`: The name by which the model calls the tool. Example: `"Issue_tracker__search_issues"`
- `registration_id`: The id of the MCP server at Project David. Example: `"mcpreg_abc123"`
- `remote_name`: The tool's name at its server. Example: `"search_issues"`

# GET /v1/mcp/servers/{server_id}/tools

- `cursor`: The `next_cursor` of the page before.

# SignInServer

- `scopes`: The rights that the sign-in can ask for. Example: `["https://www.googleapis.com/auth/gmail.readonly"]`
- `url`: The address of the server's MCP endpoint. Example: `"https://gmailmcp.googleapis.com/mcp/v1self"`

# SignInStart

- `client_id`: The id of a client that you made at the sign-in service yourself. Without it the platform uses or makes
  one.
- `client_secret`: The secret of that client, if it has one. It is stored encrypted.
- `redirect_uri`: The address of your application to which the browser comes back. Example:
  `"https://app.example.com/mcp/return"`
- `scopes`: The rights to ask for. Without them the sign-in asks for those that the server names.

# SignInStarted

- `authorization_url`: The address to open in the browser of the person who signs in. Example:
  `"https://accounts.example.com/authorize?client_id=abc123&state=xyz789"`
- `expires_at`: Until when the sign-in can be finished. Example: `"2027-01-01T08:10:00Z"`

# SignInComplete

- `code`: The `code` that the browser brought back. Example: `"4/0AbCdEf"`
- `iss`: The `iss` that the browser brought back, if there was one.
- `state`: The `state` that the browser brought back. Example: `"xyz789"`

# SignInStatus

- `ended`: Whether you were signed in and have to do it again. Example: `false`
- `issuer`: The service where you signed in. Example: `"https://accounts.example.com"`
- `scopes`: The rights that the assistants have there. Example: `["issues:read"]`
- `signed_in`: Whether you are signed in. Example: `true`

# SignInCompleted

- `ended`: Whether you were signed in and have to do it again. Example: `false`
- `issuer`: The service where you signed in. Example: `"https://accounts.example.com"`
- `scopes`: The rights that the assistants have there. Example: `["issues:read"]`
- `signed_in`: Whether you are signed in. Example: `true`

# SignedOut

- `revoked`: Whether the service was told and ended the sign-in on its side too. Example: `true`

# AwsRole

- `role_arn`: The ARN of the role in your AWS account. Example: `"arn:aws:iam::111122223333:role/ProjectDavidReadOnly"`

# AwsAccess

- `available`: Whether this deployment can take a role in another AWS account. Example: `true`
- `external_id`: The external id that the role has to ask for: the id of your account. Example: `"user_abc123"`
- `policy_arn`: The AWS policy to give to the role: it can read, and change nothing. Example:
  `"arn:aws:iam::aws:policy/ReadOnlyAccess"`
- `principal_arn`: The AWS identity of this deployment that the role has to trust. Example:
  `"arn:aws:iam::444455556666:role/ProjectDavid"`
- `role_arn`: The ARN of the role in your AWS account, once you have given it. Example: `null`
- `trust_policy`: The role's trust policy, ready to paste. Example: `{"Version": "2012-10-17", "Statement": []}`

# ScratchpadRead

- `created_at`: When it was made, in UTC. Example: `"2027-01-01T08:00:00"`
- `id`: The id of the scratchpad. Example: `"scratchpad_abc123"`

# ScratchpadUpdate

- `meta_data`: Names and values of your own, in place of those that stood there.

# ScratchpadList

- `object`: Always `list`.

# ScratchpadContentRead

- `content`: The text of the scratchpad. Example:
  `"1. Find three museums\n2. Compare opening hours"`
- `updated_at`: When it was last changed, in UTC. Example: `"2027-01-01T08:00:00Z"`

# ScratchpadContentUpdate

- `content`: The new text. Example:
  `"1. Find three museums\n2. Compare opening hours"`

# ScratchpadEntryCreate

- `content`: The note. Example: `"The Louvre is closed on Tuesdays."`

# ScratchpadEntryRead

- `content`: The note. Example: `"The Louvre is closed on Tuesdays."`
- `created_at`: When it was written. Example: `"2027-01-01T08:00:00Z"`

# ScratchpadEntryList

- `object`: Always `list`.

# ScratchpadStateCleared

- `cleared`: Whether it is empty now.
- `id`: The id of the scratchpad. Example: `"scratchpad_abc123"`
- `object`: Always `scratchpad.state.cleared`.
- `scope`: What was emptied: the text (`content`), the notes (`entries`) or both (`all`).

# ScratchpadDeleted

- `id`: The id of the scratchpad. Example: `"scratchpad_abc123"`
- `object`: Always `scratchpad.deleted`.

# MemoryRead

- `assistant_id`: The id of the assistant that wrote it. Example: `"asst_abc123"`
- `content`: What the assistant noted. Example: `"Prefers answers in French."`
- `end_user`: The person whom it is about, by your application's name for them. `null` for a note about the account.
  Example: `"ann"`
- `id`: The id of the memory. Example: `"mem_abc123"`
- `object`: Always `memory`.
- `thread_id`: The id of the thread in which it was written. Example: `"thread_abc123"`

# MemoryList

- `object`: Always `list`.
- `last_id`: The id of the last entry on this page: the `after` of the next. Example: `"mem_abc123"`

# MemoryDeleted

- `id`: The id of the memory. Example: `"mem_abc123"`
- `object`: Always `memory.deleted`.

# MemoriesDeleted

- `deleted`: How many memories are gone. Example: `1`
- `object`: Always `memory.deleted`.

# GET /v1/memories

- `end_user`: Only memories about this person, by your application's name for them.

# DELETE /v1/memories

- `all`: Delete every memory of the account. Give this or `end_user`.
- `end_user`: Delete what is remembered about this person.

# DELETE /v1/memories/{memory_id}

- `memory_id`: The id of the memory. Example: `"mem_abc123"`

# FileResponse

- `bytes`: Its size in bytes. Example: `48213`
- `created_at`: When it was uploaded, in UTC. Example: `"2027-01-01T08:00:00"`
- `expires_at`: Until when it can be used. `null` for a file that stays. Example: `null`
- `filename`: The name that it was uploaded with. Example: `"handbook.pdf"`
- `id`: The id of the file. Example: `"file_abc123"`
- `object`: Always `file`.
- `purpose`: What it was uploaded for. Example: `"assistants"`
- `status`: Its state.

# FileDeleteResponse

- `id`: The id of the file. Example: `"file_abc123"`
- `object`: Always `file`.

# Body_upload_file_endpoint_v1_uploads_post

- `file`: The file, 500 MB at most by default. Example: `"@handbook.pdf"`
- `purpose`: What it is for: `assistants` for documents and archives, `vision` for pictures. Example: `"assistants"`

# GET /v1/files

- `purpose`: Only files with this purpose.

# GET /v1/files/{file_id}/signed-url

- `as_attachment`: Whether the browser saves the file, whatever its type, and does not show it.
- `expires_in`: How many seconds the link works, 86,400 (a day) at most.
- `use_real_filename`: Whether the saved file gets the name that it was uploaded with.

# StoreCreate

- `config`: Names and values of your own.
- `distance_metric`: How two vectors are compared: `COSINE`, `EUCLID` or `DOT`. Example: `"COSINE"`
- `embedding_model`: The model with which the platform makes the vectors of your documents and searches. Without it you
  bring the vectors yourself. Example: `"microsoft/harrier-oss-v1-0.6b@f9b9dc8d367d443f2479d27aa5d8d2850c0774ee"`
- `name`: The name of the store. Example: `"Handbook"`
- `shared_id`: A name of your choice from which the store's id is made. The same one again answers 409. Example:
  `"handbook-2027"`
- `vector_size`: How many numbers a vector has. With `embedding_model`: 1024. Example: `1024`

# StoreRead

- `collection_name`: The name of its collection in the vector database. Example: `"pdvs_abc123"`
- `config`: Names and values of your own. Example: `{}`
- `distance_metric`: How two vectors are compared: `COSINE`, `EUCLID` or `DOT`. Example: `"COSINE"`
- `embedding_model`: The model that makes the vectors. `null` where you bring them yourself. Example:
  `"microsoft/harrier-oss-v1-0.6b@f9b9dc8d367d443f2479d27aa5d8d2850c0774ee"`
- `file_count`: How many files it holds. Example: `1`
- `id`: The id of the store. Example: `"vect_abc123"`
- `name`: The name of the store. Example: `"Handbook"`
- `object`: Always `vector_store`. Example: `"vector_store"`
- `status`: Its state. Example: `"active"`
- `updated_at`: When it was last changed, in seconds since 1970. Example: `1798790400`
- `vector_size`: How many numbers a vector has. Example: `1024`

# VectorStoreRead

- `collection_name`: The name of its collection in the vector database. Example: `"pdvs_abc123"`
- `config`: Names and values of your own. Example: `{}`
- `distance_metric`: How two vectors are compared: `COSINE`, `EUCLID` or `DOT`. Example: `"COSINE"`
- `file_count`: How many files it holds. Example: `1`
- `id`: The id of the store. Example: `"vect_abc123"`
- `name`: The name of the store. Example: `"Handbook"`
- `object`: Always `vector_store`. Example: `"vector_store"`
- `status`: Its state. Example: `"active"`
- `updated_at`: When it was last changed, in seconds since 1970. Example: `1798790400`
- `vector_size`: How many numbers a vector has. Example: `1024`

# POST /v1/vector-stores

- `owner_id`: For administrators: the account that the store is made for. Without it, yours.

# DELETE /v1/vector-stores/{vector_store_id}

- `permanent`: Whether the store and its vectors are destroyed at once. Otherwise it is hidden, and destroyed after 48
  hours by default.

# GET /v1/vector-stores/admin/by-user

- `owner_id`: The account whose stores you want to see.

# GET /v1/vector-stores/lookup/collection

- `name`: The `collection_name` of the store. Example: `"pdvs_abc123"`

# DELETE /v1/vector-stores/{vector_store_id}/files

- `file_path`: The `file_path` of the file. Example: `"docs/handbook.pdf"`

# NativeAttachmentCreate

- `source_file_id`: The id of an [uploaded file](#upload-a-file) of yours, which the platform reads and searches.
  Example: `"file_abc123"`

# RawAttachmentCreate

- `file_id`: An id of your choice for the record. Example: `"handbook-2027"`
- `file_name`: The name of the file. Example: `"handbook.pdf"`
- `file_path`: Your own path of the file. Example: `"docs/handbook.pdf"`
- `status`: The state that the record begins with.

# AttachmentRead

- `attempt_count`: How many times the platform has tried to read the file. Example: `1`
- `error_message`: Why it failed. Example: `null`
- `file_name`: The name of the file. Example: `"handbook.pdf"`
- `file_path`: The path of the file in the store: of an uploaded file its id, of a record of yours the path that you
  gave. Example: `"file_abc123"`
- `id`: The id of the file in this store. Example: `"vsf_abc123"`
- `indexed_chunk_count`: In how many passages it can be searched. Example: `42`
- `object`: Always `vector_store.file`. Example: `"vector_store.file"`
- `processed_at`: When its state last changed, in seconds since 1970. Example: `1798790430`
- `source_available`: Whether the uploaded file is still there. Example: `true`
- `source_file_id`: The id of the uploaded file. Example: `"file_abc123"`
- `status`: `queued`, `processing`, `completed` or `failed`. Example: `"completed"`
- `meta_data`: Names and values of your own, kept as they are. Example: `{}`

# VectorStoreFileRead

- `error_message`: Why it failed. Example: `null`
- `file_name`: The name of the file. Example: `"handbook.pdf"`
- `file_path`: Your own path of the file. Example: `"docs/handbook.pdf"`
- `id`: The id of the record. Example: `"vsf_abc123"`
- `object`: Always `vector_store.file`. Example: `"vector_store.file"`
- `processed_at`: When its state last changed, in seconds since 1970. Example: `1798790430`
- `status`: Its state. Example: `"completed"`
- `meta_data`: Names and values of your own, kept as they are. Example: `{}`

# VectorStoreFileCreate

- `file_id`: An id of your choice for the record. Example: `"handbook-2027"`
- `file_name`: The name of the file. Example: `"handbook.pdf"`
- `file_path`: Your own path of the file. Example: `"docs/handbook.pdf"`
- `status`: The state that the record begins with.

# VectorStoreFileUpdateStatus

- `error_message`: Why it failed, for `failed`.
- `status`: The new state of the record. Example: `"completed"`

# VectorUpsert

- `file`: A record of the file that the vectors come from, made in the same step.
- `metadata`: Names and values of each text, one object for each. A search can filter by them. Example:
  `[{"page": 4}]`
- `texts`: The texts, one for each vector, 65,536 characters each at most. Example: `["Leave is 25 days a year."]`
- `vector_name`: The name of the vector, for a collection with several.
- `vectors`: The vectors, each as long as the store's `vector_size`. Example: `[[0.12, -0.08, 0.33]]`

# VectorUpsertResult

- `file`: The record of the file, where you gave one. Example: `null`
- `points_inserted`: How many vectors were stored. Example: `1`
- `status`: `success`. Example: `"success"`

# POST /v1/vector-stores/{vector_store_id}/vectors

- `Idempotency-Key`: A text of your choice, 255 characters at most. Send the same one when you repeat the upload, and it
  is stored and counted once. Example: `"handbook-2027-page-3"`

# TextSearch

- `filters`: Only texts whose metadata fits, in the form of a
  [Qdrant filter](https://qdrant.tech/documentation/concepts/filtering/).
- `offset`: How many of the best to skip.
- `query_text`: What you look for, in words. The store needs an `embedding_model`. Example:
  `"How many days of leave do I have?"`
- `score_threshold`: Only hits with this score or more.
- `top_k`: How many hits to give at most.

# VectorSearch

- `filters`: Only texts whose metadata fits, in the form of a
  [Qdrant filter](https://qdrant.tech/documentation/concepts/filtering/).
- `offset`: How many of the best to skip.
- `query_vector`: What you look for, as a vector with the store's `vector_size`. Example: `[0.12, -0.08, 0.33]`
- `score_threshold`: Only hits with this score or more.
- `top_k`: How many hits to give at most.
- `vector_field`: The name of the vector to compare with, for a collection with several.

# VectorHit

- `id`: The id of the passage. Example: `"6f1c0b52-5a0e-4c7e-9d7f-2f6f0a1b9c11"`
- `meta_data`: The same as `metadata`. Example: `{"page": 4}`
- `metadata`: The names and values of the passage. Example: `{"page": 4}`
- `retrieved_at`: When it was found, in seconds since 1970. Example: `1798790400`
- `score`: How near it is to what you look for. Example: `0.83`
- `text`: The passage. Example: `"Leave is 25 days a year."`
- `vector_id`: The same as `id`. Example: `"6f1c0b52-5a0e-4c7e-9d7f-2f6f0a1b9c11"`

# WorkspacePut

- `base`: The branch where the work starts. Without it, the repository's default branch. Example: `"main"`
- `branch`: The name of the work's own branch, 100 characters at most. The deployment's prefix goes before it. Without it
  the branch is named after the thread. Example: `"fix-login"`
- `repository`: The repository to clone, as host, owner and name. Example: `"github.com/acme/shop"`
- `source_file_id`: The id of an uploaded archive of yours to unpack: `.tar`, `.tar.gz`, `.tgz` or `.zip`. Example:
  `null`

# WorkspaceStatus

- `base_commit`: The commit that the work started from. Example: `"9fceb02d0ae598e95dc970b74767f19372d61af8"`
- `branch`: The work's own branch. Example: `"projectdavid/fix-login"`
- `bytes`: The size of all its files. Example: `1284096`
- `expires_at`: When it will be deleted if nobody uses it, in seconds since 1970. Example: `1799049600`
- `files`: How many files it holds. Example: `214`
- `last_used_at`: When it was used last, in seconds since 1970. Example: `1798790400`
- `repository`: The repository that it was cloned from. Example: `"github.com/acme/shop"`
- `session_live`: Whether a Run works in it now. Example: `false`
- `source_sha256`: The SHA-256 digest of the archive that it was made from. Example: `null`
- `state`: `importing`, `ready`, `in_use` while a Run works in it, or `deleting`. Example: `"ready"`

# WorkspaceExport

- `format`: `diff` for the changes as a patch, `archive` for all the files. Example: `"diff"`

# WorkspaceExported

- `file_id`: The id of the new file, which you can [download](#get-a-download-link). Example: `"file_abc123"`

# PullRequestOpen

- `base`: The branch that it goes into. Without it, the repository's default branch. Example: `"main"`
- `body`: The text of the pull request. Example: `"Keeps the cart when a session ends."`
- `draft`: Whether it is opened as a draft.
- `title`: Its title. Example: `"Keep the cart"`

# PullRequestOpened

- `base`: The branch that it goes into. Example: `"main"`
- `created`: Whether it is new. `false` when one from this branch was open already. Example: `true`
- `draft`: Whether it is a draft.
- `head`: The branch with the work. Example: `"projectdavid/fix-login"`
- `number`: Its number in the repository. Example: `42`
- `url`: Its address. Example: `"https://github.com/acme/shop/pull/42"`

# LinkStarted

- `authorize_url`: The address to open in the browser of the person who links the account. Example:
  `"https://github.com/login/oauth/authorize?client_id=Iv1.abc123&state=xyz789"`
- `expires_at`: Until when the link can be finished. Example: `"2027-01-01T08:10:00Z"`

# LinkComplete

- `code`: The `code` that the browser brought back. Example: `"abc123"`
- `state`: The `state` that the browser brought back. Example: `"xyz789"`

# GitLink

- `account_id`: The number of the account at GitHub. Example: `583231`
- `linked_at`: When it was linked. Example: `"2027-01-01T08:00:00Z"`
- `login`: The name of the account. Example: `"octocat"`

# RepositoryList

- `accounts`: The accounts whose repositories are in the list. Example: `["acme"]`
- `complete`: `false` when there are more than the list holds, when a part could not be read, and when nothing of the
  `account` that you named is listed. Example: `true`
- `repositories`: The repositories that you and the platform's GitHub App can both reach.

# RepositoryChoice

- `can_push`: Whether you may push to it. Example: `true`
- `private`: Whether only some people can see it. Example: `true`
- `pushed_at`: When somebody last pushed to it. Example: `"2026-12-30T16:20:00Z"`

# BranchList

- `branch_prefix`: What the deployment puts before the name of a work's own branch. Example: `"projectdavid/"`
- `branches`: The names of the branches: the default one first, then by name. Example: `["main", "develop"]`
- `complete`: `false` when there are more than the list holds. Example: `true`

# GET /v1/git/repositories

- `account`: Only repositories of this GitHub account.

# GET /v1/git/repositories/{owner}/{name}/branches

- `name`: The name of the repository. Example: `"shop"`
- `owner`: The GitHub account that it belongs to. Example: `"acme"`

# NetworkCredential

- `updated_at`: When it was last changed, in UTC. Example: `"2027-01-01T08:00:00Z"`
- `created_at`: When it was stored. Example: `"2027-01-01T08:00:00Z"`
- `header`: The name of the header. Only for the kind `header`.
- `host`: The host that gets it. Example: `"npm.example.com"`
- `kind`: `bearer`, `basic` or `header`. Example: `"bearer"`
- `username`: The user's name. Only for the kind `basic`.

# GET /v1/coding/network-credentials/{host}

- `host`: The host that the credential is for. Example: `"npm.example.com"`

# PUT /v1/coding/network-credentials/{host}

- `header`: The name of the header that carries the secret, for the kind `header`. Example: `"X-Registry-Token"`
- `host`: The host that the credential is for. Example: `"npm.example.com"`
- `kind`: `bearer` for a token in the `Authorization` header, `basic` for a user's name and a password, or `header` for
  a header that you name. Example: `"bearer"`
- `username`: The user's name, for the kind `basic`. Example: `"build"`
- `value`: The secret: 1 to 4,096 visible ASCII characters. It is stored encrypted and never shown again. Example:
  `"the-token-of-the-registry"`

# POST /v1/chat/completions

- `max_completion_tokens`: The most tokens that the model may write. Example: `1024`
- `messages`: The conversation, as OpenAI writes it. Example: `[{"role": "user", "content": "Hello"}]`
- `model`: The name of the [model](#list-models). Example: `"projectdavid/ergo-1.0"`
- `reasoning_effort`: How long the model thinks before it answers, for a model that lists its levels. Example:
  `"medium"`
- `stop`: Up to four texts at which the model stops, for the models that take them. Example: `["END"]`
- `stream`: Whether the answer comes as server-sent events while it is written. Example: `false`
- `stream_options`: `{"include_usage": true}` for a last frame with the counts. Example: `{"include_usage": true}`
- `tool_choice`: `auto`, `none`, `required`, or one function by its name. Example: `"auto"`
- `tools`: The functions that the model may ask for. Your program runs them. Example: `[{"type": "function"}]`

# POST /v1/responses

- `input`: One question, or the conversation as OpenAI's Responses API writes it. Example: `"Hello"`
- `instructions`: What the model is told before the conversation. Example: `"Answer briefly."`
- `max_output_tokens`: The most tokens that the model may write. Example: `1024`
- `model`: The name of the [model](#list-models). Example: `"projectdavid/ergo-1.0"`
- `reasoning`: `{"effort": …}`: how long the model thinks before it answers. Example: `{"effort": "medium"}`
- `stream`: Whether the answer comes as server-sent events while it is written. Example: `false`
- `tool_choice`: `auto`, `none`, `required`, or one function by its name. Example: `"auto"`
- `tools`: The functions that the model may ask for. Your program runs them. Example: `[{"type": "function"}]`

# POST /anthropic/v1/messages

- `max_tokens`: The most tokens that the model may write. Example: `1024`
- `messages`: The conversation, as Anthropic writes it. Example: `[{"role": "user", "content": "Hello"}]`
- `model`: The name of the [model](#list-models). Example: `"projectdavid/ergo-1.0"`
- `output_config`: `{"effort": …}`: how long the model thinks before it answers. Example: `{"effort": "medium"}`
- `stop_sequences`: Up to four texts at which the model stops, for the models that take them. Example: `["END"]`
- `stream`: Whether the answer comes as server-sent events while it is written. Example: `false`
- `system`: What the model is told before the conversation. Example: `"Answer briefly."`
- `thinking`: Whether the model's thinking is shown. Example: `{"type": "adaptive"}`
- `tool_choice`: `auto`, `none`, `any`, or one tool by its name. Example: `{"type": "auto"}`
- `tools`: The functions that the model may ask for. Your program runs them. Example: `[{"name": "get_weather"}]`

# DELETE /v1/coding/network-credentials/{host}

- `host`: The host that the credential is for. Example: `"npm.example.com"`

# CodingCapabilities

- `available`: Whether this deployment can run coding work at all. Example: `true`
- `environments`: The environments that the coding tool can name. Example: `["standard"]`
- `explorers`: Helpers that read a part of the code for the model.
- `git`: Work on repositories.
- `limits`: How much a workspace and a session may use.
- `modes`: The modes that the coding tool can have. Example: `["plan", "build", "approve"]`
- `network`: What the work can reach in the network.

# NetworkCapability

- `credentials`: Sign-ins for private hosts.
- `enabled`: Whether you may give the work a list of hosts. Example: `true`
- `max_hosts`: How many hosts of your own the list can hold. Example: `20`

# CredentialsCapability

- `enabled`: Whether you may store credentials. Example: `true`
- `max`: How many you may store. Example: `5`
- `per_agent`: How many one assistant can use. Example: `8`
- `used`: How many you have stored. Example: `2`

# GitCapability

- `enabled`: Whether you may work on repositories. Example: `true`
- `host`: The host of the repositories. `null` where it is off. Example: `"github.com"`
- `install_url`: Where you give the platform's GitHub App access to your repositories. Example:
  `"https://github.com/apps/example/installations/new"`

# ExplorersCapability

- `enabled`: Whether the model may send out helpers. Example: `true`
- `max`: How many at once. Example: `3`
- `seconds`: How many seconds one has. Example: `600`

# CodingLimits

- `approval_seconds`: How many seconds a step in approve mode waits for your decision. Example: `600`
- `lifetime_seconds`: How many seconds a session lasts at most. Example: `14400`
- `retention_seconds`: How many seconds a workspace is kept after its last use. Example: `259200`
- `sessions_per_owner`: How many sessions you can have at the same time. Example: `2`
- `sessions_total`: How many sessions the deployment can have at the same time. Example: `8`
- `workspace_bytes`: How many bytes a workspace can hold. Example: `1073741824`
- `workspaces_per_owner`: How many workspaces you can have. Example: `10`

# ProviderKeyCreate

- `api_key`: The key that the provider gave you. It is stored encrypted and never shown again. Example:
  `"YOUR_PROVIDER_KEY"`
- `name`: Your name for the key. Example: `"Together"`
- `provider`: `together-ai`, `hyperbolic` or `deepseek`. Example: `"together-ai"`

# ProviderKeyUpdate

- `name`: The new name. Example: `"Together, production"`

# ProviderKeyRead

- `created_at`: When it was added, in UTC. Example: `"2027-01-01T08:00:00"`
- `id`: The id of the key: the `provider_key_id` of a completion. Example: `"pkey_abc123"`
- `name`: Your name for the key. Example: `"Together"`
- `revoked_at`: When you revoked it. Example: `null`
- `provider`: The provider whose key it is. Example: `"together-ai"`

# ApiKeyCreateRequest

- `expires_in_days`: After how many days the key ends. Without it the key has no end. Example: `90`

# ApiKeyCreateResponse

- `details`: What can be read of the key later too.
- `plain_key`: The key itself. This is the only time that it is shown. Example: `"ea_Ab3dE…"`

# ApiKeyDetails

- `created_at`: When it was made, in UTC. Example: `"2027-01-01T08:00:00"`
- `expires_at`: When it ends, in UTC. `null` for a key without an end. Example: `null`
- `is_active`: Whether it works. Example: `true`
- `last_used_at`: When it was used last, in UTC and to five minutes. Example: `"2027-01-01T08:30:00"`
- `prefix`: The first eight characters of the key, which name it and open nothing. Example: `"ea_Ab3dE"`

# ApiKeyListResponse

- `keys`: The keys of the account.

# POST /v1/users/{user_id}/assistants/{assistant_id}

- `user_id`: The id of the account that gets the assistant. Example: `"user_def456"`

# DELETE /v1/users/{user_id}/assistants/{assistant_id}

- `user_id`: The id of the account that loses the assistant. Example: `"user_def456"`

# GET /v1/users/{user_id}/apikeys

- `include_inactive`: Whether keys that no longer work are in the list too.

# POST /v1/users/{user_id}/apikeys

- `read_only`: Whether the key may only read. It begins with `ro_`, and every request that would change something
  answers 403.

# UsageSummary

- `attempt_count`: How many calls of a model there were. Example: `1`
- `coverage_scope`: Only calls that the platform recorded are counted.
- `estimated`: What the platform estimated, where the provider gave no count.
- `group_by`: What the `groups` stand for. Example: `"model"`
- `groups`: The same counts for each provider, model, assistant, thread or day.
- `provider_reported`: What the providers reported.
- `scope`: Your whole account.

# UsageGroup

- `attempt_count`: How many calls of a model there were. Example: `1`
- `estimated`: What the platform estimated, where the provider gave no count.
- `key`: The provider, the model, the id, or the beginning of the day in microseconds since 1970. Example:
  `"together-ai/openai/gpt-oss-120b"`
- `provider_reported`: What the providers reported.

# UsageAttemptPage

- `object`: Always `list`.

# UsageAttempt

- `authority`: Where the counts come from: the provider, an estimate, or nowhere. Example: `"provider_reported"`
- `conflicting_response_ids`: Whether the provider gave the answer more than one id. Its counts are then left out.
- `created_at_us`: When the call was asked for, in microseconds since 1970. Example: `1798790401000000`
- `effective_assistant_id`: The assistant that made the call. Example: `"asst_abc123"`
- `estimator`: How the counts were estimated. Example: `null`
- `execution_actor_id`: Which worker of the Run made the call. Example: `null`
- `execution_epoch_id`: Which [attempt](#list-execution-attempts) at the Run it belongs to. Example:
  `"6b1f0a2c9d8e4f7ab3c5d6e7f8091a2b"`
- `finished_at_us`: When the answer ended, in microseconds since 1970. Example: `1798790412000000`
- `invalid_usage_frames`: How many counts of the provider could not be read. Example: `0`
- `logical_request_id`: The id of the request that the call belongs to. Example: `null`
- `provider`: The provider of the model. Example: `"together"`
- `requested_assistant_id`: The assistant that the Run was made for. Example: `"asst_abc123"`
- `requested_model`: The model that was asked for. Example: `"together-ai/openai/gpt-oss-120b"`
- `root_run_id`: The Run at the head of the work: this one, or the one that gave it a part. `null` where no attempt
  is recorded. Example: `"run_abc123"`
- `started_at_us`: When the answer began, in microseconds since 1970. Example: `1798790401000000`
- `transport_status`: How far the call came. Example: `"completed"`
- `upstream_model`: The model as the provider calls it. Example: `"openai/gpt-oss-120b"`
- `usage_is_final`: Whether the counts are the provider's last word. Example: `true`

# GET /v1/usage

- `assistant_id`: Only calls of this assistant.
- `group_by`: Give the same counts for each of these too. A day begins at midnight UTC.
- `model`: Only calls of this model.
- `provider`: Only calls of this provider.
- `provider_key_id`: Only calls with this provider key.
- `run_id`: Only calls of this Run and of the work that it gave to others.
- `thread_id`: Only calls in this thread.

# GET /v1/usage/attempts

- `after`: The `next_cursor` of the page before.
- `assistant_id`: Only calls of this assistant.
- `model`: Only calls of this model.
- `provider`: Only calls of this provider.
- `provider_key_id`: Only calls with this provider key.
- `run_id`: Only calls of this Run and of the work that it gave to others.
- `thread_id`: Only calls in this thread.

# GET /v1/health

- `check_storage`: Whether the file storage is looked at too.

# GET /v1/models/{model}

- `model`: The name of the model. Example: `"projectdavid/ergo-1.0"`

# UserCreate

- `oauth_provider`: The service where the person signs in, `local` for a password. Example: `"google"`
- `provider_user_id`: The person's id at that service. Example: `null`

# UserUpdate

- `email`: The new email address. Only an administrator can change it.
- `email_verified`: Whether the address is known to belong to the person. Only an administrator can change it.

# UserRead

- `created_at`: When the account was made, in UTC. Example: `"2027-01-01T08:00:00"`
- `id`: The id of the account. Example: `"user_abc123"`
- `oauth_provider`: The service where the person signs in. Example: `"google"`

# AdminProvisionUserRequest

- `external_reference`: The account's id in your own system. The same one again gives the same account. Example:
  `"customer-42"`
- `key_name`: The name of the key. An earlier key with this name ends.

# AdminProvisionUserResponse

- `key`: The new key.
- `keys_revoked`: How many earlier keys with this name ended. Example: `0`
- `user`: The account.
- `user_created`: Whether the account is new. Example: `true`

# ProtectedResourcesResponse

- `assistant_id`: The id that the Playground's assistant of this account has. Example:
  `"asst_playground_5a2e084061eae2209d14bb47650ce453f9b053745e55d047"`
- `assistant_state`: `protected`, `missing`, or `conflict` when something else has its id. Example: `"protected"`
- `key_state`: `protected`, `unprotected`, `inactive`, `missing` or `conflict`. Example: `"protected"`
- `other_protected_assistants`: How many other assistants of the account are protected. Example: `0`
- `other_protected_keys`: How many other keys of the account are protected and work. Example: `0`

# ServiceKeys

- `keys`: The prefixes of the account's protected keys that work. Example: `["ea_Ab3dE"]`

# AccountAccess

- `account`: `present`, `administrator`, `deleting`, `deleted` or `unknown`. Example: `"present"`
- `keys`: The prefixes of its keys that work. Example: `["ea_Ab3dE"]`

# AccessClosed

- `keys`: The prefixes of the keys that this turned off. Keep them: opening the account takes them. Example:
  `["ea_Ab3dE"]`
- `runs_cancelled`: How many Runs were cancelled. Example: `0`

# AccessKeys

- `keys`: The prefixes that closing the account answered. Example: `["ea_Ab3dE"]`

# AccessOpened

- `keys`: The prefixes of those keys that work now. Example: `["ea_Ab3dE"]`

# GET /v1/admin/users/{target_user_id}/protected-resources

- `key_prefix`: The prefix of the key to look at. Example: `"ea_Ab3dE"`

# PlatformCapacity

- `coding_tasks`: The coding tasks that had a session in the last day.
- `machine`: The machine that the API runs on, with the disk that holds the containers. `null` where it can't be read.
- `read_at`: When these numbers were read, in seconds since 1970. Example: `1798848000`
- `sandbox`: The service in which code runs. `null` when it does not answer.

# MachineCapacity

- `disk`: The disk, counted as `df` counts it.
- `memory`: The memory.
- `processors`: The processors.

# DiskCapacity

- `free_bytes`: How many bytes can still be written. Example: `64424509440`
- `free_inodes`: How many files can still be made. Example: `12400000`
- `used_bytes`: How many bytes are taken. Example: `35433480192`
- `used_inodes`: How many files there are. Example: `650000`

# MemoryCapacity

- `available_bytes`: How much a new program can have. Example: `7194070220`
- `swap_free_bytes`: How much of the swap is free. Example: `0`
- `swap_total_bytes`: How much swap there is. Example: `0`
- `total_bytes`: How much there is. Example: `16374562816`

# ProcessorCapacity

- `busy_seconds`: How long the processors worked since the machine started, all of them together. Example: `181440.5`
- `count`: How many there are. Example: `2`
- `idle_seconds`: How long they had nothing to do. Example: `3447360.0`
- `stolen_seconds`: How long they waited for the machine below a virtual one. Example: `363.2`

# SandboxCapacity

- `coding`: The sessions of coding agents. `null` while the service starts.
- `executions`: How many programs of the Code Interpreter run now. Example: `1`
- `shells`: How many computer shells are open now. Example: `0`

# CodingTasks

- `by_status`: How many of them have which status now. The explorers that a task sends are part of it. Example:
  `{"completed": 31, "failed": 2, "cancelled": 4, "in_progress": 1}`
- `since`: When that day began, in seconds since 1970. Example: `1798761600`

# CodingCapacity

- `limits`: What the operator allows. `null` where a setting is not valid.
- `refused`: How many Runs were turned away since `started_at`, by the reason. A Run that asks again counts once.
- `sessions`: The sessions, each a sandbox of its own.
- `started_at`: When the service started, in seconds since 1970. The counts began then. Example: `1798761600`
- `state`: `ready`, or `unavailable` where no session can start. Example: `"ready"`
- `workspaces`: The workspaces that are kept.

# CodingCapacityLimits

- `idle_seconds`: How many seconds a session waits for its next call. Example: `600`
- `lifetime_seconds`: How many seconds a session lasts at most. Example: `14400`
- `retention_seconds`: How many seconds a workspace is kept after its last use. Example: `259200`
- `session_cpus`: How many processors one session can use. Example: `2`
- `session_memory_bytes`: How many bytes of memory one session can use. Example: `2147483648`
- `sessions_per_owner`: How many Runs of one account can have a session at the same time. Example: `2`
- `sessions_total`: How many sessions there can be at the same time. Example: `8`
- `workspace_bytes`: How many bytes a workspace can hold. Example: `1073741824`
- `workspaces_per_owner`: How many workspaces one account can have. Example: `10`

# CodingSessions

- `closed`: How many sessions have ended, by the reason. Example: `{"idle": 2, "run_ended": 39}`
- `live`: How many there are now. Example: `1`
- `opened`: How many have started. Example: `42`
- `seconds_at`: For how many seconds there were so many sessions at the same time. Two answers together say how long the
  sandbox was full between them, and how full it was at most. Example: `{"0": 84000.0, "1": 2100.5, "2": 300.0}`
- `start_seconds`: How long the last sessions took from their first call until they were ready, the newest last, 200 at
  most. Example: `[0.84, 0.79]`

# CodingRefusals

- `failed`: The session did not start. Example: `0`
- `owner`: The account had as many sessions as it can have. Example: `1`
- `total`: The sandbox had as many as it can have. Example: `0`
- `workspaces`: The account had as many workspaces as it can have. Example: `0`

# CodingWorkspacesKept

- `bytes`: How many bytes they held when each was last used. Example: `734003200`
- `count`: How many there are. Example: `12`
- `most_per_owner`: How many the account has that has the most. Example: `4`
- `owners`: How many accounts have one. Example: `5`
- `removed`: How many were removed since `started_at`, because their time had ended. Example: `7`

# WebReadRequest

- `force_refresh`: Whether the page is fetched again, although it was read a moment ago.
- `url`: The address of the page. Example: `"https://example.com/article"`

# WebScrollRequest

- `page`: Which part of the page to give, counted from 0. Example: `1`
- `url`: The address of the page, which was read before. Example: `"https://example.com/article"`

# WebSearchRequest

- `query`: The words to look for. Example: `"opening hours"`
- `url`: The address of the page, which was read before. Example: `"https://example.com/article"`

# SerpSearchRequest

- `count`: How many results to give at most.
- `engines`: The names of the search engines to ask. Without them, the deployment's own choice.
- `query`: What to look for. Example: `"new rules 2026"`

# ScratchpadAppendRequest

- `note`: The note to add. Example: `"The Louvre is closed on Tuesdays."`

# ScratchpadUpdateRequest

- `content`: The new text. Example: `"1. Find three museums\n2. Compare opening hours"`

# PlaygroundBootstrapRequest

- `kind`: Which of the two assistants: the one for chat or the one for coding.

# GET /v1/computer/session

- `room_id`: The id of the thread whose computer you want to see. Example: `"thread_abc123"`

# GET /v1/sandbox-billing/{session_id}

- `session_id`: The id of the session. Example: `"5b3c1d0e9f8a4b7c8d6e5f4a3b2c1d0e"`

# GET /v1/tool-invocations/{attempt_id}

- `attempt_id`: The id of the attempt. Example: `"5b3c1d0e9f8a4b7c8d6e5f4a3b2c1d0e"`

# HTTPValidationError

- `detail`: What is wrong, one entry for each field.

# ValidationError

- `ctx`: Not used. Example: `null`
- `input`: Not used: an answer never repeats what you sent. Example: `null`
- `loc`: Where it is wrong: `body`, `query` or `path`, and the name of the field. Example: `["body", "model"]`
- `msg`: What is wrong. Example: `"Field required"`
- `type`: The kind of the mistake. Example: `"missing"`

# GET /v1/vector-stores/{vector_store_id}/files/{file_id}

- `file_id`: The id of the file in this store. Example: `"vsf_abc123"`

# DELETE /v1/vector-stores/{vector_store_id}/files/{file_id}

- `file_id`: The id of the file in this store. Example: `"vsf_abc123"`

# PATCH /v1/vector-stores/{vector_store_id}/files/{file_id}

- `file_id`: The id of the file in this store. Example: `"vsf_abc123"`
