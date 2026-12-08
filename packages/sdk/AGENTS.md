# Project David - SDK Engineering Instructions

## Canonical Governance

Before commencing work, retrieve, read and adhere to the
following organisation-wide policies.

### Agent Governance

gh api repos/project-david-ai/.github-private/contents/AGENTS.md --jq '.content | @base64d'

### Engineering and Design Philosophy

gh api repos/project-david-ai/.github-private/contents/docs/DESIGN_PHILOSOPHY.md --jq '.content | @base64d'

### Engineering Workflow

gh api repos/project-david-ai/.github-private/contents/docs/ENGINEERING_WORKFLOW.md --jq '.content | @base64d'

These documents are authoritative.

If any required policy cannot be accessed, notify the
maintainer before commencing implementation.

## Project Board

https://github.com/orgs/project-david-ai/projects/1

Retrieve current project state:

gh project item-list 1 --owner project-david-ai --limit 100 --format json

- Consult the board before commencing implementation.
- Respect work item ownership and dependencies.
- Work only on authorised objectives.
- Contribute justified proposals to the Backlog.
- Do not independently authorise additional work.
- Record implementation and verification evidence.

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

Mission stated.
Mission met.
Report to the maintainer.
