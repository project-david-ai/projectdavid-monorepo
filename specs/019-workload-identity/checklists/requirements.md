# Specification Quality Checklist: Workload identity and metadata isolation

**Purpose**: Validate the completeness and quality of this specification before it is used to plan
further work

**Created**: 2026-12-30

**Feature**: [spec.md](../spec.md)

**Note**: Reviewed by the author of this list against the code on `dev` at 4607329. The spec was
written with the build on 2026-12-26, without a checklist.

**Review Ownership**: A maintainer confirms each item when reviewing the pull request.

**Marker Semantics**: `[x]` means the criterion has been reviewed and satisfied for requirements
quality. It does not mean implementation work is complete. `[ ]` marks what waits for something that
this repository cannot show.

## Content quality

- [x] CHK001 The problem is stated before the solution: every container that reaches the metadata service holds the host's rights, and an address is not an identity
- [x] CHK002 Requirements state outcomes (which container gets which rights, what no container reaches, what an erasure may report), not implementation steps
- [x] CHK003 Every user story has a priority and an acceptance that can be tried; the stories' tests are the catalogue's and the lab run of the quickstart
- [x] CHK004 Mandatory sections (scenarios, requirements, success criteria) are complete

## Requirement completeness

- [x] CHK005 Every functional requirement is covered by an invariant (FR-001 to FR-003 by INV-WLD-01, FR-004 and FR-014 by INV-WLD-02, FR-005 and FR-006 by INV-WLD-04 and INV-WLD-05, FR-007, FR-010 and FR-013 by INV-WLD-03 and INV-WLD-06, FR-009 by INV-WLD-06, FR-012 by INV-WLD-07), or says who checks it (FR-008 the release workflow and the preflight, FR-011 the review of the Terraform)
- [x] CHK006 No `[NEEDS CLARIFICATION]` markers remain
- [x] CHK007 What the design does not protect against is stated: the host's administrator, and a compromised API that deletes an object and then has its versions removed
- [x] CHK008 The way back is part of the design (the interim mode), and it does not open the metadata service to other containers

## Testability and traceability

- [x] CHK009 Every invariant of the context is proved by at least one test and has required mutants (`test_registry.py`; 25 test functions, 53 mutants)
- [x] CHK010 What stands in for the real thing is named: the Docker engine's records, `/proc`, STS, S3 and the purge socket in the suite; the lab's stand-ins in the quickstart
- [ ] CHK011 The IPv6 rules on a kernel with IPv6 and the Terraform against the provider were seen to work (quickstart, "Not verified here")

## Safety of the text

- [x] CHK012 No account, bucket, role, host or deployment is named, and the documents say that whether a deployment has made the cutover is its operator's record
- [x] CHK013 No credential or recipe against a running host appears
