# G01 Offline foundation gate

Start after L04. Accept after L05 and verify the prerequisite evidence for L04 and L05 in the [tracker](../../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx). G02 consumes the gate result.

## Implementation review

L02 already tests divergent clones, dirty worktree preservation, conflict recovery and direct rejection at a synthetic remote. L03 tests working-tree citations, deletion and rebuild. L04 exposes the installed CLI and L05 has a manifest-driven migration entry point in the current checkout. These are component checks. The gate needs one operator workflow that proves the components work together. L04 and L05 have code in the worktree while the tracker records both as `Not started`. Confirm the accepted baselines before recording a gate pass.

Two behaviors matter for the gate. The CLI currently calls search without an embedding adapter, so the provisioned-model run needs the L03 Python entry point or a CLI configuration delivered by L04. A scratch run also confirmed that reapplying the same migration manifest returns the original receipt. A fresh replan contains zero record changes, and applying that empty manifest currently creates an audit-only receipt. Keep that distinction in the evidence.

| Reuse | Source |
| --- | --- |
| Existing clone and test remote setup | [sync tests](../../tests/sync/test_sync.py), [git sync guide](../../docs/git-sync.md) |
| Search and offline model checks | [search tests](../../tests/search/test_search.py), [compatibility notes](../../docs/search-compatibility.md) |
| CLI contract and real executable | [CLI guide](../../docs/cli.md), [CLI package](../../src/vex/cli/main.py) |
| Migration plan and approved apply | [L05 spec](l05-crm-logic-migration.md), [migration tests](../../tests/migration/test_migration_engine.py) |

## Deliverables and scope

- Own `tests/integration/test_offline_foundation.py`, new synthetic gate fixtures under `tests/fixtures/offline_foundation/` if needed, and `docs/offline-foundation-gate.md` for the human walkthrough and evidence. Route defects to the owning package with a reproducer.
- Run the installed `vex` entry point in subprocesses and assert exit codes and parsed JSON. Use `python -m vex.migration` for import. Use real scratch Git repositories, the L02 bare gate, and real local LanceDB. Use synthetic actors and records.
- Keep the automated gate credential-free. Model-dependent behavior has a separate acceptance run with a pre-provisioned local model. Use a deterministic embedding adapter only for supplemental automated hybrid coverage. Run Obsidian explicitly for editor acceptance.

## Build the integrated test

1. Use a pytest temp directory for a seed vault, a local bare remote and two clones A and B with distinct Git identity settings. Isolate Git configuration from the developer machine, set `GIT_TERMINAL_PROMPT=0` and point `VEX_STATE_DIR` at a directory outside the scratch vaults. Resolve all Git paths explicitly. Seed using the installed `vex init` command.
2. In seed, run migration `plan --source SRC --vault SEED --manifest FILE`. Inspect the counts and require zero blockers. Apply with the manifest and explicit synthetic actor. Apply the same manifest again and assert the same receipt, record count, IDs and bytes. Generate a fresh manifest and require zero planned record changes. Include at least one imported Deal represented by a Product with offering details, one buyer Opportunity linked to it, and a retained evidence or organization link. Assert contents through CLI `get` and L01 validation. Keep the manifest outside the vault. Install the synthetic receive gate and publish seed to the branch used for cloning. Supply the documented receive-side test actor.
3. Give both clones the seed head and make the bare remote temporarily unavailable to both. Leave unrelated paths untouched. In A mimic an editor save by directly editing a managed record's Markdown body under a known heading. In B run a typed record update against its current byte revision. Use distinct records for the required independent edit scenario. Assert A's `vex get` reads the new bytes, `vex validate` passes, and a search for a unique body token returns the expected vault ID, record ID, relative path, heading, source lines and exact working-tree revision. Compare the citation against file bytes and check that B cannot see A's edit yet. While disconnected, check at least one CLI get, list, validate and write or search against each clone. Assert a stale typed update returns exit 4 and leaves bytes unchanged. Explicitly commit both edits locally and record the resulting heads. Restore the same bare remote without changing branch history.
4. Add an uncommitted draft to a clone and invoke CLI sync. Assert exit 4, `dirty_worktree`, and unchanged draft bytes, Git staging index and HEAD. Remove only the test-owned draft, then sync A and B until both converge. Assert the remote contains both offline changes. Inspect the merge parents and confirm the independent heads are reachable. After pull, use CLI get and search to read the other clone's changes.
5. On the same valid seed record, create competing edits to one frontmatter field from a common base. Publish A, then sync B. Assert exit 4, an inspectable conflict ID, and an unchanged B head and worktree. Use `vex conflict show ID` to assert all three versions, revisions and the field name. Assert the remote still points at A. Put a reviewed resolution at the reported relative path in a temp directory and run `vex conflict resolve ID --from DIR`. Sync and validate both clones. Assert both now read the reviewed value and both former heads remain reachable.
6. In a scratch clone at the accepted tip, commit a schema-valid record that points at a missing ID and attempt an ordinary Git push to the accepted branch. Assert the hook rejects it, the branch SHA stays fixed, and the invalid commit remains available locally. Rebuild an index from a fresh clone of the accepted branch. Compare record IDs and citation path, heading, lines and byte revision for the gate queries to a rebuilt index in a converged clone. Compare ranked results only with identical retrieval mode, inputs and model configuration. Inspect tracked paths and assert that the migration manifest, search projection and conflict bundles are absent.

