# Tasks: Distribution and licensing

**Input**: Design documents from `/specs/011-distribution-licensing/`

**Prerequisites**: plan.md, spec.md, data-model.md, contracts/

**Tests**: requested (every invariant needs a test and the suite needs a required kill list).

**Organization**: Phase 1 records what the baseline delivered for this context (done). Phase 2
(Convergence) holds one task per gap of this context. The fixes landed in this monorepo (the
cutover is done and the legacy repositories are archived), with regression tests in
`tests/invariants/test_distribution.py` and the platform package, required mutants in
`mutation/kill_list.yaml` and a closed entry for the gap in `tests/invariants/invariants.yaml`;
the bracketed legacy repository name records where the code lived when the task was written. The
same work is ordered across contexts in [001 tasks](../001-platform-baseline/tasks.md) under the
id given as "001: Tnnn".

## Format: `[ID] [P?] [Story] Description`

- **[P]**: can run in parallel (different files, no dependency)
- **[Story]**: the user story in spec.md (US1 to US4)

## Phase 1: Baseline (done)

- [X] T001 Catalogue INV-DST-01 and INV-DST-02 under context `distribution` in `tests/invariants/invariants.yaml`
- [X] T002 [P] [US1] Prove signature, expiry and the finite grace period (INV-DST-01) in `tests/invariants/test_distribution.py`
- [X] T003 [P] [US2] Encode GAP-08 as two strict expected failures (INV-DST-02) in `tests/invariants/test_distribution.py`
- [X] T004 Required mutants M-DST-01 to M-DST-03 in `tests/invariants/mutation/kill_list.yaml`
- [X] T005 Render [contracts/invariants.md](contracts/invariants.md) with `python tests/invariants/render_contracts.py`

**Checkpoint**: 2 invariants proved by 4 test functions, 1 gap encoded, 3 of 3 mutants killed.

## Phase 2: Convergence (remediation of registered gaps)

- [X] T006 [US2] GAP-08 (medium): pin the license trust anchor in code (drop the `PDAVID_PUBLIC_KEY_B64` override) and treat a future-dated grace marker as no grace; then add required mutants for both guards [legacy: projectdavid-platform] (001: T039)
- [X] T007 [P] [US1] Side finding: make `validate_license` return `invalid` for a license with a naive `expires_at` instead of raising `TypeError` [legacy: projectdavid-platform] (part of 001: T044)

**Checkpoint (2026-12-12)**: INV-DST-02 enforced: 9 test functions (13 cases) in
`test_distribution.py` and 9 unit tests in the platform package, M-DST-04 to M-DST-13 killed
(13 of 13 for the context), GAP-08 closed. The marker is read by `_read_grace_start`; one that
cannot be read, has no time zone or is dated more than a day ahead is no grace, and the key is a
constant (the environment variable is no longer read). Deleting the marker still restarts the
period: an offline check cannot prevent that.

## Phase 3: The coding agent's services in the self-host stack (spec 016)

- [X] T008 Record the self-host stack's coding services: the sandbox's workspaces' volume (016 phase 2a, T054) and the egress proxy's service, network and volumes (016 phase 2b, T037), and what an upgraded stack's reconciliation adds and leaves to the operator (016 research E45) [done 2026-12-19: spec.md, Assumptions; no rule of this context changes]
- [X] T009 Record the git proxy of coding sessions in the self-host stack: the service `coding-git`, its network and its two volumes, the API's and the sandbox's mounts, the app's files that the operator mounts into the API alone, git off by default, and what an upgraded stack's reconciliation leaves to the operator (016 phase 2c, T070) [done 2026-12-19]
- [X] T010 Record the egress proxy's control socket for Core in the self-host stack: the volume `coding_egress_control`, mounted by the API and the proxy alone, where Core opens each coding session's egress socket (016 T059), and the API's mount that an upgraded stack's reconciliation leaves to the operator (016 research E45) [done 2026-12-19: spec.md]
- [X] T011 Record the egress proxy's two settings for the operator's private origins in the self-host stack: `CODING_EGRESS_PRIVATE_ORIGINS` and `CODING_EGRESS_PRIVATE_CA_FILE` in the proxy's environment list and the `.env` example, empty by default, with the CA file and any internal name in the operator's own compose override (016 T058) [done 2026-12-19: spec.md]
- [X] T012 Record the git proxy's three settings for the operator's git host in the self-host stack: `CODING_GIT_GITHUB_URL`, `CODING_GIT_GITHUB_NETWORKS` and `CODING_GIT_GITHUB_CA_FILE` in the proxy's environment list and the `.env` examples, empty by default, with the CA file and any internal name in the operator's own compose override (016 T072) [done 2026-12-19: spec.md]
- [X] T013 Record the one setting that the owner's network credentials add to the self-host stack: `CODING_EGRESS_CREDENTIALS`, read by the API alone, off (0) by default, in the three `.env` examples; no compose file, volume, network or service changes (016 T047) [done 2026-12-20: spec.md]
- [X] T014 Record the one setting that the egress proxy's cache adds to the self-host stack: `CODING_EGRESS_CACHE_MB`, read by the proxy alone, 0 (off) by default, named in the proxy's environment list in the generated, the development and the platform package's two compose files and listed in the three `.env` examples; no service, volume, network or mount changes (016 T083) [done 2026-12-20: spec.md]

## Phase 4: The outbound gateway in the self-host stack (spec 017)

