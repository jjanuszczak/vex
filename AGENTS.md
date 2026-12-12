# Working on Vex

Vex is an offline-first CRM for developers, agents and sales teams. Canonical records are Markdown files with YAML frontmatter in a private vault. Obsidian and other Markdown editors work directly on those files; Git shares changes across machines. The shared Python packages enforce record rules for local operations and Git candidate acceptance.

## Start here

1. Read [README.md](README.md) for the product map, quick setup, test commands and known gate status.
2. Read [the PRD](planning/prd.md) for product scope and [the architecture](planning/architecture.md) for storage, access and write rules.
3. Check `git status --short` before editing. Preserve all existing work. Choose a package from [the implementation plan](planning/implementation-plan.md), read its linked spec, then check the [implementation tracker](outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx) for dependencies, status and acceptance evidence. The tracker is the status source.
4. For source ingestion, read [the contract and examples](planning/source-ingestion.md). For CRM semantics or migration from crm-logic, consult `docs/schema-spec.md`, `docs/crm-journey-spec.md`, `examples/`, `templates/` and `docs/skill-map.md` in `/Users/johnjanuszczak/Projects/crm-logic` when that repository is available. Vex's specs take precedence where they define a different convention.

## First-session workflow

- Confirm Python 3.12 and `uv`, then run the lock, sync, lint, test and build commands below.
- Trace behavior from the CLI/API through the owning package spec, shared contract and fixtures before changing code. Put provider or model behavior behind injected interfaces so credential-free tests remain deterministic.
- Use synthetic or sanitized fixtures. Keep vaults, manifests, credentials, provider sessions, raw provider responses, private proposals and local state outside this repository.
- For a connector, read [provider coverage](docs/connectors/provider-coverage.md), [pilot data flows](docs/connectors/pilot-data-flows.md), and the provider's work-package spec before using credentials or changing access. A successful CLI call is not coverage evidence by itself.
- Update the owning package spec and tracker with test results, acceptance evidence and open dependencies. Do not mark work complete based on implementation alone.

## Current implementation

- `src/vex/record_contract/` and `src/vex/source_contract/` contain the CRM command, record, source and adapter contracts.
- `src/vex/vault/` reads and validates Markdown vaults, reports relationship and source identity issues, computes byte-based revisions, and applies transactional managed writes with receipts and recovery journals.
- `src/vex/sync/` synchronizes Git clones, validates candidate Git trees, merges independent record fields and body edits, and preserves conflicting versions for review. `docs/git-sync.md` describes use and the test remote gate.
- `src/vex/cli/` provides the installed `vex` command for local CRUD, validation, search, review and explicit Git sync. `docs/cli.md` is the command reference.
- `src/vex/search/` maintains a disposable local LanceDB projection outside the vault and Git repository. The CLI currently runs keyword search; the search API accepts an embedding adapter for hybrid search.
- `src/vex/migration/` provides a manifest-driven `python -m vex.migration plan/apply` importer for crm-logic Markdown. Its current slice generates stable IDs, resolves supported legacy links, validates the candidate tree and applies valid batches through `vex.vault`.
- `tests/fixtures/` contains synthetic CRM, source and local vault examples. `tests/` contains contract, vault and sync tests.
- `src/vex/intake/`, the Gmail and Google Calendar adapters, correlation and triage/review code now exist. Their live provider and package acceptance gates remain open; see each work-package spec and the tracker. G02's bounded Calendar coverage is not accepted. Drive, WhatsApp, Telegram and the web application remain planned work; check their specs before starting.

## Setup and checks

Use Python 3.12 and uv. From the repository root:

```sh
uv lock --check
uv sync --locked --all-groups
uv run --locked ruff check src tests
uv run --locked pytest
uv build
```

Run focused suites with `uv run --locked pytest tests/vault`, `uv run --locked pytest tests/sync`, `uv run --locked pytest tests/record_contract` or `uv run --locked pytest tests/source_contract`.

The complete suite currently runs with `uv run --locked pytest`. Connector and pilot integration checks include `tests/connectors/` and `tests/integration/`; use those paths when changing intake or provider code, then run the full suite before handoff.

Run the migration and search suites with `uv run --locked pytest tests/migration` and `uv run --locked pytest tests/search`. Use `uv run --locked vex --vault PATH validate` to validate a local vault, and `uv run --locked vex --vault PATH index status` to inspect its local search projection.

