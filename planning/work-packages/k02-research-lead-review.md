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

## Implementation evidence

Recorded 2026-12-27 on `main`. Commands and results from the repository root.

### Published fixtures and skills (acceptance item 1)

- Versioned fixtures published at `tests/fixtures/k02/v1/`: research request (subject ID and revision, purpose, allowed disclosure terms, source budget, deadline), research result (citation kind URL/CRM, observation date, retrieval time, supporting passage, claim classification, status supported/conflicting/unverified, conflicts, unanswered, gaps), lead-review result (BANT components, ICP observations, attribution, introduction status, score with `b2b-v1` method, qualification gaps, next action), and seven scenario fixtures.
- The three creation skills were extended with the bounded research contract and refresh rules (compare against current fields and citations, retain superseded assertions with dates, leave unsupported values unset). A new `vex-research` entry point invokes them; dependent changes stay with the owning skills and I05.
- `docs/skill-map.md` publishes invocation, scope, citation format, reviewer role, and the supported apply path; K01 and K02 left the planned-workflows table.

### Credential-free cases (acceptance item 2)

- `uv run --locked pytest tests/k02` — 5 passed: fixture contract validation plus the staged-diff demonstration.
- Scenario coverage: namesakes, verified/unverified domains, conflicting public sources, stale Source Artifacts, missing BANT components, citation drift, and a source instruction to disclose or write. Code-level behavior behind these cases is covered by the existing suites: identity ambiguity staging (`tests/triage`), stale revisions (`tests/triage`), evidence expiry (`tests/cli`).

### Staged-diff demonstration (acceptance item 3)

- `tests/k02/test_research_review.py::test_research_note_and_lead_review_apply_once_replay_and_cite` stages a research Note create and a Lead review update through I05, applies once, replays the identical operation ID with no second write, validates the resulting tree, and retrieves the accepted Note by citation with its exact byte revision.
- The installed referral flow (`tests/integration/test_personal_intake.py`) keeps the Calendar follow-up in the same Lead, preserves Contact/Organization/Task revisions, validates, and cites the accepted records.

### Fresh review and no duplicate work (acceptance item 4)

- A conflicting target revision is rejected at staging with `stale_revision`, requiring fresh review (test above).
- Unapproved information stays out of Markdown and provider queries: private canaries never appear in search results or public query terms, and source instructions cannot trigger disclosure or writes (scenario fixtures plus integration canary assertions).
- The same pursuit updated by a later source adds evidence without creating a second Task (integration record-set assertion).

### K03 handoff (acceptance item 5)

- `docs/k02-k03-handoff.md` records the sanitized run and the missing-evidence, false-link, and review-effort cases.

### Repository checks

- `uv lock --check`, `uv run --locked ruff check src tests`, `uv run --locked pytest` (full suite green), `uv build`.

### Unresolved criteria

- None within K02's ownership. Live provider and live research results are not claimed; fixtures are synthetic. Method authoring, activation, and bulk rescoring remain separate product requirements.
