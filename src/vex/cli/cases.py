"""Installed ``vex case`` commands over the CS02 support-operations service.

Every mutating subcommand reads one typed request file, validates it with the published CS02
contract, and runs a single vault batch. Denials map to the installed CLI exit codes.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from vex.support.case_contract import validate_case_operation
from vex.support.case_operations import CaseOperationsService
from vex.vault import VaultFailure

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_INVALID = 2
EXIT_NOT_FOUND = 3
EXIT_CONFLICT = 4
EXIT_FORBIDDEN = 5

# Subcommand -> request operation discriminator.
ACTION_OPERATIONS = {
    "open": "open",
    "assign": "assign",
    "classify": "classify",
    "contact": "log_contact",
    "wait": "wait",
    "resume": "resume",
    "link": "link_external",
    "restore": "record_restoration",
    "resolve": "resolve",
    "close": "close",
    "reopen": "reopen",
    "amend": "amend",
}


class CaseCliError(Exception):
    def __init__(self, code: str, message: str, exit_code: int = EXIT_INVALID):
        super().__init__(message)
        self.code, self.exit_code = code, exit_code


def add_case_parser(parent: argparse.ArgumentParser) -> None:
    case = parent.add_parser("case", help="customer-service case operations")
    sub = case.add_subparsers(dest="case_action", required=True)
    for action, operation in ACTION_OPERATIONS.items():
        parser = sub.add_parser(action, help=f"case {operation} request")
        parser.add_argument("--file", required=True, help="typed case-operation request JSON")
    get = sub.add_parser("get", help="one case with its ordered event trail")
    get.add_argument("case_id")
    listing = sub.add_parser("list", help="cases filtered by status, queue, assignee, or Account")
    listing.add_argument("--status")
    listing.add_argument("--queue")
    listing.add_argument("--assignee")
    listing.add_argument("--account")


def _load_request(path: str, expected_operation: str) -> Any:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CaseCliError("invalid_input", "request file is unreadable") from exc
    if not isinstance(data, dict):
        raise CaseCliError("invalid_input", "request file must be a JSON object")
    if data.get("operation") != expected_operation:
        raise CaseCliError(
            "invalid_usage", f"request operation {data.get('operation')!r} does not match the subcommand"
        )
    try:
        return validate_case_operation(data)
    except ValidationError as exc:
        raise CaseCliError("invalid_record", str(exc)) from exc


def _failure(exc: VaultFailure) -> CaseCliError:
    code = exc.code
    exit_code = (
        EXIT_CONFLICT if code in {"stale_revision", "operation_conflict", "stale_snapshot"}
        else EXIT_FORBIDDEN if code == "forbidden"
        else EXIT_NOT_FOUND if code == "record_not_found"
        else EXIT_INVALID if code in {"invalid_record", "unsupported_operation"}
        else EXIT_FAILURE
    )
    return CaseCliError(code, str(exc), exit_code)


def _render(result: dict[str, Any]) -> list[str]:
    outcome = result.get("outcome")
    case_id = result.get("case_id", "")
    if outcome == "accepted":
        suffix = " (replayed)" if result.get("replayed") else ""
        return [f"accepted {case_id} -> {result.get('status')}{suffix}"]
    if outcome == "pending":
        return [f"pending review: {result.get('proposal_id')} ({result.get('reason')})"]
    if outcome == "review_required":
        candidates = ", ".join(result.get("candidates", []))
        return [f"review required: {result.get('reason')} ({candidates})"]
    return [f"{outcome}: {case_id}"]


def run_case(vault: Any, args: argparse.Namespace, actor: str) -> tuple[Any, int, bool]:
    action = args.case_action
    service = CaseOperationsService(vault)
    try:
        if action == "get":
            view = service.get_case(args.case_id)
            lines = [
                f"case {view['case_id']}: {view['case']['status']} "
                f"queue={view['case']['queue_key']} assignee={view['case'].get('assignee_id')}",
                f"events: {len(view['events'])}",
            ]
            return {"view": view, "rendered": lines}, EXIT_OK, False
        if action == "list":
            view = service.list_cases(status=args.status, queue_key=args.queue,
                                      assignee_id=args.assignee, account_id=args.account)
            lines = [
                f"- {entry['case_id']} | {entry['status']} | {entry['queue_key']} | "
                f"assignee={entry['assignee_id']}"
                for entry in view["cases"]
            ]
            lines.append(f"total: {view['total']}")
            return {"view": view, "rendered": lines}, EXIT_OK, False
        request = _load_request(args.file, ACTION_OPERATIONS[action])
        result = service.execute(request, actor_id=actor)
        return {**result, "rendered": _render(result)}, EXIT_OK, False
    except VaultFailure as exc:
        raise _failure(exc) from exc