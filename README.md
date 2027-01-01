# Vex

Vex is an offline-first CRM for developers, agents and sales teams. It turns evidence from email, calendars, meeting notes and messages into relationship history, follow-ups and proposed CRM changes. People work with records in Obsidian or any Markdown editor. Git shares changes between machines.

## Project state

The repository has working CRM and source contracts, a local Markdown vault engine, Git sync with conflict handling, cited local search, and the installed `vex` CLI. Local intake, Gmail and Google Calendar adapters, meeting correlation, and triage/review code are also present. The bounded Gmail and Calendar personal pilot passed G02 on 2026-12-26. Relationship briefs and cited answers (K01), research and lead-review skills (K02), and the pilot evaluation suite (K03) are complete; the hosted API and vault access (T01) and the web dashboard review surface (T02) are complete. The team usability packages (U01–U10: vault join, sync with receive-only mode, installation diagnostics, provider setup, source search, first intake review, team intake ownership, daily intake recovery, relationship handoff, and member/device lifecycle) are complete on fixture evidence; the deployed hosted offboarding slice of U10 and team coverage remain gated by G03, the team pilot gate, which is the next gate. Check the [implementation tracker](outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx) for package status and acceptance evidence. Code being present does not mean its acceptance gates passed.

The [foundation review](planning/work-packages/foundation-review.md) records contract and repository findings. The [implementation plan](planning/implementation-plan.md) links package specs and release gates. Do not infer package completion from code being present; the tracker is the status source.

`vex-triage` uses the Organization, Contact, and Lead skills to prepare one evidence-backed referral proposal. A credential-free Gmail and Calendar test verifies combined approval and record reuse with fixture effects. G02 also recorded live combined approval, cited retrieval and verification from a second authorized clone. See the [skill map and implementation handoff](docs/skill-map.md) for the workflow and acceptance cases.

## What works today

- `vex.record_contract` defines CRM record validation and command models. `vex.source_contract` defines source artifact models and adapter interfaces.
- `vex.vault` opens or initializes a vault, parses Markdown records, validates the full tree and relationships, computes byte-based revisions, reads snapshots and applies managed changes with locking, recovery and audit receipts.
- `vex.sync` synchronizes Git branches, validates candidate commits, merges independent record fields and non-overlapping body edits, and preserves conflicting versions for explicit review and resolution. A receive-only mode (`vex sync --receive-only`) fetches and fast-forwards without ever publishing local commits.
- `vex.cli` provides local record, validation, search, review and explicit sync commands. See the [beginner-friendly user manual](docs/user-manual.md) and [CLI reference](docs/cli.md).
- `vex.search` builds a disposable LanceDB projection outside the vault and Git repository. The CLI uses keyword search. The Python search API accepts an embedding adapter for hybrid retrieval and source/provenance filters for canonical Source Artifacts, including scoped Google Drive file metadata; it does not perform live Drive discovery.
- `vex.migration` plans and applies crm-logic Markdown imports through a reviewed JSON manifest and the vault batch writer. L05 is complete. A real-vault import left a reconciliation backlog documented in the L05 spec.
- `vex.intake` provides a local SQLite queue, checkpointed adapter runner, policy-gated source publication, encrypted local evidence, manual summary capture, `vex intake poll/review`, and `vex evidence open`. Private candidates can be triaged and reviewed before publication. The current Source Artifact is metadata-only; full-source publication remains future work. See [the user manual](docs/user-manual.md) and [local intake](docs/intake.md) for operator steps and privacy boundaries.
- `vex.connectors.gmail` maps messages and implements timestamp-window polling through the F03 client boundary, with overlap, scoped page checkpoints, and a bounded read-only `gwscli` transport. The bounded live mailbox pilot passed with the recorded account and data flow; see [Gmail adapter status](docs/connectors/gmail.md).
- `vex.connectors.google_calendar` maps Calendar events and polls allowlisted calendars through a sync-token client or gwscli rolling snapshot. The bounded live snapshot pilot passed; see [Google Calendar adapter status](docs/connectors/google-calendar.md).
- `vex.connectors.google_drive` captures Picker-selected file metadata and bounded content through the F03 contract, with versioned revision polling, trash/permission outcomes, and Meet backing-file deduplication. Credential-free fixture acceptance passed; the pinned `gwscli` transport is qualified for metadata and bounded content, and live Picker acceptance awaits an operator session.
- `vex.triage` stages typed evidence-backed proposals, applies or dismisses them with revision checks, and can auto-log a routine received-email Activity under an explicit local policy. See [CLI review and triage](docs/cli.md).
- `vex.correlation` assembles accepted source artifacts into relationship and thread context for triage. It uses explicit lineage and reviewed links; it does not merge messages on subject similarity alone.
- `vex.context` assembles relationship, meeting, and daily context with evidence citations and bounded operator-provisioned synthesis; cited answers answer questions from vault evidence. K01 complete.
- `vex.evaluation` provides the credential-free pilot evaluation suite with fixed labeled cases, tuning/held-out strata separation, and a scorecard. K03 complete.
- `vex.hosted` provides the hosted vault API: GitHub OAuth identity, role/action grants, accepted-branch reads, typed searches, versioned commands, proposal decisions, pending-operation and projection status. T01 complete.
- `vex.web` serves a dependency-free browser client over the hosted API for browsing, reviewing, and editing the published vault. T02 complete.
- Research and lead review: the `vex-research` skill gathers and verifies public sources with bounded claims and a lead review. K02 complete.
- Synthetic examples live under `tests/fixtures/`. Contract, vault, sync, migration and search tests live under `tests/`.

