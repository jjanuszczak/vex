# X08 Governed data exchange and retention

Planned. Start after F02 with synthetic schemas. Accept after G03, L01, L05 and T01. Own operator workflows for reviewed generic import/export, bulk changes, consent data and coordinated retention decisions. L05 retains crm-logic migration. F04 qualifies data flows, I01 manages restricted evidence, and T01 owns hosted grants. Approval and deletion rules belong in services.

## Import, export and bulk operations

- Begin with a specified CSV or JSON format. Version its mapping, required types and target schema, then normalize into existing records. Preview created, updated, identical, conflicting and rejected rows with safe codes, validation and reference dependencies. Keep staged inputs outside the canonical vault.
- Bind operator approval to the mapping version, input digest, target vault and current snapshot. Apply independent bounded batches with deterministic IDs and receipts. A dependent group is atomic. Define retry and restart behavior and show committed versus pending groups. Provide an operator recovery path for each committed group.
- Export explicit authorized fields from a pinned snapshot using a named recipient or purpose. Review the preview, row count and field set before generating the artifact. Exclude restricted private evidence and guard spreadsheet-compatible output against formula interpretation. Scope temporary files and deletion to the approved audience and retention.
- Use the same preview, approval and receipt path for bulk edits. Validate source references, ownership and expected revisions. A changed filter or stale target requires a fresh preview.

## Consent and retention

Define typed per-purpose communication preferences, source, effective time, conflicting state and reviewer. Distinguish revoked, restricted and unknown. Gate any future activation or outbound integration through that policy. Store only the consent data needed by approved workflows. Define who can submit, review and execute retention or erasure actions. Enumerate affected canonical records, evidence, projections, caches, hosted backups and known clones. Reuse I01 purge and T01 invalidation, plus supported L01 operations. Preserve required audit metadata without retaining the purged content. Report any retained history, delayed expiry or known copies whose erasure cannot be confirmed. Test against synthetic sources.

## Acceptance

Reconcile an import with a malformed row and a blocked dependency. Inject partial execution and confirm only documented groups commit and retries stay idempotent. Verify revision-change refusal, scoped export and formula-safe output. Record evidence that withdrawn consent blocks its configured purpose. Exercise a retention request through preview, reviewed apply, projection invalidation and documented remaining copies. Record separate approval for any live data flow.
