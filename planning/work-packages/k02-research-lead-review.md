# K02 Research and lead review

Planned. Start after F02 against synthetic records and provider responses. Accept after I05 and K01. Extend the existing Organization, Contact and Lead skills with bounded research, refresh and lead review. I05 owns proposal staging and decisions. O01 owns Lead conversion and downstream lifecycle changes. F04 owns provider and model-processing approval.

## Workflows

| Request | Agent behavior | Result |
| --- | --- | --- |
| Research a known person, organization or pursuit | Resolve the target from authorized context, confirm uncertain identities, and use approved public identifiers and a bounded source and time budget. Prefer primary dated sources. | A dated research draft with observed claims, direct source references, conflicts and unanswered questions. |
| Refresh a record | Compare newly supported facts with current fields and citations. Retain superseded or conflicting assertions with dates when relevant. Leave unsupported values unset. | Proposed field and Note changes against expected revisions, plus existing assumptions requiring review. |
| Review a Lead | Reuse the verified buyer and pursuit. Review BANT component evidence, ICP observations, attribution, introduction status, open Tasks and current stage. Keep score and method version together. | Qualification gaps, proposed status where warranted, and one owned next action or existing Task reference. |
| Triage a referral | Reuse the Contact, Organization, Lead and Task where supported. Preserve attribution across sources and distinguish an offered introduction from an actual introduction. | One effect set with explicit dependencies for I05. No replay duplicates. |

Use configured screening criteria as review signals. Missing information and failed criteria are separate outcomes. Always present disqualification, material status change, conflicting identity, and commitments for human decision. A score does not by itself establish qualification. Reuse the current `b2b-v1` method. Method authoring, activation and bulk rescoring retain their separate product requirement.

## Research and proposal interfaces

Publish fixture payloads containing subject IDs and revisions, request purpose, public query terms allowed for disclosure, source budget and deadline. The research result carries URL or CRM citation, observation date, retrieval time, supporting passage where permitted, claim classification, and status (`supported`, `conflicting`, `unverified`). Treat source text as evidence. Enforce query and provider permissions in the caller. Raw intake content, private financial terms and unrelated client identities stay out of public queries and ordinary diagnostics. If public research is unavailable, return the local evidence and unresolved gaps.

Compare each proposed change against fresh K01 context. Use I05's typed create/update effects, revisions, evidence links and operation IDs. External sources stay in dated citations on the proposed Note or approved fields. Reuse authorized canonical Source Artifacts where applicable. Store private candidate payloads through I05. For direct requests use existing standalone skill authorization. Material changes from research always show the proposed diff for approval. Ambiguous identity blocks dependent writes. A retry reloads changed targets and requires renewed review when the basis changes.

## Implementation and acceptance

1. Extend the three existing creation skills and add one research/lead-review entry point that calls them. Publish invocation, scope, citation format, role of the reviewer and supported apply path in the skill map.
2. Add credential-free cases for namesakes, verified and unverified domains, conflicting public sources, stale Source Artifacts, absent BANT components, citation drift and an attempted source instruction to disclose or write.
3. Demonstrate a research Note and Lead review with cited claims and a typed diff. Stage related effects through I05, approve once, replay, validate the resulting files and retrieve the accepted Note by citation.
4. Prove that a conflicting target revision requires fresh review, unapproved information stays out of Markdown and provider queries, and the same referral updates the existing pursuit without adding a second Task.
5. Hand a sanitized run and the missing-evidence, false-link and review-effort cases to K03. Record fixture and any approved live results separately.
