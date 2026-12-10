"""Pre-receive entry point for the synthetic bare-repository acceptance gate."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .engine import _is_ancestor, _text, validate_candidate


def run_pre_receive(repo: str, vault_id: str, branch: str, authorized_actor: str) -> int:
    """Validate incoming refs using actor configuration held by the hook installation."""
    root = Path(repo)
    actor = os.environ.get("VEX_SYNC_ACTOR", "")
    if actor != authorized_actor:
        print("Vex gate: unauthorized actor", file=sys.stderr)
        return 1
    accepted_ref = f"refs/heads/{branch}"
    updates = []
    for line in sys.stdin:
        parts = line.strip().split()
        if len(parts) != 3:
            print("Vex gate: malformed pre-receive update", file=sys.stderr)
            return 1
        updates.append((parts[0], parts[1], parts[2]))
    planned_accepted = next((new for _, new, ref in updates if ref == accepted_ref), None)
    for old, new, ref in updates:
        object_format = _text(root, "rev-parse", "--show-object-format", check=False) or "sha1"
        zero = "0" * (64 if object_format == "sha256" else 40)
        if ref == accepted_ref:
            if new == zero:
                print("Vex gate: cannot delete the accepted branch", file=sys.stderr)
                return 1
            if old != zero and not _is_ancestor(root, old, new):
                print("Vex gate: accepted branch updates must be fast-forward", file=sys.stderr)
                return 1
            accepted = None if old == zero else old
        elif ref.startswith("refs/heads/"):
            if planned_accepted and planned_accepted != zero:
                accepted = planned_accepted
            else:
                accepted = _text(
                    root, "rev-parse", "--verify", f"{accepted_ref}^{{commit}}", check=False
                )
                accepted = accepted.splitlines()[-1] if accepted else None
            if new == zero:
                continue
        else:
            continue
        validation = validate_candidate(vault_id, accepted, new, actor=actor, root=root)
        if not validation.valid:
            for issue in validation.diagnostics:
                coordinate = f"{issue.path}: " if issue.path else ""
                print(f"Vex gate: {coordinate}{issue.message}", file=sys.stderr)
            return 1
    return 0
