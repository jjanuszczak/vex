# CS05 acceptance scenario map

Every scenario runs credential-free at the fixed evaluation instant
`2026-12-28T12:00:00+00:00` against the deterministic fixture vaults.

| Scenario | Proves | Test |
| --- | --- | --- |
| Two vaults, two actors, overlapping display names | Identity resolves from verified subjects, never display names or queue ownership | `test_my_cases_uses_authenticated_subject_not_display_name` |
| Views: active, unassigned, my cases, waiting, approaching deadline, breached | Each view's membership at the fixed clock | `test_views_counts_and_stable_ordering_at_fixed_revision_and_clock` |
| Stable ordering: priority, next deadline, case ID tie-breaker | Deterministic queue order | same test |
| Filters: Account, owner, queue, priority, status, product | Each filter narrows correctly | `test_filters_account_queue_priority_status` |
| Counts, cursor, evaluation instant, snapshot from the same accepted view | One consistent accepted view | `test_views_counts_and_stable_ordering_at_fixed_revision_and_clock` |
| Pagination restart when the snapshot changes | Cursor carries the fingerprint; a changed snapshot restarts pagination | `test_pagination_restarts_when_snapshot_changes` |
| Bounded accepted-snapshot read with degraded coverage and indexed revision | Stale projection still serves the accepted view, marked degraded | `test_index_lag_reports_degraded_coverage` |
| Case detail: status, responsibility, clock source and freshness, Activity, open Tasks, timeline, outcome, safe external references | Detail assembly gates on membership; only approved-system links render | `test_case_detail_grants_and_safe_references`, `test_detail_outcome_and_membership_gate_before_details` |
| Internal summaries distinct from recorded customer communications | Separate detail sections | `test_case_detail_grants_and_safe_references` |
| Case commands through T01 versioned authorization and operation status | CS02 delegation, pending/accepted/denied/stale states, poll path | `test_operator_update_permitted_and_supervisor_denial`, `test_case_command_through_browser_transport`, `test_pending_recovery_and_revocation`, `test_stale_submission_leaves_state_intact` |
| Permitted operator update and supervisor-only denial through API and browser | `case_supervise` grant mapping; contributor denied, admin permitted | `test_operator_update_permitted_and_supervisor_denial`, `test_case_command_through_browser_transport` |
| Revocation | Pending operations cancelled; future access denied | `test_pending_recovery_and_revocation` |
| Fresh clone | Accepted clone validates and shows the same queue | `test_fresh_clone_sees_the_same_accepted_queue` |
| Cited readback | Account context citations pin exact revisions and snapshot identity | `test_cited_account_context_readback` |
| Canaries: restricted source text, attachment names, wrong-vault case existence | Containment across list, detail, search, brief, error, and log surfaces | `test_canary_containment_across_surfaces`, `test_error_and_log_surfaces_stay_safe` |
| Keyboard use and narrow screens | Skip link, live regions, addressable views, narrow-screen layout | `test_browser_client_cases_view_structure` |

CS02/CS03 interfaces consumed (documented in `src/vex/hosted/case_queue.py`):

- `CaseOperations.submit(submission, actor_id=...)` -> dict with `outcome`,
  `affected_records`, `error_code`, `error_message`, `reload_hint`.
- `ServiceClockEvaluator.evaluate(case_id, evaluation_instant)` ->
  `CaseClockEvaluation(policy_source, clock, due_at, remaining_seconds, state,
  evaluated_at, evidence_ids, coverage)` or None.
