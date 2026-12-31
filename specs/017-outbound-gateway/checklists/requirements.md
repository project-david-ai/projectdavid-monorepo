# Specification Quality Checklist: Outbound gateway

**Purpose**: Validate the completeness and quality of this design before it is built

**Created**: 2026-12-20

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code at `775cad8` (the head of the pull request of
spec 016's phases 2c and 3; `dev` at `8014be0` for the rest), when the design was proposed and its
rules were proposals ([contracts/proposed-invariants.md](../contracts/proposed-invariants.md)). The
design was approved and built since: [spec.md](../spec.md), status.

**Review Ownership**: A maintainer confirms each item when reviewing the design.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete. `[ ]` marks what waits for the
maintainer or for the build.

## Content quality

- [x] CHK001 Requirements state outcomes (a connection that a tenant or a model chooses cannot reach the platform's own services even when Core's check fails; the browser and SearxNG reach nothing of the platform but the API; an operator knows what to change), not implementation steps
- [x] CHK002 Every user story has a priority, a planned independent test and acceptance scenarios (the later story, US6, is design only and says so)
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete

## The question asked

- [x] CHK004 The question "one common outbound agent gateway module, like AgentCore Gateway?" is answered with a recommendation (one core and one set of rules, three planes), its reasons (credential custody, client trust, blast radius, failure isolation, independent switches) and how AgentCore and Claude Code's cloud sessions split the same work (research D1, O1 to O4)
- [x] CHK005 The alternatives are recorded with why each was not chosen: one process, a plane per destination type, Core's policy alone, firewall rules in the API, a plane that resolves names for Core, a third-party gateway, an MCP-aware plane now, internal networks without a plane (research, section 9)

## Requirement completeness

- [x] CHK006 Every functional requirement names the proposed rule that makes it testable, or says why none does (FR-011 the deployment tool's own tests, FR-013 the migration plan, FR-014 the existing suites)
- [x] CHK007 No `[NEEDS CLARIFICATION]` markers remain; the open choices are M1 to M7, each with a proposed answer, none blocking the review
- [x] CHK008 Every fact about the code has a command that reproduces it; every outside fact names its source and the date it was read (research.md, sections 2 and 3)
- [x] CHK009 What stays outside the plane is named with its reason: the operator's own destinations (`INV-AUT-05`), tool authority (principle XI), TLS termination and credential injection for Core's own connections (spec, Out of scope; research D17)

## Testability and traceability

- [x] CHK010 Every proposed invariant has planned proofs and example required mutants, and every proposed gap names its severity and the invariants it weakens
- [x] CHK011 The proposed ids are marked as proposals; the catalogue, the tests and the kill list are untouched, and the registry test passes unchanged
- [ ] CHK012 The bounds' defaults and the cost of the tunnel are confirmed by measurement (research, section 10; M4): measured on the build machine on 2026-12-20; the measurement on a release host with public pages, which SC-005 asks for, is open
- [x] CHK013 Ordinary chat, every route's status codes, the SDK and the coding proxies' behaviour are unchanged by design (FR-012, FR-014); refusals keep today's classes and texts but one new text for a bound

## Safety of the text

- [x] CHK014 No credential, personal name, production configuration or exploit-level recipe appears in the documents; SearxNG's fixed key is named as a fact, not repeated
- [x] CHK015 Nothing from the private portal repositories or the private governance repository is copied here
- [x] CHK016 The constitution change is stated in its words with its version kind (MINOR: a requirement added, none weakened) and its invariants line (plan.md)

## Deployments

- [x] CHK017 Every compose file and generator that the repository ships changes together, and a suite check finds them by itself (contracts/network-placement.md, section 5)
- [x] CHK018 A deployment that runs a compose file of its own has a migration plan: the exact change, read-only checks where the stack serves, the rollback and the credential to rotate (plan.md)
- [x] CHK019 The governed deployment tool's constraint (one pin per service, no other change) is found and answered (research E15, D15; tasks T015)
- [x] CHK020 The maintainer decides M1 (fail closed by default) before the build, since it decides what an upgrade without the plane does (approved as proposed on 2026-12-20: research, section 11)
