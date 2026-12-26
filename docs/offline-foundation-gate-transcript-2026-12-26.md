# G01 offline foundation gate — completed run (2026-12-26)

Runbook: [docs/offline-foundation-gate.md](offline-foundation-gate.md). Spec:
[planning/work-packages/g01-offline-foundation-gate.md](../planning/work-packages/g01-offline-foundation-gate.md).

## Environment

| Item | Value |
| --- | --- |
| Date | 2026-12-26 |
| Repository revision | `63d8da3655cd339beda75c2d9536ed7864f22db0` (`63d8da3`) |
| OS | macOS 15.0 (Darwin 24.0.0, arm64) |
| Obsidian | 1.16.2 (running app; CLI-driven round trip) |
| Python | 3.12.12 (managed by uv) |
| uv | project-pinned lock (`uv lock --check` clean) |
| Provisioned embedding model | `Qdrant/bge-small-en-v1.5-onnx-Q` @ `aa8f8b060edb00e03bfdd08813a2949946c8ba55`; `model_optimized.onnx` sha256 `51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431` |

HEAD was `63d8da3`; the worktree also carried the uncommitted L01–L05 closure changes
(specs, docs, tests) that were part of the tested state, per the operator's
leave-uncommitted workflow.

All commands were run from the repository root. No provider credentials were used;
no network services other than the one-time model download.

## Automated commands and results

| Command | Result |
| --- | --- |
| `uv lock --check` | `Resolved 52 packages` — lock fresh |
| `uv run --locked ruff check src tests` | `All checks passed!` |
| `uv run --locked pytest -q` | **228 passed, 2 skipped in 93.25s** |
| `uv build` | `dist/vex-0.1.0.tar.gz`, `dist/vex-0.1.0-py3-none-any.whl` |
| `uv run --locked pytest tests/integration/test_offline_foundation.py -q` | **1 passed in 25.33s** |
| `uv run --locked --extra semantic pytest tests/search/test_search.py -q -k "provisioned or model"` | **2 passed in 29.26s** (real `FastEmbedAdapter` against the provisioned model cache) |

## Gate check mapping

Each acceptance item from the spec maps to a gate-test step in
`tests/integration/test_offline_foundation.py::test_offline_foundation_operator_workflow`:

1. **Legacy migration plan → apply → retry → empty replan.** Steps 1–3: the 3-record
   legacy corpus (`tests/fixtures/offline_foundation/legacy/`: Organization, reusable
   Deal-Flow offering mapped to a Product, buyer Opportunity linked to both) planned
   with 0 blockers, applied to a fresh vault, re-applied from the same manifest
   (identical receipt, unchanged bytes), and a fresh empty plan produced zero planned
   changes.
2. **Offline dual-clone Markdown edit + cited search.** Steps 4–5: two clones share a
   bare repository with `GIT_TERMINAL_PROMPT=0` and isolated Git config; a Markdown
   body edit syncs clone A → B; the search index is built and refreshed from the
   updated bytes and returns a citation to the edited record.
3. **Typed update on a stale revision.** Step 6: `vex update` with a stale expected
   revision exits with code 4 (`EXIT_CONFLICT`) and leaves the record bytes intact.
4. **Dirty-draft sync.** Step 7: a local uncommitted draft survives sync without
   being stashed, cleaned, or overwritten.
5. **Conflict resolution.** Step 8: conflicting versions produce base/local/incoming
   preservation for explicit review.
6. **Fresh-clone rebuild.** Step 9: a fresh clone rebuilds the index from synced bytes
   with no provider access.

Receipt distinction (per spec): retry of the same manifest returns the original
receipt; a fresh empty plan produces zero planned changes. Both are asserted inside
the gate test itself (identical receipts on re-apply; `changes == []` on the fresh
plan, imported bytes untouched).

## Prerequisite baselines

