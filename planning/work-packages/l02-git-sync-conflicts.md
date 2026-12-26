# L02 Git sync and conflicts

Synchronize two editable Git clones of the same vault. Validate the exact tree that will be shared and keep competing edits recoverable. Support the CLI and an ordinary Git candidate branch through the same acceptance gate.

## Ownership and dependencies

Own `src/vex/sync/`, `tests/sync/` and a Git acceptance example under `docs/`. Start against [F02](f02-crm-command-contracts.md) fixture trees. Accept after F01 and [L01](l01-vault-engine-validation.md). L01 owns record parsing, graph rules, receipts and the writer lock. L02 owns Git refs, conflict handling and candidate acceptance. T01 owns hosted authenticated submission and deployment of a protected remote.

Expose `sync(vault, remote, branch)`, `inspect_conflict(vault, conflict_id)`, `resolve_conflict(vault, conflict_id, resolution_directory)` and `validate_candidate(vault_id, accepted_commit, candidate_commit, *, actor)` from `vex.sync`. Resolve commits to immutable object IDs before validation. Return a typed sync result with `status`, `local_head`, `remote_head`, optional `candidate_head` or `conflict_id`, and relative-path diagnostics. Use statuses `up_to_date`, `local_only`, `synced`, `dirty_worktree`, `invalid_candidate`, `conflict`, `remote_unavailable` and `remote_advanced`. Distinguish recovery-required I/O or an unsupported branch state as infrastructure failures.

## Sync sequence

1. Require the vault marker and the checked-out configured branch. Resolve the remote by configured name, and pass Git arguments without a shell. Reject detached HEAD, an unfinished Git operation, unrelated or shallow history that lacks a usable merge base, and a mismatched vault marker. Record current HEAD. An omitted remote selection with no configured remote returns `local_only`. An explicit unknown remote is a configuration error.
2. Check staged, unstaged and untracked files using machine-readable Git status. Leave dirty files in place and list relative paths. Ask the caller to validate and explicitly commit desired changes before retrying. Ignore generated local state via L01's initialized ignore rules. Never stash, clean or hard reset the user's checkout. In a shared checkout, verify ignored paths cannot collide with tracked candidate writes before installation.
3. Fetch the configured branch and capture its exact tip. If the remote branch is unborn, allow an initial publication only through the configured gate; validate the whole initial tree. For an existing branch compare same, ancestor and diverged cases. If the remote is ahead, validate its candidate before fast-forwarding. If the local branch is ahead, validate it against the fetched tip before publishing.
4. For divergent tips, use an isolated temporary Git worktree or index. Preserve base, local and incoming commits. Build a candidate with both parents and run the semantic merge below even when Git reports a textually clean merge. Use normal Git merge for ancillary tracked files and include unresolved ancillary conflicts in the report. Keep prior audit receipts immutable by comparing against the accepted tip and local history. The same receipt path can merge only when both sides carry identical bytes.
5. Validate the complete candidate tree and baseline with L01. Recheck local HEAD, the working tree and affected path preconditions before installing a valid candidate under the shared lock. Use Git's no-overwrite checkout safeguards. Push only the exact candidate commit to the designated remote branch using an ordinary non-forced update. If the remote advanced, preserve the local candidate and report the observed tips so rerunning fetches and revalidates. If the push response is lost, fetch and check whether the remote accepted that exact commit before retrying. A local commit or merge is available offline even when the remote rejects publication.

## Semantic merge and resolution

| Situation by stable record ID | Outcome |
| --- | --- |
| One side unchanged from base | Take the other side, including a path-only move or deletion. |
| Both sides add the same ID | Accept identical file bytes and path. Report any divergent content or path as a conflict. |
| Both sides modify one record | Compare presence and values by top-level frontmatter field, with a separate missing-value sentinel. Merge independent changes and identical edits. Treat differing values to the same field as a conflict, including edits inside one list or mapping. |
| Both sides edit the Markdown body | Use a three-way line merge and preserve both changes if the hunks are disjoint. Overlap stays a conflict. |
| Delete against edit or move, divergent moves, path collisions, ID replacement or invalid YAML | Stop. Record the competing versions and reason. A syntactically valid merge can still fail complete-tree graph validation. |

Use L01's round-trip support to preserve unchanged bytes and comments. Include comment-only or formatting-only changes in the merge decision. When preserving them alongside semantic edits is ambiguous, return a conflict with both versions. Store conflict bundles in Git-local state, referenced by a persistent local recovery ref for the input commits. Include base/local/incoming commit IDs, paths, revisions and field names. Make values or full versions available on explicit inspection. The regular status result only reports coordinates and a conflict ID.

For resolution, export a proposed candidate directory outside the live checkout. The human supplies resolved file bytes or explicit deletions for the reported paths. Bind this resolution to the bundle's heads. Re-run semantic merge with those choices and validate the whole result. If HEAD or the fetched remote tip changed, retain the bundle and report stale resolution. Publish the resulting validated candidate through the same sync path.

## Publish through a trusted gate

Ship a bare-repo pre-receive integration for the test remote. Validate the candidate tree fetched from Git objects, including marker, paths, both Source Artifact layers, graph constraints and receipt immutability. Require a fast-forward update, prohibit deleting the accepted branch, and keep validator code and actor configuration outside the candidate tree. In the test remote use an explicitly configured synthetic authorized actor and reject an unauthorized actor in a separate test. A platform without server hooks can submit a candidate branch to an equivalent protected acceptance workflow. Document that deployment contract for T01, including how it must validate the final merge result against the current accepted tip and obtain authenticated actor identity. Git author strings carry display attribution.

## Acceptance

Run `uv run --locked pytest tests/sync` with a temporary bare remote, two clones and no credentials. Show independent records and independent fields on one record converge. Prove same-field edits, overlapping bodies, delete-versus-edit and rename collisions preserve recoverable versions. Stage a dirty edit and an untracked draft and compare hashes after a blocked sync. Use Git directly to submit a duplicate source identity and a dangling reference to the remote gate and verify the accepted ref stays put. Inject a third push between candidate validation and publish, rerun sync and verify no commit disappears. Exercise explicit resolution, interrupted publication, a local-only vault, invalid incoming YAML and an unauthorized actor. Save the commit graph, conflict bundle example and test summary as acceptance evidence.

## Implementation evidence (2026-12-26)

- The sync suite proves every acceptance item with a temporary bare remote, two clones and no credentials: independent records and independent fields converge; identical same-ID additions merge while divergent additions of one ID stay a recoverable conflict; same-field edits, overlapping bodies, delete-versus-edit and divergent moves preserve base, local and incoming versions.
- Dirty staged edits and untracked drafts stay byte-identical after a blocked sync. Direct Git submissions at the bare gate (duplicate source identity, dangling references, invalid trees) are rejected and the accepted ref stays put; a valid candidate branch passes; an unauthorized actor is rejected.
- A third push injected between candidate validation and publish preserves the local candidate; rerunning sync publishes without losing commits. Rejected publication keeps the local commit for retry; unavailable remotes and local-only vaults return typed results without touching the checkout.
- Explicit resolution is proven, including stale resolution when the local or remote head changes (bundle retained and reported) and explicit `.delete` resolution for delete-versus-edit conflicts. `docs/git-sync.md` carries the commit graph, conflict bundle example and test summary as acceptance evidence.
- Checks on 2026-12-26: `uv run --locked pytest tests/sync` 21 passed; full suite 199 passed; Ruff, lock check, locked sync and build pass. F01 and L01 gates are met; L02 is accepted. The test bare-repository hook remains a test integration; T01 owns hosted authenticated acceptance.
