# Private candidate decisions

## Purpose

Complete I01/I05 review for sources that have durable encrypted evidence and a queued intake candidate but no canonical Source Artifact yet. The operator must be able to inspect the captured source and exact proposed vault changes, then apply the source alone or with selected CRM effects, dismiss it, or defer it. All decision payloads and private proposal text stay encrypted outside the vault and Git.

This specification owns the private-candidate decision path. It does not replace published Proposal records or their existing revision-checked `ProposalService` flow. The implementation must distinguish `localproposal_...` IDs from canonical `proposal_...` record IDs.

## Operator contract

The installed CLI exposes:

```text
vex intake review [--include-deferred]
vex triage --source candidate_ID [--effects-file FILE]
vex review localproposal_ID
vex review localproposal_ID --apply --expected-revision REV --operation-id ID [--include-effect EFFECT_ID ...]
vex review localproposal_ID --dismiss --expected-revision REV --operation-id ID --reason CODE
vex review localproposal_ID --defer --expected-revision REV --operation-id ID [--reason CODE]
```

`intake review` lists pending and deferred candidates with safe metadata, candidate revision, proposal ID when staged, status, and opaque evidence reference. Deferred candidates remain visible in the queue and can be triaged again by explicit operator request. Terminal candidates are absent from the active queue; status counts and minimal deduplication metadata remain available through intake status.

`vex triage --source candidate_ID` validates current I01 access, evidence revision, policy, and publication audience, assembles I04 relationship context, and stages a private proposal. The default proposal contains a Source Artifact create diff. An optional effects file can add individually selectable CRM effects. The file is private input and must be outside the repository. Candidate triage never applies an effect.

Each private proposal has a review revision. `vex review localproposal_ID` returns its current status, review revision, source diff, relationship context, rationale, and selectable effect IDs with exact typed changes. It does not print raw source text. The operator opens source text separately with the scoped I01 evidence command.

## Decision semantics

### Apply

- Require the local authorized actor, explicit expected private-proposal revision, operation ID, current connection authorization, unexpired matching source evidence revision, unchanged policy version, and unchanged revisions for all selected effect targets.
- Always include the approved Source Artifact operation. Include only CRM effects whose IDs the operator explicitly selected. Recheck source identity and vault target state immediately before the write.
- Commit the Source Artifact and selected CRM operations through one `vex.vault.apply_batch()` call. The batch must validate as a complete vault snapshot and produce one immutable L01 receipt. Canonical CRM records link to the new Source Artifact where their schema supports evidence links.
- Persist an encrypted decision intent before the vault call. On restart after an uncertain outcome, replay the exact same operation ID and changes. L01's receipt makes a committed write idempotent. Do not recompute the intent after a receipt may exist.
- After a successful or recovered receipt, atomically record the decision and affected revisions. If the operator approved the Source Artifact without selecting any CRM effects, mark the candidate `source_published`, keep its metadata-only job payload, retain the encrypted source evidence and the unselected encrypted effects until the evidence's existing expiry, and keep the candidate visible for follow-up review. The proposal view must identify the Source Artifact as already published, pin its current byte revision, and show the remaining effects. A later approval applies only the selected CRM effects in a separate L01 batch and rechecks the published Source Artifact revision. Once follow-up effects are applied or dismissed, purge the private source and proposal. If no follow-up decision occurs, deny reads and purge the private evidence and proposal at expiry; retention is never extended by review or deferral.
- If the operator approves the Source Artifact and one or more CRM effects together, apply them in one L01 batch and purge the private evidence and proposal after the receipt. Return safe affected record IDs, revisions, and receipt operation ID.
- Applying with no selected effects is a source-only approval. It must not create CRM entities that were not shown in the reviewed diff.

### Dismiss

