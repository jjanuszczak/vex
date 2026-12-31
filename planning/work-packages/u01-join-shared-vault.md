# U01 Join or open a shared vault

## User outcome

“I have a vault checkout or a private GitHub repo URL. Help me start working in the right vault.” Deliver `.agents/skills/vex-join-vault/SKILL.md`, including an install/discovery check for the installed Vex CLI, and a short join example. Start from L04. Accept against L01 and L03. Read the [user manual](../../docs/user-manual.md) and [CLI reference](../../docs/cli.md).

## Workflow

1. Collect an existing path, or a credential-free GitHub SSH/HTTPS URL and a new destination outside the Vex source tree and any other vault. Capture an expected vault ID and branch when the team provides them. Confirm the repo identity and authorized access with the user. Use the installed Git authentication flow and leave login prompts with the operator.
2. Resolve paths before comparing them. For an existing directory, check its vault marker, root, current branch, and configured remote. Treat missing marker, mismatched expected identity, nested path, detached HEAD, or unexpected upstream as distinct outcomes. Offer an explicit branch choice where needed. Preserve existing edits and remotes. If cloning, use a fresh destination and verify the resulting checkout before adopting it. On interruption, inspect the destination and report whether it can be resumed or a fresh destination is required.
3. Run `vex --vault PATH --json validate`. Use an explicit path on every subsequent command, including when multiple clones share a vault ID. Run a bounded search for an operator-supplied term or open one sample record. An empty valid vault is ready and reports no sample. Return the vault ID, local path to the operator, remote name, branch/upstream, checked-out revision, validation result, and sample citation or empty status.
4. Offer U02 for publication and U04 for optional provider intake. The join itself creates no provider binding, schedule, or durable default vault selection. Keep local state outside Git.

## Acceptance

- Exercise an existing dirty vault, a fresh clone from a synthetic private-remote substitute, an empty vault, mismatched identity, nested destination, and a blocked clone. Compare before and after for the existing checkout.
- Demonstrate explicit vault selection from a different working directory with two available vaults. Verify a valid sample citation and that all commands used the intended checkout.
- Record a live private GitHub clone separately from fixture results. The skill owns onboarding. L01 and Git own validation and checkout behavior.

## Handoff

Use `tests/vault`, `tests/cli`, and a two-clone transcript or synthetic integration fixture. Return the selected path, vault ID, branch, and commit to U02 and U06. Update the user manual through the orchestrator.

## Implementation evidence (2026-12-31)

Delivered `.agents/skills/vex-join-vault/SKILL.md` with the CLI discovery check, input collection and identity confirmation, existing-checkout inspection with distinct outcomes, fresh-destination cloning with verification and resume-versus-fresh reporting, explicit-path `vex validate`, one bounded search or sample record for the first citation, empty-valid-vault handling, the result report, U02/U04 next-step offers, no durable default vault selection, and local state outside Git. The skill owns onboarding only; L01 owns validation and L02 owns checkout and sync behavior, and no CLI surface was reimplemented.

Added `tests/cli/test_join_shared_vault.py` (8 tests, credential-free, installed `vex` entry point in subprocesses against synthetic bare remotes and scratch Git; no network):

- `test_existing_dirty_vault_open_preserves_edits` — existing dirty checkout opened read-only; before/after comparison proves the edited bytes, byte revision, HEAD, and dirty worktree state are preserved.
- `test_fresh_clone_from_synthetic_private_remote_is_verified` — fresh clone from a synthetic private-remote substitute; marker, vault ID, branch, upstream, HEAD, and `origin` verified before adoption, then `validate` passes.
- `test_empty_valid_vault_is_ready_and_reports_no_sample` — empty vault validates, lists no records, and search returns an empty success with a ready refresh state and no degraded reason.
- `test_mismatched_expected_identity_stops_before_adoption` — `validate` exposes the vault ID for comparison against the expected identity, and re-initializing with a conflicting ID is refused with `invalid_vault`.
- `test_nested_and_markerless_paths_are_rejected` — nested vault, vault inside an unrelated Git repository, and missing marker each stop with distinct `invalid_vault` outcomes (exit 1).
- `test_blocked_clone_reports_resume_or_fresh_destination` — unwritable destination blocks the clone and adopts nothing; a fetched-but-unchecked-out destination resumes with `checkout -f` and then validates; unrelated content cannot be resumed and requires a fresh destination.
- `test_detached_head_and_unexpected_upstream_are_distinct_outcomes` — detached HEAD yields an empty current branch and `vex sync` refuses without `--branch` (exit 2, `invalid_usage`); an upstream remote other than the team's origin is surfaced for an explicit branch choice.
- `test_two_clones_same_vault_id_use_explicit_selection` — two clones share one vault ID; from a neutral working directory every command carries `--vault`, the markerless default reports `vault_not_found`, an edit confined to one clone is cited by the other with vault ID, record ID, relative path, heading path, line range, and byte revision, and the search projection stays outside both checkouts and Git.

Commands run:

| Command | Result |
| --- | --- |
| `uv sync --locked --all-groups` | Pass; installed `vex` entry point available to the tests. |
| `uv run --locked pytest tests/cli/test_join_shared_vault.py` | 8 passed. |
| `uv run --locked ruff check src tests` | Pass. |
| `uv run --locked pytest tests/cli` | 33 passed (8 new plus the existing CLI suite). |
| `uv run --locked pytest tests/vault` | 22 passed (unchanged; confirms L01 nesting/marker behavior the skill relies on). |

Acceptance coverage:

- Existing dirty vault, fresh clone from a synthetic private-remote substitute, empty vault, mismatched identity, nested destination, and blocked clone are all exercised above, with a before/after comparison for the existing checkout.
- Explicit vault selection from a different working directory with two available vaults is demonstrated, with a valid sample citation and per-clone checkout isolation.
- The workflow bullets (expected identity/branch capture, identity and upstream confirmation, distinct outcomes, resume-versus-fresh, explicit `--vault` on every command, bounded search or sample record, empty-vault readiness, result report, U02/U04 offers, no durable default, local state outside Git) are covered by the skill sections and the tests named above.

Open criteria:

- Live private GitHub clone evidence (SSH and HTTPS) is recorded separately by the operator; this package is fixture-only for now. Hosted repository authorization and Git login remain with the authorized operator.
- The U02 sync skill does not exist yet; the join skill links to the U02 spec as the offered next step. U06 can consume the selected path, vault ID, branch, and commit returned by this workflow.
- No missing CLI interface was found: `validate` exposes the vault ID, search citations carry the full citation fields, `vault_not_found` and `invalid_vault` outcomes exist, and `sync` guards detached HEAD. One observation for L04's owner: no single JSON command reports branch/upstream/remote together, so the skill uses plain Git inspection commands; if U02 or U03 wants one identity-and-upstream status object, that is a new shared command to bring back to its owner.
- The user manual and skill-map updates belong to the orchestrator; proposed patches are in the U01 report.

