# CS01 case fixtures — public contract for CS02–CS05

Synthetic fixtures only. No private vault data, credentials, or restricted evidence
handles appear here. Every file is a Markdown record with YAML frontmatter using the
existing record envelope; record IDs are the stable operator references.

## Layout

- `valid/` — a complete valid vault: Organizations, Accounts, Contacts, an
  Opportunities/Engagements pair (closed-won lineage), a Product, a metadata-only
  Source Artifact, eleven Cases, and 30 Case Events. It covers every case status
  (`new`, `in_progress`, `waiting_customer`, `waiting_internal`, `resolved`,
  `closed`) and every event kind (`opened`, `assigned`, `classification_amended`,
  `waiting`, `resuming`, `acknowledged`, `substantive_contact`, `restoration`,
  `resolution`, `closure`, `reopening`, `correction`). It validates clean under
  `vex.vault.validate_snapshot`.
- `rejected/` — one minimal vault tree per failure scenario. Each tree produces
  exactly its intended diagnostic(s); see `mapping.yaml`.
- `legacy-vault/` — a vault with no cases. Proves the additive schema upgrade:
  a legacy vault validates unchanged and existing record bytes are preserved when
  case types are introduced on top of it.

## Sequence semantics (CS02–CS05 must follow)

- Every case has a contiguous per-case event sequence starting at 1 with no
  duplicates. Two events claiming the same sequence on one case are competing
  transitions and fail validation.
- Each new event uses `max(sequence) + 1` for its case. Two offline clones that
  both append at the same position collide; the sync conflict flow keeps both
  versions and one side re-sequences during resolution.
- The recorded sequence determines accepted state; `occurred_at` determines
  milestone timing. Events are immutable once accepted: supersede with a
  `correction` event carrying `corrects_event_id`, never edit bytes.

## Governed fields (event-backed at acceptance)

`status`, `assignee_state`, `assignee_id`, `queue_key`, `classification`,
`severity`, `priority`, `waiting_reason`, `next_review_at`,
`resolution_reason_code`, `customer_notified_event_id`, `supervisor_exception`,
`duplicate_of_case_id`. Changing any of them requires a matching attributable
event in the same accepted candidate (see `CASE_TRANSITION_EVENT_KINDS` and
`CASE_GOVERNED_FIELD_KINDS` in `src/vex/vault/engine.py`). Narrative fields
(`title`, Markdown body, `related_ids`, `evidence_ids`, `outcome_summary`, intake
metadata) may be edited directly by hand.

## Outcome codes

Standard command outcome codes (`invalid_record`, `forbidden`,
`record_not_found`, `stale_revision`, `operation_conflict`) apply at the vault
entry point; Git acceptance reports `invalid_candidate` with relative-path
diagnostics, or a recoverable `conflict` for competing edits. `mapping.yaml`
pins each fixture to its entry point, outcome code, and diagnostic fragment.