- [X] T015 Record the outbound gateway's services in the self-host stack: `agent-egress` (the API's image with its own entry point, on `agent_egress_network` alone, with the volumes `agent_egress` and `agent_egress_search`) and `searxng-relay` (the API's image, in SearxNG's network namespace); the browser on `web_render_network` and SearxNG on `search_network`, both internal and shared only with the API; the plane's settings (`AGENT_EGRESS_*`, none of them a credential) in the plane's environment list and the `.env` examples; SearxNG's key generated for each deployment and passed to it as `SEARXNG_SECRET` (017: T013, T014; INV-GWY-06, INV-AUT-18) [done 2026-12-20: no invariant of this context changes; a deployment with a compose file of its own follows the migration plan of 017's plan and quickstart]

## Dependencies and execution order

- Both phases are complete; T006 and T007 were independent.
- Phase 5: its tasks are independent; T016 and T017 first, since every new installation meets them.

## Phase 5: Convergence (2026-12-26)

Found against `dev` at e0e16e4 by the reverse engineering of that day. The gap ids and invariant
ids marked "proposed" are not registered yet.

- [X] T016 HIGH [US3] A new installation gets a malformed `ASSISTANTS_BASE_URL`: the default is written with spaces (`http: // nginx_proxy: 80`), and since the packaged compose file reads the variable for the API (8e101e9) it reaches Core, which uses it for calls back to itself (`packages/platform/projectdavid_platform/start_orchestration.py:396`; `packages/platform/docker-compose.yml:224` and its packaged copy; the training services are given `http://api:80`, where the API listens on 9000, `:706`, `:746`). Done when: the default is the API's address inside the stack and parses, the obsolete value is added to `_ENV_DEFAULT_MIGRATIONS` (`:437`) so that existing runtimes are repaired, and a test generates a runtime and parses every URL in it (FR-003, proposed INV-DST-04, proposed GAP-216). Verified: probe (generated `.env` holds the value; `docker compose config` hands it to the API; a client built on it cannot connect). [done 2026-12-26: the default and the compose files name `http://api:9000` (training services too), `_ENV_DEFAULT_MIGRATIONS` repairs a generated `.env`; INV-DST-04, GAP-216; `test_distribution.py` generates a runtime and checks every address]
- [X] T017 MEDIUM [US3] The generated `.env` is readable by other users of the host (mode 0644 under umask 022) and the first run prints the database URLs with their passwords (and `API_KEY`, and `ADMIN_API_KEY` where one is set), also for a managed runtime (`start_orchestration.py:1499`, `:1503-1515`, `:511-517`). Done when: the file is created with mode 0600 (and an existing generated one is tightened), no secret is printed unless the operator asks, and a test under umask 022 proves both (FR-004, proposed INV-DST-03, proposed GAP-217). Verified: probe. [done 2026-12-26: INV-DST-03 and GAP-217; `write_env_file` and `restrict_env_file`, the summary says only whether a value is set; 3 test functions in `test_distribution.py`, M-DST03-01 to -04]
- [X] T018 MEDIUM [US1] `projectdavid_common` declares the MIT license in its metadata while its `LICENSE` is PolyForm Noncommercial (`packages/common/pyproject.toml:13`). Done when: the metadata names the license of the file, and a check holds every package's metadata against its `LICENSE` (FR-012). Verified: by reading. [done 2026-12-26: `projectdavid_common` declares PolyForm Noncommercial; `tools/ci/check_registry.py` checks every package; it reaches PyPI with the next release of common]
- [ ] T019 MEDIUM [US3] The public platform package carries a file of per-model charging rates named as a development policy, and its `provision-billing` command depends on files outside this repository (`packages/platform/projectdavid_platform/managed_bridge_policy.dev.json`, `billing_provisioning.py`). Done when: the owner has decided what may be public; the package depends on nothing outside this repository; and no rate of the platform's own is shipped (FR-008). Verified: by reading. [waits for the owner's decision on which rates and which portal-coupled provisioning may be public; nothing was changed]
- [X] T020 LOW [US3] `configure --set` passes the value as a regular-expression replacement, so a value with a backslash (a Windows path) stops with `bad escape` or is changed (`start_orchestration.py:2786-2796`). Done when: the value is written literally, with a test (FR-004). Verified: probe. [done 2026-12-26: `env_line` writes the form that Compose and python-dotenv both read back (single quotes where the value holds `$`), refuses one that no form carries, and the replacement is a function; `--set` no longer strips the value; `tests/test_configure.py`]
- [X] T021 LOW [US4] `--nuke` warns about the stack's data and then prunes every unused container, image and volume of the host (`docker system prune -a --volumes --force`), other projects' among them (`start_orchestration.py:2092-2123`). Done when: only the stack's resources are removed, or the warning says exactly what else goes and asks for it separately (FR-010). Verified: by reading. [done 2026-12-26: `pdavid --nuke` and `platform-api docker-manager --nuke` take down the stack's own project with `down --volumes --remove-orphans --rmi all` and prune nothing; `tests/test_nuke_and_join.py`, `apps/core/tests/unit/test_docker_manager_cli.py`]
- [X] T022 LOW [US3] `worker --join` runs the inference worker image at `:latest` while the stack pins its release, so a joining host can run another version of Ray and of Core's code, which the command then tells Ray to ignore (`start_orchestration.py:2414`; `docker-compose.yml:625`). Done when: the worker runs the image of the stack's release, with a test (FR-009). Verified: by reading. [done 2026-12-26: the worker runs the image that the packaged compose file names for `inference-worker`, and no longer tells Ray to ignore a version mismatch; `tests/test_nuke_and_join.py`]

## Local setup on Linux (2026-12-28)

- [X] T023 LOW [US3] GAP-242: a dev stack brought up as root on Linux refused every file upload, because Samba's user did not own the share (FR-006, INV-DST-05). Done when: an empty share is that user's, or the CLI names the command. Verified: by an end-to-end run.
