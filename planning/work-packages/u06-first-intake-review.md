# U06 Complete the first intake review

Add a first-run entry point to `.agents/skills/vex-triage/SKILL.md` and an installed-CLI integration walkthrough. Start with I05 fixtures. Accept after U02, U04 and U05. Read [private review](../../docs/intake.md), [I05](i05-triage-proposal-review.md), and the CLI reference.

## Workflow

1. Take one authorized connection and selected vault. Reuse an eligible queued candidate or, with operator authorization, run the approved one-page setup poll. Present safe metadata, candidate state and available evidence. If the queue is empty, show the searched coverage and let the user choose another authorized connection or a manual sample.
2. Open only the selected evidence revision using its connection and opaque ref. Use the established triage workflow with the approved data flow for any model. If text is missing, expired, or unavailable to the model, present the supported metadata-only or manual-summary route only where the existing policy allows it. Keep other candidates pending.
3. Stage typed effects through I05 and show the exact proposed records, source metadata and revision. Ask which effects to approve, defer, or dismiss. Use a stable operation ID for the reviewed decision. For stale revision, reload the diff and renew approval. For interruption, inspect queue, proposal and receipt before retrying.
4. Validate and retrieve the approved change by citation. Show which CRM fields and metadata are published records and what evidence remains local, including evidence expiry where available. For a shared vault, hand the reviewed publication to U02, then verify the accepted revision and cited record from a second authorized clone. Leave local-only approvals explicitly labeled as local.

## Acceptance

Use a synthetic referral in `tests/integration` with an existing Organization, one new or reused Contact, and a reviewed Task. Demonstrate selected-effect apply, duplicate-free replay, stale approval, denial, defer, and metadata/evidence separation in the clone. Exercise local-only and two-clone routes. Capture separate operator evidence for one supported provider. Drive is optional for this milestone. The orchestrator coordinates changes to shared triage docs.
