# [1.21.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.20.0...v1.21.0) (2026-12-08)


### Features

* **accounting:** introduce tenant-owned inference usage ledger ([dac7370](https://github.com/project-david-ai/projectdavid-orm/commit/dac7370f48557126f7ff8f5fd2e374c690709b73))

# [1.20.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.19.0...v1.20.0) (2026-12-06)


### Features

* **orm:** add durable generated artifact associations ([beaaff2](https://github.com/project-david-ai/projectdavid-orm/commit/beaaff26163b14347240b477672e6b74ebe580b7))

# [1.19.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.18.0...v1.19.0) (2026-12-02)


### Features

* **orm:** add durable ingestion activity registry ([8019067](https://github.com/project-david-ai/projectdavid-orm/commit/8019067c11fdef06b86988ce5df1a0e923c44c80))
* **orm:** support durable native vector ingestion ([ff1816c](https://github.com/project-david-ai/projectdavid-orm/commit/ff1816cbd91095ea10c83d131990baaf0d1e0954))

# [1.18.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.17.0...v1.18.0) (2026-11-24)


### Features

* **orm:** add durable account erasure receipts ([9cbca40](https://github.com/project-david-ai/projectdavid-orm/commit/9cbca40e89232b7e7672bf447a65e9a65a219a06))

# [1.17.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.16.0...v1.17.0) (2026-11-22)


### Features

* **orm:** add user-scoped provider key model ([26a4155](https://github.com/project-david-ai/projectdavid-orm/commit/26a4155aa401b839cd81c8f68b86b3489ca6ead5))

# [1.16.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.15.0...v1.16.0) (2026-11-21)


### Features

* **orm:** add protected assistant classification ([e4d45e4](https://github.com/project-david-ai/projectdavid-orm/commit/e4d45e460e8df05d4afd9db774289c2ce079aed8))

# [1.15.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.14.0...v1.15.0) (2026-11-21)


### Features

* **orm:** add protected user-scoped API key classification ([8f8b3f8](https://github.com/project-david-ai/projectdavid-orm/commit/8f8b3f8e0ab2be8745589d609117d3d4f5d38dbc))

# [1.14.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.13.1...v1.14.0) (2026-11-13)


### Features

* **orm:** add durable execution lineage and forensic audit models ([21f89d3](https://github.com/project-david-ai/projectdavid-orm/commit/21f89d385273d21e39fcc32911039fcde6457032))

## [1.31.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.30.0...orm-v1.31.0) (2027-01-02)


### Features

* **core:** sign in to MCP servers, DeepSeek's own API, native tool calls, an API reference, and images from one list of packages ([1465ada](https://github.com/project-david-ai/projectdavid-monorepo/commit/1465adae31961f759e2945c9a445c8f913e4b4f9))


### Bug Fixes

* **orm:** name what the interface hands on ([29e41d6](https://github.com/project-david-ai/projectdavid-monorepo/commit/29e41d69b5a052a891415da52499435f3ff38a2b))

## [1.30.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.29.1...orm-v1.30.0) (2026-12-31)


### Features

* **core:** an AWS account for agents, one answer per tool call, safer defaults, and specs that match the code ([2a9b956](https://github.com/project-david-ai/projectdavid-monorepo/commit/2a9b956448e73f28126d19c93156f665431de203))


### Documentation

* hold the repairs of how data is kept and deleted to rules ([18fcfdb](https://github.com/project-david-ai/projectdavid-monorepo/commit/18fcfdbc04cf2c0e6eb22d1ea8a8484bcea5124a))
* say that the hosted service needs no commercial licence ([f81ff8a](https://github.com/project-david-ai/projectdavid-monorepo/commit/f81ff8a945f984ec7fa13fe2d966e0a4b3f560f0))

## [1.29.1](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.29.0...orm-v1.29.1) (2026-12-30)


### Bug Fixes

* reconcile licensing notices and package authors with terms of use ([09e27ac](https://github.com/project-david-ai/projectdavid-monorepo/commit/09e27acad0aeaede31b037c6d157573e201f9a3f))
* reconcile licensing notices and package authors with terms of use ([c475e14](https://github.com/project-david-ai/projectdavid-monorepo/commit/c475e14d36ab40946084f0fc9bf329072fd1edad))

## [1.29.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.28.0...orm-v1.29.0) (2026-12-28)


### Features

* rebuild the specs from dev and close the gaps they found ([b3d0faf](https://github.com/project-david-ai/projectdavid-monorepo/commit/b3d0fafc838f1f777952d3c8ae3a63ff1f22a677))


### Bug Fixes

* **core:** let erasure finish, manage nothing without an owner, drop deleted history ([55aa8f4](https://github.com/project-david-ai/projectdavid-monorepo/commit/55aa8f4772185414df2d522de8da3c42e7616aea))
* **packages:** declare floors that hold every imported name, and check them in CI ([54b71bc](https://github.com/project-david-ai/projectdavid-monorepo/commit/54b71bcd1fd6f5017422ad91c42f56269707a949))


### Performance Improvements

* keep a vector search and upload from reading all that a store holds ([6ddc3a3](https://github.com/project-david-ai/projectdavid-monorepo/commit/6ddc3a37c9e733cd0c1867e45591bf91905d93ae))

## [1.28.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.27.0...orm-v1.28.0) (2026-12-26)


### Features

* **orm,core,platform:** dynamic input/output wallet budgets, Kimi 262k cap, drop legacy defaults ([33713d6](https://github.com/project-david-ai/projectdavid-monorepo/commit/33713d6d5eee9678c780e9fe22d7b2fa93062a70))
* **orm,core:** remove legacy 2048 and 8192 max_tokens defaults ([9b9a427](https://github.com/project-david-ai/projectdavid-monorepo/commit/9b9a4277eead9e1c38ed9b78ab21d6d87b4c529a))

## [1.27.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.26.0...orm-v1.27.0) (2026-12-25)


### Features

* **common,orm,core,sdk:** configurable reasoning_effort for Kimi models ([6b60cb1](https://github.com/project-david-ai/projectdavid-monorepo/commit/6b60cb1631646e724cfc3dd082ae294f90e22d3f))
* **common,orm,core:** add reasoning_effort schema, ORM, migration and Bedrock capability primitives ([bd1db9d](https://github.com/project-david-ai/projectdavid-monorepo/commit/bd1db9d9cd1d359f248129bde8a329e96dfb78e5))

## [1.26.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.25.0...orm-v1.26.0) (2026-12-21)


### Features

* coding agent phases 2c and 3, phase 4's tooling, phase 2a's follow-ups, egress sockets opened by Core, the CLI with its ACP mode, private origins, pull requests, other GitHub hosts, the Responses and Messages APIs, approve mode, steering, safe repeats, Runs that keep running, explorer sub-runs, network credentials, a cache of anonymous downloads, what a deployment offers and bounds for coding (spec 016) and the outbound gateway (spec 017) ([b880041](https://github.com/project-david-ai/projectdavid-monorepo/commit/b880041ad52027b625260267456f8102418c5869))
* **orm:** tables for the git links and workspace repositories of coding sessions ([a279d74](https://github.com/project-david-ai/projectdavid-monorepo/commit/a279d74592f949e85dcf38aed5a03062c76ac991))

## [1.25.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.24.0...orm-v1.25.0) (2026-12-19)


### Features

* **core:** integrate vector storage billing and entitlement enforcement ([ed02bf4](https://github.com/project-david-ai/projectdavid-monorepo/commit/ed02bf4e0836240cb83a9b83358f33c74ed610a6))
* **core:** integrate vector storage billing and entitlement enforcement ([429151a](https://github.com/project-david-ai/projectdavid-monorepo/commit/429151a3dd55b774c369bf0d290df4fc2f1905c4))

## [1.24.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.23.0...orm-v1.24.0) (2026-12-18)


### Features

* **core:** account for vector inventory lifecycle transitions ([2043541](https://github.com/project-david-ai/projectdavid-monorepo/commit/2043541e5a5326e92e31964858e420270616bfdb))
* **core:** account for vector inventory lifecycle transitions ([8d3b94e](https://github.com/project-david-ai/projectdavid-monorepo/commit/8d3b94ea5adab03333437988485160a0728e10bb))
* **core:** establish shadow vector inventory and idempotent raw publication ([2535856](https://github.com/project-david-ai/projectdavid-monorepo/commit/2535856c4ad798c63ac9e9d998db53a34768b14b))
* **core:** establish shadow vector storage inventory ([e1456d6](https://github.com/project-david-ai/projectdavid-monorepo/commit/e1456d651af012756cce840ed4d1908aa4f3979d))
* **core:** reconcile vector inventory and account erasure cutoffs ([ce5b92f](https://github.com/project-david-ai/projectdavid-monorepo/commit/ce5b92f843fa15257c78ac89731bd99cf8a40488))
* **core:** reconcile vector inventory and account erasure cutoffs ([9c024a8](https://github.com/project-david-ai/projectdavid-monorepo/commit/9c024a886d77bf636046782327b48df3b45de6c7))


### Bug Fixes

* **core:** enforce idempotent raw vector publication and accounting ([6d30a17](https://github.com/project-david-ai/projectdavid-monorepo/commit/6d30a17294f758bf685c86f120a800a95c17a270))

## [1.23.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.22.0...orm-v1.23.0) (2026-12-14)


### Features

* **bedrock:** implement Ergo inference and durable cache-write accounting ([1c3da68](https://github.com/project-david-ai/projectdavid-monorepo/commit/1c3da683436d8ebe378a41ebde73932e4cbc3636))

## [1.22.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/orm-v1.21.0...orm-v1.22.0) (2026-12-12)


### Features

* **orm:** add durable cache-write token accounting ([33a47c4](https://github.com/project-david-ai/projectdavid-monorepo/commit/33a47c4bcf93ccf477cce031e556350f7b307a65))
* **orm:** add durable cache-write token accounting ([be43d05](https://github.com/project-david-ai/projectdavid-monorepo/commit/be43d05c4e140d655579f1ec5bba01548b5e824f))

## [1.13.1](https://github.com/project-david-ai/projectdavid-orm/compare/v1.13.0...v1.13.1) (2026-09-29)


### Bug Fixes

* **deps:** decouple ORM from Common runtime ([4e1ca2e](https://github.com/project-david-ai/projectdavid-orm/commit/4e1ca2e9b2a1b84d014fc0447849964bf974daf5))
* **exports:** expose Scratchpad through public ORM API ([205ae03](https://github.com/project-david-ai/projectdavid-orm/commit/205ae03ebe801701d9c19ce83e1b59764a8ab93b))

# [1.13.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.12.0...v1.13.0) (2026-09-29)


### Features

* **schema:** add thread-associated scratchpad resource ([5e8d87c](https://github.com/project-david-ai/projectdavid-orm/commit/5e8d87c6641b4eed245feb42c373c91bd643cfc3))

# [1.12.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.11.0...v1.12.0) (2026-09-28)


### Features

* **schema:** add canonical message sequence ordering ([ca58196](https://github.com/project-david-ai/projectdavid-orm/commit/ca581964f244a704bd2dd8e7f8bacb65a24ee6d7))

# [1.11.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.10.0...v1.11.0) (2026-09-27)


### Features

* add tenant credential persistence ([d222bc0](https://github.com/project-david-ai/projectdavid-orm/commit/d222bc0764dfb10ced00006b68a06c6a55d1b508))

# [1.10.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.9.1...v1.10.0) (2026-09-26)


### Features

* add MCP registration persistence models ([61867c1](https://github.com/project-david-ai/projectdavid-orm/commit/61867c139ed1fa2ca1de3d263a5a77dabf0242dd))

## [1.9.1](https://github.com/project-david-ai/projectdavid-orm/compare/v1.9.0...v1.9.1) (2026-08-27)


### Bug Fixes

* allow inference GPU memory fallback ([6936f4a](https://github.com/project-david-ai/projectdavid-orm/commit/6936f4ab89ea1be7b264d832f74a7ffaaa7384a4))

# [1.9.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.8.0...v1.9.0) (2026-04-19)


### Features

* **schema:** add cancelled_at column to TrainingJob ([134d8cf](https://github.com/project-david-ai/projectdavid-orm/commit/134d8cf63d1ec889841a7bdae5f39efbf5b9ee43))

# [1.8.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.7.0...v1.8.0) (2026-04-12)


### Features

* **inference_deployment:** add mm_processor_kwargs column ([ae55b96](https://github.com/project-david-ai/projectdavid-orm/commit/ae55b96acf0696b27b27afa24d9ab515bb35481c))

# [1.7.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.6.3...v1.7.0) (2026-04-12)


### Features

* **inference_deployment:** add vLLM hyperparam columns ([6c6de67](https://github.com/project-david-ai/projectdavid-orm/commit/6c6de67eca69c7e71c9c3755765254fe1aeac25d))

## [1.6.3](https://github.com/project-david-ai/projectdavid-orm/compare/v1.6.2...v1.6.3) (2026-04-11)


### Bug Fixes

* **orm:** declare Base locally in models.py — remove dependency on projectdavid_common.projectdavid_orm.base ([0d43ad1](https://github.com/project-david-ai/projectdavid-orm/commit/0d43ad1984a72765d651b4080325cecbe35ca3ef))

## [1.6.2](https://github.com/project-david-ai/projectdavid-orm/compare/v1.6.1...v1.6.2) (2026-04-05)


### Bug Fixes

* **exports:** trigger release with correct ORM __init__ exports ([bb7092b](https://github.com/project-david-ai/projectdavid-orm/commit/bb7092bd88104b5ab4a1f59b988d876d3b4170e6))

## [1.6.1](https://github.com/project-david-ai/projectdavid-orm/compare/v1.6.0...v1.6.1) (2026-04-04)


### Bug Fixes

* **exports:** expose all ORM models via __all__ and top-level imports ([33ea05b](https://github.com/project-david-ai/projectdavid-orm/commit/33ea05b04e155039de958a43e21bc06c7fccf761))

# [1.6.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.5.0...v1.6.0) (2026-03-29)


### Features

* publish v1.6.0 — skip duplicate v1.5.0 on PyPI ([636aaf6](https://github.com/project-david-ai/projectdavid-orm/commit/636aaf67a7cedfdd094d47229984074b1305b491))

# [1.5.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.4.0...v1.5.0) (2026-03-29)


### Bug Fixes

* correct semantic-release script path to update_version.py ([59af721](https://github.com/project-david-ai/projectdavid-orm/commit/59af721199849f06c89804df3b28d287e2aa47f6))


### Features

* add max_tokens to Assistant, fix temperature and top_p Integer to Float on Assistant and Run ([b990759](https://github.com/project-david-ai/projectdavid-orm/commit/b9907590bdf46c1d20f908faac7dcfe3ed70d404))
* add nullable endpoint field to BaseModel ([a902d5b](https://github.com/project-david-ai/projectdavid-orm/commit/a902d5ba45852cfbb8f6cd31ebcfed3850fc2354))
* add nullable endpoint field to BaseModel ([6f4aa94](https://github.com/project-david-ai/projectdavid-orm/commit/6f4aa949a7167cdce9311c8d9b03ecd16d373830))
* bump to v1.6.0 — clear duplicate PyPI artefact ([0e616e3](https://github.com/project-david-ai/projectdavid-orm/commit/0e616e36e2a1007e4276223f25443f00c01e727d))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([edf837a](https://github.com/project-david-ai/projectdavid-orm/commit/edf837a7810ee744df011d81f56e5f761ba4135a))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([f4165da](https://github.com/project-david-ai/projectdavid-orm/commit/f4165da7a1784b2e9e89b01384a2a9fb2d898b61))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([ff4a08b](https://github.com/project-david-ai/projectdavid-orm/commit/ff4a08b6b92cb4355568cc299c2e6b51f248cd34))
* Phase 4 ([fb58012](https://github.com/project-david-ai/projectdavid-orm/commit/fb580125b975369c3a3a089f177c31e74561c72e))
* Phase 4 ([6c0c17c](https://github.com/project-david-ai/projectdavid-orm/commit/6c0c17cae3f4560b6dbed4621a4e6844a982d525))
* Phase 5a ([0ea00c5](https://github.com/project-david-ai/projectdavid-orm/commit/0ea00c5ccde65c4e9d191ed1239e0fe1d069c4d0))
* Phase 5a ([32cd97b](https://github.com/project-david-ai/projectdavid-orm/commit/32cd97b97e6fdff515318a61d902d3eb755447d8))
* trigger fresh publish after tag cleanup ([3ad924b](https://github.com/project-david-ai/projectdavid-orm/commit/3ad924be92635c8e4b2f870a021f47496cab32cb))
* trigger release — max_tokens, Float fix, remove BatfishSnapshot, Gold Standard CI ([1569cff](https://github.com/project-david-ai/projectdavid-orm/commit/1569cffcf18bb4fc44f897707ee2aa6e362edc72))

# [1.5.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.4.0...v1.5.0) (2026-03-29)


### Bug Fixes

* correct semantic-release script path to update_version.py ([59af721](https://github.com/project-david-ai/projectdavid-orm/commit/59af721199849f06c89804df3b28d287e2aa47f6))


### Features

* add max_tokens to Assistant, fix temperature and top_p Integer to Float on Assistant and Run ([b990759](https://github.com/project-david-ai/projectdavid-orm/commit/b9907590bdf46c1d20f908faac7dcfe3ed70d404))
* add nullable endpoint field to BaseModel ([a902d5b](https://github.com/project-david-ai/projectdavid-orm/commit/a902d5ba45852cfbb8f6cd31ebcfed3850fc2354))
* add nullable endpoint field to BaseModel ([6f4aa94](https://github.com/project-david-ai/projectdavid-orm/commit/6f4aa949a7167cdce9311c8d9b03ecd16d373830))
* bump to v1.6.0 — clear duplicate PyPI artefact ([0e616e3](https://github.com/project-david-ai/projectdavid-orm/commit/0e616e36e2a1007e4276223f25443f00c01e727d))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([edf837a](https://github.com/project-david-ai/projectdavid-orm/commit/edf837a7810ee744df011d81f56e5f761ba4135a))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([f4165da](https://github.com/project-david-ai/projectdavid-orm/commit/f4165da7a1784b2e9e89b01384a2a9fb2d898b61))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([ff4a08b](https://github.com/project-david-ai/projectdavid-orm/commit/ff4a08b6b92cb4355568cc299c2e6b51f248cd34))
* Phase 4 ([fb58012](https://github.com/project-david-ai/projectdavid-orm/commit/fb580125b975369c3a3a089f177c31e74561c72e))
* Phase 4 ([6c0c17c](https://github.com/project-david-ai/projectdavid-orm/commit/6c0c17cae3f4560b6dbed4621a4e6844a982d525))
* Phase 5a ([0ea00c5](https://github.com/project-david-ai/projectdavid-orm/commit/0ea00c5ccde65c4e9d191ed1239e0fe1d069c4d0))
* Phase 5a ([32cd97b](https://github.com/project-david-ai/projectdavid-orm/commit/32cd97b97e6fdff515318a61d902d3eb755447d8))
* trigger release — max_tokens, Float fix, remove BatfishSnapshot, Gold Standard CI ([1569cff](https://github.com/project-david-ai/projectdavid-orm/commit/1569cffcf18bb4fc44f897707ee2aa6e362edc72))

# [1.5.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.4.0...v1.5.0) (2026-03-29)


### Bug Fixes

* correct semantic-release script path to update_version.py ([59af721](https://github.com/project-david-ai/projectdavid-orm/commit/59af721199849f06c89804df3b28d287e2aa47f6))


### Features

* add max_tokens to Assistant, fix temperature and top_p Integer to Float on Assistant and Run ([b990759](https://github.com/project-david-ai/projectdavid-orm/commit/b9907590bdf46c1d20f908faac7dcfe3ed70d404))
* add nullable endpoint field to BaseModel ([a902d5b](https://github.com/project-david-ai/projectdavid-orm/commit/a902d5ba45852cfbb8f6cd31ebcfed3850fc2354))
* add nullable endpoint field to BaseModel ([6f4aa94](https://github.com/project-david-ai/projectdavid-orm/commit/6f4aa949a7167cdce9311c8d9b03ecd16d373830))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([edf837a](https://github.com/project-david-ai/projectdavid-orm/commit/edf837a7810ee744df011d81f56e5f761ba4135a))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([f4165da](https://github.com/project-david-ai/projectdavid-orm/commit/f4165da7a1784b2e9e89b01384a2a9fb2d898b61))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([ff4a08b](https://github.com/project-david-ai/projectdavid-orm/commit/ff4a08b6b92cb4355568cc299c2e6b51f248cd34))
* Phase 4 ([fb58012](https://github.com/project-david-ai/projectdavid-orm/commit/fb580125b975369c3a3a089f177c31e74561c72e))
* Phase 4 ([6c0c17c](https://github.com/project-david-ai/projectdavid-orm/commit/6c0c17cae3f4560b6dbed4621a4e6844a982d525))
* Phase 5a ([0ea00c5](https://github.com/project-david-ai/projectdavid-orm/commit/0ea00c5ccde65c4e9d191ed1239e0fe1d069c4d0))
* Phase 5a ([32cd97b](https://github.com/project-david-ai/projectdavid-orm/commit/32cd97b97e6fdff515318a61d902d3eb755447d8))
* trigger release — max_tokens, Float fix, remove BatfishSnapshot, Gold Standard CI ([1569cff](https://github.com/project-david-ai/projectdavid-orm/commit/1569cffcf18bb4fc44f897707ee2aa6e362edc72))

# [1.5.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.4.0...v1.5.0) (2026-03-28)


### Bug Fixes

* correct semantic-release script path to update_version.py ([59af721](https://github.com/project-david-ai/projectdavid-orm/commit/59af721199849f06c89804df3b28d287e2aa47f6))


### Features

* add max_tokens to Assistant, fix temperature and top_p Integer to Float on Assistant and Run ([b990759](https://github.com/project-david-ai/projectdavid-orm/commit/b9907590bdf46c1d20f908faac7dcfe3ed70d404))
* add nullable endpoint field to BaseModel ([a902d5b](https://github.com/project-david-ai/projectdavid-orm/commit/a902d5ba45852cfbb8f6cd31ebcfed3850fc2354))
* add nullable endpoint field to BaseModel ([6f4aa94](https://github.com/project-david-ai/projectdavid-orm/commit/6f4aa949a7167cdce9311c8d9b03ecd16d373830))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([edf837a](https://github.com/project-david-ai/projectdavid-orm/commit/edf837a7810ee744df011d81f56e5f761ba4135a))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([f4165da](https://github.com/project-david-ai/projectdavid-orm/commit/f4165da7a1784b2e9e89b01384a2a9fb2d898b61))
* max_tokens on Assistant, temperature/top_p Integer to Float, remove BatfishSnapshot, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([ff4a08b](https://github.com/project-david-ai/projectdavid-orm/commit/ff4a08b6b92cb4355568cc299c2e6b51f248cd34))
* Phase 4 ([fb58012](https://github.com/project-david-ai/projectdavid-orm/commit/fb580125b975369c3a3a089f177c31e74561c72e))
* Phase 4 ([6c0c17c](https://github.com/project-david-ai/projectdavid-orm/commit/6c0c17cae3f4560b6dbed4621a4e6844a982d525))
* Phase 5a ([0ea00c5](https://github.com/project-david-ai/projectdavid-orm/commit/0ea00c5ccde65c4e9d191ed1239e0fe1d069c4d0))
* Phase 5a ([32cd97b](https://github.com/project-david-ai/projectdavid-orm/commit/32cd97b97e6fdff515318a61d902d3eb755447d8))

# [1.4.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.3.0...v1.4.0) (2026-03-23)


### Features

* Phase 5a ([7213c69](https://github.com/project-david-ai/projectdavid-orm/commit/7213c698beb56eddb5230bbcf609f250e6b20c5e))

# [1.3.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.2.0...v1.3.0) (2026-03-23)


### Features

* Phase 4 ([235a547](https://github.com/project-david-ai/projectdavid-orm/commit/235a54724dee1555c6e23febc9dec5d85dda5328))

# [1.2.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.12...v1.2.0) (2026-03-22)


### Features

* add internal_hostname to  InferenceDeployment ([20aa5d2](https://github.com/project-david-ai/projectdavid-orm/commit/20aa5d23fae57e510b63bcb59b24ff0c1544be9b))

## [1.1.12](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.11...v1.1.12) (2026-03-21)


### Bug Fixes

* clean up column formatting and relationships in models for improved readability and consistency ([fb5a873](https://github.com/project-david-ai/projectdavid-orm/commit/fb5a8736c6d3fa726c806e6bba7de06f00f234e4))
* clean up column formatting and relationships in models for improved readability and consistency ([fb5e05f](https://github.com/project-david-ai/projectdavid-orm/commit/fb5e05f5b0c94d05f1ce4b32ce46b61f8f33f96d))
* clean up column formatting and relationships in models for improved readability and consistency ([bca098e](https://github.com/project-david-ai/projectdavid-orm/commit/bca098e76a04011bff6a3d719100d76dbbc650b9))
* standardize timestamp columns, add soft-delete logic, and improve comments in models ([480baa1](https://github.com/project-david-ai/projectdavid-orm/commit/480baa17f1f34b575d3e6ba921ba6df9be3ac13b))
* standardize timestamp columns, add soft-delete logic, and improve comments in models ([568c93d](https://github.com/project-david-ai/projectdavid-orm/commit/568c93dc8523c159ebc0c67f5a6b909cc2fe6352))

## [1.1.11](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.10...v1.1.11) (2026-03-20)


### Bug Fixes

* add updated_at column to TrainingJobs table. ([18f38b7](https://github.com/project-david-ai/projectdavid-orm/commit/18f38b77802200038a3bd30bea01492f431d79f0))
* remove projectdavid_common dependency from pyproject.toml ([8550789](https://github.com/project-david-ai/projectdavid-orm/commit/85507896809a78ff44b0ca07258c3a727d7a2819))
* standardize timestamp columns, add soft-delete logic, and improve comments in models ([b9859c7](https://github.com/project-david-ai/projectdavid-orm/commit/b9859c74802dde63945d22485db9b426f447c971))
* update model imports and clean up column definitions in models ([5cc9fff](https://github.com/project-david-ai/projectdavid-orm/commit/5cc9fff84411a36e486742a6736934d41191ade6))

## [1.1.10](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.9...v1.1.10) (2026-03-20)


### Bug Fixes

* standardize timestamp columns, add soft-delete logic, and improve comments in models ([0aa5983](https://github.com/project-david-ai/projectdavid-orm/commit/0aa59836c1f37c5ee70a90cea269bfa2a2a8fb1f))
* standardize timestamp columns, add soft-delete logic, and improve comments in models ([d28dbc2](https://github.com/project-david-ai/projectdavid-orm/commit/d28dbc28a8413a67790f46627b0f35b2e828427c))

## [1.1.9](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.8...v1.1.9) (2026-03-19)


### Bug Fixes

* add updated_at column to TrainingJobs table. ([bf438d8](https://github.com/project-david-ai/projectdavid-orm/commit/bf438d8856af88a03d41dab3b7cf4d5bd56ce339))
* remove projectdavid_common dependency from pyproject.toml ([6537c42](https://github.com/project-david-ai/projectdavid-orm/commit/6537c42a1a7437c19a601fd154e655739c8f005b))

## [1.1.8](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.7...v1.1.8) (2026-03-19)


### Bug Fixes

* remove projectdavid_common dependency from pyproject.toml ([8f6faa1](https://github.com/project-david-ai/projectdavid-orm/commit/8f6faa1d494a864998e31aa073308c13c65889cf))

## [1.1.7](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.6...v1.1.7) (2026-03-19)


### Bug Fixes

* remove projectdavid_common dependency from pyproject.toml ([15fe2f7](https://github.com/project-david-ai/projectdavid-orm/commit/15fe2f79d6d2ac6ed5fdc59f71a8df891727aeb0))

## [1.1.6](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.5...v1.1.6) (2026-03-19)


### Bug Fixes

* remove redundant newline in README.md instructions ([81a423f](https://github.com/project-david-ai/projectdavid-orm/commit/81a423fb14dc4d46640b3a8d6b5748ddb794f720))
* upgrade projectdavid_common to v0.53.0 and remove redundant comments in models.py ([ac95695](https://github.com/project-david-ai/projectdavid-orm/commit/ac9569594868bbcbcefe5987195518482fad962b))

## [1.1.5](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.4...v1.1.5) (2026-03-18)


### Bug Fixes

* streamline test_tag_release workflow by removing `dev` branch logic and updating PyPI token configuration ([89a1be2](https://github.com/project-david-ai/projectdavid-orm/commit/89a1be2b410a1ce275f36e224fa407a4be4a1a26))

## [1.1.4](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.3...v1.1.4) (2026-03-18)


### Bug Fixes

* remove unused id-token permission from test_tag_release workflow ([c7225e7](https://github.com/project-david-ai/projectdavid-orm/commit/c7225e7432a26bf1fe32d429347ab79c286bced1))

## [1.1.3](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.2...v1.1.3) (2026-03-18)


### Bug Fixes

* remove unused id-token permission from test_tag_release workflow ([cd79ff9](https://github.com/project-david-ai/projectdavid-orm/commit/cd79ff9465b532031c64a7add2a9785a8bfef567))

## [1.1.2](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.1...v1.1.2) (2026-03-18)


### Bug Fixes

* remove unused id-token permission from test_tag_release workflow ([a34000d](https://github.com/project-david-ai/projectdavid-orm/commit/a34000da052f404db798da691ab2c5fa5815eeeb))

## [1.1.1](https://github.com/project-david-ai/projectdavid-orm/compare/v1.1.0...v1.1.1) (2026-03-18)


### Bug Fixes

* update PyPI repository URLs and add attestations flag in test_tag_release workflow ([a2dca7e](https://github.com/project-david-ai/projectdavid-orm/commit/a2dca7e521732302f8d0acb86390f3f061aae07e))

# [1.1.0](https://github.com/project-david-ai/projectdavid-orm/compare/v1.0.0...v1.1.0) (2026-03-18)


### Bug Fixes

* remove redundant newline in README.md instructions ([dea758d](https://github.com/project-david-ai/projectdavid-orm/commit/dea758d4d80eb0e6f2b75e80e712652779afbe63))


### Features

* add version.py for managing application versioning ([6ec6e42](https://github.com/project-david-ai/projectdavid-orm/commit/6ec6e425eba9e790e2a4a4c24aea5fa60c1f1057))

# 1.0.0 (2026-03-18)


### Bug Fixes

* codebase for improved readability by consistently formatting SQLAlchemy column definitions and relationships. Adjust test log messages for clarity. ([e302b55](https://github.com/project-david-ai/projectdavid-orm/commit/e302b5580d35537db028a4cbea23d2d7f833cffc))


### Features

* Set up release automation and project metadata files, including .releaserc.json, scripts, and editor configurations. ([4a747bb](https://github.com/project-david-ai/projectdavid-orm/commit/4a747bbf133f19c31629587955dd009545e241b5))

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---