- Require the current review revision, authorized actor, operation ID, and a bounded reason code or short operator reason.
- In one local SQLite transaction, mark the candidate dismissed, mark the proposal terminal, remove it from the active review queue, and retain the source identity/revision tombstone so overlap or replay cannot reopen the decision.
- Purge raw source text and private proposal payload after the durable local decision. A purge failure remains a sanitized cleanup-pending state retried on the next local maintenance/review command; it never restores the candidate to the active queue.
- Dismissal writes no canonical Markdown and creates no L01 receipt.

### Defer

- Require the current review revision, authorized actor, operation ID and optional reason.
- In one local SQLite transaction, set both candidate and proposal to deferred. Keep the candidate and evidence in the queue, retain its dedupe identity, and exclude it from active triage suggestions unless the operator explicitly selects it or requests deferred items.
- Deferral creates no Markdown, no L01 receipt, and no provider call. It does not change the evidence revision or extend its expiry. If evidence expires or access is revoked, the next review reports unavailable/stale and requires a new authorized capture.

## Optional CRM effects file

The effects file contains only proposed changes, not source text:

```json
{
  "rationale": "Short private rationale grounded in the captured source.",
  "effects": [
    {
      "effect_id": "effect_short_stable_id",
      "label": "Create a follow-up task",
      "operation": "create",
      "record": {"schema_version": 1, "id": "task_example", "type": "task"},
      "body": ""
    },
    {
      "effect_id": "effect_update_contact",
      "label": "Update the matching contact",
      "operation": "update",
      "record_id": "contact_example",
      "expected_revision": "sha256:current-vault-revision",
      "field_changes": {"title": "Updated title"}
    }
  ]
}
```

The schema requires complete valid record data for creates, exact target revisions for updates, unique effect IDs, and explicit labels. Reject source_artifact, proposal, destructive delete, unknown, protected, invalid, or stale changes. Validate each effect against the current vault and validate the combined selected batch with the Source Artifact before staging. Recheck all conditions at apply time. Effect labels and rationale are private. The diff lists each effect separately so the human can select zero or more.

## Local state, recovery, and privacy

- Keep private proposal status and decision intent in the per-vault I01 SQLite database outside the vault. Store private proposal payload and any replayable decision changes encrypted through `EvidenceStore`; SQLite stores only references, digests, operation IDs and safe status fields.
- Migrate existing private-candidate rows from the legacy local triage database without changing IDs, evidence references, source revisions, pending statuses, or proposal contents. Migration is idempotent and never copies decrypted content into SQLite.
- Use a per-proposal decision lease or `BEGIN IMMEDIATE` transition so concurrent apply, dismiss, and defer cannot both win. A terminal decision is immutable. A different operation ID or different intent after a decision begins returns a conflict.
- Recover `applying` intents on `intake review`, `vex review`, and decision retry. Revalidate access and evidence before the first L01 call. If a receipt exists, replay the exact intent and finalize local state without reinterpreting the proposal. If no receipt exists and the precondition is stale, leave the candidate pending and require fresh review.
- Keep raw text, relationship-context proposal data, CRM effect payloads, and dismissal reasons out of logs, stdout diagnostics, ordinary search, canonical records until approval, Git, and the shared vault.
- Dismissal/purge and retention cleanup never delete prior accepted Markdown or Git history. Disconnect blocks new decisions and prevents pending raw evidence reads.

## Acceptance

1. Credential-free installed-CLI tests cover source-only apply, selected-effect apply, unselected effects excluded, dismissal, deferral, replay, concurrent decisions, stale source/evidence/policy/target revisions, access revocation, expiry, and invalid effect payloads.
2. Inject failures before the L01 call, during the write, after the L01 receipt and before local finalization, and during evidence purge. Restart services, replay the same operation, and assert exactly one receipt and one canonical effect, or no canonical changes when the batch did not commit.
3. Assert combined apply creates a canonical Source Artifact and selected records in one L01 batch; source-only apply creates no CRM entity but keeps captured evidence and unselected effects available offline until the original expiry; later follow-up approval creates only selected CRM effects in one separate L01 batch and checks the Source Artifact revision. Dismiss/defer create no additional Markdown; terminal decisions do not reappear after overlap poll; deferred and source-published candidates remain visible and can be explicitly reopened.
4. Verify the user-facing CLI displays current review revisions, exact diffs and selected-effect choices. Verify raw source and effect canaries are absent from Git, logs, diagnostics and ordinary search. Keep proposals and evidence reopenable offline until combined apply, follow-up CRM decision after source-only approval, dismissal purge, expiry or revocation.
5. Update `.agents/skills/vex-triage/SKILL.md` to invoke only supported commands and walk the operator through the exact pending decision. Preserve the published-proposal review path and existing routine Activity policy as separate flows.

