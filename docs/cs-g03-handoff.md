# CS01–CS07 and G03 closeout handoff

Status: written 2027-01-02 by the integration owner after the customer-service build session.
This handoff closes the session's context for a new agent that will finish **G03** and the
**CS0x** work packages. Read [AGENTS.md](../AGENTS.md), the [implementation tracker](../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx),
and the referenced docs before acting. Do not redo proven work.

## Repository state

- Integration branch: `cs-integration`, pushed to `origin` at `6c4f705`. Working tree clean.
- The per-package branches (`cs01-case-contract` … `cs07-support-automation`) exist locally only;
  all their content is merged into `cs-integration`.
- The user's concurrent commit `4eff491` (opportunity/Lead journey skills + tracker edit) is
  preserved in the history. Do not reset, clean, or stash it.
- Repository checks at handoff, all green on `cs-integration`:
  `uv lock --check`, `uv run --locked ruff check src tests`, `uv run --locked pytest`
  (**891 passed, 2 skipped**), `uv build`.

## What is complete (fixture evidence; tracker rows updated)

| Package | Status | Evidence anchors |
| --- | --- | --- |
| CS01 | Complete | Contract in `src/vex/record_contract/`, validation in `src/vex/vault/`, fixtures `tests/fixtures/cases/` with `mapping.yaml`; commits `1ce7f16`, `2311566` |
| CS02 | Complete | `src/vex/support/case_operations.py`, `vex case` CLI, fixtures `tests/fixtures/support_ops/`; commits `aad7523`, `6815209` |
| CS03 | Complete | `src/vex/support/service_levels/`, fixtures `tests/fixtures/service_levels/`; commits `9a424af`, `9881fda` |
| CS04 | Complete (fixture) | `src/vex/support/intake/`, fixtures `tests/fixtures/support_intake/`; live mailbox read pending; commit `8663896` |
| CS05 | Complete (fixture) | `src/vex/hosted/case_queue.py`, web Cases view, search/context extensions, fixtures `tests/fixtures/case_queue/`; commit `30bd9d0` |
| CS06 | In progress | 12-scenario credential-free rehearsal `tests/integration/test_support_pilot.py`, wiring adapters `src/vex/support/integration_wiring.py`, runbook `docs/support-pilot-runbook.md`, scorecard `docs/support-pilot-scorecard.md`; commit `7b3182a` |
| CS07 | In progress | `src/vex/support/automation/` with bounded X09-aligned administration slice; 32 fake-evidence tests; commit `be145f6` |
| G03 | In progress | Credential-free and deployed API proofs recorded; open operator browser session items remain |

Known contract gaps routed to the integration owner, recorded not forced: no typed
"approved routing to Product" event field (enhancement disposition signaled via
`acknowledged` + `classification_amended` with `classification: enhancement`); no
service-tier field on Cases (tier distinction is policy-side in CS03).

## What the new session must close

### 1. G03 (operator session required)

Everything pending is human-operator work on the deployed build; the credential-free and
deployed API proofs are recorded — do not repeat them. Follow
[docs/g03-next-session-checklist.md](g03-next-session-checklist.md) exactly:

- Start the deployed build per the checklist's prerequisites; confirm repo checks green first.
- Complete each open operator browser exercise (vault isolation in UI, keyboard-only review,
  small viewport, pending/delayed projection, stale-proposal review, session expiry, O01 daily
  ops scenario, O02 intake health/schedule scenario).
- Record the active review-time measurement against the K03 scenarios in
  [docs/k03-g03-handoff.md](k03-g03-handoff.md).
- Optional: two-live-identity concurrent-edit walkthrough (needs a second GitHub account).
- Closing G03: record outcomes, update `docs/g03-deployed-build.md`, the G03 spec, and the
  tracker row with exact results and the gate decision. Keep incomplete runs pending and name
  the missing condition. Do not accept G03 from implementation or synthetic tests alone.

### 2. CS06 live rollout (gated on the G03 decision)

After G03 closes, run the live pilot per [docs/support-pilot-runbook.md](support-pilot-runbook.md):

- Record the operator prerequisites: approved support mailbox and window, clone audience,
  authorized published fields, restricted evidence owner, retention procedure, service calendar
  and policy version (support lead approves live policy values), named support lead /
  engineering / security-or-compliance contacts.
