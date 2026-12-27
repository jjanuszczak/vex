# X06 Data quality and reconciliation

Planned. Start the read-only audit after L05. Accept after G03, L01 and L05. Own operator workflows for migration reconciliation, duplicate review and cleanup planning. L05 owns mapping and manifest apply. L01 owns graph validation and any supported merge, archival or removal. T01 governs hosted effects.

## Audit and operator review

Read one authorized vault snapshot and optional local L05 manifest. Report parse, mapping and link blockers by stable safe code, with reviewable record references for authorized operators. Include exact email, verified domain and external identity matches plus weak name candidates. Distinguish exact evidence from heuristics. Join known stale or incomplete records using documented criteria and report the threshold and coverage. Flag contradictory facts with dates and sources. Treat invalid or unavailable records as a coverage issue. The audit does not mutate canonical records.

For the blocked migration backlog, read the actual authorized manifest and group issues by resolution path: reference mapping, missing required fact, collision, ignored item and parse exclusion. Have the operator record supported overrides or defer. Rerun L05 planning from the reviewed manifest, check that approvals match source hashes and destination fingerprint, and apply using L05's supported path. Keep raw values and paths in the local review context. Publish only aggregate counts and safe reasons.

## Managed reconciliation

Validate duplicate survivors and check inbound references, evidence, type integrity, related Tasks and historical IDs before staging a merge. Preview each field and reference rewrite, provenance retention and the fate of the superseded record. Define old-ID handling and tombstone or alias behavior in F02/L01 with migration consumers. Require explicit human approval. Managed merge, archive or removal can ship only when the owning service supports atomic commit, exact revision checks, recovery and index invalidation. Until then deliver reviewed mappings and safe typed edits via existing operations.

## Acceptance

- Produce an audit on a vault with legacy paths, two namesakes, a verified duplicate, broken references and stale obligations. Check false-match handling and authorization.
- Resolve a synthetic blocked L05 manifest, demonstrate a validated apply and idempotent rerun, and report what remains pending. Record live reconciliation separately.
- Before enabling merge writes, demonstrate fresh revision, retry and crash recovery, full candidate validation, receipt traceability and correct references and search results across two clones.
