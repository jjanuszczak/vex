# Create a Vex Organization

## Purpose

Create or update a Vex Organization from intake, supplied notes, or a direct request, and build a cited company profile when creating the record.

## When to use it

Use this when `vex-triage` finds an organization in intake, often through a Contact or Lead, or when the user asks Vex to add an organization directly. An organization can qualify on its own. Use the same matching steps when new intake may add information to an existing record.

Public research across multiple sources is the most time-consuming part. A simple intake record followed by a later enrichment pass is possible. The preferred workflow does the full research at creation and flags gaps for a later update.

## Inputs

| Input | Where it lives |
| --- | --- |
| Intake evidence | The selected candidate in the target vault's Vex intake review queue. In an authorized local session, use `vex evidence open` with the candidate's evidence reference, revision, and connection to read the captured email or message. |
| Direct request | The user's instructions, notes, copied text, or specifically identified file. |
| Existing records | Organization, Contact, Lead, and source records in the selected Vex vault. |
| Public evidence | Public websites, company materials, news, and other public sources returned by searches for the Organization or associated Contact names. |

Identify the target vault and starting evidence before proceeding. Read the selected intake item through Vex's local evidence access. Keep private source text and identifiers inside the authorized session. Only the Organization name and associated Contact names may be taken from private input into public search queries.

## Steps

1. Read the selected intake item, notes, or instructions. Identify the organization the user wants recorded and any Contacts or Leads the evidence connects to it.
2. Search the vault for an existing Organization. Compare the name and, when available, the domain, known aliases, and relationship context. Check public sources if a brand or abbreviation needs verification.
3. If the Organization already exists, reuse it. Add supported information from the new intake and preserve unrelated content. Ask the user if the match is uncertain.
4. If it is new, prepare the Vex fields from supplied or verified information. Research the company across multiple public sources and fill as many of the 11 profile sections as the evidence supports, in priority order.
5. Cite material facts and check Contact and Lead associations against the evidence. If substantial profile information is missing, add the follow-up tag, name the major gaps, and state what a later enrichment pass should look for.
6. Save routine changes through Vex when the identity is clear and the content is suitable for the vault audience. Ask the user to resolve uncertain identity or sensitive inclusion first. When preparing the combined referral proposal, include the Organization in the same review as the source, Contact, and Lead.
7. After saving, validate the vault and read back the affected records. Verify the profile, citations, supported links, and follow-up tag when needed. Report what was created, updated, or reused and any remaining gaps.

## Profile sections in priority order

The profile lives in the Organization's Markdown body. Use verified material for each section.

1. **Cover**. Company logo, official name, value-driven tagline, and current year.
2. **Contents & Welcome**. Table of contents and a short foreword from the founder or CEO when available.
3. **Company Overview**. Founding year, headquarters, team size, purpose, and a plain-language description of what the company does.
4. **Mission, Vision & Values**. One sentence each for mission and vision, plus three to five actionable core values when supported.
5. **Products & Services**. Offerings grouped by customer need, with the problem each solves and who it serves.
6. **Key Numbers & Reach**. Years in business, projects, active clients, geographic footprint, and available financials. Identify the reporting period, currency where relevant, and entity the figures cover.
7. **Case Studies / Portfolio**. Two or three real projects with the challenge, solution, and measurable result when available.
8. **Clients & Testimonials**. Recognizable client logos and two or three short, attributed quotes from decision-makers when available.
9. **Leadership & Team**. Verified photos, titles, and one-line track records for founders and key department heads.
10. **Compliance & Awards**. Business registration numbers, ISO standards, licenses, memberships, and notable awards when verified.
11. **Contact & CTA**. Public office address, phone, email, website, social links, a scannable QR code, and a clear next action when supported.

## Decisions

- If the exact name points to one existing Organization and there is no conflicting evidence, reuse it. If a near match could be an alias or a separate entity, check public evidence and ask the user if uncertainty remains.
- If intake adds supported facts to an existing record, update that record. If it adds no supported facts, reuse the record as it stands.
- If a new Organization has a verified official name and a reliable description of what it does, it can be saved. If either is missing, ask for the missing information. When the record meets the minimum but the profile still needs substantial work, mark it for follow-up.
- If public sources disagree about the same fact for the same entity and period, prefer the more recent evidence. If recency does not resolve the conflict, use the source's public reach or prominence. If the evidence still cannot support a choice, flag the gap and leave the disputed claim out.
- If the agent is concerned that source details may be sensitive for the vault audience, keep those details out of the proposed profile until the user decides whether to include them. Ask in the authorized session.
- If intake supports a Contact or Lead relationship, use the existing record or include the supported link in the owning workflow's effect. If no relationship is supported, save the Organization on its own when it meets the minimum.

## Definition of done

- The correct Organization was created, updated, or reused. A new record has at least a verified official name and a reliable description of what it does.
- New-record research covered all 11 sections in order. The profile includes as many verified sections as possible, supported by citations, with financials when available.
- The record or proposal identifies supported source, Contact, and Lead links. Significant missing information is called out with a follow-up tag and a next action.
- The user resolved any uncertain identity or sensitive inclusion before the affected write. Routine writes may proceed directly. The combined referral uses one review and apply.
- Vex validation and read-back confirm the saved record and its supported links.

## Edge cases

| Case | Expected handling |
| --- | --- |
| Manulife Financial, Manulife Philippines, and a shorter Manulife brand name appear in different sources | Check which company or brand each source refers to. Attribute facts to that entity and ask the user if the match remains uncertain. |
| Only the official name and business description can be verified | Save the minimum record, cite the evidence, and tag it for later enrichment. |
| Sources use different years, currencies, or company scopes | Compare like with like before applying the recency rule. Label the period, currency, and entity where relevant. |
| A Calendar follow-up refers to the same Gmail referral | Resolve the Organization against the same vault and reuse it. Verify that triage also reuses the existing Contact and Lead when the evidence supports them. |

The Manulife case comes from operator experience. No specific record or intake item was supplied for rechecking it.

## Vex implementation notes

Use the Organization contract for structured fields and the Markdown body for the profile. Contacts can link through `organization_ids` and Leads through `organization_id`. The current Organization contract has no structured `tags` field. An inline Markdown tag such as `#needs-profile` is a proposed way to mark gaps. Confirm the tag convention when building the skill.

Use the Vex vault writer for direct changes. For the combined Gmail referral, return the Organization effect or existing ID to `vex-triage`. The acceptance case is one reviewed proposal linking the source, Contact, Organization when supported, and Lead at `prospect`. The Calendar follow-up should reuse the records. Follow the existing proposal and validation flow. [Vex skills and the MVP handoff](../docs/skill-map.md)
