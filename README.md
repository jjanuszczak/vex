# Vex

Vex is an offline-first CRM for developers, agents and sales teams. It turns evidence from email, calendars, meeting notes and messages into relationship history, follow-ups and proposed CRM changes. People work with records in Obsidian or any Markdown editor. Git shares changes between machines.

## Project state

The repository has working CRM and source contracts, a local Markdown vault engine, and Git sync with conflict handling. The CLI, intake pipeline, LanceDB search and provider adapters remain planned work. Check the [implementation tracker](outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx) for current package status and acceptance gates. L01 and L02 have implementation slices, but remain in progress until their tracked dependencies and acceptance evidence are complete.

The [foundation review](planning/work-packages/foundation-review.md) records contract and repository findings. The [implementation plan](planning/implementation-plan.md) links package specs and release gates. Do not infer package completion from code being present; the tracker is the status source.

## What works today

- `vex.record_contract` defines CRM record validation and command models. `vex.source_contract` defines source artifact models and adapter interfaces.
- `vex.vault` opens or initializes a vault, parses Markdown records, validates the full tree and relationships, computes byte-based revisions, reads snapshots and applies managed changes with locking, recovery and audit receipts.
- `vex.sync` synchronizes Git branches, validates candidate commits, merges independent record fields and non-overlapping body edits, and preserves conflicting versions for explicit review and resolution.
- Synthetic examples live under `tests/fixtures/`. Contract, vault and sync tests live under `tests/`.

The application CLI is planned for L04 and is not available yet. Use the Python service APIs directly for development. `docs/git-sync.md` shows the sync, candidate validation, conflict inspection and resolution flow. The test remote hook described there is not a production authentication mechanism; T01 owns the hosted acceptance path.

## How the system is organized

Canonical records are Markdown files with YAML frontmatter, stable IDs and evidence links. Users can edit those files offline. The vault engine validates record and relationship rules and protects managed writes. The sync engine shares Git commits and checks complete candidate trees before publication. Conflicts remain recoverable for human review.

Each private vault belongs in its own data repository, separate from this code repository. Git shares the Markdown changes. The future local LanceDB index will be built outside Git on each machine; hosted search will use a separate index built from accepted commits. Products represent sellable inventory. Opportunities represent a buyer's commercial pursuit.

For the product scope and write rules, read the [PRD](planning/prd.md) and [architecture](planning/architecture.md). For provider modes and boundaries, read [provider coverage](docs/connectors/provider-coverage.md) and [pilot data flows](docs/connectors/pilot-data-flows.md). The provider decisions are documented plans, not proof of account authorization.

## Get started

Install Python 3.12 and [uv](https://docs.astral.sh/uv/). From the repository root:

```sh
uv lock --check
uv sync --locked --all-groups
uv run --locked ruff check src tests
uv run --locked pytest
uv build
```

To run a focused test suite:

```sh
uv run --locked pytest tests/record_contract
uv run --locked pytest tests/source_contract
uv run --locked pytest tests/vault
uv run --locked pytest tests/sync
```

The vault and sync APIs are exported from `vex.vault` and `vex.sync`. For example, initialize a local vault and validate its current contents:

```python
from vex.vault import initialize_vault, load_snapshot

vault = initialize_vault("/path/to/private-vault", vault_id="vault_example")
snapshot = load_snapshot(vault)
if not snapshot.valid:
    for issue in snapshot.diagnostics:
        print(issue)
```

Keep real contact data and provider content out of this repository. Use synthetic fixtures for development. See [AGENTS.md](AGENTS.md) for package workflow, design rules and provider boundaries.

## Repository map

| Path | Contents |
| --- | --- |
| `src/vex/record_contract/` | CRM record models and command contracts |
| `src/vex/source_contract/` | Source input models and adapter interfaces |
| `src/vex/vault/` | Markdown vault parsing, validation, snapshots and managed writes |
| `src/vex/sync/` | Git sync, semantic merge, conflict recovery and candidate validation |
| `tests/fixtures/crm/` | Synthetic CRM records and command examples |
| `tests/fixtures/sources/` | Valid, invalid and replay source examples |
| `tests/fixtures/local_vault/` | Synthetic Markdown vault records |
| `tests/` | Contract, vault and sync acceptance tests |
| `docs/git-sync.md` | Local sync flow, conflict handling and remote acceptance contract |
| `planning/work-packages/` | Ownership boundaries and acceptance criteria |
| `.github/workflows/ci.yml` | Python 3.12 lint, test, lock and build checks on Linux and macOS |

## Contributing

Start with [AGENTS.md](AGENTS.md), then read the [PRD](planning/prd.md), [architecture](planning/architecture.md) and the relevant package specification. Choose work from the [implementation plan](planning/implementation-plan.md), check dependencies and acceptance evidence in the tracker, and keep that evidence current. Preserve existing work in the checkout and keep changes within the package's ownership scope.

Vex builds on the linked `crm-logic` project's schema, workflow patterns and examples. Preserve its entity distinctions and relationship semantics, applying Vex's design where it has a newer convention.
