# Roster template

Maintain one roster per team through the authorized admin channel. Copy the
table below; one row per authorized scope. Keep sanitized labels only.

| vault ID | provider | scope label (sanitized) | responsible operator | designated runner | primary reviewer | escalation contact (if different) | schedule mode | last verification date | status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| vault_team_a | gmail | shared team mailbox | operator_a | operator_a | operator_a | — | scheduled | 2027-01-10 | active |
| vault_team_a | google_calendar | team planning calendar | operator_b | operator_b | operator_b | lead_review | paused | 2027-01-08 | verifying |

## Field rules

- **vault ID**: the vault's stable ID. Never a raw repo URL or local path.
- **provider**: `gmail`, `google_calendar`, `google_drive`, or `whatsapp`.
- **scope label**: a sanitized human label for the collection. Never raw
  account IDs, collection refs, mailboxes, or calendar IDs.
- **responsible operator**: the person accountable for the scope.
- **designated runner**: exactly one per scope coordinates capture and
  schedule runs. A second operator claiming the same scope joins as a
  co-runner or reviewer without runner duty until the team reassigns.
- **primary reviewer**: defaults to the authorized operator on the capture
  device, because the private candidate is device-local and actor-scoped.
- **escalation contact**: record only when different from the primary
  reviewer; otherwise it defaults to the primary reviewer.
- **schedule mode**: `none`, `manual`, `scheduled`, or `paused`. Enable
  `scheduled` only after access verification and one designated runner.
- **last verification date**: ISO date of the last verified provider
  connection, grants, and hosted membership check. Null until verified.
- **status**: `active`, `verifying`, `gap` (old device unavailable or
  transfer unverified), or `retired`.

## Never record

Raw account and collection IDs, credentials, connection config file contents,
archives, queue state, checkpoints, evidence paths, or private source text.
These stay on the authorized device. The roster coordinates work; technical
authority is checked separately through the provider connection, Vex grants,
and hosted membership.

## Machine-readable shape

The validated shapes live in `vex.intake.roster` (`ROSTER_CONTRACT_VERSION = 1`):

```python
RosterEntry(
    vault_id="vault_team_a",
    provider="gmail",
    scope_label="shared team mailbox",
    responsible_operator="operator_a",
    designated_runner="operator_a",
    primary_reviewer="operator_a",
    escalation_contact=None,          # defaults to primary_reviewer
    schedule_mode="scheduled",        # none | manual | scheduled | paused
    last_verification_date="2027-01-10",
    status="active",                  # active | verifying | gap | retired
)

RecoveryHandoff(
    vault_id="vault_team_a",
    provider="gmail",
    scope_label="shared team mailbox",
    previous_owner="operator_a",
    new_designated_runner="operator_c",
    pending_work_disposition="quarantined",  # none | drained | quarantined | escalated | unknown
    coverage="verified",                     # verified | unknown
    cursor_consequence="reset",              # preserved | reset (takeover approved)
    quarantined_expired=2,
    smoke_test="passed",                     # passed | failed | not_run
    escalation_contact=None,
    notes="",                                # sanitized; no secrets or evidence paths
)
```

`validate_roster` enforces one designated runner and one active schedule per
scope; `validate_handoff` rejects verified coverage without a smoke test and
a drained disposition while coverage is unknown. Extra fields are forbidden,
so credentials or raw IDs cannot be added to an entry.