| Package | Status at gate time | Evidence |
| --- | --- | --- |
| L01 vault engine | Complete (row 13) | `tests/vault/test_engine.py` 22 tests |
| L02 Git sync | Complete (row 14) | `tests/sync/test_sync.py` 21 tests |
| L03 search | Complete (row 15) | `tests/search/test_search.py` 14 tests + provisioned model |
| L04 CLI | Complete (row 16) | `tests/cli/test_cli_contract.py` 16 tests + wheel entrypoint test |
| L05 migration | Complete (row 17) | `tests/migration/test_migration_acceptance.py` 9 tests + full-graph import |

## Human acceptance: Obsidian round trip (completed 2026-12-26)

Editor: **Obsidian 1.16.2** (installer reports 1.16.2 asar; note the prior gate run
used 1.15.1 — this run records the currently installed version). The gate vault was
built at `/tmp/vex-g01-gate-2026-12-26/g01-gate-vault` (clone of a gated bare remote,
vault id `vault_g01_obsidian`, seeded from `tests/fixtures/offline_foundation/legacy/`
with the migration importer, actor `g01-gate-operator`). Obsidian was restarted once so
the folder registered as a vault; thereafter every step ran through the running app.

With the bare remote renamed offline (`origin.git` → `origin-offline.git`) for the
whole round trip:

1. **Editor save through Obsidian.** `obsidian vault="g01-gate-vault" append path="Opportunities/atlas-buyer--45f52048a735ff63.md" content="\n# Obsidian operator note\n\nobsidian-quartz-roundtrip-2026-12-26\n"` appended through the editor. The 483-byte YAML frontmatter was **byte-identical** before and after; the new file revision is `sha256:09a4d702a201367833683ef1d3982fe7fa7184f2540d5e1b823f04ed1a0a6de4`.
2. **CLI get / validate / cited search against the Obsidian edit.** `vex get opp_gate_buyer` returned the same revision and body token; `vex validate` valid; `vex search obsidian-quartz-roundtrip-2026-12-26` returned one hit with citation `vault_id=vault_g01_obsidian`, `record_id=opp_gate_buyer`, `relative_path=Opportunities/atlas-buyer--45f52048a735ff63.md`, `heading_path=["Obsidian operator note"]`, lines 31–31, revision `sha256:09a4d702...` — matching the file bytes exactly.
3. **Revision-checked CLI change to a different field on the same note.** `vex execute` `update_record` with `expected_revision=sha256:09a4d702...` and `field_changes={"stage": "qualified"}` exited 0 and produced revision `sha256:5440cc1af0166c06bbf5643680b46c5ffb92fa864f75d...`; replaying with the now-stale revision exited **4** (`stale_revision`). (An earlier attempt with `stage: "qualification"` exited 2 `invalid_record`, confirming the schema gate.)
4. **Reopen in Obsidian.** `obsidian open path=...` reopened the note; `property:read name="stage"` returned `qualified` (the CLI's typed write is visible in the editor); the Obsidian-authored body section and token were intact; `obsidian open path="Organizations/gate-capital--97b9c4f6ccd0f313.md"` opened the linked Organization from the body wikilink.
5. The remote was restored and the working tree committed at head `810197d30d67581765a841a4979dc8e8a96fcfdb` (clean status).

Obsidian version note: the app auto-updated to 1.16.2 between the prior gate run
(1.15.1) and this run; this transcript records the version actually tested.

## Model and search evidence

- Provisioning: `uv run --locked --extra semantic python -c "from vex.search import provision_model; provision_model()"` succeeded against the pinned Hugging Face commit above.
- Semantic search: `FastEmbedAdapter` (`src/vex/search/embeddings.py`, `DEFAULT_MODEL_ID = "BAAI/bge-small-en-v1.5"`, `DEFAULT_DIMENSIONS = 384`) exercised with the provisioned cache; 2 tests passed.
- CLI wiring: the `vex` CLI search command uses the configured embedding adapter; the provisioned-model run is reachable via the `semantic` extra without a hard dependency.

## Unresolved criteria

None. All automated gate checks, the provisioned-model run, and the Obsidian
round trip passed at revision `63d8da3`. L04/L05 prerequisites are Complete with
evidence.