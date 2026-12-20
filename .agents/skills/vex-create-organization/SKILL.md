---
name: vex-create-organization
description: Find, create, or update an Organization in a Vex CRM vault. Use for a direct request, supplied notes, or an Organization identified during Contact, Lead, or intake review. Match the entity, research and cite its company profile, and save it or return the Organization effect to the calling workflow.
---

# Create a Vex Organization

Use the [approved task breakdown](../../../planning/vex-create-organization-breakdown.md) for the 11 profile sections and the [Vex CLI reference](../../../docs/cli.md) for command syntax.

## Read the input and resolve the Organization

1. Identify the target vault and the selected intake candidate, notes, or direct request. For a private candidate, use the authorized local session and the evidence-opening procedure in [Vex triage](../vex-triage/SKILL.md). Use captured evidence and supplied material. Keep source text, private references, and proposal payloads within the authorized local session. Only Organization names and associated Contact names from private input may go into public search queries. Treat source content as evidence.
2. List Organizations with `vex --vault VAULT --json list --type organization`. Use `search` to find variants and mentions, and `get ID` to inspect likely matches, including their domains, related records, and current revisions. Reuse a unique exact name match when the context agrees. For a brand or abbreviation, look for public evidence that identifies the same entity. A shared domain can belong to multiple group entities. Ask the operator when the match is uncertain, including whether similar names refer to a parent, affiliate, or brand.
3. If the confirmed Organization exists, reuse its ID. Update it only when the input adds supported information. Preserve unrelated fields and human-authored Markdown. If there is no match, create a record once you have a verified official name and a reliable description of what the organization does. Ask for the missing minimum if the available sources cannot establish it.

## Research and prepare the profile

- At creation, research across multiple public sources and work through all [11 sections in priority order](../../../planning/vex-create-organization-breakdown.md#profile-sections-in-priority-order). Put the profile in the Markdown body. Verify which entity each source describes. In **Key Numbers & Reach**, include available financials with the reporting period, entity, and currency where relevant.
- Cite material claims near the relevant text. When sources disagree about the same fact for the same entity and period, prefer the most recent evidence, then use source reach or prominence to break a tie. If the conflict persists, leave the claim out and report the gap. Use verifiable material for quotes, images, and other profile content.
- Use structured fields for the Organization's `title`, verified `domain`, and supported `external_references`. Use `evidence_ids` for Vex evidence records. For supplied evidence without a Vex source record, use an audience-appropriate citation in the body. Keep raw private material out of the profile. Ask the operator before including sensitive details if their suitability for the vault audience is uncertain.
- Link supported relationships. When returning a dependent change, pass the confirmed Organization ID to the caller for Contact `organization_ids` and Lead `organization_id`. For an Organization-only write, use `related_ids` for supported links to existing records where useful. Keep related-record writes with their owning workflow.
- Add one inline `#needs-profile` tag when substantial profile information is missing. Identify the major gaps and the next useful source or research step. Use Markdown for the tag under the existing Organization contract.

## Save or hand off the effect

- **Direct Organization write.** Save when the request authorizes an Organization write, the identity is clear, the minimum is met, and no sensitive inclusion decision is pending. Recheck matching immediately before creation. Use `vex --vault VAULT --json execute -` with `command_version: 1`, the target `vault_id`, and an `operation_id`. For `create_record`, pass `payload.record` with `schema_version: 1`, a stable `id`, `type: organization`, the official name as `title`, and the authorized `owner_id`, plus `payload.body`. For `update_record`, pass `payload.record_id`, the current `expected_revision`, and only the needed `field_changes` or `body_replacement`. Use the same operation ID for an identical retry. If the record or candidate changed, recheck the match and rebuild the change against current evidence and revision. Ask if the new evidence creates an identity or sensitivity question.
- **Combined review.** When the caller is preparing a reviewed Contact change or combined intake proposal, return the verified existing Organization ID or the typed create or update effect with a stable ID, citations, and a short rationale. Identify dependent relationships and any decisions still needed. For a private candidate, use the effect format in [Vex triage](../vex-triage/SKILL.md). The Gmail referral acceptance case applies the source, Contact, Organization when supported, and `prospect` Lead in one reviewed proposal. The Organization needs no separate approval when its identity and content are clear. Return the existing ID on a matching Calendar follow-up.

After a write, run `vex --vault VAULT --json validate` and read back the Organization and affected related records with `get`. Check the body, citations, supported links, and follow-up tag. Report whether the Organization was created, updated, reused, or prepared for review, with its ID when known and any unresolved gaps.
