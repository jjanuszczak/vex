---
name: vex-join-vault
description: "Join or open a shared Vex vault: confirm identity and access, clone or inspect an existing checkout, validate, and retrieve one cited sample before offering sync or provider setup."
---

# Join or open a shared vault

Use this skill when an operator has an existing vault checkout or a credential-free GitHub SSH/HTTPS URL for a shared vault. The skill owns onboarding. [L01](../../../planning/work-packages/l01-vault-engine-validation.md) owns vault validation and [L02](../../../planning/work-packages/l02-git-sync-conflicts.md) owns Git checkout and sync behavior; do not reimplement either.

## 1. Confirm the installed CLI

```sh
command -v vex
```

If `vex` is not on PATH, install from the Vex source checkout with `uv sync --locked`, or invoke it as `uv run --locked vex` from that checkout. The vault is a separate data folder, never a directory inside the source checkout.

## 2. Collect inputs and confirm identity

Ask the operator for:

- An existing vault path, or the repository URL plus a fresh destination directory outside the Vex source tree and every other vault.
- The expected vault ID and branch when the team provides them.
- Confirmation of the repository identity and authorized access. Use the installed Git authentication flow and leave login prompts with the operator. Never paste credentials into ordinary output.

## 3. Existing checkout: inspect before comparing

Resolve the path first, then check the vault marker, checkout root, current branch, and configured remotes:

```sh
test -f PATH/vex-vault.json
git -C PATH rev-parse --show-toplevel
git -C PATH branch --show-current
git -C PATH remote -v
git -C PATH config --get-regexp '^branch\.'
```

Treat each condition as a distinct outcome:

- **Missing or malformed marker**: not a vault. Run `vex --vault PATH --json validate` and report the `invalid_vault` error (exit 1).
- **Mismatched expected identity**: the vault ID differs from the expected one. Stop and confirm the intended vault with the operator; never adopt silently.
- **Nested path**: a vault inside another vault or an unrelated Git repository. `validate` exits 1 with `invalid_vault`; choose a different destination.
- **Detached HEAD**: `branch --show-current` is empty. Offer an explicit branch choice; `vex sync` refuses without `--branch`.
- **Unexpected upstream**: the configured remote or branch is not the team's. Surface it and offer an explicit branch choice.

Preserve existing edits and remotes. Never stash, clean, or reset a dirty checkout. Reading and `vex validate` never write.

## 4. Clone into a fresh destination

Clone the credential-free URL into a destination that does not exist or is empty:

```sh
git clone <ssh-or-https-url> DESTINATION
```

Verify the resulting checkout before adopting it: the marker is present, the vault ID matches the expected identity, the branch matches the expected branch, HEAD matches the remote branch, and `origin` points at the expected repository.

On interruption, inspect the destination and report whether it can be resumed or a fresh destination is required:

- A checkout whose `.git` exists, whose `origin` matches the expected URL, and whose expected branch ref is present can be resumed with `git -C DESTINATION checkout -f BRANCH`.
- A partial fetch, unrelated files, or a missing `.git` requires a fresh destination. Never resume into a directory with unrelated content.

## 5. Validate and retrieve one cited sample

Validate with an explicit path, and pass `--vault PATH` explicitly on every later command:

```sh
vex --vault PATH --json validate
```

Exit 0 means the working tree is valid and reports the vault ID. A non-zero exit reports issues with relative paths and field paths; resolve or review them before sharing.

For the first citation, run one bounded search for an operator-supplied term, or open a single sample record:

```sh
vex --vault PATH --json search TERM --limit 5
vex --vault PATH --json get RECORD_ID
```

A search citation carries the vault ID, record ID, relative path, heading path, line range, and byte revision. An empty valid vault is ready: `validate` passes, `list` returns no records, and search reports a ready refresh state with no results. Report that empty status instead of inventing a sample.

## 6. Report the result

Return to the operator: the vault ID, the local path, the remote name, the branch and upstream, the checked-out revision, the validation result, and the sample citation or empty status.

There is no durable default vault selection. When multiple clones share one vault ID, every command must carry the intended `--vault PATH`; from a directory with no vault marker, Vex reports `vault_not_found` instead of guessing. Local state such as the search projection, intake queue, and evidence stays outside Git, under the configured state directory.

## 7. Offer the next steps

- Publishing and receiving changes: the [sync workflow](../../../planning/work-packages/u02-sync-vault.md) (U02), starting with `vex --vault PATH sync`.
- Optional provider intake: [vex-setup](../vex-setup/SKILL.md) (U04).

Joining itself creates no provider binding, no schedule, and no default vault selection.

## Join example

```sh
git clone git@github.com:your-org/your-vault.git ~/Vex/team
vex --vault ~/Vex/team --json validate
vex --vault ~/Vex/team --json list
vex --vault ~/Vex/team --json search "<operator-supplied term>" --limit 5
```

## Decisions and limits

- The operator explicitly chooses the branch when HEAD is detached or the upstream is unexpected, the clone destination, and resume versus a fresh destination after an interruption.
- The operator confirms a mismatched vault identity before any command runs against the checkout.
- Join performs read-only inspection; the only write is `git clone` into the operator-chosen destination. Publication, sync, and provider binding are offered, never performed by the join itself.
- Keep private record text out of ordinary output; citations and diagnostics carry metadata and relative paths only.