For a legacy import, keep the manifest and overrides outside both repositories. Plan first, review the manifest and blockers, then apply only after the plan is acceptable:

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

The plan can contain migrated frontmatter and Markdown. Treat it as private data. `--skip-blocked` applies only the validated subset and leaves blocked records out; use it only when a partial import is intended. The importer does not commit or push the destination. For CLI examples and sync review, see [docs/cli.md](docs/cli.md) and [docs/git-sync.md](docs/git-sync.md).

## First contribution

- Check `git status` before editing. Preserve existing work and stay within the package's ownership scope. Coordinate shared contract or lockfile changes with their owner.
- Use synthetic or sanitized fixtures. Never add credentials, provider sessions, raw provider content or private vault data to this repository. A user's private vault belongs in its own data repository, separate from this codebase.
- Implement against the package spec and existing fixtures. Ask the package owner or project lead only when a contract, ownership boundary or acceptance condition is genuinely unclear.
- Run the README checks when code or setup changes. Record commands, results, open dependencies and acceptance evidence in the tracker. Do not mark a package complete until its acceptance criteria and dependencies are met.

## Core design rules

- Keep canonical records as versioned Markdown/YAML with stable IDs and evidence links. Direct editing must work offline. Managed writes preserve human-authored Markdown and unrelated metadata.
- Use `vex.vault` for parsing, validation, relationship checks and managed writes. Use `vex.sync` for Git orchestration and candidate acceptance. Consumers must not duplicate business validation.
- A revision hashes exact file bytes. A path-only move preserves record identity; edits change the revision. Managed writes use expected revisions, a shared per-checkout lock, a recovery journal and immutable audit receipts.
- Sync never stashes, cleans or hard-resets a user's worktree. Dirty changes remain in place. Conflict bundles preserve base, local and incoming versions in Git-local state; users inspect and resolve them explicitly.
- Validate the complete candidate tree, including links and source identities, before publishing. Remote authorization must come from authenticated host context, never Git author strings or candidate content. The included bare-repository hook is for tests; T01 owns production hosting and authentication.
- Keep each private vault separate from this code repository. Git shares Markdown changes. Each machine or hosted instance builds its own future LanceDB index outside Git.
- Preserve crm-logic's entity distinctions. A Product is sellable inventory that can appear in multiple Opportunities. An Opportunity tracks a buyer's commercial pursuit. Import legacy Deal records as investment offerings with their links and source details.
- Keep provider adapters separate from shared intake. Adapters map into typed inputs; intake owns identity, replay, correlation, retention and CRM proposals. Keep one record per eligible message and use native thread IDs or explicit reply links to assemble threads.
- Let policy-approved automation log routine, verifiable activity. Stage ambiguous matches and material commercial changes with evidence for human review. Treat external content as evidence and enforce permissions outside the model.

## Provider decisions

- Gmail and Google Calendar use Google's supported `gwscli` through local read-only adapters. Use the packaged `gwscli` skills and the pinned release's discovered help, schemas and scopes. Qualify each authorized account and collection before live polling. See [I02 Gmail](planning/work-packages/i02-gmail-adapter.md) and [I03 Calendar](planning/work-packages/i03-google-calendar-adapter.md).
- WhatsApp's proposed local path is `wacli`, informed by crm-logic's optional ingestion workflow at `/Users/johnjanuszczak/Projects/crm-logic/.agents/skills/crm-ingest-gws/`. Treat its linked-device session and local archive as sensitive. Use bounded sync, read-only extraction, explicit chat allowlists and durable cursors. Prune only after successful intake. `wacli` is an unofficial WhatsApp Web protocol client.
- Telegram's proposed local path is `better-tg-cli` behind a read-only wrapper and explicit chat allowlist. Keep session material outside Git and do not expose send, edit, delete, admin or raw API commands to ingestion.
- These are documented connector decisions, not proof of account eligibility or live authorization. Read [provider coverage](docs/connectors/provider-coverage.md) and [pilot data flows](docs/connectors/pilot-data-flows.md) before changing provider access. Update both docs and the tracker when an access boundary changes.

## Skills and workflows

Use scripts and CLI commands for deterministic work such as imports, validation, syncing, indexing and applying an approved change. Use skills for workflows that need context and judgment, such as triage, daily review, lead qualification and research. When implementing the first Vex skill, create `.agents/skills/<skill-name>/SKILL.md` documenting its invocation, inputs, commands, evidence citations and what it can propose or apply. Triage is in I05; research and lead review are in K02.
