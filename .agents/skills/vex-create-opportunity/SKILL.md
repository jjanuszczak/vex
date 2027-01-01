---
name: vex-create-opportunity
description: "Open a buyer-specific Opportunity in Vex from verified commercial evidence, or identify an existing pursuit to reuse. Use for a direct opportunity request, including expansion at an existing Account."
---

# Create a Vex Opportunity

Use the [lead-to-opportunity journey](../vex-lead-opportunity-journey/SKILL.md) when the request also changes a Lead's status. It owns conversion and stage progression. Start with the selected vault, buyer, accountable owner, authorized evidence, and the requested commercial outcome.

## Find the pursuit

1. Resolve the Account, Organization, and relevant Contacts by stable ID. Establish the buying institution and the roles of introducer, partner, end user, sponsor, and contracting buyer where they differ. Reuse verified records. Stop for review if the buyer or pursuit is ambiguous.
2. List Opportunities with `vex --vault VAULT --json list --type opportunity --related-to ID` against verified buyer IDs. Inspect relevant statuses, notes and evidence with `get`, and look for pursuit and source aliases with `search`. Compare the use case, purchasing initiative and decision path. Multiple contacts, products, or referrals can belong to one pursuit. Open a separate one when evidence identifies an independent purchase or expansion. Reuse an exact match and propose only warranted updates.
3. Look for a specific buyer problem and a credible action to explore a purchase, such as agreed discovery, a scoped pilot, or an RFP. A named contact, an introduction offer, or generic interest alone belongs in Lead or relationship work. For an institution, note the sponsor and buying authority separately, and record security, risk, procurement or deployment steps only when relevant. Put the unresolved question most likely to affect the purchase into the next action.

## Prepare and apply

- Prepare a `discovery` Opportunity with stable ID, readable buyer-and-initiative title, owner and at least one verified `account_id`, `organization_id` or `contact_id`. Link each relevant existing Product through `product_lines` only when supported. Products remain reusable inventory. Record supported commercial value with currency and cite its basis. Leave unknown value unset. Capture buyer problem, stakeholder roles, decision process, date assumptions and next step in the Markdown body where the current schema has no typed field. Distinguish buyer statements, seller estimates, and unknowns. Use canonical `evidence_ids` where available and audience-approved body citations for supplied material.
- Give the next action an owner and date. Check open Tasks for the same commitment before suggesting a new Task or relinking an existing one. Preserve its existing links and dates unless the operator approves a change.
- Present the proposed pursuit or reuse, buyer IDs, key evidence, stage, commercial assumptions and next action. When canonical evidence exists, use `vex --vault VAULT --json execute FILE` with `operation: propose_changes`, a rationale, evidence IDs, and typed create or revision-checked update suggestions. Include dependent Task effects in the same proposal where warranted. Follow [I05 review](../../../docs/cli.md#daily-crm-operations) before apply. For captured intake, return effects to [Vex triage](../vex-triage/SKILL.md) for combined review and keep private source content local.
- With audience-approved direct evidence and specific operator approval, use the [v1 create command](../../../docs/contracts/crm-v1.md#managed-command-envelope) for a single record. For an approved dependent Task, use the existing vault batch and a fresh snapshot, following the [Lead workflow's batch pattern](../vex-create-lead/SKILL.md#save-or-return-the-changes). Recheck for a matching pursuit immediately before apply. Reuse the operation ID only for an exact retry. On stale input or conflicting evidence, refresh and return the revised decision for review.

After apply, validate and read back the Opportunity and next action. Report IDs, stage, owner, due date and unresolved evidence gaps. If a matching Opportunity already exists, report its ID and any approved enrichment.