## Human acceptance

1. Open clone A as a folder vault in Obsidian. Edit a synthetic note body and save while its remote is unavailable. Repeat the CLI get and cited-search checks from step 3. Apply a revision-checked CLI change to another field in the same note, reopen the file in Obsidian, and confirm the original body, new field and linked record open correctly.
2. Provision the accepted L03 local embedding model before disconnecting. While offline, run the same cited query through `vex.search.search(vault, query, embedding=adapter)`, or the CLI if L04 has added model configuration. Confirm hybrid mode and record the model identifier and asset checksum. Run the CLI keyword check independently. Follow L03's platform and model acceptance requirements and record any unavailable prerequisite.
3. Run the focused integration test and the repository lock, sync, lint, pytest and build commands from [README](../../README.md). Record OS, Obsidian and model versions, tested Git revision, exact commands and outcomes, cited path and revision, conflict ID and accepted commit IDs. Record missing runs explicitly. Mark the gate complete after the end-to-end test, human checks, and prerequisite evidence pass.

## Implementation evidence (2026-12-26)

Gate run recorded in [docs/offline-foundation-gate-transcript-2026-12-26.md](../../docs/offline-foundation-gate-transcript-2026-12-26.md) at revision `63d8da3655cd339beda75c2d9536ed7864f22db0` (`63d8da3`), macOS 15.0 (Darwin 24.0.0, arm64), Python 3.12.12 via uv.

Automated results (all from repository root):

- `uv lock --check` — resolved 52 packages, lock fresh.
- `uv run --locked ruff check src tests` — all checks passed.
- `uv run --locked pytest -q` — **228 passed, 2 skipped** in 93.25s.
- `uv build` — `dist/vex-0.1.0.tar.gz` and `dist/vex-0.1.0-py3-none-any.whl`.
- `uv run --locked pytest tests/integration/test_offline_foundation.py -q` — **1 passed** in 25.33s. This single gate test exercises all six acceptance areas: migration plan → apply → receipt-replay retry → empty replan (3-record synthetic corpus — Organization, offering Product, buyer Opportunity; 0 blockers); offline dual-clone Markdown edit with cited search (citation compared against file bytes and byte revision); stale typed update exit 4 with bytes intact; dirty-draft sync leaving draft, index, and HEAD unchanged; conflict show/resolve with base/local/incoming preservation; fresh-clone index rebuild with migration manifest, projection, and conflict bundles absent from tracked paths.
- Provisioned-model run: `Qdrant/bge-small-en-v1.5-onnx-Q` @ `aa8f8b060edb00e03bfdd08813a2949946c8ba55`, `model_optimized.onnx` sha256 `51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431`. `uv run --locked --extra semantic pytest tests/search/test_search.py -k "provisioned or model"` — **2 passed** in 29.26s with the real `FastEmbedAdapter` against the provisioned cache.

Prerequisite baselines confirmed at gate time: L01–L05 all Complete with their own evidence (L04 row 16, L05 row 17). The earlier blocker note ("L04/L05 recorded Not started") is resolved.

Human acceptance completed 2026-12-26 with Obsidian **1.16.2** (the app auto-updated from 1.15.1 between gate runs; the current version is what was tested). With the bare remote renamed offline, an editor append through the running Obsidian app left the 483-byte YAML frontmatter byte-identical (new revision `sha256:09a4d702...`); CLI get/validate/cited-search matched the edited bytes (citation heading `Obsidian operator note`, lines 31–31, same revision); a revision-checked CLI `update_record` (`stage: qualified`) exited 0 producing revision `sha256:5440cc1a...` and a stale replay exited 4 (`stale_revision`); reopening in Obsidian showed the typed field, the intact editor body, and opened the linked Organization from the body wikilink. Full transcript: [docs/offline-foundation-gate-transcript-2026-12-26.md](../../docs/offline-foundation-gate-transcript-2026-12-26.md).
