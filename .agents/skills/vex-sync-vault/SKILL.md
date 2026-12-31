---
name: vex-sync-vault
description: "Get the shared vault changes, publish approved edits, and resolve sync conflicts in a Vex CRM vault with receive-only fetch, explicit publication authorization, and reviewed conflict resolution."
---

# Sync a vault and resolve conflicts

Use this skill for "get the shared changes," "publish my edits," and "resolve this
conflict." The vault is a separate private data repository; Git shares its Markdown.
Sync never stashes, cleans, or hard-resets the checkout, and dirty work stays in place.
Keep private vault content out of ordinary output and diagnostics.

## 1. Inspect state before any sync

Inspect the selected vault before choosing an action:

```sh
git -C PATH status --short --branch
git -C PATH log --oneline @{upstream}..HEAD
git -C PATH log --oneline HEAD..@{upstream}
```

Label ahead/behind counts as cached until a remote check; they reflect the last fetch.
Distinguish and report separately: an offline or unavailable remote, a branch with no
configured upstream, a dirty worktree with tracked or untracked changes, and unpublished
local commits. Check for an existing conflict bundle or unfinished Git operation before
proposing a sync. Use [vex-setup](../vex-setup/SKILL.md) when the vault is not joined yet.

## 2. Get the shared changes (receive-only)

Treat "get changes" as receive-only. It fetches and validates under the checkout lock,
installs a verified fast-forward, and returns up to date when both tips are equal. It
never publishes:

```sh
uv run --locked vex --vault PATH --json sync --receive-only --remote origin --branch main
```

A refused receive-only sync returns status `receive_refused` with exit code 4 when the
remote branch is missing, the local branch has outgoing commits, or the histories have
diverged. Route each refusal separately: commit or discard dirty work explicitly first,
authorize publication for outgoing commits, or run combined sync to stage a merge or
conflict for divergence.

## 3. Publish my edits (combined sync needs explicit authorization)

Before a combined sync, show the operator the intended files and the outgoing commits
that publication would carry, then require explicit authorization:

```sh
uv run --locked vex --vault PATH --json sync --remote origin --branch main
```

Validate and commit only authorized changes. Dirty work and unapproved commits are never
published: sync refuses a dirty worktree, leaves unrelated edits in place, and reports
the clean-checkout requirement when they block sync. Inspect staged changes, including
pre-existing commits or hunks, before authorizing.

## 4. Remote advance and bounded retry

When sync reports `remote_advanced`, the remote moved during publication and the local
candidate is retained. Refresh the preview with a fresh receive-only fetch, confirm the
publication intent still covers the new remote tip, and retry boundedly (at most two
attempts). Never force-update the remote branch.

## 5. Resolve this conflict

Read the saved competing versions, then show the operator base, local, and incoming
values for each conflicting path and field:

```sh
uv run --locked vex --vault PATH --json conflict show ID
```

Ask the operator to choose the intended result for every competing edit. Prepare the
resolution in a private temporary directory outside the vault: write each resolved file
at its reported path, or create an empty `<path>.delete` marker for an explicit deletion.
Apply it and revalidate:

```sh
uv run --locked vex --vault PATH --json conflict resolve ID --from /private/tmp/vex-resolution
uv run --locked vex --vault PATH --json validate
```

Report the final local revision and remote acceptance when verified. The bundle retains
base, local, and incoming commits until resolution; a stale resolution is reported when
either head changed, and the bundle stays intact.

## 6. Hosted-protected branches

On a hosted-protected branch, writes requiring service acceptance use the T01 command
path with the authenticated actor. The local bare-repository gate is a test integration,
not production authentication. Stop on a provider or service refusal and report the safe
reason code.