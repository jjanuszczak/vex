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
