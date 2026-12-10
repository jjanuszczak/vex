# Vex

Vex is an offline-first CRM for developers, agents and the sales teams they support. It turns email, calendar events, meeting notes and messages into relationship history, follow-ups and proposed CRM changes. Sales and business development teams can review the evidence and make decisions without typing the same information into another system.

## How it works

1. A connector captures permitted items from a source such as Gmail or Google Calendar. Vex links related messages and meeting notes to existing records when the evidence supports the match.
2. Agents extract what changed and who owes the next move. They can log routine activity under vault policy and stage material or uncertain changes for review. Each proposed change links to its sources.
3. Humans and agents can work directly in Obsidian, any Markdown editor, or the CLI. A private Git repository shares changes when users reconnect. The planned web app gives teammates remote access to the same vault and review workflow.

The canonical records use YAML frontmatter and Markdown. An embedded LanceDB index on each machine supports offline search and cited retrieval. Hosted search and dashboards use a separate index built from accepted Git commits. Product records describe sellable inventory across industries. Opportunities track sales with specific buyers.

## Project status

The repository includes the Python scaffold, F02 CRM and command contracts, F03 source and adapter contracts with fixtures, and F04 provider access and data-flow decisions. The local vault, intake, CLI and connector implementations remain future work. Check the [implementation tracker](outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx) for package status and acceptance evidence. F01's scaffold is present, but its acceptance checks have not yet been recorded there.

The first product milestone is a local vault that two users can edit, search and sync. The personal intake pilot starts with Gmail, Google Calendar and manual capture. Provider decisions are documented for future connectors: Gmail and Calendar use Google's official `gwscli` behind a local read-only adapter; WhatsApp uses the proposed local `wacli` path; Telegram uses `better-tg-cli` behind a read-only wrapper and chat allowlist. These decisions do not establish account eligibility or live authorization. Read [provider coverage](docs/connectors/provider-coverage.md) and [pilot data flows](docs/connectors/pilot-data-flows.md) before implementing provider access.

Agent skills will live under `.agents/skills/` when their workflows are implemented. The first Vex skill must include a `SKILL.md` describing when to invoke it, its inputs and commands, evidence citations, and the changes it can propose or apply.

## Development setup

Install Python 3.12 and [uv](https://docs.astral.sh/uv/), then run:

```sh
uv lock --check
uv sync --locked --all-groups
uv run --locked ruff check src tests
uv run --locked pytest
uv build
```

To run one test file, use `uv run --locked pytest tests/test_bootstrap.py`. The application CLI is planned for work package L04 and is not yet available.

## Contributing

Start with [AGENTS.md](AGENTS.md), then read the [PRD](planning/prd.md), [architecture](planning/architecture.md), and the relevant work package spec. Choose a package from the [implementation plan](planning/implementation-plan.md#parallel-work-packages). Check dependencies and acceptance evidence in the [implementation tracker](outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx), and keep its owner, status, checks and evidence current. Use synthetic fixtures and keep provider credentials, sessions, raw content and private vault data out of the code repository.

| Path | Current contents |
| --- | --- |
| `src/vex/record_contract/` | CRM record models and command contracts from F02 |
| `src/vex/source_contract/` | Source input models and adapter interfaces from F03 |
| `tests/fixtures/crm/` | Synthetic CRM records and command examples |
| `tests/fixtures/sources/` | Valid, invalid and replay source examples |
| `tests/` | Contract validation and package smoke tests |
| `.github/workflows/ci.yml` | Pull request and push checks |
| `planning/work-packages/` | Package ownership, build steps and acceptance criteria |

| Document | What it covers |
| --- | --- |
| [Product requirements](planning/prd.md) | Who Vex is for, what it automates and what people review |
| [Architecture](planning/architecture.md) | Record format, offline Git sync, permissions and search |
| [Source ingestion](planning/source-ingestion.md) | Connector interface, canonical source types and example records |
| [Implementation plan](planning/implementation-plan.md) | Build sequence, parallel work packages and release checks |
| [Provider coverage](docs/connectors/provider-coverage.md) | Supported modes, access boundaries, provider evidence and open checks |
| [Pilot data flows](docs/connectors/pilot-data-flows.md) | Local and hosted data movement, retention, review and revocation flows |

Vex builds on the linked `crm-logic` project's schema, workflow patterns and example records. The implementation plan describes what to carry forward and how to map legacy inventory to Products.
