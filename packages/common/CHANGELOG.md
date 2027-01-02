# [0.82.0](https://github.com/project-david-ai/entities-common/compare/v0.81.0...v0.82.0) (2026-12-08)


### Features

* **accounting:** introduce public usage API contracts ([ac8b9b0](https://github.com/project-david-ai/entities-common/commit/ac8b9b060050b8352e9e0eaefedfb0c4df970561))
* **accounting:** introduce typed run usage contracts ([2633a76](https://github.com/project-david-ai/entities-common/commit/2633a76fac22c0ed8c2e72b8e32097da97837b61))

# [0.81.0](https://github.com/project-david-ai/entities-common/compare/v0.80.0...v0.81.0) (2026-11-26)


### Features

* **common:** add shared function definition validation ([6e31915](https://github.com/project-david-ai/entities-common/commit/6e319152458c55348712dd570a1824f0b57c98d9))

# [0.80.0](https://github.com/project-david-ai/entities-common/compare/v0.79.0...v0.80.0) (2026-11-22)


### Features

* **common:** add provider key management contracts ([59bb6af](https://github.com/project-david-ai/entities-common/commit/59bb6af1e31208085c6aa2576fb3cb7333db4343))

# [0.79.0](https://github.com/project-david-ai/entities-common/compare/v0.78.0...v0.79.0) (2026-11-21)


### Features

* add playground bootstrap contract and automated PR workflow ([d4ab4d7](https://github.com/project-david-ai/entities-common/commit/d4ab4d7903fe02ba392241a9d1ee05cbdab29d59))

# [0.78.0](https://github.com/project-david-ai/entities-common/compare/v0.77.1...v0.78.0) (2026-11-14)


### Features

* add public execution ledger response contracts ([df4377b](https://github.com/project-david-ai/entities-common/commit/df4377bef1ac334c3b45debc0d8993c897a3bfac))

## [0.88.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.87.0...common-v0.88.0) (2027-01-02)


### Features

* **common:** ask for a new Run without an id or times ([4651cc5](https://github.com/project-david-ai/projectdavid-monorepo/commit/4651cc59f94b7b2b2206a19a4411542405de7dad))
* **common:** give the Playground's coding tasks a protected assistant of their own ([cf133eb](https://github.com/project-david-ai/projectdavid-monorepo/commit/cf133eb999adb34df7e73d9d414007a50fecdbf6))
* **core:** sign in to MCP servers, DeepSeek's own API, native tool calls, an API reference, and images from one list of packages ([1465ada](https://github.com/project-david-ai/projectdavid-monorepo/commit/1465adae31961f759e2945c9a445c8f913e4b4f9))

## [0.87.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.86.1...common-v0.87.0) (2026-12-31)


### Features

* **core:** an AWS account for agents, one answer per tool call, safer defaults, and specs that match the code ([2a9b956](https://github.com/project-david-ai/projectdavid-monorepo/commit/2a9b956448e73f28126d19c93156f665431de203))


### Bug Fixes

* **common:** install no part of the server with the SDK ([d579f44](https://github.com/project-david-ai/projectdavid-monorepo/commit/d579f44157ab6d14d948e301064c167823fa0d8e))


### Documentation

* hold the repairs of how data is kept and deleted to rules ([18fcfdb](https://github.com/project-david-ai/projectdavid-monorepo/commit/18fcfdbc04cf2c0e6eb22d1ea8a8484bcea5124a))
* say that the hosted service needs no commercial licence ([f81ff8a](https://github.com/project-david-ai/projectdavid-monorepo/commit/f81ff8a945f984ec7fa13fe2d966e0a4b3f560f0))

## [0.86.1](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.86.0...common-v0.86.1) (2026-12-30)


### Bug Fixes

* reconcile licensing notices and package authors with terms of use ([09e27ac](https://github.com/project-david-ai/projectdavid-monorepo/commit/09e27acad0aeaede31b037c6d157573e201f9a3f))
* reconcile licensing notices and package authors with terms of use ([c475e14](https://github.com/project-david-ai/projectdavid-monorepo/commit/c475e14d36ab40946084f0fc9bf329072fd1edad))

## [0.86.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.85.0...common-v0.86.0) (2026-12-28)


### Features

* count written cache tokens in usage summaries and a Run's turns across calls ([b310804](https://github.com/project-david-ai/projectdavid-monorepo/commit/b310804db3452a354084b034cd2bd6fdf79d5808))
* rebuild the specs from dev and close the gaps they found ([b3d0faf](https://github.com/project-david-ai/projectdavid-monorepo/commit/b3d0fafc838f1f777952d3c8ae3a63ff1f22a677))


### Bug Fixes

* **common:** declare the license of the LICENSE file, and check it for every package ([f8fb8ae](https://github.com/project-david-ai/projectdavid-monorepo/commit/f8fb8ae7f2c9aa7eebe53bb2740fef7c34b24ab6))
* **core:** bound a scratchpad and drop its keys with its thread ([ba44cda](https://github.com/project-david-ai/projectdavid-monorepo/commit/ba44cdabe76360c046ea975da667c53f26b36011))
* **core:** bound the lifetime of an API key ([654c86d](https://github.com/project-david-ai/projectdavid-monorepo/commit/654c86db7d2fbe1de3dbe005fc22ff46f3bd5f82))
* **core:** fence writes against erasure and drop no accepted field ([e0b219c](https://github.com/project-david-ai/projectdavid-monorepo/commit/e0b219c6cdd7b7f9d69e76f4bf1b06d99034431a))
* **core:** record when an API key was last used ([19a94ac](https://github.com/project-david-ai/projectdavid-monorepo/commit/19a94ac5127ad52e051f7b39b2127c34fc4538ec))

## [0.85.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.84.1...common-v0.85.0) (2026-12-25)


### Features

* **common,orm,core,sdk:** configurable reasoning_effort for Kimi models ([6b60cb1](https://github.com/project-david-ai/projectdavid-monorepo/commit/6b60cb1631646e724cfc3dd082ae294f90e22d3f))
* **common,orm,core:** add reasoning_effort schema, ORM, migration and Bedrock capability primitives ([bd1db9d](https://github.com/project-david-ai/projectdavid-monorepo/commit/bd1db9d9cd1d359f248129bde8a329e96dfb78e5))

## [0.84.1](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.84.0...common-v0.84.1) (2026-12-24)


### Bug Fixes

* **common:** support optional run instructions ([2013f98](https://github.com/project-david-ai/projectdavid-monorepo/commit/2013f9814f1e18b56cb54a9000ec0c0cc1b9485f))
* **common:** support optional run instructions ([b1683d7](https://github.com/project-david-ai/projectdavid-monorepo/commit/b1683d7fdc3df1b5c91f645e724b1f919dc87ad9))

## [0.84.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.83.1...common-v0.84.0) (2026-12-20)


### Features

* **common:** add the coding tool to the platform tool types ([b723e85](https://github.com/project-david-ai/projectdavid-monorepo/commit/b723e8523829034cad581b04623eb1cf87cdf3bb))
* **core:** coding tools for Agent Mode Runs in gVisor sessions, with allow-listed downloads (coding agent phase 2) ([d06c25e](https://github.com/project-david-ai/projectdavid-monorepo/commit/d06c25ef767661b9f2817ecd53a5be1e9f12d91d))

## [0.83.1](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.83.0...common-v0.83.1) (2026-12-18)


### Documentation

* say how the repository works since the cutover in the instruction files and the constitution ([b888178](https://github.com/project-david-ai/projectdavid-monorepo/commit/b888178728ee6a5b0f7407fbe95a38dc5ad39492))

## [0.83.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/common-v0.82.0...common-v0.83.0) (2026-12-14)


### Features

* **accounting:** expose cache-write usage in attempt retrieval contract ([612d59c](https://github.com/project-david-ai/projectdavid-monorepo/commit/612d59c70a730783c97c2c73dca71efff24c3239))
* **bedrock:** implement Ergo inference and durable cache-write accounting ([1c3da68](https://github.com/project-david-ai/projectdavid-monorepo/commit/1c3da683436d8ebe378a41ebde73932e4cbc3636))
* managed inference and secure multimodal execution ([a07ccfe](https://github.com/project-david-ai/projectdavid-monorepo/commit/a07ccfe25c53326642c9f8fa44576f0dc19801d8))

## [0.77.1](https://github.com/project-david-ai/entities-common/compare/v0.77.0...v0.77.1) (2026-11-12)


### Bug Fixes

* make run model and tool resources optional to support assistant inheritance ([1346a93](https://github.com/project-david-ai/entities-common/commit/1346a9329d272c91367aa1b6839fa12b937496c6))

# [0.77.0](https://github.com/project-david-ai/entities-common/compare/v0.76.0...v0.77.0) (2026-09-29)


### Features

* **scratchpads:** add data-plane contracts ([6fc7d17](https://github.com/project-david-ai/entities-common/commit/6fc7d17cb76bd07882459ed2152478f33912b537))

# [0.76.0](https://github.com/project-david-ai/entities-common/compare/v0.75.0...v0.76.0) (2026-09-29)


### Features

* **schemas:** add scratchpad resource contracts ([46c2824](https://github.com/project-david-ai/entities-common/commit/46c282438a8e45998b706044982e7e9d78e448b6))

# [0.75.0](https://github.com/project-david-ai/entities-common/compare/v0.74.0...v0.75.0) (2026-09-27)


### Features

* add MCP authentication schemas ([db85783](https://github.com/project-david-ai/entities-common/commit/db857835098f2fbea7c5e1a88188980dd32cb7bf))

# [0.74.0](https://github.com/project-david-ai/entities-common/compare/v0.73.0...v0.74.0) (2026-09-26)


### Features

* add MCP registration contracts ([9b3ae49](https://github.com/project-david-ai/entities-common/commit/9b3ae4962bb35c8720aabdadb34dc4b5dd8722e2))

# [0.73.0](https://github.com/project-david-ai/entities-common/compare/v0.72.2...v0.73.0) (2026-08-30)


### Features

* expose thread materialization state ([3af5120](https://github.com/project-david-ai/entities-common/commit/3af5120d3da97def8977ad796117bbdad064e9d0))

## [0.72.2](https://github.com/project-david-ai/entities-common/compare/v0.72.1...v0.72.2) (2026-08-21)


### Bug Fixes

* trigger release for provider prefix model routing ([fa8de7c](https://github.com/project-david-ai/entities-common/commit/fa8de7c37d38b9aa9b150458554b8a8992a212e6))

## [0.72.1](https://github.com/project-david-ai/entities-common/compare/v0.72.0...v0.72.1) (2026-08-20)


### Bug Fixes

* add Together AI mapping for Kimi K3 ([b3870fb](https://github.com/project-david-ai/entities-common/commit/b3870fb1672494dfb0a51843be92c4997aa8d19e))

# [0.72.0](https://github.com/project-david-ai/entities-common/compare/v0.71.0...v0.72.0) (2026-04-22)


### Features

* **training:** expose target_modules as a tunable TrainingConfig field ([b4735d4](https://github.com/project-david-ai/entities-common/commit/b4735d43e794e7bb277f1da00366aae1cae0adaf))

# [0.71.0](https://github.com/project-david-ai/entities-common/compare/v0.70.2...v0.71.0) (2026-04-22)


### Features

* **constants:** expose canonical training BASE_DEFAULTS and PROFILES ([c9c4196](https://github.com/project-david-ai/entities-common/commit/c9c41967a50a64b3c1e0ff52b31cc6c279e21a7c))

## [0.70.2](https://github.com/project-david-ai/entities-common/compare/v0.70.1...v0.70.2) (2026-04-21)


### Bug Fixes

* **common:** expose TrainingJobCancelResponse on ValidationInterface facade ([8747def](https://github.com/project-david-ai/entities-common/commit/8747def38fef0f78d0fa2eb77ae3fe9e9b66f497))

## [0.70.1](https://github.com/project-david-ai/entities-common/compare/v0.70.0...v0.70.1) (2026-04-21)


### Bug Fixes

* **common:** expose TrainingConfig on ValidationInterface facade ([efafe9f](https://github.com/project-david-ai/entities-common/commit/efafe9f7ee921c08c0f645b563824f263e298814))

# [0.70.0](https://github.com/project-david-ai/entities-common/compare/v0.69.0...v0.70.0) (2026-04-20)


### Features

* **training:** expand TrainingConfig with full hyperparameter surface ([a11e0aa](https://github.com/project-david-ai/entities-common/commit/a11e0aa95b4dc1a495a02dc52a328f3102aa8dd1))

# [0.69.0](https://github.com/project-david-ai/entities-common/compare/v0.68.0...v0.69.0) (2026-04-19)


### Features

* **schema:** add TrainingJobCancelResponse + cancelled_at column ([4df7ae8](https://github.com/project-david-ai/entities-common/commit/4df7ae859abe2a0dd6e76729a0b1cfaeec15c735))

# [0.68.0](https://github.com/project-david-ai/entities-common/compare/v0.67.0...v0.68.0) (2026-04-19)


### Features

* **schema:** add TrainingConfig for parameterized fine-tuning jobs ([7c611e7](https://github.com/project-david-ai/entities-common/commit/7c611e757a7e3ee0405b1406c8ffe12ec2a338ad))

# [0.67.0](https://github.com/project-david-ai/entities-common/compare/v0.66.0...v0.67.0) (2026-04-13)


### Features

* **schemas:** add mm_processor_kwargs to ActivateBaseModelRequest and ActivateFineTunedModelRequest ([6e33432](https://github.com/project-david-ai/entities-common/commit/6e33432753e32211c5995d97fb8ba63805e63021))

# [0.66.0](https://github.com/project-david-ai/entities-common/compare/v0.65.2...v0.66.0) (2026-04-12)


### Features

* **schemas:** add DeploymentUpdateRequest schema ([ff67212](https://github.com/project-david-ai/entities-common/commit/ff67212f20835d534e2d9602d582a687470c0ceb))

## [0.65.2](https://github.com/project-david-ai/entities-common/compare/v0.65.1...v0.65.2) (2026-04-11)


### Bug Fixes

* **stream-schema:** remove static model guard — routing handles validation dynamically; mapped_model property resolves vllm/ prefix and sovereign forge deployments ([b6c1ed4](https://github.com/project-david-ai/entities-common/commit/b6c1ed408ac85ff331170630409d0af34a6f73ff))

## [0.65.1](https://github.com/project-david-ai/entities-common/compare/v0.65.0...v0.65.1) (2026-04-09)


### Bug Fixes

* **schemas:** add missing shecma exports ([6b91445](https://github.com/project-david-ai/entities-common/commit/6b91445babc684efcb0d344dffaaf29cd3ebfcbb))

# [0.65.0](https://github.com/project-david-ai/entities-common/compare/v0.64.1...v0.65.0) (2026-04-09)


### Features

* **schemas:** add deployment_schemas and clean up registry_schemas ([db2e9f5](https://github.com/project-david-ai/entities-common/commit/db2e9f50cf3a5d9618ec6d1d466f4c68fef8aaaa))

## [0.64.1](https://github.com/project-david-ai/entities-common/compare/v0.64.0...v0.64.1) (2026-04-04)


### Bug Fixes

* **check_admin_status:** correct doubled module path in UserModel import ([2e166d8](https://github.com/project-david-ai/entities-common/commit/2e166d8108b70fdf56cdc2fc43c8b6eaa4e93381))

# [0.64.0](https://github.com/project-david-ai/entities-common/compare/v0.63.0...v0.64.0) (2026-04-04)


### Features

* **utilities:** migrate _is_admin to projectdavid-common ([d3e70c0](https://github.com/project-david-ai/entities-common/commit/d3e70c0e5fa22cf14d66f32d40a41e42f94b4ee6))

# [0.63.0](https://github.com/project-david-ai/entities-common/compare/v0.62.0...v0.63.0) (2026-04-02)


### Features

* **schema:** support dynamic Sovereign Forge deployment models in StreamRequest — bypass static MODEL_MAP for vllm/vllm_dep_* identifiers ([a1cc669](https://github.com/project-david-ai/entities-common/commit/a1cc6692ea6bf7e116d85462d539a8ee4281074b))

# [0.62.0](https://github.com/project-david-ai/entities-common/compare/v0.61.5...v0.62.0) (2026-03-31)


### Features

* add DeactivateModelResponse and DeployBaseModelResponse schemas to registry_schemas and ValidationInterface ([19097f1](https://github.com/project-david-ai/entities-common/commit/19097f159af5a224425b3d03b3ce1d1eb59d7688))

## [0.61.5](https://github.com/project-david-ai/entities-common/compare/v0.61.4...v0.61.5) (2026-03-29)


### Bug Fixes

* change max_tokens default from 2048 to None to defer to model provider defaults ([c8d0855](https://github.com/project-david-ai/entities-common/commit/c8d085588aab17c05e92dad040c4f8159ac31fa9))

## [0.61.4](https://github.com/project-david-ai/entities-common/compare/v0.61.3...v0.61.4) (2026-03-29)


### Bug Fixes

* use correct secret PROD_PYPI_TOKEN ([bbec9c7](https://github.com/project-david-ai/entities-common/commit/bbec9c7863ae725ee54be3b0c7ec7788e2c2576c))

## [0.61.3](https://github.com/project-david-ai/entities-common/compare/v0.61.2...v0.61.3) (2026-03-29)


### Bug Fixes

* align release workflow with working services template ([d88547b](https://github.com/project-david-ai/entities-common/commit/d88547b66b7f9e315f69f6a150a5e621513ee986))

## [0.61.2](https://github.com/project-david-ai/entities-common/compare/v0.61.1...v0.61.2) (2026-03-29)


### Bug Fixes

* disable attestations, scope release permissions to job level ([18e2351](https://github.com/project-david-ai/entities-common/commit/18e235187238c842a88143ad8835d73db33b2523))

## [0.61.1](https://github.com/project-david-ai/entities-common/compare/v0.61.0...v0.61.1) (2026-03-29)


### Bug Fixes

* remove id-token write permission to prevent trusted publishing interference ([920c89f](https://github.com/project-david-ai/entities-common/commit/920c89fae33dff1c90fb003438195295fef60253))

# [0.61.0](https://github.com/project-david-ai/entities-common/compare/v0.60.0...v0.61.0) (2026-03-29)


### Bug Fixes

* clean UTF-8 NoBOM .gitignore ([915a7ca](https://github.com/project-david-ai/entities-common/commit/915a7ca0aaeac971f965a7a2603e2ab3d42469d7))


### Features

* add max_tokens to AssistantCreate/Read/Update schemas, Gold Standard CI, align black/isort to estate standard, remove file_service from common ([d58714d](https://github.com/project-david-ai/entities-common/commit/d58714d40f50d9b87260cb79ae9255406f9fc426))
* add max_tokens to AssistantCreate/Read/Update schemas, Gold Standard CI, align black/isort to estate standard, remove file_service from common ([eacde95](https://github.com/project-david-ai/entities-common/commit/eacde958af94599e28d79446b22db899e41a3563))
* Add model registry schemas ([ef7d47a](https://github.com/project-david-ai/entities-common/commit/ef7d47a338b5cc70758c30325cf44fe444bfbe9e))

# [0.61.0](https://github.com/project-david-ai/entities-common/compare/v0.60.0...v0.61.0) (2026-03-29)


### Bug Fixes

* clean UTF-8 NoBOM .gitignore ([915a7ca](https://github.com/project-david-ai/entities-common/commit/915a7ca0aaeac971f965a7a2603e2ab3d42469d7))


### Features

* add max_tokens to AssistantCreate/Read/Update schemas, Gold Standard CI, align black/isort to estate standard, remove file_service from common ([d58714d](https://github.com/project-david-ai/entities-common/commit/d58714d40f50d9b87260cb79ae9255406f9fc426))
* add max_tokens to AssistantCreate/Read/Update schemas, Gold Standard CI, align black/isort to estate standard, remove file_service from common ([eacde95](https://github.com/project-david-ai/entities-common/commit/eacde958af94599e28d79446b22db899e41a3563))
* Add model registry schemas ([ef7d47a](https://github.com/project-david-ai/entities-common/commit/ef7d47a338b5cc70758c30325cf44fe444bfbe9e))

# [0.60.0](https://github.com/project-david-ai/entities-common/compare/v0.59.0...v0.60.0) (2026-03-23)


### Features

* Add stream bool to stream_schema.py ([1b0d9ae](https://github.com/project-david-ai/entities-common/commit/1b0d9ae4784476369e3f165a5aac94a9b6540171))

# [0.59.0](https://github.com/project-david-ai/entities-common/compare/v0.58.0...v0.59.0) (2026-03-23)


### Features

* Add tensor_parallel_size to ActivateModelResponse and update model_config ([72ed4a7](https://github.com/project-david-ai/entities-common/commit/72ed4a700a06a044aba3506b029c625f2d7d81cd))

# [0.58.0](https://github.com/project-david-ai/entities-common/compare/v0.57.0...v0.58.0) (2026-03-22)


### Features

* Add fine-tuned model key `vllm/david-ft` to `VLLM_MODELS` in AI model map ([e37dea6](https://github.com/project-david-ai/entities-common/commit/e37dea64dc71e7540d5812b72794286f9d7cbf44))

# [0.57.0](https://github.com/project-david-ai/entities-common/compare/v0.56.0...v0.57.0) (2026-03-21)


### Features

* Add offline ([f635226](https://github.com/project-david-ai/entities-common/commit/f635226d5ed0230f54d24c649e70a1ec2f6c9841))

# [0.56.0](https://github.com/project-david-ai/entities-common/compare/v0.55.1...v0.56.0) (2026-03-20)


### Features

* Add fine-tuned model key `vllm/david-ft` to `VLLM_MODELS` in AI model map ([fb58a79](https://github.com/project-david-ai/entities-common/commit/fb58a79066e74436f4780288650ccede1d075c01))

## [0.55.1](https://github.com/project-david-ai/entities-common/compare/v0.55.0...v0.55.1) (2026-03-20)


### Bug Fixes

* Update AI model compatibility dict ([cc78091](https://github.com/project-david-ai/entities-common/commit/cc780912f7009e3523ab759129de34aa5bbe7647))
* Update training schema with `updated_at` and `deleted_at` fields to align with SQLAlchemy model changes ([a94d571](https://github.com/project-david-ai/entities-common/commit/a94d571340649c32d9a60efebc353949c79e2423))

# [0.55.0](https://github.com/project-david-ai/entities-common/compare/v0.54.0...v0.55.0) (2026-03-19)


### Features

* Add TrainingQueueItem to training schema ([4077ecf](https://github.com/project-david-ai/entities-common/commit/4077ecfdbac1c4c5bce970b2219a627407723e30))

# [0.54.0](https://github.com/project-david-ai/entities-common/compare/v0.53.0...v0.54.0) (2026-03-19)


### Features

* Add JSON Linesfeat MIME: Add MIME type mapping type to constants for `.jsonl` files ([63bbc67](https://github.com/project-david-ai/entities-common/commit/63bbc679f1cbd336cb8285de5c5f588985171c32))

# [0.53.0](https://github.com/project-david-ai/entities-common/compare/v0.52.0...v0.53.0) (2026-03-19)


### Features

* Add TrainingQueueList schema to validation imports and constants ([17c24fa](https://github.com/project-david-ai/entities-common/commit/17c24fa1e74aaf1e8c287dab1d9828202724316c))

# [0.52.0](https://github.com/project-david-ai/entities-common/compare/v0.51.0...v0.52.0) (2026-03-19)


### Features

* Add FileService implementation and expand training schemas ([f28cb42](https://github.com/project-david-ai/entities-common/commit/f28cb42ef0707962a857c39430e04dd5786baa4b))

# [0.51.0](https://github.com/project-david-ai/entities-common/compare/v0.50.0...v0.51.0) (2026-03-19)


### Features

* Add FileService implementation and expand training schemas ([a91e03b](https://github.com/project-david-ai/entities-common/commit/a91e03b044c3af9321550b317d96ac0e845b41ee))

# [0.50.0](https://github.com/project-david-ai/entities-common/compare/v0.49.0...v0.50.0) (2026-03-17)


### Features

* Refine training schemas with file metadata fields ([e4915d6](https://github.com/project-david-ai/entities-common/commit/e4915d6b99df19643913a534a720af9dfeb73463))

# [0.49.0](https://github.com/project-david-ai/entities-common/compare/v0.48.0...v0.49.0) (2026-03-17)


### Features

* Add SQLAlchemy ORM base and update dependencies ([3f8fd1e](https://github.com/project-david-ai/entities-common/commit/3f8fd1e9276521e3a59bdb121aa3029540ec2aa7))

# [0.48.0](https://github.com/project-david-ai/entities-common/compare/v0.47.0...v0.48.0) (2026-03-17)


### Features

* Add training schemas for datasets, jobs, and fine-tuned models ([d8b5591](https://github.com/project-david-ai/entities-common/commit/d8b55916edc48d3a00e9d36731bcb65fc3726f21))

# [0.47.0](https://github.com/project-david-ai/entities-common/compare/v0.46.0...v0.47.0) (2026-03-13)


### Features

* Add new Qwen and Nvidia models to AI model map ([4d77fa9](https://github.com/project-david-ai/entities-common/commit/4d77fa9c631948729d9fa3b848f2b09cf8f83f59))

# [0.46.0](https://github.com/project-david-ai/entities-common/compare/v0.45.0...v0.46.0) (2026-03-13)


### Features

* Add minicpm-v:8b to AI model map ([5ba57da](https://github.com/project-david-ai/entities-common/commit/5ba57da9cb8c10769b659ac2a48fc520e5007373))

# [0.45.0](https://github.com/project-david-ai/entities-common/compare/v0.44.0...v0.45.0) (2026-03-13)


### Features

* Add Qwen3.5-4B to VLLM_MODELS map ([06de6cb](https://github.com/project-david-ai/entities-common/commit/06de6cb4ddea7b5cd626f92aef1da7f3ecd9ded9))

# [0.44.0](https://github.com/project-david-ai/entities-common/compare/v0.43.1...v0.44.0) (2026-03-12)


### Features

* Add attachments support and refine Message schema fields ([b422001](https://github.com/project-david-ai/entities-common/commit/b422001fb5433a382e81957a6278a7287e83ef25))

## [0.43.1](https://github.com/project-david-ai/entities-common/compare/v0.43.0...v0.43.1) (2026-03-12)


### Bug Fixes

* update PLATFORM_TOOLS import path in assistants_schema ([c205da5](https://github.com/project-david-ai/entities-common/commit/c205da5b60c48a72512ad6f33622ebd7710b9d88))

# [0.43.0](https://github.com/project-david-ai/entities-common/compare/v0.42.0...v0.43.0) (2026-03-12)


### Bug Fixes

* update PLATFORM_TOOLS import path in assistants_schema ([45b15d3](https://github.com/project-david-ai/entities-common/commit/45b15d39d194cd1dacdca49c2daa981d0f94bdeb))


### Features

* Expand VLLM_MODELS with additional Qwen, Mistral, Llama, Phi, Gemma, DeepSeek, and InternVL2 entries ([7e8a3fa](https://github.com/project-david-ai/entities-common/commit/7e8a3fa2b6339c2d63b7bcf0b21a555b3e651ddf))
* Refactor PLATFORM_TOOLS structure to use a list and update entries ([f072d0a](https://github.com/project-david-ai/entities-common/commit/f072d0a6d78a227632bebf5222d7b1fd13e8c239))
* Update message content schema to support multimodal content types ([b59c602](https://github.com/project-david-ai/entities-common/commit/b59c602333128e5d5deb72b31875bdea9d543608))

# [0.42.0](https://github.com/project-david-ai/entities-common/compare/v0.41.0...v0.42.0) (2026-03-11)


### Features

* Add VLLM_MODELS to model map. ([3e4d811](https://github.com/project-david-ai/entities-common/commit/3e4d8117e0acbe58ae0c37d3c7a3ffd7b177363b))

# [0.41.0](https://github.com/project-david-ai/entities-common/compare/v0.40.1...v0.41.0) (2026-03-07)


### Features

* add optional owner_id to Thread schemas and update participant_ids description ([2980ce5](https://github.com/project-david-ai/entities-common/commit/2980ce5cd4f6dd093a0a711848e492a3e9932d27))

## [0.40.1](https://github.com/project-david-ai/entities-common/compare/v0.40.0...v0.40.1) (2026-03-07)


### Bug Fixes

* remove unused service_token field from StreamRequest schema ([354eda1](https://github.com/project-david-ai/entities-common/commit/354eda1c8de29c1747104fe655d339d32e3189ab))

# [0.40.0](https://github.com/project-david-ai/entities-common/compare/v0.39.0...v0.40.0) (2026-03-07)


### Features

* add optional service_token to StreamRequest schema ([d75c18b](https://github.com/project-david-ai/entities-common/commit/d75c18b99a3cc443ee3c5385a0cf287cc046e41c))

# [0.39.0](https://github.com/project-david-ai/entities-common/compare/v0.38.0...v0.39.0) (2026-03-06)


### Features

* add optional owner_id to AssistantRead schema. ([8d639b5](https://github.com/project-david-ai/entities-common/commit/8d639b59f91c9c5fb61e0eff878ffe6033d65b59))

# [0.38.0](https://github.com/project-david-ai/entities-common/compare/v0.37.0...v0.38.0) (2026-03-06)


### Features

* add optional meta_data field to StreamRequest schema ([88e22b6](https://github.com/project-david-ai/entities-common/commit/88e22b6c8ea7bc725c94296ed5e7bfabbaff51bd))

# [0.37.0](https://github.com/project-david-ai/entities-common/compare/v0.36.0...v0.37.0) (2026-03-04)


### Features

* add OLLAMA_MODELS registry with local inference routing prefix ([6d2aff4](https://github.com/project-david-ai/entities-common/commit/6d2aff4c135e741d011a0054c92887088751812e))

# [0.36.0](https://github.com/project-david-ai/entities-common/compare/v0.35.0...v0.36.0) (2026-03-03)


### Features

* Add file_search to PLATFORM_TOOLS ([68db291](https://github.com/project-david-ai/entities-common/commit/68db2912a4508b827a8567a2c2d4440612345955))

# [0.35.0](https://github.com/project-david-ai/entities-common/compare/v0.34.0...v0.35.0) (2026-02-27)


### Features

* Add batfish_schema.py ([c6cf308](https://github.com/project-david-ai/entities-common/commit/c6cf308acf12d7d528eb222c03065fdbe15eef40))

# [0.34.0](https://github.com/project-david-ai/entities-common/compare/v0.33.0...v0.34.0) (2026-02-27)


### Features

* Add batfish_schema.py ([c314016](https://github.com/project-david-ai/entities-common/commit/c314016739d01d13fe4a8c0715cc884dbfa0585b))

# [0.33.0](https://github.com/project-david-ai/entities-common/compare/v0.32.0...v0.33.0) (2026-02-27)


### Features

* Add  generate_snapshot_id ([46c94bc](https://github.com/project-david-ai/entities-common/commit/46c94bc9c7b930d5865868c6c119aea0e7095358))

# [0.32.0](https://github.com/project-david-ai/entities-common/compare/v0.31.0...v0.32.0) (2026-02-27)


### Features

* new batfish_schema.py ([9f67506](https://github.com/project-david-ai/entities-common/commit/9f67506ca2c97699e4262e4e98c96b03c54a1ee8))

# [0.31.0](https://github.com/project-david-ai/entities-common/compare/v0.30.0...v0.31.0) (2026-02-27)


### Features

* batfish_schema.py ([c718127](https://github.com/project-david-ai/entities-common/commit/c71812786776a6d3aed7a4c7f99092ee04aa56ad))

# [0.30.0](https://github.com/project-david-ai/entities-common/compare/v0.29.1...v0.30.0) (2026-02-25)


### Features

* add PLATFORM_TOOLS in plaform_tools.py ([e14cd67](https://github.com/project-david-ai/entities-common/commit/e14cd671bc0044dd8c6fa045e9bf41d0c0087e0f))

## [0.29.1](https://github.com/project-david-ai/entities-common/compare/v0.29.0...v0.29.1) (2026-02-24)


### Bug Fixes

* scope inventory to user_id, remove assistant_id partition key ([d634754](https://github.com/project-david-ai/entities-common/commit/d63475452609264614097dabd0365d9ac7c43c93))

# [0.29.0](https://github.com/project-david-ai/entities-common/compare/v0.28.0...v0.29.0) (2026-02-24)


### Features

* add engineer field to Assistant validation schemas (Create, Read, Update) ([8ec24f5](https://github.com/project-david-ai/entities-common/commit/8ec24f5e53b1af118419a7330412e99c2e3db60e))

# [0.28.0](https://github.com/project-david-ai/entities-common/compare/v0.27.1...v0.28.0) (2026-02-24)


### Features

* add engineer field to Assistant validation schemas (Create, Read, Update) ([faeace7](https://github.com/project-david-ai/entities-common/commit/faeace7e9add252c7fb36495fd13c302f19276a5))

## [0.27.1](https://github.com/project-david-ai/entities-common/compare/v0.27.0...v0.27.1) (2026-02-23)


### Bug Fixes

* remove 'provider' field from StreamRequest schema ([7ff7d2f](https://github.com/project-david-ai/entities-common/commit/7ff7d2fc1c51aa4c0c230503a3310ca2e16d9c7d))

# [0.27.0](https://github.com/frankie336/entities_common/compare/v0.26.0...v0.27.0) (2026-02-12)


### Features

* Add together-ai/Qwen/Qwen3-Next-80B-A3B-Instruct/deep-research to routing. ([b02afd4](https://github.com/frankie336/entities_common/commit/b02afd474f2a821ba56047caa8746af4d40ace0b))

# [0.26.0](https://github.com/frankie336/entities_common/compare/v0.25.0...v0.26.0) (2026-02-11)


### Bug Fixes

* Reserve platform tool names ([1b2cd3d](https://github.com/frankie336/entities_common/commit/1b2cd3d04fe6c782ebebb661060332734a55a7c6))


### Features

* Add deep_research toggle to assistants_schema.py ([496786c](https://github.com/frankie336/entities_common/commit/496786cc0607a4dc52bfdbb21c9e63d0a2b3d4e9))
* Add deep_research toggle to assistants_schema.py ([dad34db](https://github.com/frankie336/entities_common/commit/dad34dba559be6e025e0da84c85e881c9330fa19))
* Add deep_research toggle to assistants_schema.py ([6b78732](https://github.com/frankie336/entities_common/commit/6b78732dbcc39bee44df73d2adfb113d1a0a9518))

# [0.25.0](https://github.com/frankie336/entities_common/compare/v0.24.1...v0.25.0) (2026-02-10)


### Features

* Add web_access param to assistants_schema.py ([1865987](https://github.com/frankie336/entities_common/commit/1865987ff5c744c7c1c24342eacb8969f99a74e9))
* Add web_access param to assistants_schema.py ([38c4565](https://github.com/frankie336/entities_common/commit/38c4565d69c19a3fea8a81a3dd407b84a6db1cff))
* Add web_access param to assistants_schema.py ([c314317](https://github.com/frankie336/entities_common/commit/c3143176cde9e8bd6ee84b4e2adc90a30719a361))

## [0.24.1](https://github.com/frankie336/entities_common/compare/v0.24.0...v0.24.1) (2026-02-10)


### Bug Fixes

* update TOGETHER_AI_MODELS ([bb53e69](https://github.com/frankie336/entities_common/commit/bb53e698832ac1d5940f54dea87351e5edb26094))

# [0.24.0](https://github.com/frankie336/entities_common/compare/v0.23.1...v0.24.0) (2026-02-10)


### Features

* Add DeviceIngest schema ([6fad231](https://github.com/frankie336/entities_common/commit/6fad2316a2c5464de0438ff8e778d9676f745e2d))

## [0.23.1](https://github.com/frankie336/entities_common/compare/v0.23.0...v0.23.1) (2026-02-08)


### Bug Fixes

* turn off logging ([3052836](https://github.com/frankie336/entities_common/commit/305283621ce676c2557a9bfc9d77d00b30369911))

# [0.23.0](https://github.com/frankie336/entities_common/compare/v0.22.0...v0.23.0) (2026-02-07)


### Features

* Implement ToolValidator ([864fa6a](https://github.com/frankie336/entities_common/commit/864fa6af4ea0772a1526cadc375ee43a2814d48d))
* Implement ToolValidator ([ab20f5b](https://github.com/frankie336/entities_common/commit/ab20f5b32e6fd8b09f0ec76193b5f52fa933b7c8))

# [0.22.0](https://github.com/frankie336/entities_common/compare/v0.21.9...v0.22.0) (2026-02-05)


### Features

* add decision_telemetry, agent_mode to assistants_schema.py ([8768298](https://github.com/frankie336/entities_common/commit/8768298c0669c86b6549d3ebf7cb85ea888a5c63))

## [0.21.9](https://github.com/frankie336/entities_common/compare/v0.21.8...v0.21.9) (2026-02-01)


### Bug Fixes

* Resolve issues ActionRead decision_payload renamed to decision ([a073954](https://github.com/frankie336/entities_common/commit/a0739549e9d498aed7e1b11b39f22e8748be3b44))

## [0.21.8](https://github.com/frankie336/entities_common/compare/v0.21.7...v0.21.8) (2026-01-31)


### Bug Fixes

* Add decision_payload and confidence_score to ActionRead schema ([61d1e37](https://github.com/frankie336/entities_common/commit/61d1e379ed61e5617ada7c04fcd76bd9340c4fe1))

## [0.21.7](https://github.com/frankie336/entities_common/compare/v0.21.6...v0.21.7) (2026-01-29)


### Bug Fixes

* Add many new TogetherAI models to TOGETHER_AI_MODELS ([140b7aa](https://github.com/frankie336/entities_common/commit/140b7aababca215458ad643b7e2edb58bb839cbe))

## [0.21.6](https://github.com/frankie336/entities_common/compare/v0.21.5...v0.21.6) (2026-01-27)


### Bug Fixes

* Update AI model compatibility dict ([e7c3334](https://github.com/frankie336/entities_common/commit/e7c3334f9dcf7150c3df01ff464a9d55586733a5))

## [0.21.5](https://github.com/frankie336/entities_common/compare/v0.21.4...v0.21.5) (2026-01-25)


### Bug Fixes

* Remove Tools schema ([85698bc](https://github.com/frankie336/entities_common/commit/85698bc2f895ae3100f01d4c91bd6e0caba72945))

## [0.21.4](https://github.com/frankie336/entities_common/compare/v0.21.3...v0.21.4) (2026-01-25)


### Bug Fixes

* refactor tools field in AssistantUpdate ([11cb730](https://github.com/frankie336/entities_common/commit/11cb73097b21350ff10089b2feda523ab9edf115))

## [0.21.3](https://github.com/frankie336/entities_common/compare/v0.21.2...v0.21.3) (2026-01-25)


### Bug Fixes

* Update TOGETHER_AI_MODELS dictionary ([05a2166](https://github.com/frankie336/entities_common/commit/05a21661c29f4ed8819b0a9781a186a09b3d2ace))

## [0.21.2](https://github.com/frankie336/entities_common/compare/v0.21.1...v0.21.2) (2026-01-24)


### Bug Fixes

* Update TOGETHER_AI_MODELS dictionary ([7ebe3e6](https://github.com/frankie336/entities_common/commit/7ebe3e698a45420efcc446a5ad95b30e1bb99e52))

## [0.21.1](https://github.com/frankie336/entities_common/compare/v0.21.0...v0.21.1) (2026-01-19)


### Bug Fixes

* Update messages_schema.py with too_call_id param ([51f3b2f](https://github.com/frankie336/entities_common/commit/51f3b2f617775624a3e0c0244f74ef900bde46e9))
* Update messages_schema.py with too_call_id param ([5988bda](https://github.com/frankie336/entities_common/commit/5988bdad22d333c000d93050dfe3399c050cc14b))

# [0.21.0](https://github.com/frankie336/entities_common/compare/v0.20.0...v0.21.0) (2026-01-19)


### Bug Fixes

* Update actions_schema.py with too_call_id param ([80c967f](https://github.com/frankie336/entities_common/commit/80c967f5652ad92dda7de46eeb42c999bb33aaa1))


### Features

* Remove support for proprietary models. ([ef340ca](https://github.com/frankie336/entities_common/commit/ef340caefdb4c28012d5d887e06b058c74b93c8d))

# [0.20.0](https://github.com/frankie336/entities_common/compare/v0.19.1...v0.20.0) (2026-01-17)


### Features

* Add support for models: ([9c94fda](https://github.com/frankie336/entities_common/commit/9c94fda988da656038cf1f5f7077d38387fb3eaa))

## [0.19.1](https://github.com/frankie336/entities_common/compare/v0.19.0...v0.19.1) (2026-01-17)


### Bug Fixes

* break up MODEL_MAP ([174e554](https://github.com/frankie336/entities_common/commit/174e554e0be974e6a996e1b4cad49d615894668c))

# [0.19.0](https://github.com/frankie336/entities_common/compare/v0.18.0...v0.19.0) (2025-10-14)


### Features

* **runs:** make truncation_strategy optional on create; add safe migration to string w/ default 'auto' ([8d14e11](https://github.com/frankie336/entities_common/commit/8d14e11fb2fe2a9d9a07bde68572375712f78604))
* **runs:** make truncation_strategy optional on create; add safe migration to string w/ default 'auto' ([258542c](https://github.com/frankie336/entities_common/commit/258542cc7c1d32d616ec9aa6e8920af501487b6e))

# [0.18.0](https://github.com/frankie336/entities_common/compare/v0.17.19...v0.18.0) (2025-10-12)


### Features

* **runs:** make truncation_strategy optional on create; add safe migration to string w/ default 'auto' ([4e11c8b](https://github.com/frankie336/entities_common/commit/4e11c8bc2cf9c299e9343635f2f38ee61b8564eb))

## [0.17.19](https://github.com/frankie336/entities_common/compare/v0.17.18...v0.17.19) (2025-08-26)


### Bug Fixes

* TruncationStrategy Enum. ([c0511d7](https://github.com/frankie336/entities_common/commit/c0511d71b1b6ef3393759781c916293f952fed5a))

## [0.17.18](https://github.com/frankie336/entities_common/compare/v0.17.17...v0.17.18) (2025-08-26)


### Bug Fixes

* TruncationStrategy Enum. ([cd6e2d1](https://github.com/frankie336/entities_common/commit/cd6e2d161f5a67f42fa894b99655eee880b61eab))

## [0.17.17](https://github.com/frankie336/entities_common/compare/v0.17.16...v0.17.17) (2025-08-25)


### Bug Fixes

* tool_choice to optional. ([5e0a719](https://github.com/frankie336/entities_common/commit/5e0a7194124f671a463a2f63cb56a131c85597f7))

## [0.17.16](https://github.com/frankie336/entities_common/compare/v0.17.15...v0.17.16) (2025-08-22)


### Bug Fixes

* set incomplete_details type to string ([fafffa1](https://github.com/frankie336/entities_common/commit/fafffa1f16008fdd14f603066406b7285f7aff6d))

## [0.17.15](https://github.com/frankie336/entities_common/compare/v0.17.14...v0.17.15) (2025-08-21)


### Bug Fixes

* set incomplete_details type to string ([34af8e7](https://github.com/frankie336/entities_common/commit/34af8e70b1363299e3fd8409dc0308e7f1b5a73a))

## [0.17.14](https://github.com/frankie336/entities_common/compare/v0.17.13...v0.17.14) (2025-08-21)


### Bug Fixes

* Normalize time stamps to epoch integer format instead of datetime. ([ed4673e](https://github.com/frankie336/entities_common/commit/ed4673e9a8f5d382dcde1156f8505c1534dab2ae))

## [0.17.13](https://github.com/frankie336/entities_common/compare/v0.17.12...v0.17.13) (2025-08-13)


### Bug Fixes

* correctly import RunListResponse ([9fe0e50](https://github.com/frankie336/entities_common/commit/9fe0e505eaa240ffed5e210dcaa949fdadd38527))

## [0.17.12](https://github.com/frankie336/entities_common/compare/v0.17.11...v0.17.12) (2025-08-12)


### Bug Fixes

* add RunListResponse ([9b5ea72](https://github.com/frankie336/entities_common/commit/9b5ea72ba94b7eccd88ee6d1ca2588e4633dc8e4))

## [0.17.11](https://github.com/frankie336/entities_common/compare/v0.17.10...v0.17.11) (2025-07-10)


### Bug Fixes

* Add MessageDeleted to schema's ([c36af00](https://github.com/frankie336/entities_common/commit/c36af007be63b90c3c3cda1e135f51b6bb7e74fe))

## [0.17.10](https://github.com/frankie336/entities_common/compare/v0.17.9...v0.17.10) (2025-07-09)


### Bug Fixes

* properly expose MessagesList ([2a47066](https://github.com/frankie336/entities_common/commit/2a47066101952f7b98a6ff66f75cb6ac78ff8dc1))

## [0.17.9](https://github.com/frankie336/entities_common/compare/v0.17.8...v0.17.9) (2025-07-09)


### Bug Fixes

* MessagesList schema for message list envelope. ([291d12e](https://github.com/frankie336/entities_common/commit/291d12ea9256132ce06807c7a19622e020168a58))

## [0.17.8](https://github.com/frankie336/entities_common/compare/v0.17.7...v0.17.8) (2025-07-08)


### Bug Fixes

* Expose ThreadUpdate ([1fb582c](https://github.com/frankie336/entities_common/commit/1fb582cf5bfc410ac9fda0433a39157b092a1578))

## [0.17.7](https://github.com/frankie336/entities_common/compare/v0.17.6...v0.17.7) (2025-07-06)


### Bug Fixes

* Expose ThreadDeleted ([03c8367](https://github.com/frankie336/entities_common/commit/03c8367c81c58f15728d441f8195eea32b299a8a))
* Expose ThreadDeleted ([1eaa8b3](https://github.com/frankie336/entities_common/commit/1eaa8b3de66c5be452b23962eb87d4f0db4ba6f1))

## [0.17.6](https://github.com/frankie336/entities_common/compare/v0.17.5...v0.17.6) (2025-07-06)


### Bug Fixes

* Add DeleteThread schema2. ([7308392](https://github.com/frankie336/entities_common/commit/73083922c44ded6668feae199f96743bb782b381))

## [0.17.5](https://github.com/frankie336/entities_common/compare/v0.17.4...v0.17.5) (2025-07-06)


### Bug Fixes

* Add DeleteThread schema. ([8fb4cf4](https://github.com/frankie336/entities_common/commit/8fb4cf49197788d9955ec3a768522c9a08969c60))

## [0.17.4](https://github.com/frankie336/entities_common/compare/v0.17.3...v0.17.4) (2025-07-06)


### Bug Fixes

* Update AssistantUpdate with new schema. ([79af8c7](https://github.com/frankie336/entities_common/commit/79af8c768c53fa58fe7fe43cffffb0490924408c))

## [0.17.3](https://github.com/frankie336/entities_common/compare/v0.17.2...v0.17.3) (2025-06-30)


### Bug Fixes

* Remove platform_tools from schema requirement. ([2eb208a](https://github.com/frankie336/entities_common/commit/2eb208a71318a725ca8601973c8390669c5db062))

## [0.17.2](https://github.com/frankie336/entities_common/compare/v0.17.1...v0.17.2) (2025-05-15)


### Bug Fixes

* enforce specific platform tool types ([60b7bbe](https://github.com/frankie336/entities_common/commit/60b7bbed62a37af20214f64de49f3b9da7a5acda))
* enforce specific platform tool types ([421ce35](https://github.com/frankie336/entities_common/commit/421ce3562a9eaf352481cf0ee009001940bd43c7))

## [0.17.1](https://github.com/frankie336/entities_common/compare/v0.17.0...v0.17.1) (2025-05-14)


### Bug Fixes

* user-id logic ([f95411d](https://github.com/frankie336/entities_common/commit/f95411d710b64279a6fbdb6a3b203bdd4bef533c))

# [0.17.0](https://github.com/frankie336/entities_common/compare/v0.16.2...v0.17.0) (2025-05-13)


### Features

* Associate runs with user_id ([5621874](https://github.com/frankie336/entities_common/commit/56218742d85515951c79f51f3550bad5c9f0cfe1))

## [0.16.2](https://github.com/frankie336/entities_common/compare/v0.16.1...v0.16.2) (2025-05-09)


### Bug Fixes

* add file_search to PLATFORM_TOOLS ([61481c5](https://github.com/frankie336/entities_common/commit/61481c55328caf9c1c3540096bf79c7d7d65f107))

## [0.16.1](https://github.com/frankie336/entities_common/compare/v0.16.0...v0.16.1) (2025-05-08)


### Bug Fixes

* participant ID optional param ([e98b1d2](https://github.com/frankie336/entities_common/commit/e98b1d2156074e3d5b5c00615dc3507e6a360514))

# [0.16.0](https://github.com/frankie336/entities_common/compare/v0.15.1...v0.16.0) (2025-05-08)


### Features

* PLATFORM_ASSISTANT_ID_MAP ([0875f9b](https://github.com/frankie336/entities_common/commit/0875f9b417b12fe2ae400684f00081f0d8778188))
* PLATFORM_ASSISTANT_ID_MAP ([3b9dd5d](https://github.com/frankie336/entities_common/commit/3b9dd5ddbb6b330da4fff641be518175cbd3ff42))
* PLATFORM_ASSISTANT_ID_MAP ([8e23d18](https://github.com/frankie336/entities_common/commit/8e23d18ab9d7759467a8321f775e8c65e43eaaa8))
* PLATFORM_ASSISTANT_ID_MAP ([9e71cc6](https://github.com/frankie336/entities_common/commit/9e71cc68f6c115b2263089944ead7f5fdd276e54))

## [0.15.1](https://github.com/frankie336/entities_common/compare/v0.15.0...v0.15.1) (2025-05-07)


### Bug Fixes

* Pydantic schema – make participant_ids optional ([dfc6a55](https://github.com/frankie336/entities_common/commit/dfc6a55be35754c9f40fecdf9c34bce357c194ed))

# [0.15.0](https://github.com/frankie336/entities_common/compare/v0.14.1...v0.15.0) (2025-05-04)


### Features

* Add support to display line and page numbers in vector search output ([882eff4](https://github.com/frankie336/entities_common/commit/882eff499310c26fe04ba46e100cabc34bb95708))

## [0.14.1](https://github.com/frankie336/entities_common/compare/v0.14.0...v0.14.1) (2025-05-04)


### Bug Fixes

* Adding support for structured vector search output ([e5111f7](https://github.com/frankie336/entities_common/commit/e5111f7e662336c2439151c7d384d7018e8bcf83))

# [0.14.0](https://github.com/frankie336/entities_common/compare/v0.13.1...v0.14.0) (2025-05-04)


### Features

* Adding support for structured vector search output ([2914ae0](https://github.com/frankie336/entities_common/commit/2914ae0a14e7315eaa03c6112d2e8338472548e1))

## [0.13.1](https://github.com/frankie336/entities_common/compare/v0.13.0...v0.13.1) (2025-05-01)


### Bug Fixes

* Adding  tool_resources schema. ([e665ae2](https://github.com/frankie336/entities_common/commit/e665ae27109a48b86dcbe651c69d3a8b684acb95))

# [0.13.0](https://github.com/frankie336/entities_common/compare/v0.12.0...v0.13.0) (2025-04-30)


### Features

* Drop user_id from create_vector_store(), inferring it from the API key. Add list_my_vector_stores() (token-scoped) and deprecates the old get_stores_by_user() ([747412e](https://github.com/frankie336/entities_common/commit/747412ea45bcf1b5d236f753e94a6f8a778427ad))

# [0.12.0](https://github.com/frankie336/entities_common/compare/v0.11.0...v0.12.0) (2025-04-29)


### Features

* add tools_resources field ([a7dd99d](https://github.com/frankie336/entities_common/commit/a7dd99df88b300edf006626ff3cae569fd0135ed))

# [0.11.0](https://github.com/frankie336/entities_common/compare/v0.10.7...v0.11.0) (2025-04-27)


### Features

* adding platform_tools ([abf3757](https://github.com/frankie336/entities_common/commit/abf3757da2f578d1b64b22418b0b5f0d7ee8cbb8))

## [0.10.7](https://github.com/frankie336/entities_common/compare/v0.10.6...v0.10.7) (2025-04-22)


### Bug Fixes

*  created_at ---> ISO format ([bc6a609](https://github.com/frankie336/entities_common/commit/bc6a609d60382b28c16239c86db1fa37bc02f202))

## [0.10.6](https://github.com/frankie336/entities_common/compare/v0.10.5...v0.10.6) (2025-04-22)


### Bug Fixes

*  FileUploadRequest ([7cafa84](https://github.com/frankie336/entities_common/commit/7cafa842bc269e280091c689986c323c1528bbd2))
*  FileUploadRequest ([9078875](https://github.com/frankie336/entities_common/commit/9078875e9683499a44d6c52fa6d80f21ed499a91))

## [0.10.5](https://github.com/frankie336/entities_common/compare/v0.10.4...v0.10.5) (2025-04-22)


### Bug Fixes

*  Expose FileDeleteResponse ([04a64a8](https://github.com/frankie336/entities_common/commit/04a64a8e4d69ad19f87f141e2de5b37f042a19f4))

## [0.10.4](https://github.com/frankie336/entities_common/compare/v0.10.3...v0.10.4) (2025-04-22)


### Bug Fixes

*  Delete duplicate files.py ([69a54a1](https://github.com/frankie336/entities_common/commit/69a54a129e0e7c8320bdc2e73eff0b74ef374a9b))
*  Delete duplicate files.py ([5c2447b](https://github.com/frankie336/entities_common/commit/5c2447bc9adc4c0d594cc449c483076766cbbf30))
*  Delete duplicate files.py ([a96a52e](https://github.com/frankie336/entities_common/commit/a96a52ec71a14680839bf5e9ca97be66e79726e3))

## [0.10.3](https://github.com/frankie336/entities_common/compare/v0.10.2...v0.10.3) (2025-04-21)


### Bug Fixes

*  FileDeleteResponse ([396e5e8](https://github.com/frankie336/entities_common/commit/396e5e874a8379fab7963351c8f97838f32e9787))
*  FileDeleteResponse ([6879f19](https://github.com/frankie336/entities_common/commit/6879f193bf84a9a73dbf72632e37315b24fd59f5))
*  FileDeleteResponse ([49f521c](https://github.com/frankie336/entities_common/commit/49f521cf720d3a7a45179b6b1254d6a26da320d5))

## [0.10.2](https://github.com/frankie336/entities_common/compare/v0.10.1...v0.10.2) (2025-04-21)


### Bug Fixes

*  FileUploadRequest ([42d9f23](https://github.com/frankie336/entities_common/commit/42d9f239c1e98cc64750ec9f674eef9d9bfb3e1e))

## [0.10.1](https://github.com/frankie336/entities_common/compare/v0.10.0...v0.10.1) (2025-04-21)


### Bug Fixes

* File validation ([8bc7d03](https://github.com/frankie336/entities_common/commit/8bc7d0357f52533ed0e029a616792343c87b8aba))
* File validation1 ([f683c06](https://github.com/frankie336/entities_common/commit/f683c068eb23711d3cd86a968d6ddbcd7ab77c9d))

# [0.10.0](https://github.com/frankie336/entities_common/compare/v0.9.0...v0.10.0) (2025-04-17)


### Features

* add support for new models ([245b383](https://github.com/frankie336/entities_common/commit/245b38320b1e0cb611ef7a2e37ca9f7e54ba9e6f))
* add support for new models1 ([ba1f9ad](https://github.com/frankie336/entities_common/commit/ba1f9add466fbfeb1a79911e344e8b293f5aa7cf))

# [0.9.0](https://github.com/frankie336/entities_common/compare/v0.8.0...v0.9.0) (2025-04-17)


### Bug Fixes

* -"hyperbolic/Qwen/wen2.5-72B-Instruct": "Qwen/Qwen2.5-72B-Instruct", ([fc34b90](https://github.com/frankie336/entities_common/commit/fc34b90f7f8445407b85d8705bd7fac60c0c6e0d))


### Features

* add support for new models ([b45ba96](https://github.com/frankie336/entities_common/commit/b45ba96e18b2da811dc3ed40d86a3a68088ec2ac))

# [0.8.0](https://github.com/frankie336/entities_common/compare/v0.7.1...v0.8.0) (2025-04-17)


### Features

* add new model support ([cd94ced](https://github.com/frankie336/entities_common/commit/cd94ceddaad8ab4898d81b936ad2416a473cb4ee))

## [0.7.1](https://github.com/frankie336/entities_common/compare/v0.7.0...v0.7.1) (2025-04-17)


### Bug Fixes

* remove-quen-dupes ([de4fe6d](https://github.com/frankie336/entities_common/commit/de4fe6d321ee71462f29698fb4fc746a6dc4d95f))

# [0.7.0](https://github.com/frankie336/entities_common/compare/v0.6.0...v0.7.0) (2025-04-17)


### Features

* Qwen/QwQ-32B-Preview ([4cf7707](https://github.com/frankie336/entities_common/commit/4cf77078b37f344a5976178e2ba6cc17789caa69))

# [0.6.0](https://github.com/frankie336/entities_common/compare/v0.5.0...v0.6.0) (2025-04-14)


### Features

* Qwen/QwQ-32B-Preview ([4e34bbe](https://github.com/frankie336/entities_common/commit/4e34bbe860b3345d8cab1415eb74dd3afd0fbd77))
* Qwen/QwQ-32B-Preview ([2ca37d6](https://github.com/frankie336/entities_common/commit/2ca37d6205e25d4c87957eefebc83b3f5fe15f7e))

# [0.5.0](https://github.com/frankie336/entities_common/compare/v0.4.1...v0.5.0) (2025-04-14)


### Features

* Qwen/QwQ-32B-Preview ([ac3d4e6](https://github.com/frankie336/entities_common/commit/ac3d4e6884f62ae1a55abfab8aa8dba5820144a5))

## [0.4.1](https://github.com/frankie336/entities_common/compare/v0.4.0...v0.4.1) (2025-04-13)


### Bug Fixes

* StreamRequest ([5cf752e](https://github.com/frankie336/entities_common/commit/5cf752e4485cd47774a0219c47350348ae7873e5))

# [0.4.0](https://github.com/frankie336/entities_common/compare/v0.3.1...v0.4.0) (2025-04-12)


### Bug Fixes

* remove StreamRequest conflict. ([68a4536](https://github.com/frankie336/entities_common/commit/68a4536b56447c85b301fc8d913f58d7f55ef776))
* remove StreamRequest conflict. ([35301dd](https://github.com/frankie336/entities_common/commit/35301ddc35b40d9c6853a839ce2331eff05eff0e))


### Features

* Implement API key protected routes ([900203e](https://github.com/frankie336/entities_common/commit/900203eea08de85ec8c9e02d2285574c4fab57c4))
* Implement API key protected routes ([a394e08](https://github.com/frankie336/entities_common/commit/a394e086b05a7ab44b87fcc3aa36b528f4e64274))
* Implement API key protected routes ([3208d38](https://github.com/frankie336/entities_common/commit/3208d382e2bc804f6ed8e133d344dad79f007fb1))
* Implement API key protected routes ([4cd0421](https://github.com/frankie336/entities_common/commit/4cd0421ea63ad8cc02e3dc384920915114062bff))
* Implement API key protected routes ([5dcc028](https://github.com/frankie336/entities_common/commit/5dcc028332c473b0f6f6cb06766e6b688783798a))
* Implement API key protected routes ([788cade](https://github.com/frankie336/entities_common/commit/788cade223c12cce1c83c75d6bab1c7261c5cce6))

## [0.3.1](https://github.com/frankie336/entities_common/compare/v0.3.0...v0.3.1) (2025-04-11)


### Bug Fixes

* remove StreamRequest conflict. ([59b970c](https://github.com/frankie336/entities_common/commit/59b970cc681cc42f4531dd465fbbb21b94b5c1b4))
* remove StreamRequest conflict. ([d0a2d85](https://github.com/frankie336/entities_common/commit/d0a2d85ac8a084fc2f6b23065ec1ff04b4842564))
* remove StreamRequest conflict. ([fbf32e9](https://github.com/frankie336/entities_common/commit/fbf32e997c840880412869cf2a4c96e0046949af))

# [0.3.0](https://github.com/frankie336/entities_common/compare/v0.2.1...v0.3.0) (2025-04-11)


### Bug Fixes

* hyperbolic/deepseek-ai/DeepSeek-V3-0324 model map ([7210f0c](https://github.com/frankie336/entities_common/commit/7210f0c0a59610b6c390d64b7e3053c565fb6c15))
* hyperbolic/deepseek-ai/DeepSeek-V3-0324 model map ([215d424](https://github.com/frankie336/entities_common/commit/215d4244dbbfefca24b6fa05fd3fee20d64c1616))


### Features

* Add support for all google models. ([996e0df](https://github.com/frankie336/entities_common/commit/996e0dfffce49fedc5cd1f1ec4cd0ffbbf139428))
* add support for websockets ([ca18742](https://github.com/frankie336/entities_common/commit/ca18742b43aacfebd453882507373698ab575b31))
* Implement modular constants ([1a345cb](https://github.com/frankie336/entities_common/commit/1a345cb42d87dcadc2877df48150919102a5e035))
* Implement modular constants ([cae537c](https://github.com/frankie336/entities_common/commit/cae537cc0511c41a2f66d108888d393f92b23851))

## [0.2.1](https://github.com/frankie336/entities_common/compare/v0.2.0...v0.2.1) (2025-04-10)


### Bug Fixes

* MODEL_MAP types. ([d1a8568](https://github.com/frankie336/entities_common/commit/d1a85688e2831c9f9014ccd5d0e5666d3ac6af37))

# [0.2.0](https://github.com/frankie336/entities_common/compare/v0.1.16...v0.2.0) (2025-04-10)


### Features

* Add support for all google models. ([0eff4d3](https://github.com/frankie336/entities_common/commit/0eff4d356acb834e36e3459b02ed6c165beae0ae))
* add support for websockets ([3a52965](https://github.com/frankie336/entities_common/commit/3a529653173ad6e5512e5b0d8c73b51dbfb19486))

## [0.1.16](https://github.com/frankie336/entities_common/compare/v0.1.15...v0.1.16) (2025-04-08)


### Bug Fixes

* fastapi dependency ([dfb77c1](https://github.com/frankie336/entities_common/commit/dfb77c172b593ed9d931b7ab4de6b4ac57ecb066))
* formatting ([9947ab2](https://github.com/frankie336/entities_common/commit/9947ab2c544a6c8e8e1753df028e45aed2b57426))
* formatting ([1e45d1f](https://github.com/frankie336/entities_common/commit/1e45d1fa0df2ac846a4cbbb57b140a92c4be940e))
* imports ([ed69c32](https://github.com/frankie336/entities_common/commit/ed69c32167f1864bc9c8e5d53e995eaeea3c6be2))
* install black ([998f911](https://github.com/frankie336/entities_common/commit/998f91149c4e820a3a242b77023637944a6bd8ec))
* name migration ([71e3a28](https://github.com/frankie336/entities_common/commit/71e3a288089b3ad25406f9d21957b7c0adedfd2c))
* TEST_PYPI_URL ([c705014](https://github.com/frankie336/entities_common/commit/c705014fe94d64ea9522a301cc9f54bd96308783))
* TEST_PYPI_URL2 ([1dd07dc](https://github.com/frankie336/entities_common/commit/1dd07dcd0da8c839adcec50431e548d1a6412270))
* workflow ([2267aee](https://github.com/frankie336/entities_common/commit/2267aeed89a7646943966c134be21a7913b08199))

## [0.1.15](https://github.com/frankie336/entities_common/compare/v0.1.14...v0.1.15) (2025-04-08)


### Bug Fixes

* Imports order ([075742d](https://github.com/frankie336/entities_common/commit/075742d51e75ddb8d86ae79e0f9b11eb6cf4c1f8))

## [0.1.14](https://github.com/frankie336/entities_common/compare/v0.1.13...v0.1.14) (2025-04-07)


### Bug Fixes

* schemas.vectors ([53bfb45](https://github.com/frankie336/entities_common/commit/53bfb4569876add37f56d83de6c4604bde1dfbd9))

## [0.1.13](https://github.com/frankie336/entities_common/compare/v0.1.12...v0.1.13) (2025-04-07)


### Bug Fixes

* vector_file meta_data issue ([dc958bd](https://github.com/frankie336/entities_common/commit/dc958bd940a034bc53517e24f2399086671819e3))

## [0.1.12](https://github.com/frankie336/entities_common/compare/v0.1.11...v0.1.12) (2025-04-06)


### Bug Fixes

* workflow2 ([0285db9](https://github.com/frankie336/entities_common/commit/0285db9f315235578d911f35a4cd5019a86ec560))

## [0.1.11](https://github.com/frankie336/entities_common/compare/v0.1.10...v0.1.11) (2025-04-06)


### Bug Fixes

* dependency ([b48dac5](https://github.com/frankie336/entities_common/commit/b48dac5a3f432d6d869cb6a160ca616ddb8e4ca2))
* dependency 2 ([8407f0b](https://github.com/frankie336/entities_common/commit/8407f0b58dd0e4607652bee59c70a7f6032a6549))
* requirements-dev.txt ([2f1299b](https://github.com/frankie336/entities_common/commit/2f1299bf4bc9699782ba012a93b342292c3058d9))
* test ([abe4e39](https://github.com/frankie336/entities_common/commit/abe4e396fb42439a528bc82f6c337dfe31234cb1))
* test_tag_release.yml ([0620759](https://github.com/frankie336/entities_common/commit/06207599e89d6edc902d2bcae9bf225345066e2e))
* vectors.py ([73054e3](https://github.com/frankie336/entities_common/commit/73054e3d6d4328c6c7a958c99a64ab4eee8ade9c))
* workflow ([4b5a6e4](https://github.com/frankie336/entities_common/commit/4b5a6e41f7bb5311a33ba7ac6b51feb4e0435ed6))

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/)
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.1.10] - 2025-04-05

### Added

- `entities_common.utilities.load_environment` module:
  - `is_inside_container()` – Detects Docker container execution.
  - `get_env_file()` – Picks `.env.dev` or `.env.docker` based on context.
  - `load_environment()` – Loads environment variables from the right file, with host/container overrides.

- GitHub Actions: `publish.yml` now builds and publishes to Test PyPI on version tag push (`v*.*.*`).
- Added support for Pydantic v2 across all schema modules:
  - Migrated all `@validator` usages to `@field_validator` or `@model_validator`.
  - Replaced deprecated `min_items`, `example`, and legacy keyword usage.

### Changed

- Enforced formatting with `black` (line length = 100).
- CI now includes `flake8` for PEP8 linting (`max-line-length = 79`).
- All schema classes now use `ConfigDict` instead of legacy `Config`.

### Fixed

- `twine` not being found in GitHub Actions `Check built files` step — resolved by installing `twine` explicitly.
- 403 Forbidden error on Test PyPI uploads — resolved by properly storing `TEST_PYPI_TOKEN` in GitHub secrets.