Install the project with `uv sync` to use the `vex` command. `docs/cli.md` documents local record work, cited search, review and explicit Git sync. `docs/git-sync.md` shows the sync, candidate validation, conflict inspection and resolution flow. The test remote hook described there is not a production authentication mechanism; T01 owns the hosted acceptance path.

New users can start with the [Vex user manual](docs/user-manual.md), which explains vault setup, local provider configuration, polling, private review, and current feature limits.

## How the system is organized

Canonical records are Markdown files with YAML frontmatter, stable IDs and evidence links. Users can edit those files offline. The vault engine validates record and relationship rules and protects managed writes. The sync engine shares Git commits and checks complete candidate trees before publication. Conflicts remain recoverable for human review.

Each private vault belongs in its own data repository, separate from this code repository. Git shares the Markdown changes. Each machine builds its local LanceDB index outside Git; hosted search will use a separate index built from accepted commits. Products represent sellable inventory. Opportunities represent a buyer's commercial pursuit.

For the product scope and write rules, read the [PRD](planning/prd.md) and [architecture](planning/architecture.md). For provider modes and boundaries, read [provider coverage](docs/connectors/provider-coverage.md) and [pilot data flows](docs/connectors/pilot-data-flows.md). The provider decisions are documented plans, not proof of account authorization.

