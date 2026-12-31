# U04 Install tools and connect providers

Extend `.agents/skills/vex-setup/SKILL.md` with provider-specific steps. Start from L04 against fixture diagnostics. Accept the Gmail, Calendar, and WhatsApp paths with U01, U03, F04, I02, I03 and C04. Drive is a separately qualified slice after C03 exposes its final selection and ingestion interfaces. Read [provider coverage](../../docs/connectors/provider-coverage.md), [pilot data flows](../../docs/connectors/pilot-data-flows.md), and the individual provider specs before using a live account.

## Workflow

1. Confirm the selected vault and intended provider. Determine OS, executable location and approved pin using repo-owned provider guidance. Reuse matching installs. For missing or incompatible tools, give the exact supported install procedure and verify the resolved binary, version and required command shape afterward. Guide manual authentication or WhatsApp pairing under the intended account. Keep working paths available when another provider stops.
2. For Google, use the packaged gwscli workflow and verify Gmail and Calendar reads separately. Use default Google setup only for the documented primary-account case. For selective or non-default sources, use supported connection-file flow. Confirm mailbox/calendar, bounded window, grant and data-flow approval before the first poll.
3. For WhatsApp, use the supported wacli pin and an absolute private store outside both repositories. Verify linked account and store health, explicit chat allowlist, capture window, archive ceiling and retention plan before ingestion. Place the connection file and session state in private local storage.
4. For Drive, follow the merged C03 path. Treat metadata discovery, file selection and capture as distinct steps. Use the connection-bound scope and explicit confirmation for selection and ingestion. Use an exact file link when supported and authorized. Keep broader access and file-content capture outside this setup unless separately qualified and approved.
5. Run one bounded poll for each approved connection and report safe counts, coverage and reason, connection reference, and remaining manual action. Treat a healthy empty result separately from a failed poll. Direct the user to U06 for review. Enable schedules only as a separate operator choice.

## Acceptance

Fixture walkthroughs cover missing/wrong tool, cancelled sign-in/pairing, mismatched bound account, revoked grant, rejected collection, empty poll, partial success, and same-account resume preserving key, queue and checkpoint. Use `tests/connectors`, `tests/intake`, and `tests/cli` where behavior changes. Record sanitized operator evidence per provider and platform. Report Drive readiness independently. Keep the U04 baseline mergeable while C03 is active.
