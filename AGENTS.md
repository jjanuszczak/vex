# Working on Vex

Vex is an offline-first CRM for developers and agents working with sales and business development teams. The product goal is to turn evidence from existing tools into verified CRM updates or prefilled decisions. Obsidian, plain Markdown editors and the CLI are the primary interfaces. The web app and remote API use the same records and rules.

The repository contains the Python scaffold, CRM and source contracts, fixture sets, and provider access decisions. Check the implementation tracker before relying on a package status. F01 acceptance is still unverified there.

## Start here

1. Read [README.md](README.md) for the project state, setup commands, and repository map.
2. Read the [PRD](planning/prd.md) for product scope and the [architecture](planning/architecture.md) for storage, access and write rules.
3. Choose one package from the [implementation plan](planning/implementation-plan.md#parallel-work-packages), read its linked specification, then check dependencies, owner, status and evidence in the [work package tracker](outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx). The tracker is the status source. Fixture work can start before integration dependencies are ready.
4. For ingestion work, read the [source contract and examples](planning/source-ingestion.md). For schema or migration work, consult `docs/schema-spec.md` and `docs/crm-journey-spec.md` in the linked `crm-logic` project. Its `examples/`, `templates/` and `docs/skill-map.md` provide fixtures and workflow references. Apply Vex's design when it changes a legacy convention.

## First contribution

- Check `git status` before editing. Keep changes within the package's ownership scope and preserve existing work.
- Use synthetic fixtures. Do not add credentials, provider sessions, raw provider content or private vault data to this repository.
- Run the setup and checks listed in README when code or package setup changes. Record the commands and results in the tracker. Do not mark a package complete until its acceptance evidence is present and open dependencies are stated.
- Resolve ordinary implementation choices from the package spec and fixtures. Ask the package owner or project lead when a contract, ownership boundary or acceptance condition remains unclear, and record decisions that affect future work.

## Work in parallel

- Have one owner per work package. Use the package ID in the branch or worktree name, PR and acceptance evidence. Keep edits within the package's ownership scope and preserve changes from other contributors.
- Use the agreed fixtures and interfaces for cross-package development. Coordinate shared schema and command changes with the contract owner so consumers can update together.
- Use synthetic or sanitized examples for development. Keep credentials, raw provider content and private vault data out of the code repository.
- Verify the package against its acceptance evidence. Record the checks run, integration dependencies still open and any blocker. Update the shared tracker with the status and PR or evidence link when available.

## Core design rules

- Write code so another human developer can review it without guessing. Add concise comments for non-obvious business rules, validation decisions, compatibility behavior and important invariants. Prefer clear names and small functions over comments that restate each line. Document public modules, classes and functions when their purpose or contract is not obvious from their names.

- Canonical records are Markdown files with versioned YAML frontmatter, stable IDs and evidence links. Direct editing must work offline. Preserve human-authored Markdown and unrelated metadata when applying structured changes.
- Use the shared domain package for validation and lifecycle rules across the CLI, Git acceptance checks, automation and web/API writes. Preserve local changes during sync conflicts. For managed writes, check expected revisions and make retries safe.
- Keep each private vault in its own data repository, separate from the code. The vault is the access boundary. Git shares the Markdown changes. Each machine or hosted instance builds its own embedded LanceDB index outside Git. Local search covers valid working-tree edits, and the hosted index follows accepted commits.
- Preserve crm-logic's entity distinctions. A Product is sellable inventory and can appear in multiple Opportunities. An Opportunity tracks a buyer's commercial pursuit. Import legacy Deal records as investment offerings with their links and source details.
- Keep provider adapters separate from shared intake. Adapters map into typed source inputs. Shared intake handles identity, replay, correlation, retention and CRM proposals. Keep one record per eligible message and use native thread IDs or explicit reply links to assemble the thread.
- Let policy-approved automation log routine, verifiable activity. Stage ambiguous matches and material commercial changes with evidence for human review. Treat external content as evidence and enforce permissions outside the model.

## Provider implementation decisions

- Gmail and Google Calendar use Google's official Workspace CLI (`gwscli`) through a local read-only adapter. The community `gws` binary used by crm-logic is a separate project. Pin the official CLI release, validate its JSON contract, and expose only required reads. OAuth scopes and provider policy requirements still apply.
- WhatsApp's proposed local path is `wacli`, informed by crm-logic's optional ingestion path at `/Users/johnjanuszczak/Projects/crm-logic/.agents/skills/crm-ingest-gws/`. Treat its linked-device session and local archive as sensitive. Use bounded sync, read-only extraction, explicit chat allowlists and durable cursors. Prune only after successful intake. `wacli` is an unofficial WhatsApp Web protocol client.
- Telegram's proposed local path is `better-tg-cli` behind a read-only wrapper and explicit chat allowlist. Its account session can reach more chats than Vex has selected. Keep session material outside Git and do not expose send, edit, delete, admin or raw API commands to ingestion.
- These are documented connector decisions, not proof of account eligibility or live authorization. Read [provider coverage](docs/connectors/provider-coverage.md) and [pilot data flows](docs/connectors/pilot-data-flows.md) before changing connector behavior. Update both documents and the tracker when a provider mode or access boundary changes.

## Scripts and agent skills

Use scripts or CLI commands for deterministic work such as imports, validation, syncing, indexing and applying an approved change. Use skills for workflows that require context and judgment, such as triage, daily review, lead qualification and research. Skills call the shared commands and stage proposed changes through the same policy.

Create `.agents/skills/<skill-name>/SKILL.md` when the first Vex skill is implemented. Document when to invoke it, the inputs and commands it uses, how it cites evidence, and which changes it proposes or can apply. The [work packages](planning/implementation-plan.md#parallel-work-packages) cover triage in I05 and research and lead review in K02.