On macOS, use `vex setup PATH --use-default-google` to create a private vault and
bind the authenticated gwscli mailbox and primary calendar. The
[personal intake guide](docs/user-manual.md#set-up-gmail-or-calendar-intake) covers
bounded polls and the operator review step.

## Get started

Install Python 3.12 and [uv](https://docs.astral.sh/uv/). From the repository root:

```sh
uv lock --check
uv sync --locked --all-groups
uv run --locked ruff check src tests
uv run --locked pytest
uv build
```

For a quick local smoke workflow, initialize a disposable vault outside this checkout, add a record, and validate it:

```sh
uv run --locked vex init /tmp/vex-dev-vault --vault-id vault_dev
uv run --locked vex --vault /tmp/vex-dev-vault new organization \
  --id org_example --title "Example Company" --owner-id owner_local
uv run --locked vex --vault /tmp/vex-dev-vault validate
uv run --locked vex --vault /tmp/vex-dev-vault search "Example Company"
```

Use a fresh path and vault ID if that directory already exists. Never put a real CRM vault, provider state, or private source content under this repository.

## First contribution

1. Read [AGENTS.md](AGENTS.md), the [PRD](planning/prd.md), and [architecture](planning/architecture.md).
2. Check `git status --short` and preserve existing changes. Find your package in [the implementation plan](planning/implementation-plan.md), read its work-package spec, and check the tracker for dependencies and acceptance status.
3. Trace the relevant CLI/API, package code, source or record contract, and synthetic fixtures. Keep provider access behind injected clients and keep tests credential-free.
4. Use only synthetic or sanitized data. Keep private vaults, provider output, credentials, manifests and local state outside this repository.
5. Update package evidence and the tracker. Run the full checks above for code or setup changes. Leave acceptance gates open when required live or operational evidence is missing.

G02 accepted the bounded live intake pilot. The gate record describes the outcome, coverage limits and handoff to K03. The pilot used crm-logic as a historical implementation reference. See the [G02 gate](planning/work-packages/g02-personal-intake-pilot-gate.md), [pilot runbook](docs/personal-intake-pilot.md), [Gmail status](docs/connectors/gmail.md), and [Calendar status](docs/connectors/google-calendar.md).

To run a focused test suite:

```sh
uv run --locked pytest tests/record_contract
uv run --locked pytest tests/source_contract
uv run --locked pytest tests/vault
uv run --locked pytest tests/sync
uv run --locked pytest tests/migration
uv run --locked pytest tests/search
uv run --locked pytest tests/context
uv run --locked pytest tests/evaluation
uv run --locked pytest tests/hosted
uv run --locked pytest tests/web
```

Install the repository and initialize a separate private vault:

```sh
uv sync --locked
uv run --locked vex init /path/to/private-vault --vault-id vault_private
uv run --locked vex --vault /path/to/private-vault new organization \
  --id org_example --title "Example Energy" --owner-id user_local
uv run --locked vex --vault /path/to/private-vault validate
```

See [the CLI reference](docs/cli.md) for cited search, revision-checked updates, read-only proposal review, JSON command replay and explicit Git sync.

## Migrate a crm-logic vault

Keep the source CRM, destination vault, migration manifest and overrides in separate locations. The manifest contains imported record data, so store it outside both repositories and review its blockers before applying it.

```sh
uv run --locked python -m vex.migration plan \
  --source /path/to/crm-logic/crm-data \
  --vault /path/to/private-vault \
  --manifest /path/outside-repositories/import-plan.json \
  --default-owner owner_local \
  --overrides /path/outside-repositories/import-overrides.json
uv run --locked python -m vex.migration apply \
  --source /path/to/crm-logic/crm-data \
  --vault /path/to/private-vault \
  --manifest /path/outside-repositories/import-plan.json \
  --actor-id local_operator
```

The importer does not commit or push. `--skip-blocked` applies only the validated subset and leaves blocked records out. Use it only when a partial import is intended. Review exclusions and unresolved relationships before treating an import as complete.

## Check local search

```sh
uv run --locked vex --vault /path/to/private-vault --json index status
uv run --locked vex --vault /path/to/private-vault --json index rebuild
uv run --locked vex --vault /path/to/private-vault --json search "energy investment"
```

`refresh_state: ready` and a nonzero `record_count` confirm a built local projection. The CLI currently reports `mode: keyword`; no embedding model is configured for vector or hybrid search.

## Debug a feature

Start with the failing command or test and reduce it to the smallest reproducible case. Find the code and tests with `rg -n "command_or_symbol" src tests`; inspect the owning package spec and tracker row before editing. Add or update a credential-free test with synthetic input, then run that test and the package suite. After the fix, run the complete checks listed under [Get started](#get-started), inspect `git diff --check` and `git status --short`, and update the owning spec and tracker with actual results. Connector work also requires the provider preflight in [AGENTS.md](AGENTS.md); do not use a successful live command as a substitute for coverage evidence.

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

Google connector development uses the supported `gwscli`. See the [Gmail implementation spec](planning/work-packages/i02-gmail-adapter.md) for the packaged skills workflow, read allowlist and live acceptance.

## Repository map

| Path | Contents |
| --- | --- |
| `src/vex/record_contract/` | CRM record models and command contracts |
| `src/vex/source_contract/` | Source input models and adapter interfaces |
| `src/vex/vault/` | Markdown vault parsing, validation, snapshots and managed writes |
| `src/vex/sync/` | Git sync, semantic merge, conflict recovery and candidate validation |
| `src/vex/cli/` | Installed `vex` command and JSON transport |
| `src/vex/search/` | Local LanceDB projection and cited search |
| `src/vex/migration/` | Reviewed crm-logic migration plan and apply service |
| `src/vex/intake/` | Local queue, checkpoint processing, policy and restricted evidence |
| `src/vex/connectors/` | Provider adapters, including Gmail and Google Calendar |
| `src/vex/correlation/` | Thread, event and relationship context assembly |
| `src/vex/triage/` | Private and published proposal staging, review and decisions |
| `src/vex/context/` | Relationship, meeting, and daily context with cited evidence |
| `src/vex/evaluation/` | Credential-free pilot evaluation suite and scorecard |
| `src/vex/hosted/` | Hosted vault API: identity, grants, accepted reads, commands |
| `src/vex/web/` | Browser client and HTTP transport over the hosted API |
| `tests/fixtures/crm/` | Synthetic CRM records and command examples |
| `tests/fixtures/sources/` | Valid, invalid and replay source examples |
| `tests/fixtures/local_vault/` | Synthetic Markdown vault records |
| `tests/` | Contract, vault, sync, migration and search tests |
| `.agents/skills/` | Repo-local agent workflows and operator guidance |
| `docs/git-sync.md` | Local sync flow, conflict handling and remote acceptance contract |
| `docs/cli.md` | CLI reference and JSON examples |
| `docs/user-manual.md` | Beginner guide to vaults, intake, settings and triage |
| `planning/work-packages/` | Ownership boundaries and acceptance criteria |
| `.github/workflows/ci.yml` | Python 3.12 lint, test, lock and build checks on Linux and macOS |

## Contributing

Start with [AGENTS.md](AGENTS.md), then read the [PRD](planning/prd.md), [architecture](planning/architecture.md) and the relevant package specification. Choose work from the [implementation plan](planning/implementation-plan.md), check dependencies and acceptance evidence in the tracker, and keep that evidence current. Preserve existing work in the checkout and keep changes within the package's ownership scope.

Vex builds on the linked `crm-logic` project's schema, workflow patterns and examples. Preserve its entity distinctions and relationship semantics, applying Vex's design where it has a newer convention.
