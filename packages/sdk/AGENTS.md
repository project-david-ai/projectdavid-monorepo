# Project David - SDK Engineering Instructions

## Governance

The organisation's governance is kept in a private repository, `project-david-ai/.github-private`:
the agent rules for the project board, the engineering workflow, and the engineering and design
philosophy. Those documents are authoritative and are not copied into this repository. This
section says in short what they require of work here, so that a session that cannot read them
still follows them.

If you can read the private repository, read the three documents before commencing work (they are
`AGENTS.md`, `docs/ENGINEERING_WORKFLOW.md` and `docs/DESIGN_PHILOSOPHY.md`, for example with
`gh api repos/project-david-ai/.github-private/contents/<path> --jq '.content | @base64d'`); where
they differ from this file, they win. If you cannot read them, say so to the maintainer in your
first message and carry on under this summary unless you are told to wait.

### The project board

The board is https://github.com/orgs/project-david-ai/projects/1
(`gh project item-list 1 --owner project-david-ai --limit 100 --format json` reads it with a token
that has the project scope).

- It decides what is planned. Look at it before commencing implementation, respect the owner,
  priority and dependencies of an item, and work only on an objective that a maintainer has
  authorised. Do not widen an authorised objective and do not start work that nobody asked for.
- Never move an item to Done before its acceptance has been verified. Never print or commit a
  credential of the GitHub CLI.
- You may propose work. Draft items in Backlog for defects, technical debt, architectural
  proposals, dependencies, risks and findings, each with a title, the problem, the justification and
  proposed acceptance criteria. Look for a duplicate first, keep observations apart from confirmed
  defects, and leave the item in Backlog. Never promote an item to Ready or In Progress:
  maintainers decide the priority, the assignment, whether to implement it and whether the work is
  accepted.
- Record on the item what you implemented and how you verified it.

### The workflow

Work is done on a feature branch from `dev`, in a pull request into `dev`, validated by CI and
reviewed by a person before it is merged into `dev`. After that, automation takes over: static
analysis and tests, staging images, the promotion pull request from `dev` to `main`, release
versions, production images and the platform's image pins. A successful staging build is not
authority to release; promoting to `main` is a maintainer's decision. The credentials for staging,
production and automation are managed apart from ordinary engineering access, so neither an
engineer nor an agent needs or asks for them.

### Principles

Prefer the simplest design that solves the demonstrated problem, and reuse what exists. Diagnose
root causes instead of masking symptoms, preserve existing behaviour and backward compatibility
where practical, and verify behaviour before declaring success. Treat security, reliability and
maintainability as requirements. Keep interfaces predictable and errors actionable, for people and
for agents alike. Keep to the authorised scope: note unrelated discoveries on the board as drafts,
and raise any material security or data-integrity risk with the maintainer.

## Pull Request Governance

- Follow the canonical engineering workflow.
- Inspect the working tree before changing branches.
- Preserve existing uncommitted work.
- Use isolated worktrees when necessary.
- Create appropriately named feature branches from dev.
- Keep each branch and pull request scoped to its objective.
- Verify branch ancestry before opening a pull request.
- Stage only explicitly intended files.
- Run applicable regression tests before submission.
- Open implementation pull requests against dev.
- Request the appropriate human reviewer.
- Respect required CI checks and branch protection rules.
- Never approve your own contribution.
- Never bypass required peer review.
- Never merge without explicit authorisation.
- Never force-push protected branches.
- Never dismiss legitimate CI failures to obtain a merge.
- Follow established release automation.
- Never circumvent production deployment governance.

Inspect actual repository rulesets and required checks
rather than assuming that all repositories are identical.

## SDK Design Philosophy

Resend is a primary benchmark for developer experience.

Sophisticated infrastructure must be accessible through
simple, predictable and intuitive public interfaces.

- Complexity hidden by simplicity.
- Minimise integration friction.
- Prefer intuitive interfaces over explanatory documentation.
- Provide sensible defaults.
- Maintain consistent naming and method signatures.
- Avoid unnecessary configuration requirements.
- Avoid exposing internal implementation details.
- Treat UX, DX and AX as equally important concerns.
- Introduce abstractions only when they solve real problems.

## Public API Discipline

- Treat public SDK interfaces as contractual boundaries.
- Preserve backward compatibility.
- Never introduce breaking changes without explicit approval.
- Maintain consistent resource and method naming.
- Preserve typed interfaces and return contracts.
- Keep resource operations discoverable and predictable.
- Maintain synchronous and asynchronous client parity.
- Avoid divergent behaviour between equivalent clients.
- Preserve canonical Core resource identifiers.
- Do not introduce undocumented or implicit behaviour.
- Verify SDK behaviour against supported Core API contracts.

## Streaming and Resource Management

- Preserve established streaming event contracts.
- Maintain event ordering and resource associations.
- Preserve cancellation and timeout behaviour.
- Ensure deterministic resource cleanup.
- Avoid unnecessary buffering and payload duplication.
- Handle connection failures predictably.
- Never silently discard meaningful events or errors.

## Security

- Never expose API keys or authentication credentials.
- Never include credentials in logs or exceptions.
- Preserve established authentication contracts.
- Validate untrusted input at appropriate boundaries.
- Maintain secure defaults.
- Never weaken security controls to satisfy a test.

## SDK Verification

For implementation changes, run applicable lint, typing
and regression checks.

- Verify public interfaces as well as internal behaviour.
- Verify synchronous and asynchronous parity.
- Verify streaming and cancellation where affected.
- Verify error handling and recovery paths.
- Verify compatibility with supported Core API versions.
- Maintain appropriate integration and regression coverage.
- Never confuse successful compilation with successful operation.
- Never introduce test suppressions to obtain passing checks.

## Package and Release Discipline

- Follow established semantic versioning conventions.
- Preserve package installation and dependency contracts.
- Verify dependency availability before changing version pins.
- Respect automated package publication workflows.
- Never manually publish packages to circumvent release governance.
- Never expose PyPI publication credentials.
- Do not introduce speculative dependencies.
- Do not change package metadata outside the authorised scope.

## Scope Discipline

Pursue the authorised objective until its acceptance criteria are met, then report to the
maintainer. Do not add features, refactor unrelated code or build infrastructure that nobody asked
for.
