# Project David - Common Engineering Instructions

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

## Common Architecture

Common provides shared contracts and foundational
components consumed across the Project David estate.

Changes to Common may have consequences beyond the
repository in which they originate.

- Maintain clear and predictable shared contracts.
- Keep shared components independent of application logic.
- Avoid circular dependencies.
- Avoid unnecessary dependencies and abstractions.
- Maintain a single authoritative definition of shared contracts.
- Do not turn Common into a repository for miscellaneous code.
- Preserve established naming and typing conventions.
- Treat UX, DX and AX as equally important engineering concerns.

## Schema and Contract Discipline

- Treat shared schemas as public contractual boundaries.
- Preserve backward compatibility.
- Never introduce breaking changes without explicit approval.
- Preserve canonical resource identifiers.
- Maintain consistent field names and types.
- Preserve established validation and serialisation behaviour.
- Define optionality and default values explicitly.
- Avoid ambiguous or undocumented schema behaviour.
- Never weaken validation merely to satisfy a downstream test.
- Maintain compatibility with supported downstream consumers.

## Cross-Repository Dependency Discipline

Before modifying shared contracts, identify affected
downstream consumers and assess compatibility.

- Verify actual dependency relationships.
- Assess the impact of schema and interface changes.
- Coordinate changes across affected repositories.
- Establish the required release and integration order.
- Verify published dependency availability before changing pins.
- Never assume downstream consumers have adopted a new release.
- Distinguish editable development installations from
  published package versions.
- Avoid unnecessary coordinated releases.
- Document material compatibility risks.

## Security

- Preserve established validation and security contracts.
- Never expose credentials or sensitive configuration.
- Avoid introducing privileged application behaviour into
  shared foundational components.
- Never weaken security controls merely to pass tests.

## Common Verification

For implementation changes, run applicable lint, static
analysis and regression tests.

- Verify shared schemas and public contracts.
- Verify validation and serialisation behaviour.
- Verify backward compatibility.
- Verify boundary conditions and rejection behaviour.
- Verify integration with affected downstream consumers.
- Verify package installation and import behaviour.
- Never confuse successful imports with contract compatibility.
- Never introduce test suppressions to obtain passing checks.

## Package and Release Discipline

- Follow established semantic versioning conventions.
- Preserve public package and dependency contracts.
- Coordinate breaking changes with downstream consumers.
- Respect automated package publication workflows.
- Never manually publish packages to circumvent governance.
- Never expose PyPI publication credentials.
- Do not modify package metadata outside the authorised scope.

## Scope Discipline

Mission stated.
Mission met.
Report to the maintainer.
