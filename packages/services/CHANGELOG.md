## [1.2.2](https://github.com/project-david-ai/projectdavid-services/compare/v1.2.1...v1.2.2) (2026-11-16)


### Bug Fixes

* **files:** default uploads to permanent retention ([a3ec5f1](https://github.com/project-david-ai/projectdavid-services/commit/a3ec5f1180eb7a2c8904bd108e02ee6ac8c04f62))

## [1.8.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.7.0...services-v1.8.0) (2027-01-02)


### Features

* **core:** sign in to MCP servers, DeepSeek's own API, native tool calls, an API reference, and images from one list of packages ([1465ada](https://github.com/project-david-ai/projectdavid-monorepo/commit/1465adae31961f759e2945c9a445c8f913e4b4f9))


### Bug Fixes

* **services:** ask for what the package uses, and say how new it may be ([ad85b41](https://github.com/project-david-ai/projectdavid-monorepo/commit/ad85b41849b2ae5feb98786454e0d0ad421ffcac))

## [1.7.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.6.1...services-v1.7.0) (2026-12-31)


### Features

* **core:** an AWS account for agents, one answer per tool call, safer defaults, and specs that match the code ([2a9b956](https://github.com/project-david-ai/projectdavid-monorepo/commit/2a9b956448e73f28126d19c93156f665431de203))


### Documentation

* hold the repairs of how data is kept and deleted to rules ([18fcfdb](https://github.com/project-david-ai/projectdavid-monorepo/commit/18fcfdbc04cf2c0e6eb22d1ea8a8484bcea5124a))
* say that the hosted service needs no commercial licence ([f81ff8a](https://github.com/project-david-ai/projectdavid-monorepo/commit/f81ff8a945f984ec7fa13fe2d966e0a4b3f560f0))

## [1.6.1](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.6.0...services-v1.6.1) (2026-12-30)


### Bug Fixes

* reconcile licensing notices and package authors with terms of use ([09e27ac](https://github.com/project-david-ai/projectdavid-monorepo/commit/09e27acad0aeaede31b037c6d157573e201f9a3f))
* reconcile licensing notices and package authors with terms of use ([c475e14](https://github.com/project-david-ai/projectdavid-monorepo/commit/c475e14d36ab40946084f0fc9bf329072fd1edad))

## [1.6.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.5.0...services-v1.6.0) (2026-12-28)


### Features

* rebuild the specs from dev and close the gaps they found ([b3d0faf](https://github.com/project-david-ai/projectdavid-monorepo/commit/b3d0fafc838f1f777952d3c8ae3a63ff1f22a677))


### Bug Fixes

* close what a fresh reading of the branch found in runs, limits and upgrades ([61f7197](https://github.com/project-david-ai/projectdavid-monorepo/commit/61f719726b7deddc93fed0e29ab3106be1d2d755))
* **core,services:** enforce tenant ownership across internal and background file readers ([0969b23](https://github.com/project-david-ai/projectdavid-monorepo/commit/0969b23da6bb2463a3f2f70a0f2145a20ba7fe03))
* **core,services:** enforce tenant ownership across internal and background file readers ([ce62f95](https://github.com/project-david-ai/projectdavid-monorepo/commit/ce62f954f6fbe00c7ef2db6652e6614b62c31767))
* **files:** store and serve a file whatever its name, or refuse it ([388e27d](https://github.com/project-david-ai/projectdavid-monorepo/commit/388e27d33afa27ce2eee688b88606136ba76318f))
* index local uploads, end a cancelled reply, report an unhealthy local root ([4a89f06](https://github.com/project-david-ai/projectdavid-monorepo/commit/4a89f0645b51c9cedeb6015fba56ca4dd3084909))
* **packages:** declare floors that hold every imported name, and check them in CI ([54b71bc](https://github.com/project-david-ai/projectdavid-monorepo/commit/54b71bcd1fd6f5017422ad91c42f56269707a949))
* **storage:** bound what one owner stores and stream downloads ([b496412](https://github.com/project-david-ai/projectdavid-monorepo/commit/b496412d605aa21e2162e2cf2aac00f2d70778ab))
* **storage:** remove the bytes of uploads that stopped before their commit ([c64e44b](https://github.com/project-david-ai/projectdavid-monorepo/commit/c64e44b7cf2a2aa1c7e11e9971c87d80abe647bc))

## [1.5.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.4.0...services-v1.5.0) (2026-12-22)


### Features

* **storage:** add configurable local/S3 storage backend for FileStorage ([c302706](https://github.com/project-david-ai/projectdavid-monorepo/commit/c3027069eaf45e15ade18b9599e8bf22090affe4))
* **storage:** add configurable local/S3 storage backend for FileStorage ([54ae9d9](https://github.com/project-david-ai/projectdavid-monorepo/commit/54ae9d98e88d0ffd60e95d824d66c4aa8f1113c0))

## [1.4.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.3.1...services-v1.4.0) (2026-12-14)


### Features

* integrate managed Qwen inference and secure multimodal execution ([0b13904](https://github.com/project-david-ai/projectdavid-monorepo/commit/0b139045a6136848dc26e91c10bdc6d07d601b90))
* managed inference and secure multimodal execution ([a07ccfe](https://github.com/project-david-ai/projectdavid-monorepo/commit/a07ccfe25c53326642c9f8fa44576f0dc19801d8))

## [1.3.1](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.3.0...services-v1.3.1) (2026-12-12)


### Bug Fixes

* close the remaining Spec Kit gaps (GAP-02, 03 and 05 to 18) ([f7f5062](https://github.com/project-david-ai/projectdavid-monorepo/commit/f7f50620e5ad3839d67ae7e75442531efb36dd1b))
* **services:** answer another tenant's file exactly like a missing one ([e2ff20f](https://github.com/project-david-ai/projectdavid-monorepo/commit/e2ff20f2ae023d39c9ccc36881424b6355b6a294))
* **services:** list the class of a failed connection attempt, not its text ([c206318](https://github.com/project-david-ai/projectdavid-monorepo/commit/c206318abc71f03ba3fb960283d783dc8708c390))
* **services:** read only live files and keep storage errors out of responses ([73f68a0](https://github.com/project-david-ai/projectdavid-monorepo/commit/73f68a08af245d15df69bda2ac15caab1163960e))

## [1.3.0](https://github.com/project-david-ai/projectdavid-monorepo/compare/services-v1.2.2...services-v1.3.0) (2026-12-10)


### Features

* release native vector ingestion SDK ([c30ed5b](https://github.com/project-david-ai/projectdavid-monorepo/commit/c30ed5b2f969ef6ce3c5b27e1f7a021c14cb8cb6))
* **services:** support transactional file upload extensions ([5791e32](https://github.com/project-david-ai/projectdavid-monorepo/commit/5791e3275315995b5517d8abc5a4f1d0595ba247))
* transactional generated artifact uploads ([481df17](https://github.com/project-david-ai/projectdavid-monorepo/commit/481df17a830afc3ea29eca109e1bad01047b3cfa))


### Bug Fixes

* **platform:** distribute core 1.66 production images ([7f6d01b](https://github.com/project-david-ai/projectdavid-monorepo/commit/7f6d01b8b0e05d6cfdc8311d5cd04d2bf8024dda))
* **platform:** publish updated Core 1.69 image pins ([51a5f20](https://github.com/project-david-ai/projectdavid-monorepo/commit/51a5f20b9a0bed9614d5c1802f5f4ee042d4614b))

## [1.2.1](https://github.com/project-david-ai/projectdavid-services/compare/v1.2.0...v1.2.1) (2026-04-05)


### Bug Fixes

* **deps:** relax projectdavid-orm pin to minimum version constraint ([b798e17](https://github.com/project-david-ai/projectdavid-services/commit/b798e17cb8c10d3437edf0fcaa12ec08ca3e2971))
* **imports:** replace internal ORM path with top-level package import ([12309f5](https://github.com/project-david-ai/projectdavid-services/commit/12309f54e5f4fce5b414f703ace83b64353a95f7))

# [1.2.0](https://github.com/project-david-ai/projectdavid-services/compare/v1.1.0...v1.2.0) (2026-03-29)


### Bug Fixes

* bump "projectdavid-orm==1.2.0" ([5ea125d](https://github.com/project-david-ai/projectdavid-services/commit/5ea125d1b5a1b1802256b6a3dcee8977ef1d4b1e))
* bump "projectdavid-orm==1.4.0" ([8084080](https://github.com/project-david-ai/projectdavid-services/commit/8084080ee32c8b473bbc4d1863e7e43efcb86194))
* bump projectdavid-orm to 1.1.10 in pyproject.toml ([c15e980](https://github.com/project-david-ai/projectdavid-services/commit/c15e980421404e954c3915e0ebbbc842563d0c78))
* bump projectdavid-orm to 1.1.12 in pyproject.toml ([d349f11](https://github.com/project-david-ai/projectdavid-services/commit/d349f11bfd7f6ed605927f52095641e089cd69e0))


### Features

* bump projectdavid-orm to 1.6.0, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([f8d7115](https://github.com/project-david-ai/projectdavid-services/commit/f8d71153e768a85a02c6033732d9ea9319a56617))
* bump projectdavid-orm to 1.6.1 ([f3d8f31](https://github.com/project-david-ai/projectdavid-services/commit/f3d8f3141b4a39d813aaa8c63f5a2c8cc85c65b0))

# [1.1.0](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.12...v1.1.0) (2026-03-29)


### Bug Fixes

* bump "projectdavid-orm==1.5.0" ([984aae0](https://github.com/project-david-ai/projectdavid-services/commit/984aae0537d749f0b7d267cda9e04d6f36b2b1e9))


### Features

* bump projectdavid-orm to 1.6.0, Gold Standard CI, PolyForm licence, COMMERCIAL.md, SECURITY.md, pre-commit, mypy ([45f6082](https://github.com/project-david-ai/projectdavid-services/commit/45f6082c329c9fb205d6f7b97de1000164c5e31c))

## [1.0.12](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.11...v1.0.12) (2026-03-23)


### Bug Fixes

* bump "projectdavid-orm==1.2.0" ([d168a33](https://github.com/project-david-ai/projectdavid-services/commit/d168a3316fefc9acc4a47a21cece4d4a21e003f0))
* bump "projectdavid-orm==1.4.0" ([dff054d](https://github.com/project-david-ai/projectdavid-services/commit/dff054de0261c46e3a97b1e63b66bdcc7ba491ed))
* bump projectdavid-orm to 1.1.10 in pyproject.toml ([e2366b0](https://github.com/project-david-ai/projectdavid-services/commit/e2366b083eb4191062c1ad7d44e596d6b8c65ee6))
* bump projectdavid-orm to 1.1.12 in pyproject.toml ([dbdab52](https://github.com/project-david-ai/projectdavid-services/commit/dbdab52511eab8897bb24e31d3588be3295943da))

## [1.0.11](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.10...v1.0.11) (2026-03-22)


### Bug Fixes

* bump "projectdavid-orm==1.2.0" ([638620c](https://github.com/project-david-ai/projectdavid-services/commit/638620ca147959196b720cfc3629138259b760d2))
* bump projectdavid-orm to 1.1.10 in pyproject.toml ([518c42d](https://github.com/project-david-ai/projectdavid-services/commit/518c42d216180fc368a7e7ac7de62ad9a37c2834))
* bump projectdavid-orm to 1.1.12 in pyproject.toml ([85bbc7d](https://github.com/project-david-ai/projectdavid-services/commit/85bbc7d04ea9943add8cf6acfc66893eb7a619a8))

## [1.0.10](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.9...v1.0.10) (2026-03-21)


### Bug Fixes

* bump projectdavid-orm to 1.1.12 in pyproject.toml ([ba5a0a6](https://github.com/project-david-ai/projectdavid-services/commit/ba5a0a6f73199590f791ef939955c42e6439b8ea))

## [1.0.9](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.8...v1.0.9) (2026-03-20)


### Bug Fixes

* bump projectdavid-orm to 1.1.10 in pyproject.toml ([608c1c4](https://github.com/project-david-ai/projectdavid-services/commit/608c1c4cf6d9135c2cd1ab521f46ffe2e088e932))

## [1.0.8](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.7...v1.0.8) (2026-03-19)


### Bug Fixes

* bump projectdavid-orm==1.1.9 ([61c820d](https://github.com/project-david-ai/projectdavid-services/commit/61c820d73710d0c9b004f13a1a7d6efb8eb892f8))

## [1.0.7](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.6...v1.0.7) (2026-03-19)


### Bug Fixes

* relax content type check in `validate_file_type` method ([1b83b29](https://github.com/project-david-ai/projectdavid-services/commit/1b83b2981c1bdfa324e2aaf04271c996cdc495cc))
* remove unused FastAPI dependency from pyproject.toml ([600554e](https://github.com/project-david-ai/projectdavid-services/commit/600554edb8b2a660c6609a3757061d25b8baf028))
* remove version constraint for fastapi in pyproject.toml ([954cc53](https://github.com/project-david-ai/projectdavid-services/commit/954cc539fb90da72a525b62f54693211c0ea584f))
* update README to reflect package rename to `projectdavid-services` ([fa451c9](https://github.com/project-david-ai/projectdavid-services/commit/fa451c910a0871354004a4c05027ca5a07fc6429))

## [1.0.6](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.5...v1.0.6) (2026-03-19)


### Bug Fixes

* pin versions for projectdavid_common and projectdavid-orm in pyproject.toml ([5bd30c2](https://github.com/project-david-ai/projectdavid-services/commit/5bd30c2a49d5591f3133e2dca5a65ad39e4a846f))
* pin versions for projectdavid_common and projectdavid-orm in pyproject.toml ([952a923](https://github.com/project-david-ai/projectdavid-services/commit/952a923ac3fbbf77e4a254fc82ce2e6e5e4df7ce))

## [1.0.5](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.4...v1.0.5) (2026-03-19)


### Bug Fixes

* pin versions for projectdavid_common and projectdavid-orm in pyproject.toml ([81e2409](https://github.com/project-david-ai/projectdavid-services/commit/81e240997f0afa120d5f1a0ae2e226b3f878a249))
* pin versions for projectdavid_common and projectdavid-orm in pyproject.toml ([6985464](https://github.com/project-david-ai/projectdavid-services/commit/6985464cdd027f6a036b530161fa32962a8ec8c9))

## [1.0.4](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.3...v1.0.4) (2026-03-18)


### Bug Fixes

* remove unused FastAPI dependency from pyproject.toml ([5b075ef](https://github.com/project-david-ai/projectdavid-services/commit/5b075eff7bd96be2c12ad3ea9f0d3396dc7875b8))

## [1.0.3](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.2...v1.0.3) (2026-03-18)


### Bug Fixes

* remove version constraint for fastapi in pyproject.toml ([2ef59d3](https://github.com/project-david-ai/projectdavid-services/commit/2ef59d3933814d678567d79274f0d904d3c0c4c4))

## [1.0.2](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.1...v1.0.2) (2026-03-18)


### Bug Fixes

* update README to reflect package rename to `projectdavid-services` ([f946bd7](https://github.com/project-david-ai/projectdavid-services/commit/f946bd7df468d2427dcb4f21bea506a6a97a61bc))

## [1.0.1](https://github.com/project-david-ai/projectdavid-services/compare/v1.0.0...v1.0.1) (2026-03-18)


### Bug Fixes

* update GitHub Actions workflow permissions and cleanup comments ([3ed5113](https://github.com/project-david-ai/projectdavid-services/commit/3ed51137fb0eef0f65af371875f7458dbe6b1760))

# 1.0.0 (2026-03-18)


### Features

* removed ORM models and renamed package to `projectdavid-services`. ([ae680b2](https://github.com/project-david-ai/projectdavid-services/commit/ae680b28fc0bb5db7405e3c9f353f6d7fd7bf6de))

# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

---
