# U02 Sync a vault and resolve conflicts

Deliver `.agents/skills/vex-sync-vault/SKILL.md` for “get the shared changes,” “publish my edits,” and “resolve this conflict.” Start from L02. Accept with U01. Read [Git sync](../../docs/git-sync.md) and [CLI outcomes](../../docs/cli.md).

## Workflow

1. Use the selected vault path, intended upstream, and sync intent. Inspect current branch, tracked/untracked changes, existing conflict or recovery state, and commits ahead/behind a locally known upstream. Label those counts as cached until a remote check. Distinguish offline status, no upstream, dirty work, and unpublished commits.
2. Treat “get changes” as receive-only. The current sync engine can push when the live remote differs from the tracking ref. Add a narrow L02-owned receive-only option exposed as `vex sync --receive-only`. Under the existing checkout lock it fetches and validates as usual, installs a verified fast-forward, returns up to date for equal tips, and stops on a missing remote branch, outgoing commits, or divergence. It never enters a push path. Use a distinct structured outcome for a refused receive-only sync. For combined sync, show the intended files and outgoing commits and require authorization for publication. Validate and commit only authorized changes. Inspect staged changes, including pre-existing commits or hunks. Leave unrelated edits in place and report the clean-checkout requirement when they block sync.
3. Run the installed `vex sync` with the explicit vault and intended remote/branch. Route dirty work, invalid candidates, remote advance/refusal, and local-only outcomes separately. Preserve pending changes. Retry boundedly on a remote advance only after refreshing the preview and confirming publication intent still covers it.
4. For conflicts, use `vex conflict show ID` and show base, local and incoming values. Ask the operator to choose the intended result for each competing edit. Prepare the required resolution in a private temporary directory and apply via `vex conflict resolve ID --from DIR`. Validate again and report the final local revision and remote acceptance when verified. On hosted-protected branches use the T01 command path for writes requiring service acceptance.

## Acceptance

Use two synthetic clones to prove receive-only behavior, independent edits converging, and a same-field conflict with explicit resolution. Include a stale upstream ref and deleted remote branch in the receive-only tests and assert zero push calls. Show that untracked private files, dirty work, and unapproved commits are never published. Exercise a remote advance, rejected candidate, and protected branch refusal. Use `tests/sync` and `tests/cli`. U02 owns the skill and the narrow L02 engine change. Coordinate parser wiring and CLI reference updates with the orchestrator. Supply U06 with the accepted commit and retrieval instructions for the second clone.

## Implementation evidence (2026-12-31)

Landed the narrow receive-only L02 change on branch `u02-sync-vault`. `vex.sync.receive_sync(vault, remote, branch)` fetches and validates under the existing checkout lock, installs a verified fast-forward, returns `up_to_date` for equal tips, and refuses with the distinct `receive_refused` status on a missing remote branch, outgoing commits, or divergence. It never enters a push path. `vex sync --receive-only` wires it through the installed CLI with the existing JSON envelope; refusals exit 4 like other review-required outcomes. Delivered `.agents/skills/vex-sync-vault/SKILL.md` for "get the shared changes," "publish my edits," and "resolve this conflict." Its YAML frontmatter parses cleanly.

Commands and results:

- `uv run --locked pytest tests/sync tests/cli` — 61 passed (28 sync, 33 cli), no network.
- `uv run --locked ruff check src tests` — all checks passed.
- Skill frontmatter YAML parse check — passed.

Acceptance mapping:

- Receive-only cannot push (stale upstream ref, deleted remote branch, divergent history, outgoing commits, invalid incoming candidate, equal tips): `tests/sync/test_receive_only.py` and `tests/cli/test_sync_receive.py` count receive-pack invocations through a wrapped remote and assert zero push calls for every receive-only outcome.
- Independent edits converge: the CLI combined-sync merge test keeps both independent notes; the 2026-12-26 engine suite covers independent records and fields.
- Same-field conflict preserved with base/local/incoming shown: the CLI test runs `vex sync` to a conflict, `vex conflict show ID` displays all three versions, and `vex conflict resolve ID --from DIR` applies a resolution prepared in a private temp directory; revalidation passes and the bundle stays inspectable after resolution.
- Untracked private files, dirty work, and unapproved commits never published: the CLI dirty-work test proves byte-identical local state and absence from the remote tree; outgoing-commit refusal keeps the local commit and the accepted ref.
- Remote advance, rejected candidate, protected-branch refusal: the CLI divergence and merge tests exercise a remote advance against a local commit; an invalid incoming candidate is rejected before install; an unauthorized actor is refused at the bare gate with exit 2 and the accepted ref stays put.

Open criteria:

- U01 (join skill) is not landed yet; per the team plan U02 started against a fixture checkout and the orchestrator will integrate. The second-clone retrieval instructions for U06 depend on that integration.
- Hosted-protected branch acceptance remains with T01; the bare-repository gate is a test integration, not production authentication.
- `docs/cli.md` and `docs/skill-map.md` are orchestrator-owned; proposed patches were supplied in the dispatch report.
