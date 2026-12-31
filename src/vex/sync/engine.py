"""Git synchronization and candidate validation for Markdown vaults."""

from __future__ import annotations

import fcntl
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path, PurePosixPath
from typing import Iterable, Mapping

from vex.vault import Vault, open_vault
from vex.vault.engine import FORMAT_DIRS, Snapshot, ValidationIssue, revision_for, validate_snapshot

from .merge import MergeConflict, MergedRecord, semantic_merge
from .types import (
    CandidateValidation,
    ConflictEntry,
    ConflictInspection,
    ConflictVersion,
    SyncDiagnostic,
    SyncFailure,
    SyncResult,
)

_ZERO = "0" * 40
_MANAGED_DIRS = set(FORMAT_DIRS.values())


def _run(
    root: Path,
    *args: str,
    check: bool = True,
    input_bytes: bytes | None = None,
    env: Mapping[str, str] | None = None,
) -> subprocess.CompletedProcess:
    try:
        result = subprocess.run(
            ["git", "-C", str(root), *args],
            input=input_bytes,
            capture_output=True,
            check=False,
            env=None if env is None else {**os.environ, **env},
        )
    except OSError as exc:
        raise SyncFailure("git_unavailable", str(exc)) from exc
    if check and result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise SyncFailure("git_error", message or f"git {' '.join(args)} failed")
    return result


def _text(root: Path, *args: str, check: bool = True) -> str:
    return _run(root, *args, check=check).stdout.decode("utf-8", "replace").strip()


def _git_path(root: Path, value: str) -> Path:
    output = Path(_text(root, "rev-parse", "--git-path", value))
    return output if output.is_absolute() else (root / output).resolve()


def _resolve_commit(root: Path, rev: str) -> str:
    result = _text(root, "rev-parse", "--verify", f"{rev}^{{commit}}", check=False)
    if not result:
        raise SyncFailure("invalid_revision", f"not a commit: {rev}")
    return result.splitlines()[-1]


def _tree_files(root: Path, commit: str) -> tuple[dict[str, bytes], set[str]]:
    listing = _run(root, "ls-tree", "-r", "-z", "--full-tree", commit).stdout
    files: dict[str, bytes] = {}
    symlinks: set[str] = set()
    for item in listing.split(b"\0"):
        if not item:
            continue
        metadata, raw_path = item.split(b"\t", 1)
        mode, kind, object_id = metadata.decode("ascii").split(" ", 2)
        path = raw_path.decode("utf-8", "surrogateescape")
        if kind != "blob":
            continue
        if mode == "120000":
            symlinks.add(path)
        else:
            files[path] = _run(root, "cat-file", "blob", object_id).stdout
    return files, symlinks


def _managed_path(path: str) -> bool:
    p = PurePosixPath(path)
    return bool(
        p.parts
        and p.parts[0] in _MANAGED_DIRS
        and p.suffix == ".md"
        and not any(part.startswith(".") for part in p.parts)
    )


def _snapshot(vault_id: str, files: Mapping[str, bytes], symlinks: Iterable[str] = ()) -> Snapshot:
    snapshot = validate_snapshot(vault_id, files)
    if symlinks:
        extra = [
            SyncDiagnostic(path, "managed record path is a symbolic link")
            for path in symlinks
            if _managed_path(path)
        ]
        if extra:
            snapshot.diagnostics.extend(
                ValidationIssue((), issue.message, issue.path) for issue in extra
            )
    return snapshot


def _to_diagnostics(issues: Iterable[ValidationIssue]) -> tuple[SyncDiagnostic, ...]:
    return tuple(
        SyncDiagnostic(
            issue.source_file or "", issue.message, ".".join(map(str, issue.path)) or None
        )
        for issue in issues
    )


def _marker(files: Mapping[str, bytes]) -> tuple[int, str] | None:
    raw = files.get("vex-vault.json")
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None
    if (
        not isinstance(data, dict)
        or data.get("format_version") != 1
        or not isinstance(data.get("vault_id"), str)
    ):
        return None
    return 1, data["vault_id"]


def _audit_diagnostics(
    accepted: Mapping[str, bytes], candidate: Mapping[str, bytes]
) -> list[SyncDiagnostic]:
    issues = []
    for path, old_bytes in accepted.items():
        if path.startswith(".vex-audit/") and candidate.get(path) != old_bytes:
            issues.append(SyncDiagnostic(path, "audit receipts are immutable"))
    return issues


