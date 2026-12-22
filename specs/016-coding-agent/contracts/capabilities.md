# Contract: what a deployment offers for coding (task T085)

Built on 2026-12-21 (tasks T085; research D92, E63). A client that builds forms for the coding
agent (a console, an editor, a CLI) has had to guess which parts of the coding tool a deployment
has switched on for its user: network, credentials, git, explorers, and how many of each. A guess
that is wrong is found when the declaration is refused. `GET /v1/coding/capabilities` says it
first, in one read-only answer about the caller alone, from the operator's settings as they are
now. Its rule is INV-COD-32 of the context `coding` ([invariants.md](invariants.md)); INV-COD-01,
INV-COD-14, INV-COD-19, INV-COD-28 and INV-COD-29 are restated. Sessions and their limits:
[workspace-session.md](workspace-session.md). The declaration itself: [coding-tools.md](coding-tools.md).

## 1. The route

| Route (Core API, the caller's own key) | Body | Answer |
|---|---|---|
| `GET /v1/coding/capabilities` | none | 200 and the document below; 401 without a valid key |

Any valid key may read it, a read-only key included: nothing is written. It answers for the owner
of the key and for no one else, and it reads the operator's settings at the time of the request,
so a client reads it again when a form is opened rather than keeping it.

## 2. The answer

Every field is always present, so a client never guesses.

```json
{
  "available": true,
  "modes": ["plan", "build", "approve"],
  "environments": ["standard"],
  "network": {
    "enabled": true,
    "max_hosts": 20,
    "credentials": {"enabled": true, "max": 5, "used": 2, "per_agent": 8}
  },
  "git": {"enabled": true, "host": "github.com", "install_url": "https://github.com/apps/<slug>/installations/new"},
  "explorers": {"enabled": true, "max": 3, "seconds": 600},
  "limits": {
    "sessions_per_owner": 2,
    "sessions_total": 8,
    "workspaces_per_owner": 10,
    "workspace_bytes": 1073741824,
    "retention_seconds": 259200,
    "lifetime_seconds": 14400,
    "approval_seconds": 600
  }
}
```

| Field | Meaning | The rule that decides it |
|---|---|---|
| `available` | Core can reach a sandbox service: its address and the service key are set. Where it is false every workspace route and every coding call is refused (503) | `coding_workspaces.configured` |
| `modes` | the modes that a declaration may name | `coding_tool.MODES` (INV-COD-01) |
| `environments` | the environments that the operator defined and that a declaration may name; an empty list where the operator keeps the coding tool off (workspace-session.md, section 5), and Core then refuses every declaration | `coding_tool.environment_names` |
| `network.enabled` | a declaration of the allow-list level is accepted for this owner: the operator's switch is on and the owner is permitted and not denied | `egress.policy.owner_permitted` (INV-COD-14) |
| `network.max_hosts` | how many hosts of their own an owner may add to the list; 0 where the network is off for them | `CODING_EGRESS_MAX_OWNER_HOSTS` |
| `network.credentials.enabled` | the network is on for them and the operator's number of credentials is above 0 | `CODING_EGRESS_CREDENTIALS` (INV-COD-29) |
| `network.credentials.max` | how many network credentials the owner may store | the same setting; 0 where they are off |
| `network.credentials.used` | how many the caller holds now, counted from their rows (never read or decrypted); it can exceed `max` after the operator lowers the number | `coding_credentials.stored_count` |
| `network.credentials.per_agent` | how many hosts with a credential one declaration may name; 0 where they are off | `egress.credentials.MAX_DECLARED` |
| `git.enabled` | a declaration of git `fetch` or `push` is accepted for this owner | `coding_git.owner_permitted` (INV-COD-19) |
| `git.host` | the git host that the operator serves; null where git is off for the owner | `CODING_GIT_GITHUB_URL` |
| `git.install_url` | where the owner installs the operator's GitHub App on their repositories; given only for github.com and only where git is on for the owner, else null (the address of another kind of host depends on the host, and the operator tells their owners) | `coding_capabilities.install_url` |
| `explorers.enabled`, `explorers.max` | explorer sub-runs are accepted, and how many a call may start | `coding_explore.explorers` (INV-COD-28) |
| `explorers.seconds` | the time that an explorer has | `CODING_EXPLORER_SECONDS` |
| `limits.*` | the limits that a session and a workspace have (INV-COD-33), read by the names and with the defaults that the sandbox service reads them: a setting that is no positive whole number, with which the sandbox refuses to start, shows as its default | [workspace-session.md](workspace-session.md), section 6 |
| `limits.approval_seconds` | how long an approve-mode call waits for the owner's decision, held between 10 and 3,600 | `CODING_APPROVAL_SECONDS` |

The invariant's test proves each answer against the rule behind it, with the real rules: a switch
that the answer says is on is a declaration that Core accepts for that owner, a switch that it
says is off is one that Core refuses, and each number is the bound at which Core refuses. A
setting that changes one changes the other.

## 3. What the answer never holds

No secret, no value of a credential, no private origin of the operator, no address of the sandbox
or of the proxies, no host that another owner added and nothing of another owner's: the answer is
made from the caller's id and the operator's settings only. The one address in it is the GitHub
App's installation page on github.com (`install_url`); the App's slug is public, the key and the
client secret are not read here.

## 4. Clients

The SDK reads it with `client.coding_capabilities.retrieve()`, which returns the document as a
dictionary and raises the SDK's usual errors. A console shows a form's options from it, and
asks Core's own refusal for anything else: the answer is a hint that is true when it is read, and
a declaration is still checked when it is saved and again when the Run starts.
