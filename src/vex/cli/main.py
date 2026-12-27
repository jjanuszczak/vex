"""Installed ``vex`` command for offline record, search, and Git work."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from dataclasses import asdict, is_dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from vex.cli.personal import (
    DEFAULT_GOOGLE_PROVIDERS, active_google_account, google_connection_id, setup_personal,
)
from vex.context import ContextRequest, Limits, build_context
from vex.context.synthesis import RemoteSynthesizer
from vex.record_contract import validate_command, validate_record
from vex.search import SearchFilters, index_status, rebuild, search
from vex.sync import SyncFailure, inspect_conflict, resolve_conflict, sync
from vex.vault import VaultFailure, execute, initialize_vault, load_snapshot, open_vault
from vex.vault.engine import MARKER
from vex.intake import IntakeFailure, IntakeService, capture_manual
from vex.triage import ProposalService, TriageService

EXIT_OK = 0
EXIT_FAILURE = 1
EXIT_INVALID = 2
EXIT_NOT_FOUND = 3
EXIT_CONFLICT = 4
EXIT_FORBIDDEN = 5


class CliError(Exception):
    def __init__(self, code: str, message: str, exit_code: int = EXIT_INVALID):
        super().__init__(message)
        self.code, self.exit_code = code, exit_code


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json", exclude_none=True))
    if is_dataclass(value):
        return _jsonable(asdict(value))
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_jsonable(v) for v in value]
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Path):
        return str(value)
    return value


def _emit(
    args: argparse.Namespace,
    command: str,
    result: Any = None,
    error: CliError | None = None,
    *,
    native: bool = False,
) -> None:
    if args.json:
        if native:
            data = _jsonable(result)
        elif error:
            data = {
                "cli_version": 1,
                "command": command,
                "error": {"code": error.code, "message": str(error)},
            }
        else:
            data = {"cli_version": 1, "command": command, "result": _jsonable(result)}
        print(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
        return
    if error:
        print(f"Error ({error.code}): {error}", file=sys.stderr)
    else:
        print(json.dumps(_jsonable(result), ensure_ascii=False, indent=2))


def _read_json(path: str) -> Any:
    text = sys.stdin.read() if path == "-" else Path(path).read_text(encoding="utf-8")
    return json.loads(text)


def _selected_vault(explicit: str | None) -> Any:
    if explicit:
        return open_vault(explicit)
    cwd = Path.cwd().resolve()
    for root in (cwd, *cwd.parents):
        if (root / MARKER).is_file():
            return open_vault(root)
    raise CliError(
        "vault_not_found", "no Vex vault found in this directory or its parents", EXIT_FAILURE
    )


def _add_filters(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--type")
    parser.add_argument("--related-to")
    parser.add_argument("--category")
    parser.add_argument("--availability")


def _parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="vex")
    p.add_argument("--vault", help="select a vault explicitly")
    p.add_argument("--json", action="store_true", help="emit the JSON output contract")
    sub = p.add_subparsers(dest="subcommand", required=True)

    init = sub.add_parser("init")
    init.add_argument("path")
    init.add_argument("--vault-id", required=True)
    setup = sub.add_parser("setup", help="create or reuse a personal vault and bind default Google intake")
    setup.add_argument("path")
    setup.add_argument("--use-default-google", action="store_true", required=True,
                       help="authorize private capture from the active mailbox and its primary calendar")
    new = sub.add_parser("new")
    new.add_argument("type")
    new.add_argument("--title", required=True)
    new.add_argument("--owner-id", required=True)
    new.add_argument("--id")
    new.add_argument("--fields")
    new.add_argument("--body")
    new.add_argument("--operation-id")
    get = sub.add_parser("get")
    get.add_argument("id")
    listing = sub.add_parser("list")
    _add_filters(listing)
    execute_p = sub.add_parser("execute")
    execute_p.add_argument("file")
    sub.add_parser("validate")
    find = sub.add_parser("search")
    find.add_argument("query")
    _add_filters(find)
    find.add_argument("--limit", type=int, default=10)
    index = sub.add_parser("index")
    index_sub = index.add_subparsers(dest="index_action", required=True)
    index_sub.add_parser("status")
    index_sub.add_parser("rebuild")
    triage = sub.add_parser("triage")
    triage.add_argument("--source", required=True)
    triage.add_argument("--policy-file")
    triage.add_argument("--effects-file")
    review = sub.add_parser("review")
    review.add_argument("proposal_id", nargs="?")
    review.add_argument("--apply", action="store_true")
    review.add_argument("--dismiss", action="store_true")
    review.add_argument("--defer", action="store_true")
    review.add_argument("--include-effect", action="append", default=[])
    review.add_argument("--expected-revision")
    review.add_argument("--operation-id")
    review.add_argument("--reason")
    sync_p = sub.add_parser("sync")
    sync_p.add_argument("--remote")
    sync_p.add_argument("--branch")
    conflict = sub.add_parser("conflict")
    conflict_sub = conflict.add_subparsers(dest="conflict_action", required=True)
    show = conflict_sub.add_parser("show")
    show.add_argument("id")
    resolve = conflict_sub.add_parser("resolve")
    resolve.add_argument("id")
    resolve.add_argument("--from", dest="directory", required=True)
    intake = sub.add_parser("intake")
    intake_sub = intake.add_subparsers(dest="intake_action", required=True)
    intake_sub.add_parser("status")
    intake_sub.add_parser("review")
    takeover = intake_sub.add_parser("takeover", help="explicit runner takeover: review expired coverage and reset the cursor")
    takeover.add_argument("--connection-id", required=True)
    poll = intake_sub.add_parser("poll")
    target = poll.add_mutually_exclusive_group(required=True)
    target.add_argument("--connection-file")
    target.add_argument("--provider", choices=DEFAULT_GOOGLE_PROVIDERS)
    poll.add_argument("--page-budget", type=int, default=2)
    evidence = sub.add_parser("evidence")
    evidence_sub = evidence.add_subparsers(dest="evidence_action", required=True)
    evidence_open = evidence_sub.add_parser("open")
    evidence_open.add_argument("reference")
    evidence_open.add_argument("--revision", required=True)
    evidence_open.add_argument("--connection", required=True)
    capture = sub.add_parser("capture")
    capture_sub = capture.add_subparsers(dest="capture_action", required=True)
    manual = capture_sub.add_parser("manual")
    manual.add_argument("file")
    manual.add_argument("--capture-id", required=True)
    manual.add_argument("--owner-id", required=True)
    manual.add_argument("--summary-file", required=True)
    manual.add_argument("--confirm-vault-audience", action="store_true")
    manual.add_argument("--provenance-url")
    brief = sub.add_parser("brief", help="relationship, meeting, daily, or cited-answer context views")
    brief_sub = brief.add_subparsers(dest="brief_view", required=True)
    brief_relationship = brief_sub.add_parser("relationship")
    brief_relationship.add_argument("subject_id")
    brief_meeting = brief_sub.add_parser("meeting")
    brief_meeting.add_argument("--occurrence", required=True)
    brief_meeting.add_argument("--subject")
    brief_sub.add_parser("daily")
    brief_answer = brief_sub.add_parser("answer")
    brief_answer.add_argument("question")
    for brief_parser in (brief_relationship, brief_meeting, brief_sub.choices["daily"], brief_answer):
        brief_parser.add_argument("--as-of", help="RFC 3339 as-of instant with offset; defaults to now")
        brief_parser.add_argument("--time-zone", default="Asia/Manila")
        brief_parser.add_argument("--limit", type=int, default=20)
        brief_parser.add_argument("--no-model", action="store_true", help="force the extractive fallback route")
    brief_answer.add_argument("--semantic", action="store_true", help="use the provisioned local embedding adapter for hybrid retrieval")
    return p


def _record_dict(doc: Any) -> dict[str, Any]:
    result = doc.record.model_dump(mode="json", exclude_none=True)
    if doc.source_fields:
        result.update(doc.source_fields.model_dump(mode="json", exclude_none=True))
    return result


def _nested_ids(value: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key.endswith("_id") and isinstance(item, str):
                found.add(item)
            elif key.endswith("_ids") and isinstance(item, list):
                found.update(v for v in item if isinstance(v, str))
            else:
                found.update(_nested_ids(item))
    elif isinstance(value, list):
        for item in value:
            found.update(_nested_ids(item))
    return found


def _filters(args: argparse.Namespace) -> tuple[str | None, str | None, str | None, str | None]:
    return args.type, args.related_to, args.category, args.availability


def _render_brief(response: Any) -> list[str]:
    lines = [f"status: {response.status}"]
    if response.degraded_reason:
        lines.append(f"degraded: {response.degraded_reason}")
    claims_by_id = {claim.id: claim for claim in response.claims}
    for section in response.sections:
        lines.append(f"== {section.title}")
        for claim_id in section.claim_ids:
            claim = claims_by_id[claim_id]
            lines.append(f"- [{claim.classification}] {claim.text}")
        if section.advisory:
            lines.append(f"advisory: {section.advisory}")
    if response.ambiguous_subjects:
        lines.append("ambiguous subjects: " + ", ".join(subject.record_id for subject in response.ambiguous_subjects))
    if response.missing:
        lines.append("missing: " + "; ".join(response.missing))
    return lines


def _run_brief(vault: Any, args: argparse.Namespace) -> dict[str, Any]:
    if args.as_of:
        as_of = datetime.fromisoformat(args.as_of)
        if as_of.tzinfo is None or as_of.utcoffset() is None:
            raise CliError("invalid_as_of", "--as-of must include an RFC 3339 UTC offset")
    else:
        as_of = datetime.now(timezone.utc)
    request = ContextRequest(
        contract_version=1,
        view=args.brief_view,
        vault_id=vault.vault_id,
        subject_id=getattr(args, "subject_id", None) or getattr(args, "subject", None),
        occurrence_id=getattr(args, "occurrence", None),
        question=getattr(args, "question", None),
        as_of=as_of,
        time_zone=args.time_zone,
        limits=Limits(max_results=args.limit),
    )
    synthesizer = None if args.no_model else RemoteSynthesizer.from_env()
    embedding = None
    if getattr(args, "semantic", False):
        from vex.search import FastEmbedAdapter

        adapter = FastEmbedAdapter()
        embedding = adapter if adapter.provisioned else None
    response = build_context(vault, request, synthesizer=synthesizer, embedding=embedding)
    return {
        "view": args.brief_view,
        "response": response.model_dump(mode="json", exclude_none=True),
        "rendered": _render_brief(response),
    }


def _run(args: argparse.Namespace) -> tuple[Any, int, bool]:
    command = args.subcommand
    if command == "init":
        vault = initialize_vault(args.path, args.vault_id)
        return {"vault_id": vault.vault_id, "root": str(vault.root)}, EXIT_OK, False
    if command == "setup":
        return setup_personal(args.path), EXIT_OK, False
    vault = _selected_vault(args.vault)
    if command == "brief":
        return _run_brief(vault, args), EXIT_OK, False
    if command == "intake":
        service = IntakeService(vault)
        if args.intake_action == "takeover":
            return service.takeover(args.connection_id), EXIT_OK, False
        if args.intake_action == "review":
            TriageService(vault).recover_private_candidates()
            return {"items": service.review_queue()}, EXIT_OK, False
        if args.intake_action == "poll":
            from vex.connectors.gmail import GwsCliGmailClient
            if args.provider:
                connection, policy = service.configured_connection(google_connection_id(args.provider))
                try:
                    auth_client = GwsCliGmailClient()
                except ValueError as exc:
                    raise CliError("gwscli_unavailable", "install the pinned gwscli executable") from exc
                if active_google_account(auth_client, (args.provider,)) != connection.account_ref:
                    raise CliError("account_binding_changed", "active Google account differs from the vault binding",
                                   EXIT_FORBIDDEN)
                config_data = {"calendar_ids": [connection.collection_ref]}
            else:
                try:
                    config_data = _read_json(args.connection_file)
                except (OSError, json.JSONDecodeError) as exc:
                    raise CliError("invalid_input", "connection file is unreadable") from exc
                if not isinstance(config_data, dict):
                    raise CliError("invalid_input", "connection file must be a JSON object")
                from vex.source_contract import ConnectionConfig
                from vex.intake import PolicyRule
                try:
                    connection = ConnectionConfig.model_validate(config_data["connection"])
                    policy_data = dict(config_data["policy"])
                    policy = PolicyRule.model_validate(policy_data)
                except (KeyError, TypeError, ValidationError) as exc:
                    raise CliError("invalid_input", "connection file is malformed") from exc
                if connection.vault_id != vault.vault_id:
                    raise CliError("forbidden", "connection belongs to another vault", EXIT_FORBIDDEN)
                service.configure(connection, policy)
            if connection.provider == "gmail":
                from vex.connectors.gmail import GmailAdapter
                client = GwsCliGmailClient(allow_thread_metadata_reads=True,
                    content_mode=policy.capture_review_evidence)
                adapter = GmailAdapter(client, connection, policy_version=policy.version,
                    lookback_days=int(config_data.get("lookback_days", 7)),
                    page_size=int(config_data.get("page_size", 2)))
            elif connection.provider == "google_calendar":
                from vex.connectors.google_calendar import GwsCliCalendarClient, GwsCliSnapshotAdapter
                if not connection.collection_ref or config_data.get("calendar_ids") != [connection.collection_ref]:
                    raise CliError("invalid_input", "Calendar ID must be explicitly allowlisted")
                client = GwsCliCalendarClient()
                adapter = GwsCliSnapshotAdapter(client, connection,
                    calendar_ids={connection.collection_ref}, policy_version=policy.version,
                    time_zone=str(config_data.get("time_zone", "Asia/Manila")),
                    days_back=int(config_data.get("days_back", 2)),
                    days_forward=int(config_data.get("days_forward", 14)),
                    page_size=int(config_data.get("page_size", 2)))
            else:
                raise CliError("unsupported_provider", "intake poll supports configured Gmail and Calendar")
            from vex.connectors.gmail.adapter import GmailProtocolError
            from vex.connectors.google_calendar.snapshot import SnapshotProtocolError
            from vex.source_contract import AuthorizationAdapterError, RetryableAdapterError
            try:
                result = service.run_poll(adapter, page_budget=args.page_budget,
                                          connection_id=connection.connection_id)
            except (GmailProtocolError, SnapshotProtocolError,
                    AuthorizationAdapterError, RetryableAdapterError) as exc:
                raise CliError("provider_poll_failed", str(exc), EXIT_FAILURE) from exc
            return {**result, "queue": service.status()["counts"],
                    "review_candidates": len(service.review_queue())}, EXIT_OK, False
        return service.status(), EXIT_OK, False
    if command == "evidence":
        from vex.intake.evidence import EvidenceError, EvidenceStore, MacOSKeychain
        root = Path(os.environ.get("VEX_EVIDENCE_DIR", Path.home() / ".local" / "share" / "vex" / "evidence"))
        store = EvidenceStore(root, MacOSKeychain(), forbidden_roots=(vault.root,))
        actor = f"local:{__import__('getpass').getuser()}"
        try:
            payload = store.read(reference=args.reference, revision=args.revision,
                vault_id=vault.vault_id, connection_id=args.connection, actor_id=actor,
                allowed_actor_id=actor)
        except EvidenceError as exc:
            raise CliError("evidence_unavailable", str(exc)) from exc
        return payload, EXIT_OK, False
    if command == "triage":
        try:
            policy = _read_json(args.policy_file) if args.policy_file else None
            effects = _read_json(args.effects_file) if args.effects_file else None
        except (OSError, json.JSONDecodeError) as exc:
            raise CliError("invalid_input", str(exc)) from exc
        if policy is not None and not isinstance(policy, dict):
            raise CliError("invalid_input", "policy file must contain a JSON object")
        if effects is not None and not isinstance(effects, dict):
            raise CliError("invalid_input", "effects file must contain a JSON object")
        if args.effects_file:
            effects_path = Path(args.effects_file).expanduser().resolve()
            repo_root = Path(__file__).resolve().parents[3]
            if effects_path == repo_root or repo_root in effects_path.parents:
                raise CliError("forbidden", "private effects file must be outside the code repository", EXIT_FORBIDDEN)
        result = TriageService(vault).triage(args.source,
            actor_id=f"local:{__import__('getpass').getuser()}", policy=policy,
            effects=effects if args.source.startswith("candidate_") else None)
        return result, EXIT_OK, False
    if command == "capture":
        try:
            summary = Path(args.summary_file).read_text(encoding="utf-8")
            result = capture_manual(vault, {"file": args.file, "capture_id": args.capture_id,
                "owner_id": args.owner_id, "summary": summary,
                "confirm_vault_audience": args.confirm_vault_audience,
                "provenance_url": args.provenance_url},
                actor=f"local:{__import__('getpass').getuser()}")
            return result, EXIT_OK, False
        except (OSError, IntakeFailure) as exc:
            code = exc.code if isinstance(exc, IntakeFailure) else "invalid_input"
            raise CliError(code, str(exc)) from exc
    if command == "new":
        record_id = args.id or f"{args.type}_{uuid.uuid4().hex}"
        if args.operation_id and not args.id:
            raise CliError("invalid_usage", "--operation-id requires an explicit --id")
        try:
            fields = _read_json(args.fields) if args.fields else {}
        except (OSError, json.JSONDecodeError) as exc:
            raise CliError("invalid_input", str(exc)) from exc
        if not isinstance(fields, dict):
            raise CliError("invalid_input", "--fields must contain a JSON object")
        forbidden = {"id", "type", "schema_version", "title", "owner_id"}.intersection(fields)
        if forbidden:
            raise CliError(
                "invalid_input",
                f"--fields cannot override envelope fields: {', '.join(sorted(forbidden))}",
            )
        record_data = {
            "schema_version": 1,
            "id": record_id,
            "type": args.type,
            "title": args.title,
            "owner_id": args.owner_id,
            **fields,
        }
        try:
            record = validate_record(record_data)
        except ValidationError as exc:
            raise CliError("invalid_record", str(exc)) from exc
        body = Path(args.body).read_text(encoding="utf-8") if args.body else ""
        try:
            request = validate_command(
                {
                    "command_version": 1,
                    "vault_id": vault.vault_id,
                    "operation_id": args.operation_id or f"op_{uuid.uuid4().hex}",
                    "operation": "create_record",
                    "payload": {
                        "record": record.model_dump(mode="json", exclude_none=True),
                        "body": body,
                    },
                }
            )
        except ValidationError as exc:
            raise CliError("invalid_record", str(exc)) from exc
        result = execute(vault, request, actor_id=f"local:{__import__('getpass').getuser()}")
        if result.__class__.__name__ == "CommandError":
            return result, _command_exit(result), False
        return result, EXIT_OK, False
    if command == "get":
        snapshot = load_snapshot(vault)
        doc = snapshot.documents.get(args.id)
        if doc is None:
            raise CliError("record_not_found", f"record not found: {args.id}", EXIT_NOT_FOUND)
        return (
            {
                "record": _record_dict(doc),
                "path": doc.path,
                "revision": doc.revision,
                "body": doc.body,
            },
            EXIT_OK,
            False,
        )
    if command == "list":
        snapshot = load_snapshot(vault)
        typ, related, category, availability = _filters(args)
        rows = []
        for doc in snapshot.documents.values():
            record = _record_dict(doc)
            linked = _nested_ids(record)
            reverse_linked = related and doc.id in snapshot.reverse_references.get(related, set())
            if (typ and doc.record.type != typ) or (
                related and related not in linked and not reverse_linked
            ):
                continue
            if (category or availability) and doc.record.type != "product":
                continue
            if category and record.get("category") != category:
                continue
            if availability and record.get("availability_status") != availability:
                continue
            rows.append({"record": record, "path": doc.path, "revision": doc.revision})
        rows.sort(
            key=lambda row: (
                row["record"]["type"],
                row["record"]["title"].casefold(),
                row["record"]["id"],
            )
        )
        return (
            {"records": rows, "invalid_drafts": _diagnostics(snapshot.diagnostics)},
            EXIT_OK,
            False,
        )
    if command == "execute":
        try:
            request = validate_command(_read_json(args.file))
        except (OSError, json.JSONDecodeError, ValidationError, TypeError) as exc:
            raise CliError("invalid_input", str(exc)) from exc
        actor = f"local:{__import__('getpass').getuser()}"
        if request.operation == "propose_changes":
            staged = ProposalService(vault).propose(
                request.payload.model_dump(mode="json"), operation_id=request.operation_id, actor_id=actor
            )
            result = {"command_version": 1, "operation_id": request.operation_id, "outcome": "pending",
                      "affected_records": [{"record_id": staged["proposal_id"], "revision": staged["revision"]}]}
            return result, EXIT_OK, True
        if request.operation == "apply_proposal":
            applied = ProposalService(vault).apply(
                request.payload.proposal_id, request.payload.expected_revision,
                operation_id=request.operation_id, actor_id=actor,
            )
            return {"command_version": 1, "operation_id": request.operation_id, "outcome": "succeeded",
                    "affected_records": applied["affected_records"]}, EXIT_OK, True
        result = execute(vault, request, actor_id=actor)
        if result.__class__.__name__ == "CommandError":
            return result, _command_exit(result), True
        return result, EXIT_OK, True
    if command == "validate":
        snapshot = load_snapshot(vault)
        return (
            {
                "valid": snapshot.valid,
                "vault_id": snapshot.vault_id,
                "issues": _diagnostics(snapshot.diagnostics),
            },
            (EXIT_OK if snapshot.valid else EXIT_INVALID),
            False,
        )
    if command == "search":
        typ, related, category, availability = _filters(args)
        try:
            response = search(
                vault,
                args.query,
                filters=SearchFilters(
                    types=(typ,) if typ else (),
                    product_category=category,
                    product_availability=availability,
                    related_id=related,
                ),
                limit=args.limit,
            )
        except ValueError as exc:
            raise CliError("invalid_usage", str(exc)) from exc
        return response, EXIT_OK, False
    if command == "index":
        return (
            (rebuild(vault) if args.index_action == "rebuild" else index_status(vault)),
            EXIT_OK,
            False,
        )
    if command == "review":
        selected_actions = sum(bool(value) for value in (args.apply, args.dismiss, args.defer))
        if selected_actions > 1:
            raise CliError("invalid_usage", "choose only one of --apply, --dismiss or --defer")
        if args.include_effect and not args.apply:
            raise CliError("invalid_usage", "--include-effect is valid only with --apply")
        if selected_actions:
            if not args.proposal_id or not args.expected_revision or not args.operation_id:
                raise CliError("invalid_usage", "review decisions require ID, --expected-revision and --operation-id")
            if args.proposal_id.startswith("localproposal_"):
                if args.apply and args.reason:
                    raise CliError("invalid_usage", "--reason is only valid with --dismiss or --defer")
                actor = f"local:{__import__('getpass').getuser()}"
                try:
                    result = TriageService(vault).decide_candidate(args.proposal_id,
                        "apply" if args.apply else "dismiss" if args.dismiss else "defer",
                        expected_revision=args.expected_revision, operation_id=args.operation_id,
                        actor_id=actor, effect_ids=args.include_effect,
                        reason_code=args.reason)
                except VaultFailure as exc:
                    code = exc.code
                    raise CliError(code, str(exc), EXIT_CONFLICT if code in {"stale_revision", "operation_conflict"} else EXIT_FAILURE) from exc
                return result, EXIT_OK, False
            if args.defer or args.include_effect:
                raise CliError("invalid_usage", "defer and effect selection apply only to private candidate proposals")
            service = ProposalService(vault)
            actor = f"local:{__import__('getpass').getuser()}"
            try:
                if args.apply:
                    result = service.apply(args.proposal_id, args.expected_revision, operation_id=args.operation_id, actor_id=actor)
                else:
                    if not args.reason:
                        raise CliError("invalid_usage", "--dismiss requires --reason")
                    result = service.dismiss(args.proposal_id, args.expected_revision, operation_id=args.operation_id,
                                             actor_id=actor, reason=args.reason)
            except VaultFailure as exc:
                code = exc.code
                raise CliError(code, str(exc), EXIT_CONFLICT if code in {"stale_revision", "operation_conflict"} else EXIT_FAILURE) from exc
            return result, EXIT_OK, False
        TriageService(vault).recover_private_candidates()
        if args.proposal_id:
            private = TriageService(vault).private_review(
                args.proposal_id, actor_id=f"local:{__import__('getpass').getuser()}")
            if private is not None:
                return private, EXIT_OK, False
        snapshot = load_snapshot(vault)
        proposals = [d for d in snapshot.documents.values() if d.record.type == "proposal"]
        if args.proposal_id:
            proposals = [d for d in proposals if d.id == args.proposal_id]
            if not proposals:
                raise CliError(
                    "record_not_found", f"proposal not found: {args.proposal_id}", EXIT_NOT_FOUND
                )
        else:
            proposals = [d for d in proposals if d.frontmatter.get("status") == "pending"]
        proposals.sort(key=lambda d: (d.record.title.casefold(), d.id))
        return (
            {
                "proposals": [
                    {
                        "id": d.id,
                        "title": d.record.title,
                        "path": d.path,
                        "revision": d.revision,
                        "rationale": d.frontmatter.get("rationale"),
                        "status": d.frontmatter.get("status"),
                        "evidence_ids": d.frontmatter.get("evidence_ids", []),
                        "suggested_commands": d.frontmatter.get("suggested_commands", []),
                    }
                    for d in proposals
                ]
            },
            EXIT_OK,
            False,
        )
    if command == "sync":
        branch = args.branch or _git(vault.root, "branch", "--show-current")
        if not branch:
            raise CliError("invalid_usage", "detached HEAD; specify --branch")
        upstream = _git(vault.root, "config", "--get", f"branch.{branch}.remote")
        remotes = _git(vault.root, "remote")
        if remotes and not upstream and not (args.remote and args.branch):
            raise CliError(
                "invalid_usage",
                "this branch has no configured upstream; specify both --remote and --branch",
            )
        result = sync(vault, args.remote, branch)
        payload = {
            **_jsonable(result),
            "git_status": _git(vault.root, "status", "--short", "--branch"),
        }
        if result.status in {"dirty_worktree", "conflict", "remote_advanced"}:
            return payload, EXIT_CONFLICT, False
        if result.status == "invalid_candidate":
            return payload, EXIT_INVALID, False
        if result.status == "remote_unavailable":
            return payload, EXIT_FAILURE, False
        return payload, EXIT_OK, False
    if command == "conflict":
        if args.conflict_action == "show":
            item = inspect_conflict(vault, args.id)
            return (
                {
                    "conflict_id": item.conflict_id,
                    "base_commit": item.base_commit,
                    "local_commit": item.local_commit,
                    "incoming_commit": item.incoming_commit,
                    "remote": item.remote,
                    "branch": item.branch,
                    "entries": [
                        {
                            "path": e.path,
                            "record_id": e.record_id,
                            "fields": e.fields,
                            "reason": e.reason,
                            "base": _version(e.base),
                            "local": _version(e.local),
                            "incoming": _version(e.incoming),
                        }
                        for e in item.entries
                    ],
                },
                EXIT_OK,
                False,
            )
        result = resolve_conflict(vault, args.id, args.directory)
        payload = {
            **_jsonable(result),
            "git_status": _git(vault.root, "status", "--short", "--branch"),
        }
        if result.status in {"conflict", "remote_advanced", "dirty_worktree"}:
            return payload, EXIT_CONFLICT, False
        return payload, EXIT_INVALID if result.status == "invalid_candidate" else EXIT_OK, False
    raise CliError("invalid_usage", f"unknown command: {command}")


def _version(version: Any) -> dict[str, Any]:
    return {
        "commit": version.commit,
        "revision": version.revision,
        "content": version.data.decode("utf-8") if version.data is not None else None,
    }


def _git(root: Path, *args: str) -> str:
    import subprocess

    result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ""


def _diagnostics(issues: list[Any]) -> list[dict[str, Any]]:
    return [{"path": i.source_file, "field": list(i.path), "message": i.message} for i in issues]


def _command_exit(result: Any) -> int:
    exits = {
        "record_not_found": EXIT_NOT_FOUND,
        "stale_revision": EXIT_CONFLICT,
        "operation_conflict": EXIT_CONFLICT,
        "forbidden": EXIT_FORBIDDEN,
        "invalid_record": EXIT_INVALID,
        "unsupported_schema_version": EXIT_INVALID,
    }
    return exits.get(result.code, EXIT_FAILURE)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    try:
        args = parser.parse_args(argv)
        result, code, native = _run(args)
        _emit(args, args.subcommand, result, native=native)
        return code
    except SystemExit as exc:
        # argparse writes diagnostics to stderr; JSON callers still get the transport contract.
        code = int(exc.code or 0)
        if code and "--json" in argv:
            shim = argparse.Namespace(json=True)
            err = CliError("invalid_usage", "invalid command arguments")
            _emit(shim, "usage", error=err)
            return EXIT_INVALID
        return code
    except CliError as exc:
        _emit(
            args if "args" in locals() else argparse.Namespace(json="--json" in argv),
            getattr(args, "subcommand", "unknown"),
            error=exc,
        )
        return exc.exit_code
    except (VaultFailure, SyncFailure, IntakeFailure, OSError, json.JSONDecodeError) as exc:
        err = CliError(getattr(exc, "code", "io_error"), str(exc), EXIT_FAILURE)
        _emit(
            args if "args" in locals() else argparse.Namespace(json="--json" in argv),
            getattr(args, "subcommand", "unknown"),
            error=err,
        )
        return EXIT_FAILURE


if __name__ == "__main__":
    raise SystemExit(main())