def _validate_trees(
    vault_id: str,
    accepted_files: Mapping[str, bytes] | None,
    candidate_files: Mapping[str, bytes],
    accepted_commit: str | None,
    candidate_commit: str,
    accepted_links: Iterable[str] = (),
    candidate_links: Iterable[str] = (),
) -> CandidateValidation:
    diagnostics: list[SyncDiagnostic] = []
    marker = _marker(candidate_files)
    if marker is None:
        diagnostics.append(SyncDiagnostic("vex-vault.json", "candidate has no valid vault marker"))
    elif marker[1] != vault_id:
        diagnostics.append(
            SyncDiagnostic("vex-vault.json", "candidate vault identity does not match")
        )
    if accepted_files is not None:
        accepted_marker = _marker(accepted_files)
        if accepted_marker is None or accepted_marker[1] != vault_id:
            diagnostics.append(
                SyncDiagnostic("vex-vault.json", "accepted tree has a mismatched vault marker")
            )
        diagnostics.extend(_audit_diagnostics(accepted_files, candidate_files))
    base = _snapshot(vault_id, accepted_files or {}, accepted_links)
    candidate = _snapshot(vault_id, candidate_files, candidate_links)
    diagnostics.extend(_to_diagnostics(base.diagnostics))
    diagnostics.extend(_to_diagnostics(candidate.diagnostics))
    if accepted_files is not None and not base.valid:
        diagnostics.append(
            SyncDiagnostic("", "accepted baseline is invalid; refusing candidate comparison")
        )
    if diagnostics:
        return CandidateValidation(False, accepted_commit, candidate_commit, tuple(diagnostics))
    # Revalidate with the accepted snapshot so existing IDs cannot change type or be replaced in place.
    if accepted_files is not None:
        candidate = validate_snapshot(vault_id, candidate_files, baseline=base)
        diagnostics.extend(_to_diagnostics(candidate.diagnostics))
    return CandidateValidation(
        not diagnostics, accepted_commit, candidate_commit, tuple(diagnostics)
    )


def validate_candidate(
    vault_id: str | Vault,
    accepted_commit: str | None,
    candidate_commit: str,
    *,
    actor: str,
    root: str | Path | None = None,
) -> CandidateValidation:
    """Validate a Git object tree against the accepted tree without checking it out."""
    if isinstance(vault_id, Vault):
        vault = vault_id
    elif root is not None:
        root_path = Path(root).expanduser().resolve(strict=True)
        if _text(root_path, "rev-parse", "--is-bare-repository", check=False) == "true":
            vault = Vault(root_path, vault_id)
        else:
            vault = open_vault(root_path)
    else:
        vault = open_vault(Path.cwd())
    expected_id = vault.vault_id if isinstance(vault_id, Vault) else vault_id
    if vault.vault_id != expected_id:
        raise SyncFailure("vault_mismatch", "validator root does not match the requested vault ID")
    if not actor or not actor.strip():
        raise SyncFailure("actor_required", "candidate validation requires an actor")
    candidate_oid = _resolve_commit(vault.root, candidate_commit)
    candidate_files, candidate_links = _tree_files(vault.root, candidate_oid)
    accepted_oid = _resolve_commit(vault.root, accepted_commit) if accepted_commit else None
    if accepted_oid:
        accepted_files, accepted_links = _tree_files(vault.root, accepted_oid)
    else:
        accepted_files, accepted_links = None, ()
    return _validate_trees(
        expected_id,
        accepted_files,
        candidate_files,
        accepted_oid,
        candidate_oid,
        accepted_links,
        candidate_links,
    )


def _branch_ref(root: Path, branch: str) -> str:
    result = _run(root, "check-ref-format", "--branch", branch, check=False)
    if result.returncode:
        raise SyncFailure("invalid_branch", f"invalid branch name: {branch}")
    return f"refs/heads/{branch}"


def _ensure_supported(root: Path, branch: str) -> tuple[str, str]:
    current = _text(root, "symbolic-ref", "--quiet", "--short", "HEAD", check=False)
    if not current:
        raise SyncFailure("detached_head", "sync requires a checked-out branch")
    if current != branch:
        raise SyncFailure(
            "wrong_branch", f"checked out {current!r}; expected configured branch {branch!r}"
        )
    for item in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        if _git_path(root, item).exists():
            raise SyncFailure(
                "unfinished_git_operation", f"finish or abort the active Git operation: {item}"
            )
    head = _text(root, "rev-parse", "--verify", "HEAD^{commit}", check=False)
    if not head:
        raise SyncFailure("unborn_local_branch", "create an initial local commit before syncing")
    return current, head.splitlines()[-1]


