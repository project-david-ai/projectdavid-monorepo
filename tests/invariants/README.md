# Domain invariant suite

Executable form of the constitution (`.specify/memory/constitution.md`) and of the domain model
in `specs/` (the overview in `001-platform-baseline/`, one spec per bounded context in `002` to
`012`). Every invariant in `invariants.yaml` is proved by at least one
test here; known gaps are strict expected failures; `mutation/kill_list.yaml` lists the faults
the suite is required to catch.

```bash
python -m pytest -m "not mutation"   # invariants, gaps, registry (about 50 s)
python -m pytest                     # plus the 218 required mutants (about 4.5 min)
```

Production code is imported read-only (from this checkout, or from `INVARIANTS_CODE_ROOT`);
nothing here edits `packages/` or `apps/`. A fixed gap stays in the catalogue as `status: closed`,
with its regression tests and at least one required mutant that reopens it. Setup, the kill-list workflow and how to change an
invariant: `specs/001-platform-baseline/quickstart.md`.

| File | Purpose |
|---|---|
| `invariants.yaml` | the catalogue: contexts, invariants, gaps (single source of truth) |
| `test_<context>.py` | the proofs, marked `@pytest.mark.invariant(...)` and `@gap(...)` |
| `test_registry.py` | catalogue, markers, kill list, contracts and context specs agree |
| `test_harness.py` | the suite imports the configured code root |
| `test_kill_list.py` | the required kill list, as part of the suite |
| `mutation/run_kill_list.py` | applies one mutant to a temporary copy and runs its tests (`--context NAME` for one bounded context) |
| `render_contracts.py` | regenerates `specs/001-platform-baseline/contracts/*.md` and each context spec's `contracts/invariants.md` |
