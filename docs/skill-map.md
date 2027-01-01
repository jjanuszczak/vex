# Vex skills and the MVP handoff

G02 verified the bounded Gmail and Calendar intake workflow. Start with a referral that identifies a person, an organization when supported, and a concrete business reason to follow up.

## Where to start

Read [AGENTS.md](../AGENTS.md) for workspace rules, [the README](../README.md#get-started) for Python 3.12 and locked setup, and [I05](../planning/work-packages/i05-triage-proposal-review.md) for proposal ownership. Use a disposable vault outside the source checkout. The credential-free starting point is:

```sh
uv run --locked pytest tests/triage tests/integration/test_personal_intake.py \
  tests/record_contract tests/vault
```

The private queue and review commands accept typed CRM effects today. Run `vex intake review`, use `vex evidence open` for one authorized candidate, and stage proposed changes with `vex triage --source CANDIDATE_ID --effects-file FILE`. Inspect the exact diff with `vex review PROPOSAL_ID`. Only after explicit approval, apply the selected effects with the current review revision and one operation ID. For syntax and evidence handling, follow the [CLI reference](cli.md) and [pilot runbook](personal-intake-pilot.md).

| Workflow | Status | Responsibility |
| --- | --- | --- |
| [`vex-create-contact`](../.agents/skills/vex-create-contact/SKILL.md) | Available | Find or prepare a Contact from a direct request or intake. Research the person, check identity, and show the proposed details before writing. Follow the [Contact task breakdown](../planning/vex-create-contact-breakdown.md). |
| [`vex-setup`](../.agents/skills/vex-setup/SKILL.md) | Available | Create or resume a personal vault and connect providers: default Google intake, selective connections, WhatsApp capture, and Drive trial files. Diagnosis-first via `vex doctor`; verify the bound account, grants, and store health before the first bounded poll; the first review hands off to U06. Fixtures: `tests/cli/test_u04_provider_setup.py`. |
| [`vex-triage`](../.agents/skills/vex-triage/SKILL.md) | Available | Review captured evidence, stage source metadata and supplied CRM effects, and apply the operator's decision. Candidate triage without supplied effects stages a Source Artifact only. First-run entry point: see the skill's "First-run entry point" section for a vault's initial intake review (connection authorization, queue reuse or approved setup poll, empty-queue coverage, decision renewal, and U02 publication handoff); `tests/integration/test_u06_first_intake_review.py` demonstrates both sync routes. |
| [`vex-create-organization`](../.agents/skills/vex-create-organization/SKILL.md) | Available | Match and enrich an Organization from a direct request, notes, or selected intake. Save routine Organization changes directly or return an effect for combined review. Follow the [Organization task breakdown](../planning/vex-create-organization-breakdown.md). |
| [`vex-create-lead`](../.agents/skills/vex-create-lead/SKILL.md) | Available | Reuse or create a sales pursuit, cite qualification and attribution, score it, and assign the next Task. Save direct requests or return effects for triage. Follow the [Lead task breakdown](../planning/vex-create-lead-breakdown.md). |
| [`vex-create-opportunity`](../.agents/skills/vex-create-opportunity/SKILL.md) | Available | Resolve the buying institution and pursuit, reuse an exact match, or prepare a discovery Opportunity with an owned next step. Use I05 review or an approved direct L01 write. |
| [`vex-lead-opportunity-journey`](../.agents/skills/vex-lead-opportunity-journey/SKILL.md) | Available | Review qualification and defer, convert, or disqualify with evidence and operator approval. Use O01 for conversion and I05 for reviewed Opportunity progression, pause, close, and reopen. |
| [`vex-research`](../.agents/skills/vex-research/SKILL.md) | Available | Entry point for bounded public research, record refresh, and Lead review. Invokes the Contact, Organization, and Lead skills for dependent changes. Invocation: a research request with subject ID and revision, purpose, allowed disclosure terms, source budget, and deadline. Scope: public research and refresh only; staging and decisions stay with triage (I05), Lead conversion with O01. Citation format: URL or CRM citation with observation date, retrieval time, supporting passage where permitted, claim classification, and status (`supported`, `conflicting`, `unverified`). Reviewer role: the operator approves every material change; the agent never qualifies a Lead while any BANT component is missing. Supported apply path: I05 typed effects with current target revisions and one operation ID per approved decision. Fixtures: `tests/fixtures/k02/v1/`. |
| [`vex-daily-operations`](../.agents/skills/vex-daily-operations/SKILL.md) | Available | Review grouped Tasks, complete/wait/reschedule/reassign commitments, log authorized Activity and meeting closeouts, preview and apply owner handovers, convert Leads, and review weekly pipeline exceptions. Routine operations apply directly through the L01 batch; material Opportunity changes stage through I05 for review. Relationship handoff (U09): preview/filter/apply through the O01 transfer contract with a K01 cited packet; direct apply with operator approval; U02 for publication. Daily intake (U08): read-only `intake health`/`schedule show`/`review`/`brief daily` survey, state routing for backoff, revocation, and policy holds, and authorized bounded `run-schedule`/`catch-up` with safe counts; U03, U05, U06, and U07 handoffs. Fixtures: `tests/fixtures/operations/v1/`, `tests/operations/test_relationship_handoff.py`, `tests/intake/test_u08_daily_intake.py`. |
| [`vex-join-vault`](../.agents/skills/vex-join-vault/SKILL.md) | Available | Join or open a shared vault: confirm identity and access, clone or inspect an existing checkout, validate, and retrieve one cited sample. Offers sync (U02) and provider setup (U04) next. No durable default vault selection. Fixtures: `tests/cli/test_join_shared_vault.py`. |
| [`vex-sync-vault`](../.agents/skills/vex-sync-vault/SKILL.md) | Available | Get shared vault changes with receive-only sync (`vex sync --receive-only` never pushes), publish approved edits under explicit authorization, and resolve preserved conflicts through reviewed base/local/incoming resolution. Fixtures: `tests/sync/test_receive_only.py`, `tests/cli/test_sync_receive.py`. |
| [`vex-source-search`](../.agents/skills/vex-source-search/SKILL.md) | Available | Find source evidence across email, events, messages, and files with scoped canonical Source Artifact search. Read-only: search with canonical source filters, verify metadata with `vex get`, open private text only via `vex evidence open`, and use K01 cited answers. Provider lookup requires an explicit bound connection/collection and authorized data flow; WhatsApp text search is unsupported (metadata-only); Drive provider discovery is gated on C03 merge and qualification. Fixtures: `tests/search/test_u05_source_search.py`. |
| [`vex-team-intake`](../.agents/skills/vex-team-intake/SKILL.md) | Available | Assign team intake ownership: maintain a sanitized roster through the authorized admin channel, coordinate one designated runner per scope, default private-candidate review to the capture-device operator, and rehearse handovers and recovery with existing intake health, schedule, takeover, and catch-up commands. Roster and recovery handoff inputs are published for U08 and U10. Fixtures: `tests/intake/test_u07_team_intake.py`. |
| [`vex-member-lifecycle`](../.agents/skills/vex-member-lifecycle/SKILL.md) | Available | Offboard a teammate or replace a device: resolve member/vault/admin authority, inventory and preview affected grants, runners, and provider sessions, revoke hosted and Git access under authenticated authority, transfer outstanding work via U09/U07, verify denials and successor access, and recover the replacement device through U01 clone, L03 index rebuild, U04 provider reconnect, and bounded smoke checks before enabling schedules. Deployed hosted offboarding is gated on G03. Fixtures: `tests/integration/test_u10_member_device_lifecycle.py`. |

The accepted G02 pilot applied a live referral's Organization, Contact, Lead and Task together. It validated the written records and retrieved them by citation from a second authorized clone. [G02 decision](../planning/work-packages/g02-personal-intake-pilot-gate.md#gate-decision-g02-accepted-2026-12-26)

## Build the referral workflow

1. Use `vex-create-organization` to resolve a company before adding an affiliation. Use verified domain and name evidence and ask about conflicting matches. A Contact can exist without an Organization. An Account records a managed relationship with an organization and needs its own business reason.
2. Use `vex-create-lead` to track a specific pursuit. A referral with a concrete business purpose can begin at `prospect`. Record the offer, introducer, and whether the introduction happened. Associate repeat sources with the same Lead and keep any existing Task for the same action. Use `qualified` when budget, authority, need, and timeline are all confirmed. [Lead scoring](user-manual.md#lead-scoring)
3. Use `vex-triage` to compose the three skills' typed effects in one private proposal. Include dependent effects together, such as a new Organization, Contact, Lead, and linked next Task. Triage owns proposal staging, source citation, effect selection, review, and the revision-checked vault write.
4. The synthetic referral case builds one Gmail proposal and applies it through the installed CLI. A Calendar follow-up adds evidence to the same Lead and preserves the Contact, Organization, and Task. The test supplies deterministic skill effects and also verifies rejection of missing dependencies, replay, validation, and cited search. [Referral integration test](../tests/integration/test_personal_intake.py)

Trace implementation from `src/vex/cli/main.py` through `src/vex/triage/private_candidates.py` to the record contract and `src/vex/vault/engine.py`. Add focused tests under `tests/triage` and use `tests/integration/test_personal_intake.py` for the installed flow across connectors. Use synthetic content and injected providers for ordinary tests. Keep evidence, provider sessions, private proposal payloads, and vaults outside the checkout. See [G02](../planning/work-packages/g02-personal-intake-pilot-gate.md) for the authorized live run and its coverage limits.

## Planned workflows

The [team onboarding and daily use plan](../planning/work-packages/team-usability-plan.md)
specifies the team usability workflows. U01–U10 (vault join, sync with receive-only mode,
installation diagnostics, provider setup, source search, first intake review, team intake
ownership, daily intake recovery, relationship handoff, and member/device lifecycle) are
complete on fixture evidence and available through the skills above; the plan records each
wave's results and the remaining live evidence. The deployed hosted offboarding slice and
team coverage remain gated by G03.

| Workflow | Work package |
| --- | --- |
| Intake health, scheduling and exception recovery | [O02](../planning/work-packages/o02-intake-health-scheduling.md) |
| Team onboarding and offboarding, published record editing and review | [T01](../planning/work-packages/t01-hosted-api-vault-access.md) and [T02](../planning/work-packages/t02-web-dashboard-review.md) |
| Duplicate review, migration reconciliation and cleanup | [X06](../planning/work-packages/x06-data-quality-reconciliation.md) |
| Reports, saved filters, segments and forecasts | [X07](../planning/work-packages/x07-reporting-forecasting-saved-views.md) |
| Governed data exchange, consent and retention | [X08](../planning/work-packages/x08-governed-data-exchange.md) |
| Reviewed routing, reminders and configuration changes | [X09](../planning/work-packages/x09-workflow-administration.md) |

The K01 relationship brief, cited answer, and meeting prep ship through the installed `vex brief` command ([K01 spec](../planning/work-packages/k01-relationship-briefs-cited-answers.md), [CLI reference](cli.md), [user manual](user-manual.md#relationship-briefs-and-cited-answers)). K02 research, refresh, and lead review ship through the `vex-research` skill and the published fixtures at `tests/fixtures/k02/v1/`.

K03 evaluates the new intelligence workflows with the G02 baseline. A planned skill uses typed queries and command fixtures from its owning package. The proposed implementations and their acceptance criteria are in the [implementation plan](../planning/implementation-plan.md).
