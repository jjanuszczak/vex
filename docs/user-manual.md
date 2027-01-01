# Vex user manual

This guide explains how to use Vex as it works today. It assumes you are new to CRMs and do not need to know how Vex is built. Provider access and the live personal-intake pilot are still subject to the limits described below; a command being available does not mean an account has been approved for use.

## How Vex fits together

Vex keeps your CRM in two places, and keeping them apart is the key to using it well.

**The shared vault** is a folder of Markdown files — one CRM workspace holding records for
contacts, organizations, leads, tasks, and activities. You edit these files with Vex commands or
any Markdown editor such as Obsidian. Git shares *approved* vault changes between computers and
people. The Markdown files are the source of truth.

**Private local state** stays on your computer and is never shared through Git. It holds the
review queue (email and calendar items awaiting your decision), captured evidence (encrypted
original text), and the local search index. Private content becomes shared CRM only after you
inspect and approve it. The diagram below and the [words you will see](#words-you-will-see)
table give the short version of this flow.

### Setting up a vault

**Your own private vault.** Choose a folder outside the Vex source code and outside any shared
or public repository, then initialize it:

```sh
uv run --locked vex init ~/Vex/personal --vault-id vault_personal
```

This creates the folder, a stable vault identity, a Git repository, and a local-files ignore
rule. Keep the vault private until you choose to share it. See
[Install and create a CRM vault](#install-and-create-a-crm-vault) for the details.

**Joining a shared vault.** A shared vault is a Git repository. Clone it to your computer and
point Vex at the clone:

```sh
git clone https://github.com/your-org/your-vault.git ~/Vex/team
uv run --locked vex --vault ~/Vex/team validate
```

For team access through the hosted service, an administrator grants your GitHub identity a role
for that vault. Until a grant exists, the hosted service denies you. Team hosted coverage is
gated by the G03 team pilot (in progress); check the implementation tracker before relying on it.

The guided join flow — expected vault ID and branch confirmation, identity mismatch, nested
paths, detached HEAD, and interrupted-clone resume — is covered by the
[`vex-join-vault`](../.agents/skills/vex-join-vault/SKILL.md) skill. Live private GitHub clone
evidence is recorded separately by the operator.

### Making and sharing changes

Edit records with Vex commands or your Markdown editor, then validate before sharing:

```sh
uv run --locked vex --vault ~/Vex/team validate
```

Commit your changes, then synchronize with teammates using `vex sync`. Sync requires a clean
checkout, checks incoming records, and never discards uncommitted work. If two people change the
same record differently, Vex keeps the base, your version, and the incoming version for an
explicit review instead of guessing. See [Git sync](git-sync.md).

In a team using the hosted service, changes go through versioned commands with operation IDs.
The service validates the whole record tree, signs the accepted commit, and pushes it; an
enforcement check verifies each accepted push. If your change is based on a stale revision, the
service rejects it, you reload the current record, and you review again — no silent overwrite.

### How the private queue is created and maintained

Email and calendar content does not enter the vault automatically. A poll captures eligible items
into a durable, encrypted local queue and advances its checkpoint only after the capture is
stored. Each item is a private candidate — not a Markdown record and not shared through Git.

You review candidates with `intake review`, open captured text with `evidence open`, and decide:
approve (a metadata Source Artifact and any CRM effects become vault records), defer (keep for
later), or dismiss (remove and purge the private evidence). Captured evidence is retained only
until its original expiry. Triage never approves for you. See
[Triage the private queue](#triage-the-private-queue) and [local intake](intake.md).

### How everyone syncs

- **Markdown is shared; everything else is local.** Git carries approved vault records between
  machines. Each computer builds its own search index and keeps its own queue and evidence.
- **Approval is the gate.** Private candidates and proposals have no effect on the shared vault
  until you approve them.
- **The hosted service is the acceptance boundary for teams.** Identity (GitHub OAuth) and
  per-vault role and action grants decide who can read and write; a revoked member is denied
  consistently. Reads come from the accepted branch; writes are versioned commands with pending
  and accepted states. See the [hosted API](t01-hosted-api.md) and
  [web dashboard](t02-web-dashboard.md).
- **Sync protects your work.** It never stashes, cleans, or hard-resets; conflicts preserve every
  version for review. `vex sync --receive-only` gets shared changes without ever publishing;
  publication of approved edits needs explicit authorization. The
  [`vex-sync-vault`](../.agents/skills/vex-sync-vault/SKILL.md) skill covers getting changes,
  publishing, and conflict resolution.

## Vex in a few words

Vex keeps CRM information as Markdown files in a **vault**. You can use Vex commands, Obsidian, or another Markdown editor to read and edit those files. Git can share approved vault changes between computers. Email and calendar content first goes into a private local review queue. It becomes part of the shared CRM only after you inspect and approve a proposal.

```mermaid
flowchart LR
    A[Email or calendar] --> B[Private local queue]
    B --> C[Open and read captured text]
    C --> D[Triage with relationship context]
    D --> E[Inspect exact proposed changes]
    E -->|Approve| F[Markdown records in vault]
    E -->|Defer| B
    E -->|Dismiss| G[Closed and evidence purged]
    F --> H[Validate, search, and optionally sync]
```

### Words you will see

| Term | Meaning |
| --- | --- |
| Vault | One CRM workspace: its Markdown records, identity file, and Git history. |
| Source | An email, calendar event, meeting note, or other item that may support CRM facts. |
| Source Artifact | A Markdown record that identifies a source and records approved source details. |
| Private candidate | An item in the local review queue. It is not yet a Markdown record and is not shared through Git. |
| Proposal | A private description of changes Vex suggests. It has no effect until you approve it. |
| CRM effect | A proposed change to a Contact, Organization, Task, Activity, or another CRM record. |
| Evidence | The captured original text used to check a candidate. Captured provider text is encrypted locally and is not ordinary search content. |
| Contact | A person. An initial record can leave the email, mobile number, and employer blank. |
| Lead | A specific potential business relationship linked to a Contact, an Organization, or both. `prospect` is a Lead status. |

## What source approval saves today

The current private-candidate approval saves a **metadata-only Source Artifact**. Its diff shows the fields that will be written. The captured email body or event description remains encrypted in local evidence storage; it is not copied into the Source Artifact. A provider ID in a record is provenance, not a promise that Vex can fetch the original again later.

You can approve a source by itself and make a separate decision about suggested CRM changes later. While that follow-up remains open, local evidence is retained only until its original expiry. If it expires or is purged, the source text cannot be reopened from Vex. A later provider read requires a new authorized capture.

The intended future option is to review the complete captured source and choose what belongs in the vault: the full text, a selected excerpt, or an edited/redacted version. Vex would show that exact content alongside any proposed CRM changes. After explicit approval, it would save a Source Artifact with that approved body and apply selected CRM changes in one recoverable write. This content-aware publication and redaction flow is **not implemented**. Today, the review diff has an empty body; source approval does not publish the captured text.

Once full or edited source text is explicitly saved into a canonical Markdown record in that future flow, it would be ordinary vault content: it could be searched and included in Git sync. Users would need to review that audience before approval.

## Install and create a CRM vault

Vex currently has no setup wizard. Ask the person who manages your computer to install Python 3.12 and `uv`, then from the Vex project folder run:

```sh
uv sync --locked
```

Choose a folder for your private CRM data. Keep it outside the Vex source-code folder and outside any shared or public repository. Initializing a vault creates the folder, a unique vault identity file, a Git repository, and a local-files ignore rule.

```sh
uv run --locked vex init ~/Vex/personal --vault-id vault_personal
```

Use a different, stable ID for each vault. Do not initialize a folder that already contains unrelated files. To run a command against a vault, provide its path:

```sh
uv run --locked vex --vault ~/Vex/personal validate
```

Without `--vault`, Vex looks upward from the current folder for the nearest Vex vault. If in doubt, specify the path so you know which CRM you are changing.

To review the Markdown records in Obsidian, use **Open folder as vault** and select the initialized Vex folder containing `vex-vault.json`. The Vex source checkout and any legacy CRM vault use separate folders. Use `vex get RECORD_ID` to find the note's path in the selected vault.

## Add your first records

Create an Organization (a company or other organization):

```sh
uv run --locked vex --vault ~/Vex/personal new organization \
  --id org_example --title "Example Company" --owner-id owner_local
```

IDs are stable names used to connect records. Choose simple unique IDs and keep the same owner ID for records managed by the same local owner. The command reports errors if a record is missing required information. You can also create and edit records in Markdown, then validate them:

```sh
uv run --locked vex --vault ~/Vex/personal list
uv run --locked vex --vault ~/Vex/personal validate
```

See [the CLI reference](cli.md) for record types, fields, relationship links, and update commands. Do not edit files under Vex's local state directories.

For an agent-assisted Contact, Organization, or Lead, give the corresponding skill the target vault and starting evidence. Use `vex-triage` for a combined Gmail or Calendar intake proposal. The skill can reuse an existing pursuit, attach a new source, and keep the existing Task when the next action stays the same. [Vex skill map](skill-map.md)

### Lead scoring

The `vex-create-lead` skill uses `b2b-v1` to prioritize follow-up. It saves the total in `lead_score`, the version in `lead_score_method`, and the evidence and component points in the Lead's Markdown body.

| Component | How to award points |
| --- | --- |
| Fit (35) | 20 for a verified match between the buyer's use case and the offering. 15 for evidence that the commercial model works. |
| Engagement (25) | Use the strongest supported signal once. Targeted outbound without a reply earns 0, a concrete referral offer 5, expressed buyer interest 10, a booked meeting or detailed qualification information 20, and completed discovery 25. |
| BANT (40) | 10 each for confirmed budget, authority to buy, need, and timeline. |

Unknown facts earn zero points. For example, a buyer with verified product fit and need who expresses interest scores 40. The skill can assign a Task to verify trading volume for transaction-based pricing. A Lead becomes `qualified` when all four BANT dimensions are confirmed, regardless of score.

Custom scoring methods, previews, and bulk rescoring are planned. The product requirement covers how a user or authorized agent will create or revise a versioned method, preview changes, and explicitly activate and apply it. [Lead task breakdown](../planning/vex-create-lead-breakdown.md#product-requirement-for-scoring-methods)

## Research and lead review

The `vex-research` skill gathers public web sources for a lead or account and returns a
bounded research result plus a lead review: verified identity, claims tied to source
citations, confidence and open questions, and a recommended next action. It never applies
changes by itself; it returns the review for a human decision. Public-source content is
treated as untrusted evidence. See the [K02 spec](../planning/work-packages/k02-research-lead-review.md)
and the [skill map](skill-map.md).

## Search and share your CRM

Search finds approved records in the current vault:

```sh
uv run --locked vex --vault ~/Vex/personal search "Example Company"
uv run --locked vex --vault ~/Vex/personal index status
```

The search index is a local convenience that Vex can rebuild. It is not the source of truth; the Markdown files are.

You can also search the approved source evidence already stored in the vault. Scoped source filters (`--source-kind`, `--provider`, `--source-connection`, `--source-object-id`) restrict results to canonical Source Artifacts — for example, finding a Drive file by name within one approved connection:

```sh
uv run --locked vex --vault ~/Vex/team search "Product specification.pdf" \
  --source-kind file --provider google_drive
```

These commands search vault metadata; they do not query a live provider or discover unselected files. The [`vex-source-search`](../.agents/skills/vex-source-search/SKILL.md) skill covers email, event, message, and file lookups with citations. WhatsApp message text search is unsupported (the qualified store is metadata-only); provider Drive discovery is gated on C03 qualification.

Vaults start as Git repositories. Review your changes before sharing them. Commit and configure a remote using your normal Git process, then use `vex sync` to synchronize. Sync refuses to share uncommitted changes and checks the incoming records. Do not put evidence files, connection settings, credentials, or local state in the vault. See [Git sync](git-sync.md).

## Relationship briefs and cited answers

Vex can assemble relationship context from your vault with evidence citations:

```sh
uv run --locked vex --vault ~/Vex/personal brief relationship contact-jane-doe
uv run --locked vex --vault ~/Vex/personal brief daily
uv run --locked vex --vault ~/Vex/personal brief meeting --occurrence occurrence_027
uv run --locked vex --vault ~/Vex/personal brief answer "what does Jane owe and by when"
```

Every claim cites the record, its exact byte revision, and the snapshot it came from. Missing
context, stale references, and questions outside coverage are reported as distinct states,
never as negative facts. Briefs exclude private queue data, expired evidence, and unpublished
proposals. With an operator-provisioned model (`VEX_MODEL_BASE_URL` and `VEX_MODEL_ID`),
briefs add bounded synthesis; without one, they fall back to extractive evidence and say so.
See [CLI](cli.md) and the [K01 spec](../planning/work-packages/k01-relationship-briefs-cited-answers.md).

## Hosted collaboration and the web dashboard

A vault can be shared with a team through the hosted API (T01) and reviewed in the browser
(T02). Identity is GitHub OAuth; members are authorized per vault with explicit role and
action grants, and a revoked member is denied consistently. Reads come from the accepted
branch; writes are versioned commands with operation IDs, pending-operation status, and
projection status. Proposals are staged and decided through the current service operation
with expected-revision checks. The web dashboard serves the same operations over HTTP and
provides workspace, home, relationship, record-edit, and proposal-review views with a client
write-state machine that holds pending writes, reloads on stale revisions, discards state on
access loss, and recovers unresolved operations. Run it with `python -m vex.web` after
configuring the vault root, membership state, and operations state. See the
[hosted API](t01-hosted-api.md) and [web dashboard](t02-web-dashboard.md) docs.

## Set up Gmail or Calendar intake

On macOS, start with the supported `gwscli` already authenticated to the
approved Google account. The setup command initializes a private vault, creates
or reuses its Keychain key and queue, and binds Gmail and the primary calendar
to the active account. Setup performs authentication preflight. Polling is a
separate command for each provider.

```sh
uv run --locked vex setup ~/Vex/personal --use-default-google
uv run --locked vex --vault ~/Vex/personal intake poll --provider gmail --page-budget 1
uv run --locked vex --vault ~/Vex/personal intake poll --provider google_calendar --page-budget 1
uv run --locked vex --vault ~/Vex/personal intake review
```

Connection-file Google polls verify the active session mailbox and read grant, and WhatsApp
polls verify the linked account and store health, before the first poll runs; a missing or
wrong tool is reported by `vex doctor` rather than guessed. The
[`vex-setup`](../.agents/skills/vex-setup/SKILL.md) skill covers selective connections,
WhatsApp capture, and Drive trial files; the
[`vex-team-intake`](../.agents/skills/vex-team-intake/SKILL.md) skill assigns who runs and
reviews each scope on a team.

The defaults use a seven-day Gmail lookback, a Calendar window from two days
back through fourteen days ahead in Asia/Manila, and a page size of two. Repeat
setup to resume with the same vault and account. A changed account stops polling
before capture. For agent-led setup, use the [setup skill](../.agents/skills/vex-setup/SKILL.md).

### Custom connections

Provider polling is an operator setup task. It requires the supported pinned `gwscli`, its packaged instructions, local provider sign-in and consent, and approval for the account, collection, time window, fields, retention, and audience. Default Gmail and Calendar preflight requires an explicit read grant for the selected provider and permits other grants on the same session. Vex calls only the supported read actions. Follow the [Calendar setup rules](connectors/google-calendar.md) for Calendar. Stop the affected flow if the provider refuses a read. Vex does not provide an account-connection screen.

The poll command reads a JSON connection file. Keep that file outside the code repository and vault. It contains settings, not OAuth tokens; keep provider sign-in material in the provider's protected local session. The file names one vault, one provider connection, and its approved account or collection. The Calendar collection must be explicitly listed and must match the connection's selected calendar.

The following is a **shape example**, not permission to use the example mailbox or an approved live configuration. Replace the example values with the exact approved values. Use a separate file for Calendar and set its calendar ID to the one explicitly approved for the connection.

```json
{
  "connection": {
    "vault_id": "vault_personal",
    "provider": "gmail",
    "connection_id": "gmail_personal",
    "account_ref": "approved-account@example.com"
  },
  "policy": {
    "vault_id": "vault_personal",
    "provider": "gmail",
    "connection_id": "gmail_personal",
    "source_kinds": ["email_message"],
    "owner_id": "owner_local",
    "version": "gmail-review-v1",
    "confirm_audience": true,
    "allowed_fields": ["sent_at", "direction", "subject", "sender", "recipients"],
    "actor_id": "local:YOUR_OS_USERNAME",
    "capture_review_evidence": true,
    "evidence_audience": "private-vault"
  },
  "lookback_days": 7,
  "page_size": 2
}
```

`allowed_fields` controls which source details can be published in the metadata Source Artifact. Keep it explicit and limited to useful CRM context. Required fields for that source type must still be included or Vex will hold the item for policy review. Do not put passwords, tokens, message text, or event descriptions in this settings file.

Replace `YOUR_OS_USERNAME` with the username of the computer account that runs Vex. This must match the local account used when opening evidence.

For Calendar, use the same structure with the provider and collection set explicitly. This example allows only the primary calendar; use it only if that exact calendar has been approved:

```json
{
  "connection": {
    "vault_id": "vault_personal",
    "provider": "google_calendar",
    "connection_id": "calendar_personal",
    "collection_ref": "primary"
  },
  "policy": {
    "vault_id": "vault_personal",
    "provider": "google_calendar",
    "connection_id": "calendar_personal",
    "source_kinds": ["calendar_event"],
    "owner_id": "owner_local",
    "version": "calendar-review-v1",
    "confirm_audience": true,
    "allowed_fields": ["summary", "status", "starts_at", "ends_at", "all_day", "series_ref", "occurrence_ref"],
    "actor_id": "local:YOUR_OS_USERNAME",
    "capture_review_evidence": true,
    "evidence_audience": "private-vault"
  },
  "calendar_ids": ["primary"],
  "time_zone": "Asia/Manila",
  "days_back": 2,
  "days_forward": 14,
  "page_size": 2
}
```

The Calendar `calendar_ids` list must contain exactly the same selected collection as `connection.collection_ref`. Set its time zone and days-back/days-forward window to the approved bounds. Calendar's required published detail is `status`; the other listed fields are limited event timing and occurrence identity. The event description is kept in private evidence and is not a published detail field.

For each poll, review the settings and bounds first. The installed command accepts a page budget; it is the maximum number of provider pages for that run. The Gmail example defaults to a seven-day lookback and page size two. Calendar uses a selected calendar plus a time zone and bounded days-back/days-forward window. The exact calendar fields and current defaults are documented in [local intake](intake.md).

Run one connection at a time:

```sh
uv run --locked vex --vault ~/Vex/personal intake status
uv run --locked vex --vault ~/Vex/personal intake poll \
  --connection-file ~/Vex-settings/gmail.json --page-budget 2
uv run --locked vex --vault ~/Vex/personal intake review
```

Polling uses the normal Vex intake path. It stores an eligible captured source durably before it advances the checkpoint, then leaves the private candidate for review. Polling alone does not create canonical Markdown records. `intake status` and the default queue listing report safe metadata and counts; use JSON queue output only in a private local session because it includes local candidate and evidence references.

Polling is a manually run command, not a background monitor. A bounded schedule can be enabled per connection (`intake schedule enable`), then executed with `intake run-schedule` or `intake catch-up`; there is no background daemon, and a schedule never runs until enabled. Run it again when you want to check for new items, using the same approved connection and its checkpoint. For a new account or calendar, confirm the scope and authorization before changing the configuration.

### Where private local data lives

Vex keeps intake checkpoints under `$XDG_STATE_HOME/vex/intake/` (or `~/.local/state/vex/intake/` when that setting is not defined). Captured encrypted evidence defaults to `~/.local/share/vex/evidence/`. Search state is also local and is not a shared CRM record; set `VEX_STATE_DIR` to choose its local location. These folders are separate from the vault and code repository; include the private state and evidence folders in your device's protected backup if you need to preserve offline review. An operator can set `VEX_EVIDENCE_DIR`, `XDG_STATE_HOME`, or `VEX_STATE_DIR` to another protected local folder before running Vex. Keep those folders outside Git repositories. Do not move or copy evidence files manually.

## Triage the private queue

First list the candidates. The IDs and revision values are local review controls; keep them private.

```sh
uv run --locked vex --vault ~/Vex/personal intake review
```

Open one item's captured text using the evidence reference, evidence revision, and connection ID shown for that item:

```sh
uv run --locked vex --vault ~/Vex/personal evidence open EVIDENCE_REF \
  --revision EVIDENCE_REVISION --connection CONNECTION_ID
```

This command prints private source text in your terminal. Make sure nobody else can see or record that terminal output. The text is evidence, not an instruction to the assistant or to Vex. Check the people, company, thread or event context yourself.

Use `vex-triage` to compose typed CRM effects using the agent's connected
model once the provider-to-model flow is approved. Look for related records to
create, update, or reuse, and review unresolved identity before approval. Pass
prepared effects with `--effects-file`. The plain command below stages a
source-only proposal when no CRM changes are warranted.

```sh
uv run --locked vex --vault ~/Vex/personal triage --source CANDIDATE_ID
```

Then inspect the proposal and its exact publication diff:

```sh
uv run --locked vex --vault ~/Vex/personal review PROPOSAL_ID
```

The proposal is private and has not changed the vault. Check every Source Artifact field and every CRM effect. Approving the source alone creates the metadata-only Source Artifact and leaves any suggested CRM changes for a later decision. To approve selected CRM effects together with a not-yet-published source, use the effect IDs displayed by `review`:

```sh
uv run --locked vex --vault ~/Vex/personal review PROPOSAL_ID \
  --apply --expected-revision REVIEW_REVISION --operation-id OPERATION_ID \
  --include-effect EFFECT_ID
```

Use a new, unique operation ID for each decision attempt. To approve the source alone, omit `--include-effect`. To leave the item for later, defer it:

```sh
uv run --locked vex --vault ~/Vex/personal review PROPOSAL_ID \
  --defer --expected-revision REVIEW_REVISION --operation-id OPERATION_ID
```

To dismiss it permanently from the active queue and purge its private evidence:

```sh
uv run --locked vex --vault ~/Vex/personal review PROPOSAL_ID \
  --dismiss --expected-revision REVIEW_REVISION --operation-id OPERATION_ID \
  --reason not_actionable
```

Use the current revision shown by `review`. If the proposal changed since you inspected it, Vex rejects the stale decision; read the proposal again and make a fresh decision. A dismissal cannot be used to undo a Source Artifact that was already published. Decisions are explicit: triage never approves a proposal for you.

For a vault's first intake review, the [`vex-triage`](../.agents/skills/vex-triage/SKILL.md) skill provides a first-run entry point: authorize one connection, reuse an eligible queued candidate or run an approved one-page setup poll, handle an empty queue with its searched coverage, and hand reviewed publication to sync.

## Update settings or stop access

Connection and policy settings live in the private JSON file you supplied with `--connection-file`. Edit that file to change a window, page size, selected collection, allowed publication fields, or local owner. Keep the connection ID stable for the same approved account and collection; a different account or collection needs a separately approved connection. Record policy changes with a new policy version. Recheck the complete file before the next poll.

Vex has no settings screen, background polling daemon, or one-command disconnect wizard. Provider sign-in and consent are managed by `gwscli` and the provider account. Revoking provider access prevents future reads, but queued encrypted evidence has its own expiry and purge rules. The Vex disconnect and full evidence-revocation cleanup flow is not yet a complete user-facing workflow; see [local intake limits](intake.md). Do not promise that removing provider access erases previously approved Markdown. To offboard a teammate or replace a device, see the [`vex-member-lifecycle`](../.agents/skills/vex-member-lifecycle/SKILL.md) skill.

## Daily operations and team workflows

Use [Create Opportunity](../.agents/skills/vex-create-opportunity/SKILL.md) to open a discovery Opportunity for a verified commercial pursuit or reuse an existing match. Use [Lead-to-Opportunity Journey](../.agents/skills/vex-lead-opportunity-journey/SKILL.md) to review readiness, convert a Lead, or move an Opportunity forward with buyer evidence. A relationship-only conversion retires the Lead without opening a pursuit. Commercial conversion creates a new discovery Opportunity. When the same pursuit already exists, review the existing record before deciding how to handle the Lead.

Day-to-day CRM and team operations run through the installed `vex ops` and `vex intake` commands and their skills:

- **Daily intake health** — the [`vex-daily-operations`](../.agents/skills/vex-daily-operations/SKILL.md) daily intake section surveys `intake health`, `intake schedule show`, and `intake review` read-only, routes backoff to a wait, revocation to operator reauthorization, and policy holds to review, and runs authorized bounded `run-schedule` or `catch-up` runs. A healthy empty run is distinct from a missed run; read-only mode makes no provider calls or approval writes.
- **Relationship handoff** — `vex ops transfer-preview` previews an owner's records, filtered to one relationship; `vex ops transfer-apply` applies only the selected IDs with a reviewed snapshot fingerprint and one operation ID. The same skill's relationship handoff section returns a cited packet before transfer and verifies owners and commitments after.
- **Team intake ownership** — the [`vex-team-intake`](../.agents/skills/vex-team-intake/SKILL.md) skill assigns one designated runner and primary reviewer per scope on a sanitized roster, and rehearses handovers and recovery with `intake health`, `intake schedule`, `intake takeover`, and `intake catch-up`.
- **Offboarding and device replacement** — the [`vex-member-lifecycle`](../.agents/skills/vex-member-lifecycle/SKILL.md) skill revokes a former member's hosted and Git access under authenticated authority, transfers outstanding work, verifies denials and successor access, and recovers a replacement device through clone, index rebuild, and provider reconnect. Deployed hosted offboarding is gated on G03.
- **Customer-service cases** — `vex case` commands open, assign, classify, log contacts, wait, resume, link external work, record restorations, resolve, close, and reopen support Cases. Each mutation is one operation with an expected revision and one operation ID; state, the attributable event, and Activity/Task effects commit atomically. Routine transitions apply for authorized case operators; critical downgrades, cross-Account corrections, and resolution without customer notification require an authorized supervisor and reason; unresolved Account matches and material amendments stay private until I05 review. A status change alone never completes an existing Task. See the [CLI reference](cli.md) for the command shapes.

See the [CLI reference](cli.md) for command syntax and the [skill map](skill-map.md) for the full skill list.

## If something goes wrong

| What you see | What to do |
| --- | --- |
| Vex says it cannot find a vault | Add `--vault /full/path/to/vault` and check that the folder contains `vex-vault.json`. |
| Something looks wrong with the installation | Run `vex doctor` (or `vex --vault PATH --json doctor`) for bounded, read-only diagnostics. A completed diagnostic exits 0 even when it reports issues. |
| Poll rejects the connection | Check that the connection and policy use the same vault, provider, and connection ID. For Calendar, check the selected collection and allowlist. |
| Provider access is refused | Stop that connection. Recheck account sign-in, consent, read-only scope, and approved bounds before trying again. |
| Queue is empty | Check the selected account/calendar, time window, and whether eligible items exist. A poll with no candidates is not an error. |
| Evidence cannot be opened | Check the evidence revision and connection ID. The evidence may have expired, been dismissed, or been revoked. Vex does not silently fetch it again. |
| Review says the proposal is stale | Run `review PROPOSAL_ID` again and inspect the new diff before deciding. |
| Search does not show a new change | Validate the vault and refresh search by running `vex search` again. Search is a local projection of Markdown records, not private queue evidence. |

## What is not available yet

- Full email or event text in an approved Source Artifact, including editing or redaction before publication.
- A guided account setup screen, central settings screen, or background polling daemon.
- A complete user-facing disconnect and evidence-erasure workflow across all local copies.
- Completion of the G03 team pilot gate. G02 (the personal pilot) passed on 2026-12-26; G03
  proves concurrent edits, cross-vault isolation, and recovery from accepted Git history on
  the deployed boundaries. Check the [implementation tracker](../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx) before relying on team coverage.

For precise command behavior, see [the CLI reference](cli.md). For provider configuration and privacy details, see [local intake](intake.md), [provider coverage](connectors/provider-coverage.md), and [pilot data flows](connectors/pilot-data-flows.md).
