# Create a Vex Lead

## Purpose

Create or update a Vex Lead for a specific sales pursuit, research what can be verified, and give a named person the next action.

## When to use it

Use this for a direct request, a credible referral with a specific business purpose, targeted outbound outreach, or inbound interest. Use it again when a source adds evidence about an existing pursuit. The first acceptance case is B2B. The record can also link to a Contact alone, so the workflow can later support SMB and B2C sales.

The work that takes judgment is deciding whether sources describe the same pursuit and whether there is enough evidence to qualify it. In the OTC desk example, the buyer had a clear need and expressed interest. Trading volume still had to be verified before evaluating transaction-based pricing. The preferred workflow researches qualification at creation and assigns follow-up Tasks for the remaining gaps.

## Inputs

| Input | Where it lives |
| --- | --- |
| Captured intake | The selected email, message, or Calendar follow-up in the target vault's intake review queue. In the authorized local session, use the candidate's evidence reference, revision, and connection to open the captured text with `vex evidence open`. For published evidence, use the selected Source Artifact and its available details. |
| Direct input | The user's request, meeting notes, referral details, or a specifically identified file. |
| Existing CRM records | Contact, Organization, Account, Lead, Task, and evidence records in the selected Vex vault. |
| Research | Available public sources relevant to the pursuit and its qualification. |

Identify the selected vault, source, and accountable owner before writing. Use relevant intake facts for research. Get the user's approval before sending sensitive nonpublic details such as trading volume, pricing, or commercial terms to an external tool. Bring suspicious material to the user in the authorized session. Keep raw captured text and private evidence references in that session. A Source Artifact may contain only approved metadata and may require the selected candidate to read the original text. [Vex intake and evidence access](../docs/intake.md)

## Steps

1. Read the supplied evidence. Identify the buyer, what they may want, how the pursuit started, and what has actually happened.
2. Resolve the Contact and Organization. Check the company domain for a likely affiliation and verify it in context. Check for a managed Account already linked to the Organization. Use the Contact and Organization workflows when those records need preparation.
3. Search existing Leads for the buyer and business purpose across sources. Compare the technology and use case. Reuse a match and attach the new source or related records. Ask the user if the records may describe different pursuits and the evidence cannot resolve it.
4. Collect evidence of budget, authority, need, and timeline. Research the gaps where possible. Record the source for each material fact and leave unknowns open. Include useful buying context, attribution, and engagement history in the Lead's Markdown body.
5. Set the status from the evidence. Calculate the Lead score with the active scoring method and show what earned points and what remains unknown.
6. Create a linked Task for the next action, with a named owner and a deadline when known. Use the Lead creator if no other owner is indicated. If the deadline is unclear, assign the creator a Task to establish it within one to two days. Create the underlying Task once its deadline is known. Reuse an existing Task for the same action.
7. Save a direct request or an unambiguous intake change through Vex when that workflow permits a direct write. In the first Gmail referral test, return the Lead and any dependent Task effects to triage for the same reviewed proposal as the source, Contact, and Organization when supported.
8. Validate and read back the saved records. Check the Lead status, source and relationship links, the score and method version when available, and which next Tasks exist and who owns them.

## Decisions

- If there's a concrete reason for an offered introduction, targeted outbound outreach, or expressed inbound interest, create a `prospect` when the minimum record is supported. An indication of interest can warrant tracking while pricing viability or other qualification remains unknown.
- If the buyer books a meeting or provides details sufficient to begin qualification against budget, authority, need, and timeline, use `engaged`. Completed discovery also establishes engagement.
- If all four BANT dimensions are confirmed, use `qualified`. The Lead score prioritizes follow-up. Qualification depends on BANT evidence.
- If two sources point to the same buyer, technology, and use case, keep one Lead even if the referrals come through different desks or channels. A distinct business purpose can warrant a separate Lead under the same Organization. If a repeat source adds no qualification evidence or action, associate it without creating another Task.
- If the user directly requests creation, proceed without another approval once the record can be written. For intake, clear evidence can support automatic creation where the workflow permits it. Ask when the pursuit or evidence is materially unclear. Ask before sending sensitive nonpublic information outside the authorized session.
- If qualification is complete, stop at `qualified` and assign the next action. A later Lead-to-Opportunity workflow owns SDR-to-AE handoff, conversion, and multi-threading rules.

## Lead contents

