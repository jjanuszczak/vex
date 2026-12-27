# K01 Relationship briefs and cited answers

Planned. Start after F02 with fixture snapshots. Accept after L03 and I04. Own context assembly, cited answer generation, relationship briefs, meeting preparation and the operator's daily brief. L03 owns record and chunk retrieval. I04 owns thread and occurrence links. L04 exposes the local interface. T01 exposes published-vault reads. K02 consumes the same context and K03 evaluates it.

## Read contract

Publish versioned request and response fixtures before implementing CLI and web clients. A request selects one vault, a view (`relationship`, `meeting`, `daily` or `answer`), a stable subject ID or question where applicable, an explicit as-of time and time zone, and bounded date and result limits. The session supplies actor identity and policy. The response identifies the snapshot (working tree fingerprint or accepted Git commit), projection revision, retrieval mode and coverage. Return structured sections and claims. A claim contains text, a classification (observation, inference or suggested action), and supporting citation IDs. A citation contains record ID, exact byte revision, snapshot identity, relative path, heading or line span, and source date where available. Keep retrieval and generation behind injected interfaces.

Use L01/L03 to resolve stable IDs and I04 to expand evidence-backed relationships. Expand only authorized, typed links and verified thread or meeting relations. Keep relationship and occurrence ambiguities visible and avoid combining namesake records. Use structured retrieval for Tasks and dates. Rank narrative candidates with L03 keyword retrieval and compare with hybrid where a provisioned embedding adapter is available. Bound link depth, candidate count, time and passage budget. Keep scheduled, cancelled and completed items distinct. Pin records and citations to one snapshot and validate claims against the selected passages before presenting them. If the source moved, resolve by ID against the relevant revision or mark the reference stale.

## Views

| View | Required output |
| --- | --- |
| Relationship | Latest verified change, stakeholder roles when supported, active Lead/Opportunity and Product context, previous interactions, open commitments with owner and date, contradictions and missing evidence. |
| Meeting prep | The selected occurrence and participants, decision or purpose if evidenced, relationship context, open commitments and relevant materials. Show missing pre-reads within the configured 24-hour window when there is no accessible pre-read. Flag overlaps with the operator's configured quiet hours using the operator's time zone. Support a draft request for specific missing material. |
| Daily brief | What needs attention now, why it matters, who owes the next action and by when. Include due and overdue commitments, waiting reviews, upcoming meetings and items requiring a decision. Use O01 query semantics when available. Keep a fixture port for those queries so K01 can ship independently. Honor operator feed tags and date preferences. |
| Cited answer | Give a scoped answer with claim-level sources, dated disagreements, and any missing coverage. For unsupported questions return evidence links or an insufficient-evidence outcome. |

Store presentation preferences outside records, scoped to the operator or workspace. Keep the initial Manila quiet hours (22:00 to 06:00) in profile configuration. Meeting flags and draft requests are advisory. A future occurrence or invitation is evidence of scheduling. A completed interaction requires supporting evidence.

## Access and fallback

Exclude private queue data, expired evidence, unpublished proposals and hidden records from ordinary context. Apply authorization before retrieval and again when expanding links or returning excerpts. Use the approved processing route for any optional model. If it is unavailable or unsuitable for the input, return an extractive brief or ranked cited evidence, with the reason and missing sections. For no results, partial context, stale projection and insufficient evidence, return distinct status and coverage indicators. Never treat missing data as a negative factual finding. Keep external and Markdown instructions outside the tool authority boundary.

## Delivery and acceptance

1. Publish context, citation and view fixtures including an ambiguous subject, contradictory sources, absent model, and a question outside coverage.
2. Implement deterministic assembly and extractive fallbacks. Expose the local CLI with JSON and readable output through L04. Verify an uncommitted Markdown edit appears with its current local revision.
3. Add bounded synthesis and claim-to-citation validation. Run with a fake model in CI and a separately provisioned local model in an offline operator walkthrough.
4. Demonstrate a cited answer, relationship brief, daily brief and occurrence-specific meeting prep against one synthetic vault. Check due and waiting work around midnight, moved and cancelled occurrences, missing pre-reads and conflicting claims.
5. Prove that mixed-vault IDs, revoked evidence and raw private excerpts return zero unauthorized content. Verify stale and absent citations degrade safely. Hand fixtures, the retrieval comparison and documented model/coverage limits to K03. Record commands, versions and results in the tracker.
