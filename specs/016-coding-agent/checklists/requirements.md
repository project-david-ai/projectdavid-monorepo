# Specification Quality Checklist: Coding agent

**Purpose**: Validate the completeness and quality of this design before any phase of it is built

**Created**: 2026-12-17

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author against the code on `dev` at `cb63f42`. This is a design: nothing
in it is built, and its rules are proposals ([contracts/proposed-invariants.md](../contracts/proposed-invariants.md)).

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete. `[ ]` marks what waits for the maintainer
or for a later phase.

## Content quality

- [x] CHK001 Requirements state outcomes for owners, operators and the maintainer (a key that works with the agents owners already use, a session that cannot outlive its attempt, a long Run that keeps its task), not implementation steps
- [x] CHK002 Every user story has a priority, a phase, a planned independent test and acceptance scenarios
- [x] CHK003 Mandatory sections (scenarios, requirements, success criteria) are complete
- [x] CHK004 Assumptions say what was not verified: a session's start-up, memory and density; the provider's handling of `stop` and of an over-long input; the windows of four managed models; SWE-bench instance images as environments

## Requirement completeness

- [x] CHK005 Every functional requirement names the proposed rule that makes it testable, or says why none does (FR-009, FR-021, FR-026)
- [x] CHK006 No `[NEEDS CLARIFICATION]` markers remain; what is open is the maintainer's items M1 to M13, each with a proposed answer, none of which blocks phase 1
- [x] CHK007 Each phase is useful on its own, and its dependencies are stated (plan.md, tasks.md)
- [x] CHK008 Every fact about the code has a command that reproduces it on `dev`; every outside fact names its source and the date it was read (research.md, sections 2 and 3)
- [x] CHK009 Licences are checked: the OpenHands SDK, OpenCode and SWE-bench are MIT, the OpenHands application is MIT apart from its `enterprise/` directory (nothing taken from it), and the Claude Agent SDK is under commercial terms, so only its patterns are borrowed
- [x] CHK010 What is out of scope is named (approve mode, sub-runs, steering, network for sessions, other APIs, tenant provider keys on the route, condensation for ordinary Runs)

## Testability and traceability

- [x] CHK011 Every proposed invariant has a planned proof and example required mutants
- [x] CHK012 The proposed ids are marked as proposals; the catalogue, the tests and the kill list are untouched, and the registry test passes unchanged
- [ ] CHK013 The amendment of principle IX and its version are accepted (research M7); the maintainer decides before phase 2
- [ ] CHK014 The proposed defaults (session limits, retention, condensation thresholds, completions in flight) are confirmed by measurement in phases 1 to 3
- [x] CHK015 Ordinary chat and every existing route are unchanged by design (FR-001, FR-010, FR-025), and each phase's success criteria require the existing suites to pass

## Safety of the text

- [x] CHK016 No credential, personal name, production configuration or exploit-level recipe appears in the documents
- [x] CHK017 Nothing from the private portal repositories or the private governance repository is copied here; the billing service is described only by the contract that Core's public code calls
- [x] CHK018 The design adds no table, column or Run status, and gives generated code no network