def _worktree_status(root: Path) -> list[str]:
    raw = _run(root, "status", "--porcelain=v1", "-z", "--untracked-files=all").stdout
    paths: list[str] = []
    for item in raw.split(b"\0"):
        if not item:
            continue
        path = item[3:].decode("utf-8", "surrogateescape")
        if item[:2] == b"R " or item[:2] == b" C":
            following = next(
                (x for x in raw.split(b"\0") if x and x.decode("utf-8", "ignore") == path), None
            )
            if following:
                paths.append(f"{path} -> {following.decode('utf-8', 'surrogateescape')}")
            else:
                paths.append(path)
        else:
            paths.append(path)
    return sorted(set(paths))


def _configured_remote(root: Path, branch: str, explicit: str | None) -> str | None:
    names = _text(root, "remote").splitlines()
    if explicit is not None:
        if explicit not in names:
            raise SyncFailure("unknown_remote", f"Git remote is not configured: {explicit}")
        return explicit
    tracked = _text(root, "config", "--get", f"branch.{branch}.remote", check=False)
    if tracked and tracked != ".":
        if tracked not in names:
            raise SyncFailure("unknown_remote", f"configured branch remote is missing: {tracked}")
        return tracked
    if len(names) == 1:
        return names[0]
    if not names:
        return None
    raise SyncFailure(
        "remote_required", "choose a remote because this branch has several configured remotes"
    )


def _fetch_tip(root: Path, remote: str, branch: str) -> tuple[str | None, bool]:
    listed = _run(root, "ls-remote", "--heads", remote, f"refs/heads/{branch}", check=False)
    if listed.returncode:
        return None, False
    if not listed.stdout.strip():
        return None, True
    fetched = _run(root, "fetch", "--no-tags", remote, f"refs/heads/{branch}", check=False)
    if fetched.returncode:
        return None, False
    head = _text(root, "rev-parse", "--verify", "FETCH_HEAD^{commit}", check=False)
    return (head.splitlines()[-1] if head else None), True


def _is_ancestor(root: Path, older: str, newer: str) -> bool:
    return _run(root, "merge-base", "--is-ancestor", older, newer, check=False).returncode == 0


def _snapshot_at(vault: Vault, commit: str) -> tuple[Snapshot, dict[str, bytes], set[str]]:
    files, symlinks = _tree_files(vault.root, commit)
    return _snapshot(vault.vault_id, files, symlinks), files, symlinks


def _conflict_root(vault: Vault) -> Path:
    path = _git_path(vault.root, "vex-conflicts")
    path.mkdir(parents=True, exist_ok=True)
    return path


def _create_conflict(
    vault: Vault,
    *,
    base: str,
    local: str,
    incoming: str,
    remote: str,
    branch: str,
    conflicts: Iterable[MergeConflict],
) -> str:
    conflict_id = uuid.uuid4().hex
    conflict_dir = _conflict_root(vault) / conflict_id
    conflict_dir.mkdir(parents=True, exist_ok=False)
    version_trees = [_tree_files(vault.root, commit)[0] for commit in (base, local, incoming)]
    metadata = {
        "conflict_id": conflict_id,
        "vault_id": vault.vault_id,
        "base_commit": base,
        "local_commit": local,
        "incoming_commit": incoming,
        "remote": remote,
        "branch": branch,
        "conflicts": [
            {
                "path": item.path,
                "record_id": item.record_id,
                "fields": list(item.fields),
                "reason": item.reason,
                "revisions": [
                    revision_for(tree[item.path]) if item.path in tree else None
                    for tree in version_trees
                ],
            }
            for item in conflicts
        ],
    }
    (conflict_dir / "bundle.json").write_text(
        json.dumps(metadata, sort_keys=True, indent=2) + "\n", encoding="utf-8"
    )
    for name, commit in (("base", base), ("local", local), ("incoming", incoming)):
        _run(vault.root, "update-ref", f"refs/vex/conflicts/{conflict_id}/{name}", commit)
    return conflict_id


