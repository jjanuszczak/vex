---
name: vex-lead-opportunity-journey
description: "Review Lead readiness, plan and apply approved conversion in Vex, and guide the resulting Opportunity through evidence-backed sales stages, pause, close, or reopen."
---

# Manage the Vex Lead-to-Opportunity journey

Read the selected Lead and related Account, Organization, Contacts, Activities, Tasks and Opportunities in the authorized vault. Use `get` for stable IDs and revisions, `brief relationship ID` for cited context, and `ops pipeline` for pipeline exceptions. Check evidence recency and buyer identity before recommending a change. [Lead scoring and research](../../../docs/user-manual.md#lead-scoring) owns BANT and the versioned score. [Create Opportunity](../vex-create-opportunity/SKILL.md) owns direct creation and duplicate analysis. [O01](../../../docs/cli.md#daily-crm-operations) owns writes.

## Decide the Lead outcome

| Evidence | Recommendation |
| --- | --- |
| Referral, initial interest, or missing qualification evidence | Keep the Lead active in its supported state. Cite each confirmed BANT component and name the highest-value discovery question and owned next action. A high score alone is insufficient. |
| Viable relationship with a genuine timing hold | Propose `deferred` with a reason and a waiting Task with an owner and `review_on`. |
| Verified durable relationship with no active purchase | Offer relationship-only conversion where the operator wants to retire Lead work. Preserve provenance and open commitments. |
| Confirmed budget, authority, need and timeline, plus a specific buyer initiative and next step | Recommend commercial conversion. Check whether the same purchasing initiative already exists in the pipeline. |
| Evidenced lack of fit or explicit rejection | Present the reason and ask for a decision on disqualification. Leave the Lead in place pending the decision. |

Treat Lead qualification and Opportunity qualification as separate decisions. Use I05 review for proposed material Lead status changes with canonical evidence. Never infer authority to buy from a sponsor title, budget from organization size, or procurement readiness from a scheduled meeting.

## Convert once

1. Show the operator the Lead, current evidence and status, intended conversion mode, target identities, whether a matched Account will be reused, open Tasks, and any likely matching Opportunity. Commercial conversion creates a fresh discovery Opportunity. When a verified match already exists, propose enrichment of the existing Opportunity and its Lead provenance link through review. Keep Lead disposition explicit. The installed conversion command has no existing-Opportunity target. Leave a request for atomic conversion into that Opportunity pending.
2. After approval of the specific mode and target identities, re-read the Lead and candidates. If the facts or revisions reviewed have changed materially, return the updated preview. Use `vex --vault VAULT --json ops convert --file FILE` with the [v1 request fixture](../../../tests/fixtures/operations/v1/requests/lead-convert-commercial.json) as the shape. Use `mode: relationship` for relationship-only and `mode: commercial` for a new commercial pursuit. Pass the verified identity IDs, evidence IDs and Account title when supplying an Organization for commercial conversion. The service reuses or creates the Account, links open Lead Tasks and starts a commercial Opportunity at discovery. Preserve the approved intent's operation ID on exact retry.
3. Validate and read back the converted Lead, resulting links, and open Tasks. Find a converted Lead's commercial Opportunity through its related records before proposing further work. If replay returns only the Lead and identity links, use related Opportunity lookup and verify the match. Report the next action or remaining handoff.

## Advance on buyer evidence

| Target stage | Evidence to look for |
| --- | --- |
| `qualified` | Buyer-validated problem and priority, credible sponsor and decision route, a feasible commercial path, and a dated buyer next step. Record gaps and relevant risk or procurement gates. |
| `proposal` | A scoped offer or commercial path shared with the buyer, with version and delivery evidence. Record the buyer's review step. |
| `negotiation` | The buyer is working through identified terms, objections, approvals or conditions. Track who owns each material next decision. |
| `paused` | A still-viable pursuit with a specific hold reason and owned waiting review. |
| `closed-won` | Evidence of a commercial commitment with its scope and remaining obligations. Route delivery setup through the supported Engagement handoff where available. |
| `closed-lost` | A documented decision or reason to end active pursuit. Capture the reason and an agreed revisit date when appropriate. |

These are judgment criteria. Use the installed `vex ops opportunity-stage`, `opportunity-pause`, `opportunity-close`, or `opportunity-reopen` form that matches the decision. Check its request contract and allowed transition. Stage it, show the exact diff and its citations, and require the operator's explicit decision. Apply with `vex review ID --apply --expected-revision REV --operation-id ID`. A reopened pursuit needs fresh evidence and a reason. Reuse existing Tasks for outstanding commitments. On stale review, refresh it before apply. Keep customer messages and external commitments within the operator's explicit authorization.
