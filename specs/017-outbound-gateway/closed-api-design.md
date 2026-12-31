# A closed API: design

**Status**: design only (User Story 6, T024). Nothing here is built, and no client needs it yet.
The decisions at the end are the maintainer's before any of it is.

## What it buys

The agent egress plane keeps what a model chooses (web reads, searches, MCP calls) on a checked
path. The API process itself still has a route to the internet, for the destinations that the
operator configured, so a compromised or tricked API process can reach any host
([agent-egress.md](contracts/agent-egress.md), "A compromised API process"). A closed API has no
such route: what it cannot name, it cannot reach.

## What the API reaches today

| Destination | Named by | Where it is |
|---|---|---|
| database, Redis, Qdrant, sandbox, router, ingestion worker | `DATABASE_URL`, `REDIS_URL`, `QDRANT_URL`, `SANDBOX_SERVER_URL`, `INGESTION_QUERY_URL` | the stack |
| model hosts | `BEDROCK_BASE_URL`, `TOGETHER_BASE_URL`, `HYPERBOLIC_BASE_URL`, `DEEPSEEK_BASE_URL` | the internet |
| local model servers | `OLLAMA_BASE_URL`, `VLLM_BASE_URL` | the stack or an operator's private host |
| billing and storage bridges | the bridge URL settings | the operator's private network or the internet |
| file storage | the S3 endpoint and region, or `SMBCLIENT_SERVER` | the internet, or the stack |
| git host | the git settings | the internet |
| pages, searches, MCP servers, icons | chosen by a Run | already through the agent egress plane |

## The change

1. **Networks.** The API joins internal networks only: one for the stack's services and one for the
   planes. It publishes no port; the web server and the router join the stack's network and one that
   reaches the outside, and they alone take requests in.
2. **An operator plane.** A plane of its own built from the shared proxy core of the three planes
   (INV-GWY), with its own socket, rules and log. It accepts `CONNECT` only, resolves names itself,
   and opens TLS end to end. Its allowlist is derived at start from the settings above, plus
   `OPERATOR_EGRESS_ALLOW` for a destination that no setting names. A private address is refused
   unless its origin is listed as private. The log holds host, port, bytes and outcome, never a
   path or a header.
3. **Clients take it explicitly.** Several clients (the billing bridges, the git host and the
   ingestion query client among them) are built with `trust_env=False`, so a proxy variable would
   be ignored. Each outbound client takes the plane's transport, as the web and MCP clients take
   the agent egress plane's, and a test fails on a new client that is built without one. The S3
   client is configured with the plane; Samba stays on a network of the stack.
4. **No download at run time.** Already so: the one place that loads tokenizer files
   (`utilities/conversation_truncator.py`) takes local files only and estimates without them. The
   module that could have downloaded them, `utilities/count_tokens.py`, had no user and was removed
   on 2026-12-30 (001: T230).

## How it would be proved

- A test over every shipped compose file: the API is on internal networks only and publishes no
  port.
- A real-image check: from the API container a direct connection to a public address and to a
  public name fails, each configured destination answers through the plane, and an unlisted host is
  refused by the plane and recorded.
- Required mutants for the allowlist, the private-address refusal and each client's transport.

## Deployments with a compose file of their own

As for the agent egress plane ([plan](plan.md), "Migration plan"): the operator adds the plane and
the networks before upgrading, or keeps the API's route until they do. The check at start says
which of the two a deployment has.

## Decisions for the maintainer

1. A fourth plane (recommended: its rules and record stay apart from what a model chose) or a second
   rule set in the agent egress plane.
2. An allowlist derived from the settings with additions (recommended), or one written by hand.
3. Whether closed is the default for a new installation once the image and the compose files can do
   it (recommended: yes), with the open route as an acknowledged setting.
