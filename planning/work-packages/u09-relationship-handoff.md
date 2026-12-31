# U09 Hand off a relationship

Extend `.agents/skills/vex-daily-operations/SKILL.md` with a separate relationship handoff section. Start from O01 and accept with K01 and U02. Use [K01](k01-relationship-briefs-cited-answers.md), [O01](o01-daily-crm-operations.md), and the [CLI reference](../../docs/cli.md). The orchestrator merges the daily intake section from U08 separately.

## Workflow

1. Resolve the selected vault, relationship ID, current owner, incoming owner and requested scope. Clarify ambiguous names and verify the incoming owner's access separately. Use `vex brief relationship`, `vex ops tasks` and relevant CRM records on a declared snapshot where supported. Return a cited packet with recent verified change, live pursuits, open and waiting commitments, due dates, next action, and coverage gaps.
2. If the user asks to transfer ownership, run `vex ops transfer-preview`, which previews the outgoing owner's records. Filter the preview to the requested relationship and show exactly which record and task IDs will transfer. Leave unrelated and unresolved dependencies visible for a decision. If the installed contract cannot express the selected scope, report the blocking change to O01 before attempting transfer.
3. On approval, submit only the selected IDs with the reviewed snapshot fingerprint and a stable operation ID through the supported O01 transfer apply path. A stale preview requires refreshed citations/diff and renewed approval. Verify resulting owners and open commitments. Use U02 when shared publication was requested. Treat permissions, commercial stages and ownership as separate actions.

## Acceptance

Use synthetic records with two relationships under one owner, unrelated tasks, ambiguous identity, an expired preview and an absent incoming owner grant. Prove the approved relationship subset transfers, retains dates and commitments, and can be retrieved from a second authorized clone after publication. Run `tests/operations` and `tests/context` for changed behavior. Supply U10 with the packet and receipt for outstanding responsibilities.

## Implementation evidence

Recorded 2026-12-31 on branch `u09-relationship-handoff` (branched from `main` at `f733bc8`). Commands and results from the repository root.

### Skill section (deliverable 1)

`.agents/skills/vex-daily-operations/SKILL.md` gained a separate, clearly delimited `## Relationship handoff (U09)` section wrapped in `BEGIN/END U09 RELATIONSHIP HANDOFF` comment markers so U08 can merge its daily intake section independently. The frontmatter description was extended to mention relationship handoff and still parses as YAML (verified with `yaml.safe_load`). The section documents: resolving the vault, relationship ID, current owner, incoming owner and requested scope; clarifying ambiguous names via `vex brief relationship` `ambiguous_subjects`; verifying the incoming owner separately (known person record required; an owner change carries no permission grant); building the cited packet on the declared snapshot with `vex brief relationship`, `vex ops tasks --related-to`, and `vex get`; `vex ops transfer-preview` filtered to the requested relationship with exactly which record and Task IDs transfer and unrelated/unresolved dependencies kept visible; reporting a blocking change to O01 when the installed contract cannot express the scope; apply on approval with only selected IDs, the reviewed snapshot fingerprint, and a stable operation ID; stale preview requiring refreshed citations/diff and renewed approval; verifying resulting owners and open commitments; U02 sync for requested shared publication; permissions, commercial stages, and ownership as separate actions.

### Acceptance tests (deliverable 2)

New file `tests/operations/test_relationship_handoff.py` (9 tests, synthetic records only):

- `test_packet_covers_one_relationship_with_commitments_dates_and_coverage_gaps`: the K01 relationship packet cites the recent verified change to the exact byte revision on one snapshot fingerprint, shows the live pursuit with status, lists open and waiting commitments with owners and due/review dates, and reports coverage gaps (`missing` items and `degraded_reason`) without treating gaps as negative findings.
- `test_ambiguous_identity_is_listed_and_never_merged`: namesake Contacts are listed under `ambiguous_subjects`; the selected stable ID is cited and never merged.
- `test_task_view_lists_the_relationships_open_commitments_and_excludes_unrelated`: `task_list(related_to=..., owner_id=...)` returns exactly the relationship's open Tasks; the unrelated task is excluded.
- `test_preview_shows_exact_transferable_ids_and_keeps_unrelated_visible`: the preview exposes the snapshot fingerprint, every selected ID is expressible by the installed contract, and unrelated records stay visible but unselected.
- `test_absent_incoming_owner_grant_is_denied`: preview and apply both deny a non-person incoming owner (`forbidden`); state unchanged.
- `test_expired_preview_is_rejected_until_refreshed_and_reapproved`: a moved snapshot rejects the old fingerprint (`stale_snapshot`); the refreshed preview applies after renewed approval.
- `test_approved_subset_transfers_and_retains_dates_and_commitments`: only the selected north-scope IDs transfer; the waiting Task keeps status, review date, and evidence; the todo Task keeps its due date; the second relationship and the unrelated task keep the outgoing owner; the receipt shape is asserted.
- `test_packet_and_receipt_shapes_are_consumable_by_u10`: documents the exact JSON shapes (below).
- `test_second_authorized_clone_retrieves_transferred_relationship_after_publication`: against a synthetic bare remote with the repo gate, the approved subset is applied on the first clone, published through U02 `sync`, received by a second authorized clone via `receive_sync`, and the transferred owners, retained commitments, and the cited packet (showing the incoming owner) are all retrievable from the second clone.