## Implementation evidence, 2026-12-16

Implemented the local decision service, legacy private-queue migration into I01, encrypted proposal and replay-intent storage, expected-review-revision checks, selected-effect L01 batching, apply recovery through the receipt, dismissal with evidence purge, and deferral that keeps a candidate visible. The installed `vex review localproposal_ID` path coexists with published Proposal review. The repo-local triage skill now guides a user through one private candidate at a time and waits for an explicit apply, dismiss, or defer choice.

Credential-free verification: `uv run --locked pytest tests/triage/test_private_candidate_decisions.py tests/triage/test_evidence_cli.py tests/triage/test_intake_poll_cli.py` passed (13 tests). The repository check set (`uv lock --check`, locked sync, Ruff, full pytest, build, and `git diff --check`) passed earlier in this implementation session (162 tests). A read-only offline listing migrated the existing local queue into I01 and reported eight candidates: two pending proposals and six queued candidates. No candidate decision was taken and no source content was copied into repository documentation. Full G02 acceptance remains open pending the user's live decisions and publication verification, plus any other G02 gate evidence still open in its tracker.

Follow-up retention extension: source-only approval now marks the candidate `source_published`, retains encrypted evidence and the pending CRM effects until the original evidence expiry, and keeps the proposal available offline. After restart, the reviewer can inspect the Source Artifact as already published and approve selected effects in a second revision-checked L01 batch. Focused decision tests cover evidence retention, restart reopening and expiry purge; see I05 for current test results.

## Full-source review and publication (not implemented)

The intended user flow is to let an operator open the complete captured source, then decide which content belongs in the durable CRM. A future proposal must offer a clear content choice: publish the original text, publish an operator-edited or redacted excerpt, or publish no source body. It must show the exact Markdown body diff and the exact typed CRM diffs together. The operator may remove unrelated or sensitive content before approval. Assistant analysis or a generated summary must be labeled separately from verbatim source content and must never be silently substituted for it.

On explicit approval, L01 must create or update a canonical Source Artifact containing the exact approved body and metadata, plus only the selected CRM effects, in one recoverable batch and one receipt. CRM records must link to that Source Artifact using their canonical evidence links. The proposal must pin the source evidence revision, content diff, policy/audience, relationship context, and target revisions. Approval must recheck evidence access, expiry, policy, and target revisions. A stale or revoked decision writes nothing. After a successful receipt, the private retention policy may purge the encrypted capture if no follow-up decision still depends on it.

This is a desired future capability, not current behavior. The installed private proposal currently stages metadata and typed effects; its Source Artifact body diff is empty. Source-only approval therefore publishes metadata, not the message body or event description. The encrypted evidence remains local until its existing expiry when the candidate is eligible for a separate CRM follow-up. A provider object ID is provenance and does not guarantee future provider retrieval. Current acceptance and command details are in the [user manual](../docs/user-manual.md) and [local evidence specification](g02-local-evidence-review.md).

Before implementation, define how original text versus edited text is represented in the proposal, how the operator edits/redacts safely, maximum body size and supported content types, explicit publication audience confirmation, treatment of attachments and quoted email chains, search indexing, Git exposure, retention after commit, and whether private evidence can be purged immediately after the receipt. Never include hidden content in generated proposals or diagnostics.