def inspect_conflict(vault: Vault, conflict_id: str) -> ConflictInspection:
    """Return full competing versions only when the caller explicitly inspects a bundle."""
    if not conflict_id or "/" in conflict_id or ".." in conflict_id:
        raise SyncFailure("invalid_conflict_id", "conflict ID must be an opaque local key")
    path = _conflict_root(vault) / conflict_id / "bundle.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SyncFailure("conflict_not_found", f"cannot read conflict bundle: {exc}") from exc
    if data.get("vault_id") != vault.vault_id:
        raise SyncFailure("vault_mismatch", "conflict bundle belongs to another vault")
    entries: list[ConflictEntry] = []
    for item in data["conflicts"]:
        path_name = item["path"]
        versions = []
        revisions = item.get("revisions", [None, None, None])
        for commit, revision in zip(
            (data["base_commit"], data["local_commit"], data["incoming_commit"]), revisions
        ):
            tree, _ = _tree_files(vault.root, commit)
            versions.append(ConflictVersion(commit, tree.get(path_name), revision))
        entries.append(
            ConflictEntry(
                path_name,
                item.get("record_id"),
                tuple(item.get("fields", [])),
                item["reason"],
                *versions,
            )
        )
    return ConflictInspection(
        conflict_id,
        data["base_commit"],
        data["local_commit"],
        data["incoming_commit"],
        data["remote"],
        data["branch"],
        tuple(entries),
    )


def _unmerged_paths(root: Path) -> list[str]:
    raw = _run(root, "ls-files", "--unmerged", "-z").stdout
    result = set()
    for item in raw.split(b"\0"):
        if item:
            _, raw_path = item.split(b"\t", 1)
            result.add(raw_path.decode("utf-8", "surrogateescape"))
    return sorted(result)


def _write_candidate_records(
    root: Path, records: Iterable[MergedRecord], tree_files: Mapping[str, bytes]
) -> None:
    for path in tree_files:
        if _managed_path(path):
            (root / path).unlink(missing_ok=True)
    for item in records:
        target = root / item.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(item.data)


def _candidate_validation(
    vault: Vault, accepted: str, candidate_files: Mapping[str, bytes], candidate_id: str
) -> CandidateValidation:
    accepted_files, accepted_links = _tree_files(vault.root, accepted)
    return _validate_trees(
        vault.vault_id, accepted_files, candidate_files, accepted, candidate_id, accepted_links
    )


