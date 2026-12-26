# I04 Threads and meeting correlation

Start after F03. Accept after I01. Provide evidence grouping and revisioned context to I05 and K01. Use accepted source fixtures until the live adapters land.

## G02 local evidence handoff

Add a scoped reader for private G02 context using I01 candidate and evidence revisions alongside a current vault snapshot. Return ordered citations, lineage, exact relationship matches or candidates, and a context revision suitable for apply checks. A source read must enforce current access, including during correlation refresh. Private context stays out of ordinary retrieval and canonical summaries until approved. Test identical subjects in separate threads, ambiguous identity, occurrence shifts, incomplete evidence, and the exact contribution of a newly arrived message.

## Implementation review and ownership

F03 can extract a scoped native thread key, a direct reply key, a meeting reference and a backing Drive file ID. A direct reply key does not traverse the graph. Existing fixtures cover two Google Chat threads in one space, Telegram reply-only evidence, and explicit Calendar, Meet and Granola lineage. There is no context assembler, durable group binding or correlation service. Own `src/vex/correlation/`, `tests/correlation/` and synthetic fixtures for graph and lineage cases. I01 owns accepted source records and I05 owns CRM mutation decisions. [Source helpers](../../src/vex/source_contract/models.py) · [Ingestion examples](../source-ingestion.md)

## Public handoff

| Service | Behavior |
| --- | --- |
| `build_message_context(vault, source_id)` | Build one current thread or reply-chain view for an accepted message, with ordered citations, completeness and unresolved links. |
| `refresh_thread_brief(vault, source_id)` | Upsert a derived brief by stable group ID. Return revision and newly changed source inputs for triage. |
| `correlate_meeting(vault, source_id)` | Return exact, candidate or unresolved meeting matches, deduplicated evidence units, existing Activity binding if any, and reason codes. |
| `record_reviewed_link(vault, candidate, expected_context_revision, actor)` | Persist a deterministic, authorized link or rejection after validating the cited revisions. Return stale when context changed. |

A citation includes source ID, vault byte revision, source event time and approved provenance link when present. A context response carries a stable group ID, deterministic revision over sorted source IDs and hashes, ordered citations, partial-context reason codes and any restricted-evidence availability flags. Keep the derived store outside Git. Use I01's authority for current access, accepted revisions and evidence availability. Check the audience for each returned citation. Look up approved canonical Activity and evidence links through L01.

## Group messages

1. Load accepted sources by vault and restrict to the same provider, connection and mailbox or parent conversation. Group by F03 native thread key first. Scope explicit edges to this same context, resolve an opaque reply reference against provider-scoped message identity, and walk backward to the root. Maintain an index by scoped native message ID and a visited set for cycles. A reply can join its ancestor's native thread when the path is unambiguous. A reply pointing across two known native thread groups produces a conflict for review and leaves both groups intact.
2. For unresolved parents, use the missing scoped parent as a provisional anchor and mark the view partial. For a root without parent or native thread, use the root's own ID. A message without explicit lineage can cite authorized conversation context as background while remaining its own item. Shared subject, sender pair or chat space cannot form a thread. Keep Gmail copies across mailboxes as separate Source Artifacts. Link as copies only on independently verified identity evidence and retain all authorized provenance paths.
3. Use a durable group/alias mapping when a provisional reply group gains a parent, a native key or merges through late backfill. Keep an already issued group ID when one exists, using deterministic creation order and ID tie-breaking when more than one has been issued. Map losing IDs to the surviving ID and resolve aliases before refreshing a brief. Report when more than one group already has a Task or Activity binding so I05 can stage consolidation. Never silently merge different native threads. Rebuild from current records and durable bindings on restart. Carry an existing canonical Activity/effect binding through a recovery, or stage review when the binding cannot be recovered.
4. Sort by sent time normalized to UTC, then source ID to break ties. Mark missing parents, missing restricted context, incomplete provider coverage, deleted items and cycles explicitly. Refresh once per changed set of source revisions. Use a deterministic extracted view of the current message contribution and permitted previous excerpts when their evidence is available. Isolate quoted text and signatures before proposing commitments. Record that contribution is unavailable when the evidence contains only headers. The first brief can list dated contributions, active commitment IDs supplied by I05, unresolved evidence and corresponding citations. I05 owns interpretation of commitments and task transitions.

## Correlate meetings and duplicate documents