No source changes were required: the workflow composes existing O01 (`WorkflowService.preview_transfer`/`apply_transfer`, `task_list`), K01 (`build_context` relationship view), L01 (`apply_batch` via the operations service), and U02 (`sync`/`receive_sync`). The installed transfer contract expresses relationship scope through selected record IDs, so no blocking O01 change was needed.

### Commands and results

- `uv lock --check` — green.
- `uv run --locked pytest tests/operations/test_relationship_handoff.py` — 9 passed.
- `uv run --locked pytest tests/operations tests/context` — 113 passed (no changed behavior in existing tests; `tests/context` run as the touched-suite regression check).
- `uv run --locked ruff check src tests` — All checks passed.

### Handoff shapes supplied to U10 (deliverable 3)

**Packet** — the K01 relationship `ContextResponse` serialized with `model_dump(mode="json", exclude_none=True)`. Consumable keys: `contract_version`, `status`, `snapshot` (`fingerprint`, optional `git_commit`), `coverage`, `sections`, `claims` (each with `classification` and `citation_ids`), `citations` (each pinned to `record_id`, exact byte `revision`, `snapshot_identity`, `relative_path`), `missing` (coverage gaps), `ambiguous_subjects`, `degraded_reason`. Outstanding responsibilities are the `open_commitments` section claims (owner and dates) and any `overdue_actions` suggested-action claims.

**Receipt** — the `apply_transfer` result plus its request context. Result keys: `outcome` (`succeeded`) and `affected_records` (list of `{record_id, revision}` with the new revisions). The request carries the stable `operation_id`, `owner_from`, `owner_to`, the selected `record_ids`, and the reviewed `expected_snapshot` fingerprint, so a receipt stays bound to one approved intent and can be replayed or audited. For offboarding, outstanding responsibilities are resolved by querying the incoming owner with `vex ops tasks --owner-id INCOMING_OWNER` and the packet's commitment claims.

### Acceptance mapping

| Spec bullet | Evidence |
| --- | --- |
| Two relationships under one owner | `RELATIONSHIP_NORTH` / `RELATIONSHIP_SOUTH` fixtures; subset test proves only the approved relationship transfers |
| Unrelated tasks | `task-unrelated` kept visible in preview, excluded from the task view filter, owner unchanged after apply |
| Ambiguous identity | namesake Contacts listed under `ambiguous_subjects`, never merged |
| Expired preview | `stale_snapshot` rejection, refreshed preview, renewed approval |
| Absent incoming owner grant | `forbidden` on preview and apply for a non-person target |
| Subset transfers, retains dates and commitments | owner checks plus waiting status/review date/evidence and todo due date assertions |
| Retrieval from a second authorized clone after publication | bare-remote fixture: apply, `sync` publish, `receive_sync`, owner/commitment/packet retrieval from clone two |
| Run tests/operations and tests/context | 113 passed |
| Supply U10 with packet and receipt | shapes documented above and asserted in `test_packet_and_receipt_shapes_are_consumable_by_u10` |

### Open criteria

- The live operator walkthrough of a relationship handoff (resolve, packet, preview, approved apply, publication) remains for an operator session; fixture evidence does not prove it.
- Incoming-owner access verification is limited to the person-record check plus the no-permission-grant rule; hosted access revocation for the outgoing owner belongs to T01/U10.
- If a future scope needs to cross more than one outgoing owner or stage permissions separately in one transfer, that is a blocking contract change to report to O01; today the contract expresses it only as selected IDs under one `owner_from`.

