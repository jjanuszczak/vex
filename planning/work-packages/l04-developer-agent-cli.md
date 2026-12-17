# L04 Developer and agent CLI

Ship the installed `vex` command for offline record work, cited search and explicit Git sync. The CLI translates inputs and results while the owning services enforce record, search and sync rules.

## G02 local evidence handoff

Expose private source listing and explicit evidence opening through the [G02 CLI contract](../g02-local-evidence-review.md#installed-cli-contract). Route local decisions through I05. Keep text and JSON review and F02 execution behavior compatible for existing callers. Test that restricted text is available through explicit local evidence display only and that denial, expiry and invalid IDs cannot disclose text or local paths.

## Ownership and dependencies

Own `src/vex/cli/`, `tests/cli/`, a CLI reference with JSON examples, and the README's CLI setup and first workflow. Coordinate the `vex = "vex.cli:main"` entry point in `pyproject.toml` with F01. Start on [F02](f02-crm-command-contracts.md) request and result fixtures and use injected service doubles. Accept with [L01](l01-vault-engine-validation.md), [L02](l02-git-sync-conflicts.md) and [L03](l03-lancedb-projection-search.md) wired through the installed executable. I05 owns proposal staging, approvals and application. [L05](l05-crm-logic-migration.md) provides a separate module entry point so migration can ship in parallel.

## Command surface

Use standard Python argument parsing. Support global `--vault PATH` and `--json` before the subcommand. Resolve explicit paths first. Without one, find the nearest ancestor containing `vex-vault.json` and stop with a clear error if none exists. Never auto-select a different configured vault. `init` takes its destination explicitly.

| Command | Input and behavior |
| --- | --- |
| `init PATH --vault-id ID` | Call L01 initializer. Print the vault identity and root. Repeating an identical init succeeds. |
| `new TYPE --title TITLE --owner-id ID [--id ID] [--fields FILE] [--body FILE] [--operation-id ID]` | Construct F02 create with schema version 1. Generate `TYPE_<uuid4 hex>` when ID is absent and default the body to empty. Read a JSON object of type-specific fields, preserving JSON decimal strings. Reject fields that override the envelope flags. Require an explicit record ID if an operation ID is supplied. For agent replay, document saving the entire JSON command. |
| `get ID` | Read using L01. Show type, relative path, revision, validated frontmatter, Markdown body and optional F03 fields. Use pure F02 shape when read arrives through `execute`. |
| `list [--type TYPE] [--related-to ID] [--category CATEGORY] [--availability STATUS]` | Read the working-tree snapshot, filter by structured values and forward or reverse canonical links, and return records in type/title/ID order. Report invalid drafts and omit invalid rows. Product-specific filters select Products even without `--type product`. |
| `execute FILE` | Load one F02 v1 command as JSON. Support `-` for stdin. Compare request vault identity with the selected root. Execute read/create/update through L01. Provide the published proposal request shapes and a typed unsupported-operation response until I05 supplies their service. |
| `validate` | Run L01 validation and return relative paths and field paths for errors. Exit with validation failure if any record or graph invariant fails. |
| `search QUERY [--type TYPE] [--related-to ID] [--category CATEGORY] [--availability STATUS] [--limit N]` | Reconcile via L03 and return ranked, cited results with the mode and freshness metadata. An empty successful result is distinct from a refresh failure. |
| `index status\|rebuild` | Show L03 generation and validation status or explicitly rebuild the local projection. |
| `review [PROPOSAL_ID]` | List pending proposals or show a selected proposal's persisted rationale, evidence and typed suggestions. Viewing never changes state. The proposal execution commands remain with I05. |
| `sync [--remote NAME] [--branch BRANCH]` | Default to the current branch's configured upstream; where none exists, require explicit remote/branch if any remote is configured. A personal repository with no remote can return L02's `local_only`. Print Git status and conflict ID as applicable. |
| `conflict show ID` / `conflict resolve ID --from DIR` | Inspect or resolve a stored L02 conflict against the saved heads. A resolution directory may contain only the paths and deletion manifest described by L02. |

Read all input before writing. Use explicit IDs for linkage and the current revision from `get` or a prior write for `execute` updates. The actor is set from local execution context and is distinct from the requested record owner. Local authorization follows access to the selected vault. A wrong request vault ID returns F02 `forbidden` without revealing record state.

## Output contract

For `--json execute` emit the native F02 success/error object with no CLI wrapper. For other commands emit one object using either `{"cli_version":1,"command":"...","result":{...}}` or `{"cli_version":1,"command":"...","error":{"code":"...","message":"..."}}`. Transport failures on `execute`, such as malformed JSON, unsupported operations or unavailable storage, also use the CLI error envelope. Preserve structured issue arrays and service status fields when available. Serialize dates and decimals through the shared models. Use relative vault paths in diagnostics and citations. Diagnostics and debug text stay off JSON stdout. A parse or usage failure in JSON mode emits the same CLI error shape.

## G02 installed review commands (2026-12-14)

Added `vex intake poll --connection-file FILE --page-budget N`, candidate-aware `vex triage --source candidate_ID`, and read-only `vex review PROPOSAL_ID` for private pre-publication proposals. `docs/cli.md` and `docs/intake.md` describe the connection file, scope boundary, offline evidence-open command and safe output. Synthetic Gmail and Calendar subprocess-style CLI coverage is in `tests/triage/test_intake_poll_cli.py`; full repository checks pass (151 tests). The live queue milestone is ready for operator review, while L04/G02 approval, publication, receipt, sync and cited-search acceptance remains open.

| Exit | Meaning |
| --- | --- |
| 0 | Success, including zero results, local-only sync or a valid degraded search with a usable result |
| 1 | I/O, recovery, unavailable dependency or remote failure |
| 2 | Invalid usage, malformed input, unsupported command operation or failed record validation |
| 3 | Requested record absent |
| 4 | Stale revision, operation conflict, merge conflict, dirty worktree or remote advance |
| 5 | Forbidden or vault identity mismatch |

Human output identifies the record, revision or sync status and names any action needed. Document `new` with one Organization and two Opportunities that reference a shared Product, `execute` with a revision-checked update, and read-only `review`. Include offline Obsidian editing, evidence citations and explicit Git commit before sync.

## Acceptance

Run `uv run --locked pytest tests/cli` and the README checks. Test entry-point registration from an installed wheel, then use a clean temporary vault to initialize, create and get a record, link a Product, validate, read a proposal and retrieve an uncommitted note with a citation. Run sync on a local bare remote and surface a conflict without modifying a dirty file. Assert exact stdout JSON, exit codes and mutable-state outcomes for bad input, denied vault ID, unknown record, stale revision and identical or changed operation retry. Record the transcript for G01. I05 will supply separate evidence for proposal staging and applying.
