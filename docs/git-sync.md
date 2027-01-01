# Local Git sync and remote acceptance

L02 keeps Git orchestration separate from the vault schema. `vex.sync.sync()` checks a clean checkout, fetches the configured branch, validates Git object trees with L01, and then fast-forwards, publishes, or creates a two-parent merge commit. It never stashes or resets a user's worktree.

```python
from vex.sync import inspect_conflict, resolve_conflict, sync
from vex.vault import open_vault

vault = open_vault("/path/to/private-vault")
result = sync(vault, remote="origin", branch="main")

if result.status == "dirty_worktree":
    # Review and commit these files explicitly, then retry.
    print([item.path for item in result.diagnostics])
elif result.status == "conflict":
    details = inspect_conflict(vault, result.conflict_id)
    # Review base, local, and incoming bytes before writing resolved files.
    print(details.entries)
    # Put each resolved file at resolution_directory/<reported path>.
    # For an explicit deletion, create an empty <reported path>.delete file.
    resolved = resolve_conflict(vault, result.conflict_id, "/tmp/vex-resolution")
```

`inspect_conflict` exposes full versions only after an explicit request. Bundles and recovery refs live in Git-local state, outside the vault tree. They retain the base, local, and incoming commits until an operator resolves the conflict. A resolution is bound to both original heads; if either head changes, the resolver leaves the bundle intact and reports that it is stale.

**Receive-only sync.** `receive_sync(vault, remote, branch)` (installed as `vex sync --receive-only`) fetches and installs a verified fast-forward only; it never publishes local commits. Under the same checkout lock it validates the incoming candidate, returns `up_to_date` for equal tips, and refuses with `receive_refused` (CLI exit 4) when the remote branch is missing, outgoing commits exist, or histories diverged. Use it to get shared changes from a teammate; publication of approved edits goes through the regular authorized `sync` path, which shows the intended files and outgoing commits first.

## Candidate acceptance

`validate_candidate(vault_id, accepted_commit, candidate_commit, actor=...)` reads immutable Git trees and applies L01's marker, record, relationship, source identity, path, and receipt checks. It does not check out candidate files. A server or protected-branch workflow must run the same validation on the final candidate against the current accepted ref immediately before accepting it.

For local tests, install the synthetic bare-repository hook:

```python
from vex.sync import install_bare_repo_gate

install_bare_repo_gate(
    "/tmp/vex-origin.git",
    vault_id="vault_example",
    branch="main",
    authorized_actor="test-operator",
)
```

The hook refuses unauthorized actors, deletion of the accepted branch, non-fast-forward updates to it, invalid record trees, and changes to existing audit receipts. It validates candidate branches against the current accepted branch too. The actor must come from trusted receive-side authentication context. `VEX_SYNC_ACTOR` in this local test hook stands in for that context; a production host must map its authenticated submission identity into the validator call. Git author and committer strings do not establish identity.

The hook is a test-remote integration, not a production authentication mechanism. T01 must deploy equivalent validation in the hosting platform's protected acceptance path and revalidate the final merged commit against the latest accepted ref.

## L02 acceptance evidence

The divergent-clone integration tests create this commit graph. The merge commit keeps both input commits as parents:

```text
          local edit -----\
         /                 merge candidate
base ---                   /               \
         \-- incoming edit -----------------
```

A local conflict bundle stores commit IDs and per-path revisions. Competing bytes remain in the Git objects reachable through its recovery refs and are returned only by `inspect_conflict`:

```json
{
  "base_commit": "<base object ID>",
  "local_commit": "<local object ID>",
  "incoming_commit": "<incoming object ID>",
  "conflicts": [
    {
      "path": "Organizations/<stable-id-hash>.md",
      "record_id": "org_example",
      "fields": ["title"],
      "reason": "different values for the same frontmatter field",
      "revisions": ["sha256:<base>", "sha256:<local>", "sha256:<incoming>"]
    }
  ]
}
```

The sync suite uses temporary bare remotes and two clones. It covers independent records and fields, identical and divergent additions of one ID, disjoint and overlapping body edits, same-field and delete/edit conflicts, divergent moves, explicit resolution including stale bundles and explicit deletions, dirty-file preservation, invalid YAML and dangling references at the gate, duplicate source identity, unauthorized actors, ignored-file collisions, rejected publication and retry, a third remote update during publish, a local-only vault, candidate branches, and unavailable remotes. Run it with `uv run --locked pytest tests/sync`.