Keep the first version's buying and qualification details in Markdown under consistent headings. Use the structured Lead fields for its owner, status, and Contact and Organization links. The numeric score and methodology version require a contract addition.

- **Buying context.** Capture the buying role, department, seniority, account tier, and current solution when supported. Keep personal and company details on their Contact and Organization records.
- **Attribution and intent.** Keep the first source, latest meaningful touch, referral route and introducer, and whether the introduction actually occurred. Add campaign details and documented intent signals when available. An additional source should preserve earlier attribution.
- **Qualification and history.** Record budget, authority, need, and timeline separately with evidence or an open question. Include impact, a compelling event, and engagement history when supported. Link existing activity or source records where available.
- **Ownership and next action.** Record who owns the Lead and link the Tasks that move the pursuit forward. Keep the creator and Task assignee clear when they differ.

## First scoring method

Add the components for a score between 0 and 100. Missing evidence earns zero points and stays visible as an open question.

| Component | Maximum | Points |
| --- | ---: | --- |
| Fit | 35 | 20 for a verified match between the buyer's use case and what we offer. 15 for evidence that the commercial model works, such as enough trading volume. |
| Engagement | 25 | Use the strongest supported signal once. Targeted outbound without reply earns 0, a concrete referral offer 5, expressed buyer interest 10, a booked meeting or detailed qualification information 20, and completed discovery 25. |
| Qualification | 40 | Award 10 each for confirmed budget, authority, need, and timeline. |

The OTC Lead scores 40 if product fit and need are verified and the buyer has expressed interest. Unverified trading volume earns no points and becomes a research Task. These weights are Vex starting defaults. The separation of fit and engagement follows established CRM practice. [Salesforce lead qualification](https://help.salesforce.com/s/articleView?id=mktg.pardot_leadqual_parent.htm&language=en_US&type=5), [HubSpot scoring configuration](https://knowledge.hubspot.com/scoring/build-lead-scores)

### Product requirement for scoring methods

Users and authorized agents must be able to create a scoring method or revise an existing one through a versioned configuration. Validate the configuration and allow a preview against existing Leads. Make activation and rescoring explicit operations. Persist the numeric score and method version together so a saved score can be traced back to the rules that produced it. Document the default formula, worked examples, and the supported edit, preview, activation, and rescore procedure in the user manual as those capabilities ship. Future methods can support distinct B2B, SMB, or B2C sales criteria.

## Definition of done

- A new `prospect` has a linked Contact or Organization, a specific business purpose, a source citation, a named owner, and an assigned follow-up Task.
- Available BANT evidence and attribution are cited. Unknowns remain visible and useful follow-up work has a named assignee. The user's final check is the status, what the next Tasks are, and whether the right people own them.
- The result reuses a matching Lead and preserves prior sources. A follow-up that adds no action creates no duplicate Task.
- The first Gmail referral uses one reviewed proposal and saves the Lead at `prospect`. A Calendar follow-up links to the same Lead, Contact, and Organization when supported. Update status only when the follow-up adds evidence that warrants it.

## Edge cases

| Case | Expected handling |
| --- | --- |
| The same pursuit arrives via Gmail, a message, and Calendar | Compare buyer, technology, and use case. Attach the later sources to the existing Lead and reuse open Tasks. |
| Two teams at one company express interest in the same technology for the same use case | Track one pursuit and link the supporting Contacts or sources. Ask if available evidence suggests genuinely separate buying decisions and the match is unclear. |
| The same Organization asks about a distinct use case | Create a separate Lead with its own purpose and next action when the intake meets the minimum. |
| The buyer has a clear need but transaction volume is unknown | Track the Lead at the status supported by the engagement evidence. Leave commercial fit open and assign someone to verify the volume. |
| Intake contains private pricing or commercial terms | Use authorized local evidence. Get permission before sending those details to an external research tool. |

The duplicate-source case comes from operator experience. No specific vault record or intake item was supplied for rechecking it.

## Vex implementation notes

Use the installed vault writer and the existing triage proposal service for managed changes. The current Lead contract supports owner, status, Contact, and Organization links. It has no structured score or method version. Track score storage and scoring configuration as product work. Keep the first combined referral and follow-up acceptance separate from any live pilot claim. [Vex Lead and Task contracts](../src/vex/record_contract/models.py), [Vex skills and implementation handoff](../docs/skill-map.md)
