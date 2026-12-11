"""Operator-level offline integration across migration, CLI, search and Git sync."""

from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from vex.sync import install_bare_repo_gate

ACTOR = "g01-test-operator"
VAULT_ID = "vault_g01_offline"
ROOT = Path(__file__).parents[2]
LEGACY = Path(__file__).parents[1] / "fixtures" / "offline_foundation" / "legacy"
VEX = Path(sys.executable).parent / "vex"


def _run(command: list[str], *, cwd: Path | None = None, env: dict[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)


def _git(root: Path, env: dict[str, str], *args: str, check: bool = True) -> str:
    result = _run(["git", "-C", str(root), *args], env=env)
    if check and result.returncode:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout.strip()


def _commit(root: Path, env: dict[str, str], message: str) -> str:
    _git(root, env, "add", "-A")
    _git(root, env, "commit", "-m", message)
    return _git(root, env, "rev-parse", "HEAD")


def _is_ancestor(root: Path, env: dict[str, str], older: str, newer: str) -> bool:
    return _run(
        ["git", "-C", str(root), "merge-base", "--is-ancestor", older, newer], env=env
    ).returncode == 0


def _cli(root: Path, env: dict[str, str], *args: str) -> tuple[int, dict]:
    result = _run([str(VEX), "--vault", str(root), "--json", *args], cwd=root, env=env)
    assert result.stdout.strip(), f"vex {' '.join(args)} emitted no JSON: {result.stderr}"
    return result.returncode, json.loads(result.stdout)


def _note_path(root: Path, env: dict[str, str], record_id: str) -> Path:
    code, result = _cli(root, env, "get", record_id)
    assert code == 0, result
    return root / result["result"]["path"]


def test_offline_foundation_operator_workflow(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Prove the credential-free workflow on real scratch vaults, Git and LanceDB."""
    assert VEX.is_file(), "run the gate with the installed vex entry point (uv sync --locked)"
    home = tmp_path / "git-home"
    home.mkdir()
    state = tmp_path / "machine-state"
    env = {
        **os.environ,
        "HOME": str(home),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_TERMINAL_PROMPT": "0",
        "VEX_STATE_DIR": str(state),
        "VEX_SYNC_ACTOR": ACTOR,
        "PYTHONPATH": str(ROOT / "src"),
    }
    monkeypatch.setenv("VEX_STATE_DIR", str(state))
    seed = tmp_path / "seed"
    manifest_path = tmp_path / "approved-import.json"
    init = _run([str(VEX), "--json", "init", str(seed), "--vault-id", VAULT_ID], env=env)
    assert init.returncode == 0, init.stderr
    assert json.loads(init.stdout)["result"]["vault_id"] == VAULT_ID

    plan = _run(
        [sys.executable, "-m", "vex.migration", "plan", "--source", str(LEGACY),
         "--vault", str(seed), "--manifest", str(manifest_path), "--default-owner", "owner_g01"],
        cwd=ROOT, env=env,
    )
    assert plan.returncode == 0, plan.stderr
    assert json.loads(plan.stdout)["blocking_issues"] == 0
    manifest = json.loads(manifest_path.read_text())
    assert {row["id"] for row in manifest["records"]} >= {
        "org_gate_capital", "deal_gate_atlas", "opp_gate_buyer"
    }

    apply_cmd = [sys.executable, "-m", "vex.migration", "apply", "--source", str(LEGACY),
                 "--vault", str(seed), "--manifest", str(manifest_path), "--actor-id", ACTOR]
    first = _run(apply_cmd, cwd=ROOT, env=env)
    second = _run(apply_cmd, cwd=ROOT, env=env)
    assert first.returncode == second.returncode == 0, (first.stderr, second.stderr)
    first_receipt, second_receipt = json.loads(first.stdout), json.loads(second.stdout)
    assert first_receipt == second_receipt
    # The importer retry returns its original receipt and leaves the imported bytes untouched.
    assert sorted(p.relative_to(seed).as_posix() for p in seed.rglob("*.md"))
    imported_before = {p.relative_to(seed).as_posix(): p.read_bytes() for p in seed.rglob("*.md")}
    fresh_manifest = tmp_path / "fresh-plan.json"
    fresh = _run(
        [sys.executable, "-m", "vex.migration", "plan", "--source", str(LEGACY),
         "--vault", str(seed), "--manifest", str(fresh_manifest), "--default-owner", "owner_g01"],
        cwd=ROOT, env=env,
    )
    assert fresh.returncode == 0, fresh.stderr
    assert json.loads(fresh_manifest.read_text())["changes"] == []
    assert {p.relative_to(seed).as_posix(): p.read_bytes() for p in seed.rglob("*.md")} == imported_before

    code, product = _cli(seed, env, "get", "deal_gate_atlas")
    assert code == 0, product
    assert product["result"]["record"]["category"] == "investment_offering"
    assert product["result"]["record"]["availability_status"] == "available"
    code, opportunity = _cli(seed, env, "get", "opp_gate_buyer")
    assert code == 0, opportunity
    assert opportunity["result"]["record"]["organization_id"] == "org_gate_capital"
    assert opportunity["result"]["record"]["product_lines"][0]["product_id"] == "deal_gate_atlas"
    code, validation = _cli(seed, env, "validate")
    assert code == 0 and validation["result"]["valid"], validation

    # Create a gated local bare remote and publish the migrated seed.
    bare = tmp_path / "origin.git"
    _git(seed, env, "init", "--initial-branch=main")
    _git(seed, env, "config", "user.name", "G01 Fixture")
    _git(seed, env, "config", "user.email", "g01@example.test")
    _git(seed, env, "config", "commit.gpgsign", "false")
    _git(seed, env, "branch", "-M", "main")
    _commit(seed, env, "Import synthetic legacy graph")
    bare_init = _run(["git", "init", "--bare", "--initial-branch=main", str(bare)], env=env)
    assert bare_init.returncode == 0, bare_init.stderr
    install_bare_repo_gate(bare, vault_id=VAULT_ID, branch="main", authorized_actor=ACTOR)
    receiver = tmp_path / "receive-pack.sh"
    receiver.write_text(f"#!/bin/sh\nVEX_SYNC_ACTOR={shlex.quote(ACTOR)} exec git-receive-pack \"$@\"\n")
    receiver.chmod(0o755)
    _git(seed, env, "remote", "add", "origin", str(bare))
    _git(seed, env, "config", "remote.origin.receivepack", str(receiver))
    _git(seed, env, "push", "-u", "origin", "main")
    clone_a, clone_b = tmp_path / "clone-a", tmp_path / "clone-b"
    for clone in (clone_a, clone_b):
        cloned = _run(["git", "clone", str(bare), str(clone)], env=env)
        assert cloned.returncode == 0, cloned.stderr
        _git(clone, env, "config", "user.name", "G01 Fixture")
        _git(clone, env, "config", "user.email", "g01@example.test")
        _git(clone, env, "config", "commit.gpgsign", "false")
        _git(clone, env, "config", "remote.origin.receivepack", str(receiver))

    seed_head = _git(clone_a, env, "rev-parse", "HEAD")
    unavailable = tmp_path / "origin-offline.git"
    bare.rename(unavailable)
    # Editor-style body save in A, revision-checked CLI write in B, all while disconnected.
    a_note = _note_path(clone_a, env, "opp_gate_buyer")
    a_note.write_bytes(a_note.read_bytes() + b"\n# Offline operator note\n\nquartz-g01-body-citation\n")
    code, a_get = _cli(clone_a, env, "get", "opp_gate_buyer")
    assert code == 0 and "quartz-g01-body-citation" in a_get["result"]["body"]
    code, a_validation = _cli(clone_a, env, "validate")
    assert code == 0 and a_validation["result"]["valid"], a_validation
    code, a_search = _cli(clone_a, env, "search", "quartz-g01-body-citation")
    assert code == 0 and a_search["result"]["results"], a_search
    a_hit = a_search["result"]["results"][0]
    citation = a_hit["citation"]
    a_bytes = a_note.read_bytes()
    assert citation["vault_id"] == VAULT_ID
    assert citation["record_id"] == "opp_gate_buyer"
    assert citation["relative_path"] == a_note.relative_to(clone_a).as_posix()
    assert citation["heading_path"] == ["Offline operator note"]
    assert a_bytes.splitlines()[citation["start_line"] - 1 : citation["end_line"]] == [b"quartz-g01-body-citation"]
    assert citation["revision"] == "sha256:" + hashlib.sha256(a_bytes).hexdigest()
    assert "quartz-g01-body-citation" not in _cli(clone_b, env, "get", "opp_gate_buyer")[1]["result"]["body"]

    code, b_get = _cli(clone_b, env, "get", "org_gate_capital")
    assert code == 0, b_get
    domain_request = {
        "command_version": 1, "operation": "update_record", "vault_id": VAULT_ID,
        "operation_id": "g01-update-org-domain", "payload": {
            "record_id": "org_gate_capital",
            "expected_revision": b_get["result"]["revision"],
            "field_changes": {"domain": "offline.gate-capital.example"},
        },
    }
    update_file = tmp_path / "update-org.json"
    update_file.write_text(json.dumps(domain_request))
    code, updated = _cli(clone_b, env, "execute", str(update_file))
    assert code == 0, updated
    stale_file = tmp_path / "stale-update.json"
    stale_file.write_text(json.dumps({**domain_request, "operation_id": "g01-stale-org-domain"}))
    stale_bytes = _note_path(clone_b, env, "org_gate_capital").read_bytes()
    stale_code, stale = _cli(clone_b, env, "execute", str(stale_file))
    assert stale_code == 4 and stale.get("code") == "stale_revision", stale
    assert _note_path(clone_b, env, "org_gate_capital").read_bytes() == stale_bytes
    for clone in (clone_a, clone_b):
        assert _cli(clone, env, "list")[0] == 0
        assert _cli(clone, env, "validate")[1]["result"]["valid"]
    assert _cli(clone_b, env, "search", "offline.gate-capital.example")[0] == 0
    a_head = _commit(clone_a, env, "Save offline editor body")
    b_head = _commit(clone_b, env, "Save offline typed update")
    assert a_head != b_head and _git(clone_a, env, "rev-parse", "HEAD") != seed_head
    unavailable.rename(bare)

    # Sync refuses dirty worktrees without touching the draft, staging index or HEAD.
    draft = clone_a / "Notes" / "g01-uncommitted-draft.md"
    draft.parent.mkdir(parents=True, exist_ok=True)
    draft.write_bytes(b"operator-owned draft\n")
    head_before = _git(clone_a, env, "rev-parse", "HEAD")
    index_before = _git(clone_a, env, "write-tree")
    draft_before = draft.read_bytes()
    dirty_code, dirty = _cli(clone_a, env, "sync", "--remote", "origin", "--branch", "main")
    assert dirty_code == 4 and dirty["result"]["status"] == "dirty_worktree", dirty
    assert draft.read_bytes() == draft_before
    assert _git(clone_a, env, "write-tree") == index_before
    assert _git(clone_a, env, "rev-parse", "HEAD") == head_before
    draft.unlink()
    for clone in (clone_a, clone_b):
        sync_code, sync_result = _cli(clone, env, "sync", "--remote", "origin", "--branch", "main")
        assert sync_code == 0, sync_result
    sync_code, sync_result = _cli(clone_a, env, "sync", "--remote", "origin", "--branch", "main")
    assert sync_code == 0, sync_result
    merged_head = _git(clone_a, env, "rev-parse", "HEAD")
    assert _is_ancestor(clone_a, env, a_head, merged_head)
    assert _is_ancestor(clone_a, env, b_head, merged_head)
    assert _git(clone_a, env, "rev-list", "--parents", "-n", "1", merged_head).count(" ") >= 2
    assert _git(bare, env, "rev-parse", "refs/heads/main") == merged_head
    assert "offline.gate-capital.example" in _cli(clone_a, env, "get", "org_gate_capital")[1]["result"]["record"]["domain"]
    assert "quartz-g01-body-citation" in _cli(clone_b, env, "search", "quartz-g01-body-citation")[1]["result"]["results"][0]["excerpt"]

    # Competing frontmatter edits preserve both sides for a reviewed resolution.
    opp_a, opp_b = _note_path(clone_a, env, "opp_gate_buyer"), _note_path(clone_b, env, "opp_gate_buyer")
    base_stage = b"stage: discovery"
    assert base_stage in opp_a.read_bytes() and base_stage in opp_b.read_bytes()
    opp_a.write_bytes(opp_a.read_bytes().replace(base_stage, b"stage: qualified"))
    a_conflict_head = _commit(clone_a, env, "Qualify buyer opportunity")
    opp_b.write_bytes(opp_b.read_bytes().replace(base_stage, b"stage: proposal"))
    b_conflict_head = _commit(clone_b, env, "Move buyer opportunity to proposal")
    assert _cli(clone_a, env, "sync", "--remote", "origin", "--branch", "main")[0] == 0
    conflict_code, conflict_result = _cli(clone_b, env, "sync", "--remote", "origin", "--branch", "main")
    assert conflict_code == 4 and conflict_result["result"]["status"] == "conflict", conflict_result
    conflict_id = conflict_result["result"]["conflict_id"]
    assert _git(clone_b, env, "rev-parse", "HEAD") == b_conflict_head
    show_code, detail = _cli(clone_b, env, "conflict", "show", conflict_id)
    assert show_code == 0, detail
    entry = next(item for item in detail["result"]["entries"] if item["record_id"] == "opp_gate_buyer")
    assert "stage" in entry["fields"]
    assert "stage: discovery" in entry["base"]["content"]
    assert "stage: proposal" in entry["local"]["content"]
    assert "stage: qualified" in entry["incoming"]["content"]
    assert _git(bare, env, "rev-parse", "refs/heads/main") == a_conflict_head
    resolution = tmp_path / "resolution"
    resolved_path = resolution / entry["path"]
    resolved_path.parent.mkdir(parents=True)
    resolved_path.write_bytes(opp_b.read_bytes().replace(b"stage: proposal", b"stage: negotiation"))
    resolve_code, resolved = _cli(clone_b, env, "conflict", "resolve", conflict_id, "--from", str(resolution))
    assert resolve_code == 0, resolved
    for clone in (clone_a, clone_b):
        code, valid = _cli(clone, env, "validate")
        assert code == 0 and valid["result"]["valid"], valid
        sync_code, sync_result = _cli(clone, env, "sync", "--remote", "origin", "--branch", "main")
        assert sync_code == 0, sync_result
        assert "negotiation" in _cli(clone, env, "get", "opp_gate_buyer")[1]["result"]["record"]["stage"]
    accepted_head = _git(bare, env, "rev-parse", "refs/heads/main")
    for head in (a_conflict_head, b_conflict_head):
        assert _is_ancestor(clone_b, env, head, accepted_head)

    # Ordinary Git push at the receive hook rejects a schema-valid dangling relationship.
    rejected_clone = tmp_path / "invalid-candidate"
    result = _run(["git", "clone", str(bare), str(rejected_clone)], env=env)
    assert result.returncode == 0, result.stderr
    _git(rejected_clone, env, "config", "user.name", "G01 Fixture")
    _git(rejected_clone, env, "config", "user.email", "g01@example.test")
    _git(rejected_clone, env, "config", "remote.origin.receivepack", str(receiver))
    invalid = rejected_clone / "Notes" / "dangling.md"
    invalid.parent.mkdir(parents=True, exist_ok=True)
    invalid.write_text(
        "---\nschema_version: 1\nid: note_g01_dangling\ntype: note\ntitle: Dangling\n"
        "owner_id: owner_g01\nprimary_parent_id: missing_record_g01\n---\nSynthetic invalid edge.\n"
    )
    invalid_head = _commit(rejected_clone, env, "Try invalid relationship")
    push = _run(["git", "-C", str(rejected_clone), "push", "origin", "main"], env=env)
    assert push.returncode != 0
    assert _git(bare, env, "rev-parse", "refs/heads/main") == accepted_head
    assert _git(rejected_clone, env, "rev-parse", "HEAD") == invalid_head

    # A fresh checkout rebuilds an equivalent projection and returns the same citations.
    fresh_clone = tmp_path / "fresh-rebuild"
    result = _run(["git", "clone", str(bare), str(fresh_clone)], env=env)
    assert result.returncode == 0, result.stderr
    for query in ("quartz-g01-body-citation", "offline.gate-capital.example"):
        code, original = _cli(clone_a, env, "search", query)
        assert code == 0, original
        code, rebuilt = _cli(fresh_clone, env, "index", "rebuild")
        assert code == 0, rebuilt
        code, fresh = _cli(fresh_clone, env, "search", query)
        assert code == 0, fresh
        left = next(hit["citation"] for hit in original["result"]["results"])
        right = next(hit["citation"] for hit in fresh["result"]["results"])
        for field in ("record_id", "relative_path", "heading_path", "start_line", "end_line", "revision"):
            assert left[field] == right[field], (query, field, left, right)
    tracked = _git(fresh_clone, env, "ls-files").splitlines()
    assert not any("approved-import.json" in path or "lancedb" in path.lower() or "conflict" in path.lower() for path in tracked)
    assert not (fresh_clone / ".vex" / "conflicts").exists()
