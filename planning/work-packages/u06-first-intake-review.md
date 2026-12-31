# U06 Complete the first intake review

Add a first-run entry point to `.agents/skills/vex-triage/SKILL.md` and an installed-CLI integration walkthrough. Start with I05 fixtures. Accept after U02, U04 and U05. Read [private review](../../docs/intake.md), [I05](i05-triage-proposal-review.md), and the CLI reference.

## Workflow

1. Take one authorized connection and selected vault. Reuse an eligible queued candidate or, with operator authorization, run the approved one-page setup poll. Present safe metadata, candidate state and available evidence. If the queue is empty, show the searched coverage and let the user choose another authorized connection or a manual sample.
2. Open only the selected evidence revision using its connection and opaque ref. Use the established triage workflow with the approved data flow for any model. If text is missing, expired, or unavailable to the model, present the supported metadata-only or manual-summary route only where the existing policy allows it. Keep other candidates pending.
3. Stage typed effects through I05 and show the exact proposed records, source metadata and revision. Ask which effects to approve, defer, or dismiss. Use a stable operation ID for the reviewed decision. For stale revision, reload the diff and renew approval. For interruption, inspect queue, proposal and receipt before retrying.
4. Validate and retrieve the approved change by citation. Show which CRM fields and metadata are published records and what evidence remains local, including evidence expiry where available. For a shared vault, hand the reviewed publication to U02, then verify the accepted revision and cited record from a second authorized clone. Leave local-only approvals explicitly labeled as local.

## Acceptance

Use a synthetic referral in `tests/integration` with an existing Organization, one new or reused Contact, and a reviewed Task. Demonstrate selected-effect apply, duplicate-free replay, stale approval, denial, defer, and metadata/evidence separation in the clone. Exercise local-only and two-clone routes. Capture separate operator evidence for one supported provider. Drive is optional for this milestone. The orchestrator coordinates changes to shared triage docs.

## Implementation evidence (2026-12-31)

Added a first-run entry point to `.agents/skills/vex-triage/SKILL.md` covering the four workflow items: one authorized connection and selected vault with queue reuse or an operator-authorized one-page setup poll; empty-queue coverage display with another connection or a manual sample; opening only the selected evidence revision through connection and opaque ref with the approved data flow; metadata-only or manual-summary routes only where existing policy allows; other candidates staying pending; typed-effect staging through I05 with exact proposed records, source metadata, and review revision; approve/defer/dismiss with a stable operation ID; stale revision reload-and-renew; interruption inspection of queue, proposal, and receipt before retry; cited retrieval of the approved change; published-versus-local evidence separation including evidence expiry; handoff of reviewed publication to the U02 sync skill with second-clone verification; and explicit local labels for local-only approvals. The existing skill content and YAML frontmatter are preserved and the frontmatter parses.

Added `tests/integration/test_u06_first_intake_review.py` (2 credential-free installed-CLI tests) over the I05 fixtures and a synthetic Gmail referral against an existing Organization:

- **Local-only route** (`test_u06_local_only_route_decisions_and_local_label`): setup binds one authorized connection; an empty queue shows searched coverage; a bounded poll queues three candidates; the referral candidate is opened only through its connection and opaque ref; three typed effects are staged (Contact linked to the existing Organization, reviewed Task, and one unselected Note); source-only approval publishes the Source Artifact and keeps effects pending while other candidates stay pending; a stale approval fails closed with `stale_revision` (exit 4); the diff is reloaded and approval renewed with a new operation ID; selected-effect apply creates the Contact and Task, excludes the unselected effect, and leaves one receipt each for the seed, source approval, and effects approval; replay returns the identical result with no new receipt; denial removes the candidate and purges its evidence without Markdown; deferral keeps the candidate visible with its evidence retained until expiry; raw canaries never appear in vault Markdown; `vex sync` refuses the dirty worktree (exit 4) and then reports `local_only`, labeling the approval local.
- **Two-clone route** (`test_u06_two_clone_publication_and_receive_only_verification`): a synthetic bare remote with the L02 test gate; the reviewed change is committed explicitly and published through approved `vex sync` (one counted push); the second authorized clone receives it with `vex sync --receive-only` (zero receive-pack invocations), validates, and shows identical byte revisions for the Organization, Contact, Task, and Source Artifact; cited retrieval of the Task returns its accepted revision; the clone sees metadata-only Source Artifact bodies, no canary text, and no queue state, evidence files, or connection settings in the remote tree.

Commands and results:

- `uv run --locked pytest tests/integration/test_u06_first_intake_review.py` — 2 passed.
- `uv run --locked pytest tests/integration tests/triage` — 40 passed.
- `uv run --locked ruff check src tests` — all checks passed.
- Skill frontmatter YAML parse check — passed.

No `src/vex/cli/main.py` parser change was needed; the workflow uses existing commands (`setup`, `intake review/status/poll`, `evidence open`, `triage`, `review --apply/--dismiss/--defer`, `validate`, `get`, `search`, `sync`, `--receive-only`).

Acceptance mapping:

- Workflow 1 (connection, vault, queue reuse or authorized poll, empty-queue coverage): local-only test setup, empty-queue status check, and the poll steps.
- Workflow 2 (selected evidence revision, approved data flow, metadata-only routes, pending candidates): `evidence open` step and the pending-candidate assertions.
- Workflow 3 (I05 staging, exact records/revision, stable operation ID, stale renewal, interruption inspection): source-only apply, stale/fail-closed step, renewed approval, and receipt-count replay assertions.
- Workflow 4 (cited retrieval, published-vs-local separation, U02 handoff, second-clone verification, local labels): two-clone publication/receive-only/verification steps and the `local_only` label.
- Acceptance bullets: existing Organization plus new Contact and reviewed Task (both tests); selected-effect apply, duplicate-free replay, stale approval, denial, defer, metadata/evidence separation in the clone (local-only and two-clone tests); local-only and two-clone routes exercised.

Open criteria and dependencies:

- U04 (provider setup) is still landing. This acceptance depends on it: the walkthrough uses the fixture gwscli account and setup-configured connections, and the live provider connection, grants, and account binding remain operator evidence under U04.
- Changes to shared triage docs are coordinated by the orchestrator; proposed `docs/cli.md`, `docs/skill-map.md`, and user-manual patches are in the dispatch report.
- Separate operator evidence for one supported provider is a placeholder: run the same first-run review against one live authorized connection (Gmail is the intended provider) and record the operator's decisions, publication, and second-clone verification. Not yet captured.
- Drive is optional for this milestone and was not exercised.