1. Join a Calendar occurrence, Meet note and Granola note automatically only when an explicit, trusted meeting-lineage reference resolves to exactly one occurrence in the vault. Check occurrence scope first. Treat reuse of the same reference by multiple occurrences as ambiguous unless a verified occurrence-specific mapping disambiguates it. Keep a candidate's title, participants and interval matches as dated evidence for human review. A title or attendee name alone is insufficient.
2. Find existing Activities through their source evidence IDs and accepted binding. Return a proposed association and existing Activity ID. When multiple Activities already match, return a conflict to I05. Do not create a second Activity per note. Treat a cancelled occurrence as status evidence and preserve the originally recorded interaction history.
3. Group Meet and Drive material into one evidence unit only when the backing file ID is verified for a Google Meet note and matches an authorized Drive file identity within the vault. F03's helper also accepts other meeting-note providers, so check provider and the meaning of the file reference before trusting it. Preserve both source records and citations, and keep different note or transcript content separate where the backing documents differ. Count the shared document once in a brief.
4. Store a reviewed link or rejection with actor, reason, source IDs and expected byte revisions. Check those revisions again on read. When lineage changes, mark the link stale and stage review rather than silently reassigning an Activity. Keep correlation idempotent across replay and bounded by accepted evidence access. Preserve rejected links as review history.

## Acceptance evidence

- Add tests for Gmail sent and received replies, quoted text excluded from a contribution, missing ancestor, multi-hop Telegram replies, cycle, out-of-order root arrival and provisional group aliasing. Demonstrate two Google Chat threads in one space remain distinct and cross-thread explicit links go to review. Verify native thread and reply IDs against sanitized provider-shaped evidence or document the remaining live check with X02.
- Use the Calendar, Granola, Meet and Drive gold fixtures plus a synthetic Drive fixture sharing the Meet backing ID. Assert one meeting context, two distinct notes, one document evidence unit with both paths, stable Activity binding if present, and no join for a same-title unrelated meeting or series-wide code reused across occurrences.
- Integrate one replay and late backfill with I05. Assert one current brief, the same existing commitment binding, no extra Task and no revived dismissal. Verify stale, deleted and unauthorized evidence gets withheld or reported partial as defined in I01. Run `uv run --locked pytest tests/correlation tests/source_contract`.


## Implementation evidence (2026-12-21)

- Added `vex.correlation` with accepted-source context assembly, deterministic revisions and citations, Calendar/Meet/Granola meeting-lineage matching, exact Google Meet backing-Drive deduplication, existing Activity lookup, and revision-checked reviewed-link persistence outside Git.
- Added durable group issuance and alias mapping: a provisional reply group keeps its issued ID when a parent or native key arrives through late backfill; losing IDs map to the survivor; aliases resolve before brief refresh; merged groups that already carry Activity/Task bindings are reported for I05 consolidation.
- Thread briefs persist by stable group ID and refresh once per changed source revision set (`changed`, `new_source_ids`). Contributions are extracted deterministically from restricted evidence with quoted history and signatures isolated; headers-only or missing evidence records an explicit reason. I05 supplies active commitment IDs; I05 owns commitment interpretation.
- Meeting correlation marks cancelled occurrences as status evidence, reports Activity conflicts, re-checks reviewed links on read, marks links stale when lineage changes, and preserves rejected links as review history.
- Added credential-free tests: out-of-order root arrival, provisional aliasing, consolidation report, multi-hop Telegram chains, Gmail sent/received thread ordering, mailbox-separated copies, contribution isolation and reason codes, cancelled occurrence, series-wide reuse ambiguity, same-title non-join, Activity binding and conflict, stale and rejected reviewed links, and the I05 replay/late-backfill integration (one current brief, stable binding, no extra Task, dismissal not revived).
- `uv run --locked pytest tests/correlation tests/source_contract` passes (43 tests); the full suite passes (182 tests); Ruff, lock check, locked sync, and build pass.
- Remaining: live provider native thread and reply ID checks for chat providers are documented with X02; final acceptance is gated on I01 formal acceptance.

## Acceptance gate resolved (2026-12-26)

I01 reached formal acceptance on 2026-12-26 (queue/capture policy evidence in the I01 spec and tracker row 19), which was the only gate keeping this package In progress. The credential-free correlation suite continues to pass within the full repository suite (250 passed at HEAD `63d8da3` plus the uncommitted worktree; `uv run --locked pytest tests/correlation tests/source_contract` unchanged). Live chat-provider native thread/reply ID checks remain documented with X02 and are not a gate for I04. Package accepted.
