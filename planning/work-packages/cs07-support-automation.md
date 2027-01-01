# CS07 Internal reminders and engineering integration

Planned follow-on. Start after CS06. Accept after X09. Own support-specific reminder rules and one engineering handoff integration selected from pilot evidence. Use [X09](x09-workflow-administration.md) for versioned activation, dry run, pause and rollback. Use CS03 for due times, CS02 for case updates and existing T01 grants for actors. The pilot can operate with manual links and an existing staffed incident channel.

## Delivery

Select one internal destination and one engineering system. First ship due-soon or breached reminders to authorized operators. Build a stable action key from case, milestone cycle, rule version and threshold. Preview recipients and the approved payload. Confirm grant and current case revision before delivery. Use durable state for scheduled work and bounded retries. Use destination idempotency where available. Following uncertain delivery to a destination without deduplication, hold for operator reconciliation before resending. Keep a missed-job view and document the manual fallback.

Start engineering integration with a reviewed external link and a read-only status observation tied to an approved system and credential. Preserve freshness, provenance and safe errors. A status change can suggest an internal follow-up. Closing an engineering issue or incident cannot close the Vex case, mark a customer informed, or broadcast to other Accounts. Any later create or outbound action requires its own authorization, destination qualification and explicit scope. Critical paging stays with the staffed incident process.

## Acceptance

Prove reviewed preview, activation, deduplication across concurrent workers, restart, pause, retry, revoked grants and rollback with fakes. Rehearse delivery or observation in an authorized staging destination and verify the recorded receipt and operator recovery. Test a single engineering issue linked to two institution cases and a prohibited destination. Record stable action IDs and aggregate outcomes without leaking evidence or external payloads. Require operator sign-off before enabling a live rule.