def _build_merge_candidate(
    vault: Vault,
    local: str,
    incoming: str,
    base: str,
    remote: str,
    branch: str,
    resolutions: Mapping[str, bytes | None] | None = None,
) -> tuple[str | None, tuple[MergeConflict, ...], tuple[SyncDiagnostic, ...]]:
    base_snapshot, base_files, base_links = _snapshot_at(vault, base)
    local_snapshot, local_files, local_links = _snapshot_at(vault, local)
    incoming_snapshot, incoming_files, incoming_links = _snapshot_at(vault, incoming)
    for label, files, snapshot in (
        ("base", base_files, base_snapshot),
        ("local", local_files, local_snapshot),
        ("incoming", incoming_files, incoming_snapshot),
    ):
        marker = _marker(files)
        if marker is None or marker[1] != vault.vault_id:
            return (
                None,
                (),
                (
                    SyncDiagnostic(
                        "vex-vault.json", f"{label} commit has a mismatched vault marker"
                    ),
                ),
            )
    for label, snapshot in (
        ("base", base_snapshot),
        ("local", local_snapshot),
        ("incoming", incoming_snapshot),
    ):
        if not snapshot.valid:
            return (
                None,
                (),
                tuple(
                    SyncDiagnostic(
                        i.source_file or "", f"{label}: {i.message}", ".".join(map(str, i.path))
                    )
                    for i in snapshot.diagnostics
                ),
            )
    for label, files in (("local", local_files), ("incoming", incoming_files)):
        checked = validate_snapshot(vault.vault_id, files, baseline=base_snapshot)
        if not checked.valid:
            return (
                None,
                (),
                tuple(
                    SyncDiagnostic(
                        i.source_file or "", f"{label}: {i.message}", ".".join(map(str, i.path))
                    )
                    for i in checked.diagnostics
                ),
            )
    merged = semantic_merge(base_snapshot, local_snapshot, incoming_snapshot)
    tmp = tempfile.mkdtemp(prefix="vex-sync-worktree-")
    shutil.rmtree(tmp)
    try:
        _run(vault.root, "worktree", "add", "--quiet", "--detach", tmp, local)
        _run(
            Path(tmp),
            "merge",
            "--no-commit",
            "--no-ff",
            "--no-edit",
            incoming,
            check=False,
            env={"GIT_MERGE_AUTOEDIT": "no"},
        )
        unmerged = _unmerged_paths(Path(tmp))
        ancillary = [path for path in unmerged if not _managed_path(path)]
        conflicts = list(merged.conflicts)
        conflicts.extend(
            MergeConflict(path, None, (), "Git could not merge this ancillary file")
            for path in ancillary
        )
        if resolutions is None and conflicts:
            return None, tuple(_dedupe_conflicts(conflicts)), ()
        if resolutions is not None:
            unresolved = sorted({c.path for c in conflicts} - set(resolutions))
            if unresolved:
                return (
                    None,
                    tuple(_dedupe_conflicts(conflicts)),
                    tuple(
                        SyncDiagnostic(
                            path,
                            "resolution directory must contain this path or an explicit .delete marker",
                        )
                        for path in unresolved
                    ),
                )
        _write_candidate_records(
            Path(tmp), merged.records, _managed_file_subset(local_files, incoming_files, base_files)
        )
        if resolutions:
            for path, content in resolutions.items():
                target = Path(tmp) / path
                if content is None:
                    target.unlink(missing_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
        _run(Path(tmp), "add", "-A")
        remaining = _unmerged_paths(Path(tmp))
        if remaining:
            bad = tuple(
                MergeConflict(path, None, (), "unresolved Git index conflict") for path in remaining
            )
            return None, bad, ()
        tree = _text(Path(tmp), "write-tree")
        message = f"Merge vault {vault.vault_id}: {incoming[:12]} into {local[:12]}\n"
        candidate = (
            _run(
                Path(tmp),
                "commit-tree",
                tree,
                "-p",
                local,
                "-p",
                incoming,
                input_bytes=message.encode("utf-8"),
            )
            .stdout.decode()
            .strip()
        )
        candidate_files, candidate_links = _tree_files(vault.root, candidate)
        result = _validate_trees(
            vault.vault_id,
            incoming_files,
            candidate_files,
            incoming,
            candidate,
            incoming_links,
            candidate_links,
        )
        if not result.valid:
            return None, (), result.diagnostics
        _run(vault.root, "update-ref", f"refs/vex/candidates/{candidate}", candidate)
        return candidate, (), ()
    except SyncFailure:
        raise
    except Exception as exc:
        raise SyncFailure("merge_failed", str(exc)) from exc
    finally:
        _run(vault.root, "worktree", "remove", "--force", tmp, check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def _managed_file_subset(*trees: Mapping[str, bytes]) -> dict[str, bytes]:
    paths = set().union(*(set(tree) for tree in trees))
    return {path: b"" for path in paths if _managed_path(path)}


def _dedupe_conflicts(items: Iterable[MergeConflict]) -> list[MergeConflict]:
    unique: dict[tuple[str, str | None, tuple[str, ...], str], MergeConflict] = {}
    for item in items:
        unique[(item.path, item.record_id, item.fields, item.reason)] = item
    return list(unique.values())


def _lock(vault: Vault | Path):
    root = vault.root if isinstance(vault, Vault) else vault
    path = _git_path(root, "vex-write.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.open("a+b")


def _push(
    vault: Vault,
    remote: str,
    branch: str,
    candidate: str,
    expected_remote: str | None,
    local_head: str,
    conflict_id: str | None = None,
) -> SyncResult:
    pushed = _run(
        vault.root,
        "push",
        "--porcelain",
        remote,
        f"{candidate}:refs/heads/{branch}",
        check=False,
    )
    if pushed.returncode == 0:
        return SyncResult("synced", candidate, candidate, candidate, conflict_id)
    observed, reachable = _fetch_tip(vault.root, remote, branch)
    if not reachable:
        return SyncResult(
            "remote_unavailable",
            local_head,
            expected_remote,
            candidate,
            conflict_id,
            (SyncDiagnostic("", pushed.stderr.decode("utf-8", "replace").strip()),),
        )
    if observed == candidate:
        return SyncResult("synced", candidate, candidate, candidate, conflict_id)
    if observed != expected_remote:
        return SyncResult(
            "remote_advanced",
            local_head,
            observed,
            candidate,
            conflict_id,
            (SyncDiagnostic("", "remote branch advanced; local candidate is retained"),),
        )
    message = (
        pushed.stderr.decode("utf-8", "replace").strip()
        or "remote acceptance hook rejected the candidate"
    )
    return SyncResult(
        "invalid_candidate",
        local_head,
        observed,
        candidate,
        conflict_id,
        (SyncDiagnostic("", message),),
    )


def _install_candidate(vault: Vault, branch: str, expected_head: str, candidate: str) -> None:
    current = _text(vault.root, "rev-parse", "HEAD^{commit}")
    if current != expected_head:
        raise SyncFailure("local_advanced", "local branch changed while validating the candidate")
    dirty = _worktree_status(vault.root)
    if dirty:
        raise SyncFailure(
            "dirty_worktree", "worktree changed during candidate validation: " + ", ".join(dirty)
        )
    current_tracked = set(
        _run(vault.root, "ls-tree", "-r", "--name-only", "-z", "HEAD")
        .stdout.decode("utf-8", "surrogateescape")
        .split("\0")
    )
    candidate_files, candidate_links = _tree_files(vault.root, candidate)
    for path in set(candidate_files) | candidate_links:
        if path in current_tracked:
            continue
        target = vault.root / path
        if not (target.exists() or target.is_symlink()):
            continue
        ignored = _run(vault.root, "check-ignore", "-q", "--", path, check=False)
        if ignored.returncode == 0:
            raise SyncFailure(
                "ignored_path_collision", f"ignored local path blocks candidate checkout: {path}"
            )
    result = _run(vault.root, "merge", "--ff-only", candidate, check=False)
    if result.returncode:
        raise SyncFailure("install_failed", result.stderr.decode("utf-8", "replace").strip())


def sync(vault: Vault, remote: str | None, branch: str) -> SyncResult:
    """Fetch, validate, merge and publish without stashing or discarding local files."""
    if not branch or branch.startswith("-"):
        raise SyncFailure("invalid_branch", "branch must be a configured branch name")
    _branch_ref(vault.root, branch)
    # This resolves any L01 write journal before locking the checkout for synchronization.
    from vex.vault import load_snapshot

    load_snapshot(vault)
    with _lock(vault) as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        _, local_head = _ensure_supported(vault.root, branch)
        dirty = _worktree_status(vault.root)
        if dirty:
            return SyncResult(
                "dirty_worktree",
                local_head,
                None,
                diagnostics=tuple(
                    SyncDiagnostic(path, "commit or discard explicitly before syncing")
                    for path in dirty
                ),
            )
        selected = _configured_remote(vault.root, branch, remote)
        if selected is None:
            return SyncResult("local_only", local_head, None)
        remote_head, reachable = _fetch_tip(vault.root, selected, branch)
        if not reachable:
            return SyncResult(
                "remote_unavailable",
                local_head,
                None,
                (SyncDiagnostic("", f"could not fetch {selected}/{branch}"),),
            )
        if remote_head is None:
            validation = validate_candidate(vault, None, local_head, actor=_actor(vault.root))
            if not validation.valid:
                return SyncResult(
                    "invalid_candidate",
                    local_head,
                    None,
                    local_head,
                    diagnostics=validation.diagnostics,
                )
            return _push(vault, selected, branch, local_head, None, local_head)
        if local_head == remote_head:
            return SyncResult("up_to_date", local_head, remote_head)
        if _is_ancestor(vault.root, local_head, remote_head):
            validation = validate_candidate(
                vault, local_head, remote_head, actor=_actor(vault.root)
            )
            if not validation.valid:
                return SyncResult(
                    "invalid_candidate",
                    local_head,
                    remote_head,
                    remote_head,
                    diagnostics=validation.diagnostics,
                )
            try:
                _install_candidate(vault, branch, local_head, remote_head)
            except SyncFailure as exc:
                if exc.code in {"dirty_worktree", "ignored_path_collision"}:
                    return SyncResult(
                        "dirty_worktree",
                        local_head,
                        remote_head,
                        diagnostics=(SyncDiagnostic("", str(exc)),),
                    )
                raise
            return SyncResult("synced", remote_head, remote_head, remote_head)
        if _is_ancestor(vault.root, remote_head, local_head):
            validation = validate_candidate(
                vault, remote_head, local_head, actor=_actor(vault.root)
            )
            if not validation.valid:
                return SyncResult(
                    "invalid_candidate",
                    local_head,
                    remote_head,
                    local_head,
                    diagnostics=validation.diagnostics,
                )
            return _push(vault, selected, branch, local_head, remote_head, local_head)
        base_result = _run(vault.root, "merge-base", local_head, remote_head, check=False)
        if base_result.returncode:
            raise SyncFailure(
                "unrelated_history", "local and remote branches have no usable merge base"
            )
        if _text(vault.root, "rev-parse", "--is-shallow-repository") == "true":
            raise SyncFailure(
                "shallow_history", "divergent synchronization requires complete Git history"
            )
        base = base_result.stdout.decode().strip()
        candidate, conflicts, diagnostics = _build_merge_candidate(
            vault, local_head, remote_head, base, selected, branch
        )
        if diagnostics:
            return SyncResult("invalid_candidate", local_head, remote_head, diagnostics=diagnostics)
        if conflicts:
            conflict_id = _create_conflict(
                vault,
                base=base,
                local=local_head,
                incoming=remote_head,
                remote=selected,
                branch=branch,
                conflicts=conflicts,
            )
            return SyncResult(
                "conflict",
                local_head,
                remote_head,
                conflict_id=conflict_id,
                diagnostics=tuple(
                    SyncDiagnostic(item.path, item.reason, ",".join(item.fields) or None)
                    for item in conflicts
                ),
            )
        assert candidate is not None
        try:
            _install_candidate(vault, branch, local_head, candidate)
        except SyncFailure as exc:
            if exc.code in {"dirty_worktree", "ignored_path_collision"}:
                return SyncResult(
                    "dirty_worktree",
                    local_head,
                    remote_head,
                    candidate,
                    diagnostics=(SyncDiagnostic("", str(exc)),),
                )
            raise
        return _push(vault, selected, branch, candidate, remote_head, candidate)


def receive_sync(vault: Vault, remote: str | None, branch: str) -> SyncResult:
    """Fetch and fast-forward only; never publish local commits or merge."""
    if not branch or branch.startswith("-"):
        raise SyncFailure("invalid_branch", "branch must be a configured branch name")
    _branch_ref(vault.root, branch)
    # This resolves any L01 write journal before locking the checkout for synchronization.
    from vex.vault import load_snapshot

    load_snapshot(vault)
    with _lock(vault) as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        _, local_head = _ensure_supported(vault.root, branch)
        dirty = _worktree_status(vault.root)
        if dirty:
            return SyncResult(
                "dirty_worktree",
                local_head,
                None,
                diagnostics=tuple(
                    SyncDiagnostic(path, "commit or discard explicitly before syncing")
                    for path in dirty
                ),
            )
        selected = _configured_remote(vault.root, branch, remote)
        if selected is None:
            return SyncResult("local_only", local_head, None)
        remote_head, reachable = _fetch_tip(vault.root, selected, branch)
        if not reachable:
            return SyncResult(
                "remote_unavailable",
                local_head,
                None,
                diagnostics=(SyncDiagnostic("", f"could not fetch {selected}/{branch}"),),
            )
        if remote_head is None:
            return SyncResult(
                "receive_refused",
                local_head,
                None,
                diagnostics=(
                    SyncDiagnostic(
                        "", f"remote branch {selected}/{branch} does not exist; nothing to receive"
                    ),
                ),
            )
        if local_head == remote_head:
            return SyncResult("up_to_date", local_head, remote_head)
        if _is_ancestor(vault.root, local_head, remote_head):
            validation = validate_candidate(
                vault, local_head, remote_head, actor=_actor(vault.root)
            )
            if not validation.valid:
                return SyncResult(
                    "invalid_candidate",
                    local_head,
                    remote_head,
                    remote_head,
                    diagnostics=validation.diagnostics,
                )
            try:
                _install_candidate(vault, branch, local_head, remote_head)
            except SyncFailure as exc:
                if exc.code in {"dirty_worktree", "ignored_path_collision"}:
                    return SyncResult(
                        "dirty_worktree",
                        local_head,
                        remote_head,
                        diagnostics=(SyncDiagnostic("", str(exc)),),
                    )
                raise
            return SyncResult("synced", remote_head, remote_head, remote_head)
        if _is_ancestor(vault.root, remote_head, local_head):
            count = _text(vault.root, "rev-list", "--count", f"{remote_head}..{local_head}")
            return SyncResult(
                "receive_refused",
                local_head,
                remote_head,
                local_head,
                diagnostics=(
                    SyncDiagnostic(
                        "",
                        f"local branch has {count} unpublished commit(s); "
                        "receive-only sync does not publish",
                    ),
                ),
            )
        return SyncResult(
            "receive_refused",
            local_head,
            remote_head,
            diagnostics=(
                SyncDiagnostic(
                    "",
                    "local and remote branches have diverged; "
                    "run combined vex sync to stage the merge or conflict",
                ),
            ),
        )


def _actor(root: Path) -> str:
    return (
        os.environ.get("VEX_SYNC_ACTOR")
        or _text(root, "config", "--get", "vex.actor", check=False)
        or "local"
    )


def _read_resolutions(
    directory: str | Path, conflicts: Iterable[MergeConflict]
) -> dict[str, bytes | None]:
    root = Path(directory).resolve(strict=True)
    if not root.is_dir():
        raise SyncFailure("invalid_resolution_directory", "resolution path must be a directory")
    result: dict[str, bytes | None] = {}
    for path in sorted({item.path for item in conflicts}):
        relative = PurePosixPath(path)
        if relative.is_absolute() or ".." in relative.parts:
            raise SyncFailure("invalid_conflict_bundle", f"unsafe conflict path: {path}")
        target = root.joinpath(*relative.parts)
        if not target.resolve().is_relative_to(root):
            raise SyncFailure(
                "unsafe_resolution_path", f"resolution path escapes its directory: {relative}"
            )
        deleted = Path(str(target) + ".delete")
        if target.is_file() and not target.is_symlink():
            result[path] = target.read_bytes()
        elif deleted.is_file() and not deleted.is_symlink():
            result[path] = None
        else:
            raise SyncFailure(
                "incomplete_resolution", f"provide resolved bytes or {relative}.delete"
            )
    return result


def resolve_conflict(
    vault: Vault, conflict_id: str, resolution_directory: str | Path
) -> SyncResult:
    """Apply explicit path resolutions after confirming both bundle heads are still current."""
    inspection = inspect_conflict(vault, conflict_id)
    metadata_path = _conflict_root(vault) / conflict_id / "bundle.json"
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    with _lock(vault.root) as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        branch = metadata["branch"]
        _, current = _ensure_supported(vault.root, branch)
        if current != inspection.local_commit:
            return SyncResult(
                "remote_advanced",
                current,
                None,
                diagnostics=(SyncDiagnostic("", "local head changed; conflict bundle is stale"),),
            )
        remote_head, reachable = _fetch_tip(vault.root, metadata["remote"], branch)
        if not reachable:
            return SyncResult("remote_unavailable", current, remote_head, conflict_id=conflict_id)
        if remote_head != inspection.incoming_commit:
            return SyncResult(
                "remote_advanced",
                current,
                remote_head,
                conflict_id=conflict_id,
                diagnostics=(SyncDiagnostic("", "remote head changed; conflict bundle is stale"),),
            )
        base, incoming = inspection.base_commit, inspection.incoming_commit
        _, files_local, _ = _snapshot_at(vault, inspection.local_commit)
        _, files_incoming, _ = _snapshot_at(vault, incoming)
        _, files_base, _ = _snapshot_at(vault, base)
        from .merge import MergeConflict

        conflicts = [
            MergeConflict(item.path, item.record_id, item.fields, item.reason)
            for item in inspection.entries
        ]
        resolutions = _read_resolutions(resolution_directory, conflicts)
        candidate, remaining, diagnostics = _build_merge_candidate(
            vault, inspection.local_commit, incoming, base, metadata["remote"], branch, resolutions
        )
        if diagnostics:
            return SyncResult(
                "invalid_candidate",
                current,
                incoming,
                conflict_id=conflict_id,
                diagnostics=diagnostics,
            )
        if remaining:
            return SyncResult(
                "conflict",
                current,
                incoming,
                conflict_id=conflict_id,
                diagnostics=tuple(SyncDiagnostic(c.path, c.reason) for c in remaining),
            )
        assert candidate is not None
        _install_candidate(vault, branch, current, candidate)
        return _push(
            vault,
            metadata["remote"],
            branch,
            candidate,
            incoming,
            candidate,
            conflict_id,
        )


def install_bare_repo_gate(
    bare_repository: str | Path,
    *,
    vault_id: str,
    branch: str = "main",
    authorized_actor: str,
) -> Path:
    """Install a test-remote pre-receive gate; actor policy stays outside the candidate tree."""
    repo = Path(bare_repository).resolve(strict=True)
    bare = _text(repo, "rev-parse", "--is-bare-repository") == "true"
    if not bare:
        raise SyncFailure(
            "not_bare_repository", "pre-receive test gate requires a bare Git repository"
        )
    if not authorized_actor:
        raise SyncFailure("actor_required", "the test gate requires an authorized actor")
    hooks = Path(_text(repo, "rev-parse", "--git-path", "hooks"))
    if not hooks.is_absolute():
        hooks = (repo / hooks).resolve()
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "pre-receive"
    source_root = Path(__file__).resolve().parents[2]
    python_code = (
        f"import sys; sys.path.insert(0, {str(source_root)!r}); "
        "from vex.sync.hooks import run_pre_receive; "
        f"raise SystemExit(run_pre_receive({str(repo)!r}, {vault_id!r}, {branch!r}, {authorized_actor!r}))"
    )
    script = f"#!/bin/sh\nexec {shlex.quote(sys.executable)} -c {shlex.quote(python_code)}\n"
    hook.write_text(script, encoding="utf-8")
    hook.chmod(0o755)
    return hook
