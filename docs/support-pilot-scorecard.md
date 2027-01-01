# Support pilot scorecard (CS06)

Bounded pilot scorecard for the customer-service pilot. Every metric states its coverage
window and denominator. Each section is labeled **fixture** (proven credential-free),
**authorized-live** (pending operator action), or **blocked** (gated on the pilot
decision). The [runbook](support-pilot-runbook.md) describes the rehearsal; the
[CS06 spec](../planning/work-packages/cs06-support-pilot.md) defines acceptance.

## Method

Managed timing comes from the real CS03 evaluator (`evaluate_snapshot` /
`ServiceLevelsClockEvaluator`) against the bound pilot policy. It is reconciled against a
manual replay of the selected sample: the manual event trail (opened, assigned,
substantive response, resolution, reopening) is the ground truth the managed clocks must
agree with. Reporting is deterministic: the same snapshot, policy versions, and
evaluation instant produce an identical scorecard (asserted in scenario 12).

## Fixture-proven metrics (credential-free)

Proven by `tests/integration/test_support_pilot.py` scenario 12 over a three-case bounded
sample, coverage window 2026-12-22T00:00Z to 2026-12-23T00:00Z, reopen cutoff
2026-12-23T00:00Z:

| Metric | Denominator | Result |
| --- | --- | --- |
| Cases considered | 3-case bounded sample | 3 |
| First-response attainment | 3 eligible response clocks | Numerator 1, denominator 3; on-time case completed inside the window, late and unresolved cases breached |
| Managed-vs-manual agreement | Selected sample | `completed_at` and `completed_by_event_id` match the manual event trail |
| Reopen rate | 1 case resolved in the window | 1 reopened after resolution; window and cutoff stated |
| Determinism | Same inputs | Repeated report equals the first report |

Additional fixture-proven integrity metrics from the other scenarios:

| Metric | Denominator | Result |
| --- | --- | --- |
| Duplicate canonical effects on replay | Scenario 9 replay submissions | Zero (no duplicate effect, no extra document) |
| Unreconciled audit gaps | All submitted operations | Zero (every operation reaches a terminal audit status) |
| Wrong-Account published links | All case links after correction | Zero (every case keeps an authorized Account) |
| Cross-vault leaks | Git trees, diagnostics, projections, search | Zero canaries on the wrong surface |
| Lost prior events under conflict | Scenario 8 reconciliation | Zero (stale denial, explicit reload, all events present) |

## Authorized-live metrics (pending operator action)

Recorded during the live pilot once the gate allows it. Not yet collected:

- First-response, update adherence, reopen rate, aging, review corrections, duplicate or
  wrong-case commits, and capture lag over the live coverage window, with stated
  denominators.
- Managed timing versus manual replay of the selected live sample.
- Linked-summary reconciliation against the authoritative help desk while in linked-summary
  mode.
- Workflows the support lead approves, residual issues, and rollback criteria.

## Blocked

- **Live rollout and CS07**: gated on the G03 decision and evidence from the actual
  approved workflow. G03 is in progress; the operator's pilot decision is pending.
- **Service-clock sample agreement and observed manual fallback sign-off**: require the
  live sample and the named support lead / engineering / security-or-compliance contacts.
- **Coverage window for live metrics**: starts when the support lead confirms the capture
  flow and a trained backup operator can take over.

## Status

2027-01-01: fixture section complete (12 scenarios passing). Authorized-live and blocked
sections pending operator action. Do not mark the pilot accepted from fixture success
alone.