- Manual operation first; enable reviewed mailbox polling only after the support lead confirms
  the capture flow and a trained backup operator can take over.
- Collect the authorized-live scorecard section in
  [docs/support-pilot-scorecard.md](support-pilot-scorecard.md) with coverage window and
  denominators; reconcile managed timing against a manual replay of the selected sample;
  observe the manual fallback. Require zero cross-vault leaks, wrong-Account links, duplicate
  replay effects, unreconciled audit gaps.
- Update the CS06 spec and tracker row; label fixture vs authorized-live vs blocked separately.
  Fixture success alone never accepts CS06.

### 3. CS07 (gated on operator scope choice and X09)

- The support lead must confirm the automation scope (pilot evidence suggests due-soon/breached
  reminders to authorized operators plus one read-only engineering observation), qualify the
  internal destination, and record operator sign-off per exact rule version via
  `pending_live_enablements`.
- **X09 is Not started.** CS07 consumed a bounded X09-aligned slice; remaining X09 items
  (dedicated workflow-admin grant, default-owner routing, capacity limits, weekly-review
  selection, X08 purpose checks, correction-burden review) block full CS07 acceptance. Decide
  whether to implement X09 before accepting CS07.
- No live sends, no automation enabled, no customer contact without the authorizations the
  specs require.

### 4. Housekeeping for the new session

- Update tracker rows yourself (you own the workbook; workers must not edit it). Use
  `uv run --with openpyxl python` for edits.
- Update the owning specs (`planning/work-packages/g03-team-pilot-gate.md`, `cs06-*.md`,
  `cs07-*.md`) with commands, results, and unresolved criteria.
- Run the repository checks before and after changes; push the branch you work on.
- After G03, the next gate is G04 (packaged release), dependent on G03 and C01–C05 — see
  [docs/g03-next-session-checklist.md](g03-next-session-checklist.md) and the implementation plan.

## Prompt for the new session

```text
Close off G03 and the CS0x customer-service work packages in the Vex repository at
/Volumes/Dock NVMe SSD/Projects/vex.

Read first: AGENTS.md, docs/cs-g03-handoff.md, docs/g03-next-session-checklist.md,
docs/support-pilot-runbook.md, docs/support-pilot-scorecard.md, the implementation tracker,
and the G03/CS06/CS07 specs in planning/work-packages/. Check git status and the branch state
before editing; preserve the user's concurrent work (commit 4eff491 and anything newer).
The integration branch cs-integration is pushed at 6c4f705 with all CS01–CS07 code merged
and green: lock check, ruff, 891 passed / 2 skipped, build.

Work through, in order:
1. G03: run the operator-session checklist items that are pending (deployed build browser
   exercises, O01/O02 scenarios, review-time measurement). Record exact outcomes in
   docs/g03-deployed-build.md, the G03 spec, and the tracker row, with the gate decision.
   Keep incomplete runs pending and name the missing condition.
2. CS06: once the G03 decision allows live rollout, run the live pilot per the runbook —
   record the approved mailbox/window/retention/calendar prerequisites, named contacts,
   manual-first operation, then the authorized-live scorecard section with denominators,
   manual-replay reconciliation, and the observed fallback. Update the CS06 spec and tracker;
   label fixture vs authorized-live vs blocked separately.
3. CS07: ask the operator (support lead) to confirm the automation scope and qualify the
   internal destination; record sign-off per exact rule version. X09 is Not started — check
   it before accepting CS07 and decide whether X09 must be implemented first.
4. Update the owning specs and tracker rows with commands, results, and unresolved criteria.
   You own the tracker workbook; do not let parallel work edit it concurrently.
5. Run uv lock --check, uv run --locked ruff check src tests, uv run --locked pytest, and
   uv build before reporting. Push your branch and report commit IDs, check results, and any
   live prerequisites still awaiting operator action.

Constraints: no live mailbox access, customer contact, alerts, or enabled automation without
the authorization each package spec requires; keep raw evidence in the approved restricted
path; use synthetic fixtures by default; preserve one authoritative clock per obligation and
keep critical paging on the existing staffed incident channel.
```