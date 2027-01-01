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

from vex.cli.cases import CaseCliError, add_case_parser, run_case
from vex.cli.personal import (
    DEFAULT_GOOGLE_PROVIDERS, active_google_account, google_connection_id, setup_personal,
)
from vex.context import ContextRequest, Limits, build_context
from vex.context.synthesis import RemoteSynthesizer
from vex.record_contract import validate_command, validate_record
from vex.operations import (
    ActivityLogRequest,
    LeadConversionRequest,
    OpportunityCloseRequest,
    TaskReuseRequest,
    TransferApplyRequest,
    WorkflowService,
)
from vex.search import SearchFilters, index_status, rebuild, search
from vex.sync import SyncFailure, inspect_conflict, receive_sync, resolve_conflict, sync
from vex.vault import VaultFailure, execute, initialize_vault, load_snapshot, open_vault
from vex.vault.engine import MARKER
from vex.intake import IntakeFailure, IntakeService, capture_manual
from vex.intake.scheduling import (
    ScheduleConfig, ScheduleStore, ScheduledRunner, connection_health, schedule_path,
)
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


def _read_connection_file(vault, path: str):
    try:
        config_data = _read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError("invalid_input", "connection file is unreadable") from exc
    if not isinstance(config_data, dict):
        raise CliError("invalid_input", "connection file must be a JSON object")
    from vex.source_contract import ConnectionConfig
    from vex.intake import PolicyRule
    try:
        connection = ConnectionConfig.model_validate(config_data["connection"])
        policy = PolicyRule.model_validate(dict(config_data["policy"]))
    except (KeyError, TypeError, ValidationError) as exc:
        raise CliError("invalid_input", "connection file is malformed") from exc
    if connection.vault_id != vault.vault_id:
        raise CliError("forbidden", "connection belongs to another vault", EXIT_FORBIDDEN)
    return connection, policy, config_data


def _drive_config(config_data: dict[str, Any], *, allow_empty: bool = False):
    file_ids = config_data.get("file_ids") or []
    if not isinstance(file_ids, list) or not all(
            isinstance(item, str) and item for item in file_ids):
        raise CliError("invalid_input", "Drive file_ids must be a list of nonempty strings")
    if not allow_empty and not file_ids:
        raise CliError("invalid_input", "Drive connection requires an explicit Picker-selected file allowlist")
    content_trial = config_data.get("content_trial_file_ids") or []
    if not isinstance(content_trial, list) or not set(content_trial) <= set(file_ids):
        raise CliError("invalid_input", "content trial files must be a subset of the selection")
    return file_ids, content_trial, bool(config_data.get("publish_urls", False))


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
    sub.add_parser("doctor", help="bounded read-only installation diagnostics")
    find = sub.add_parser("search")
    find.add_argument("query")
    _add_filters(find)
    find.add_argument("--source-kind")
    find.add_argument("--provider")
    find.add_argument("--source-connection")
    find.add_argument("--source-object-id")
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
    sync_p.add_argument(
        "--receive-only",
        action="store_true",
        help="fetch and fast-forward only; never publish local commits",
    )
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
    target.add_argument("--provider", choices=(*DEFAULT_GOOGLE_PROVIDERS, "google_drive"))
    poll.add_argument("--page-budget", type=int, default=2)
    drive_link = intake_sub.add_parser("drive-link")
    drive_link.add_argument("url")
    drive_link.add_argument("--connection-file", required=True)
    drive_link.add_argument("--confirm-selection", action="store_true")
    drive_link.add_argument("--confirm-ingestion", action="store_true")
    drive_search = intake_sub.add_parser("drive-search")
    drive_search.add_argument("query")
    drive_search.add_argument("--connection-file", required=True)
    drive_search.add_argument("--search-enabled", action="store_true")
    drive_search.add_argument("--search-scope")
    drive_search.add_argument("--select", action="append", default=[])
    drive_search.add_argument("--confirm-selection", action="store_true")
    drive_search.add_argument("--confirm-ingestion", action="store_true")
    drive_search.add_argument("--page-size", type=int, default=10)
    intake_sub.add_parser("health", help="one safe health result per authorized connection")
    schedule = intake_sub.add_parser("schedule", help="inspect and manage the bounded poll schedule")
    schedule_sub = schedule.add_subparsers(dest="schedule_action", required=True)
    schedule_sub.add_parser("show")
    enable = schedule_sub.add_parser("enable", help="explicitly enable the bounded poll schedule")
    enable.add_argument("--connection", required=True)
    enable.add_argument("--interval", type=int)
    enable.add_argument("--page-budget", type=int)
    enable.add_argument("--backlog-limit", type=int)
    pause = schedule_sub.add_parser("pause")
    pause.add_argument("--connection", required=True)
    resume = schedule_sub.add_parser("resume")
    resume.add_argument("--connection", required=True)
    intake_sub.add_parser("run-schedule", help="run every due connection once, bounded")
    catchup = intake_sub.add_parser("catch-up", help="bounded catch-up polling for one connection")
    catchup.add_argument("--connection", required=True)
    catchup.add_argument("--max-pages", type=int, default=10)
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
    ops = sub.add_parser("ops", help="daily CRM operations: Tasks, Activity closeout, conversion, and pipeline review")
    ops_sub = ops.add_subparsers(dest="ops_action", required=True)
    ops_tasks = ops_sub.add_parser("tasks", help="grouped open-Task view")
    ops_tasks.add_argument("--owner-id")
    ops_tasks.add_argument("--status", choices=["todo", "waiting"])
    ops_tasks.add_argument("--related-to")
    ops_tasks.add_argument("--from", dest="date_from", help="inclusive ISO date filter")
    ops_tasks.add_argument("--to", dest="date_to", help="inclusive ISO date filter")
    ops_tasks.add_argument("--as-of", help="ISO calendar date; defaults to today in the operator time zone")
    ops_tasks.add_argument("--time-zone", default="Asia/Manila")
    for action, help_text in (
        ("task-complete", "complete a Task"),
        ("task-wait", "move a Task to waiting with a review date"),
        ("task-reschedule", "change a Task due or review date"),
        ("task-reassign", "hand a Task to another owner (no permission grant)"),
    ):
        parser_action = ops_sub.add_parser(action, help=help_text)
        parser_action.add_argument("record_id")
        parser_action.add_argument("--expected-revision", required=True)
        parser_action.add_argument("--operation-id", required=True)
        if action == "task-wait":
            parser_action.add_argument("--review-on", required=True)
        if action == "task-reschedule":
            parser_action.add_argument("--due-on")
            parser_action.add_argument("--review-on")
        if action == "task-reassign":
            parser_action.add_argument("--owner-id", required=True)
    ops_reuse = ops_sub.add_parser("task-reuse", help="create or reuse a Task for one commitment")
    ops_reuse.add_argument("--file", required=True, help="TaskReuseRequest JSON")
    ops_activity = ops_sub.add_parser("activity", help="log an authorized interaction summary")
    ops_activity.add_argument("--file", required=True, help="ActivityLogRequest JSON")
    transfer_preview = ops_sub.add_parser("transfer-preview", help="preview an owner handover")
    transfer_preview.add_argument("--owner-from", required=True)
    transfer_preview.add_argument("--owner-to", required=True)
    transfer_apply = ops_sub.add_parser("transfer-apply", help="apply selected owner changes atomically")
    transfer_apply.add_argument("--file", required=True, help="TransferApplyRequest JSON")
    convert = ops_sub.add_parser("convert", help="convert a Lead (relationship or commercial)")
    convert.add_argument("--file", required=True, help="LeadConversionRequest JSON")
    for name in ("opportunity-stage", "opportunity-pause", "opportunity-reopen"):
        staged = ops_sub.add_parser(name, help="stage a material Opportunity change for review")
        staged.add_argument("--file", required=True, help="staged-change JSON")
    close = ops_sub.add_parser("opportunity-close", help="stage a won or lost closeout for review")
    close.add_argument("--file", required=True, help="OpportunityCloseRequest JSON")
    pipeline = ops_sub.add_parser("pipeline", help="current-state pipeline exceptions grouped by owner")
    pipeline.add_argument("--stale-after-days", type=int, default=30)
    pipeline.add_argument("--owner-id")
    pipeline.add_argument("--as-of", help="ISO calendar date; defaults to today in the operator time zone")
    pipeline.add_argument("--time-zone", default="Asia/Manila")
    add_case_parser(sub)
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


def _ops_actor() -> str:
    return f"local:{__import__('getpass').getuser()}"


def _ops_date(value: str | None, flag: str) -> date | None:
    if value is None:
        return None
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise CliError("invalid_input", f"{flag} must be an ISO calendar date") from exc


def _ops_request(model: Any, path: str) -> Any:
    try:
        data = _read_json(path)
    except (OSError, json.JSONDecodeError) as exc:
        raise CliError("invalid_input", "request file is unreadable") from exc
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise CliError("invalid_input", str(exc)) from exc


def _ops_failure(exc: VaultFailure) -> CliError:
    code = exc.code
    exit_code = EXIT_CONFLICT if code in {"stale_revision", "operation_conflict", "stale_snapshot"} else (
        EXIT_FORBIDDEN if code == "forbidden" else (
            EXIT_NOT_FOUND if code == "record_not_found" else EXIT_FAILURE
        )
    )
    return CliError(code, str(exc), exit_code)


def _evidence_counter(vault: Any, service: Any):
    """Safe evidence-expiry counts for health views; degrades to None without the store."""

    def counter(vault_id: str, connection_id: str):
        try:
            _, policy = service.configured_connection(connection_id)
            if not policy.capture_review_evidence:
                return None  # no restricted capture is configured for this connection
            from vex.intake.evidence import EvidenceStore, MacOSKeychain
            root = Path(os.environ.get("VEX_EVIDENCE_DIR",
                                       Path.home() / ".local" / "share" / "vex" / "evidence"))
            store = EvidenceStore(root, MacOSKeychain(), forbidden_roots=(vault.root,))
            return store.count_expiring(vault_id, connection_id=connection_id)
        except Exception:
            return None

    return counter


def _whatsapp_config_path(service: Any, connection_id: str) -> Path:
    """Provider config sidecar lives with intake state, outside the vault and Git."""
    return service.path.parent / "whatsapp_connections" / f"{connection_id}.json"


def _write_whatsapp_config(service: Any, connection_id: str, config: dict[str, Any]) -> None:
    path = _whatsapp_config_path(service, connection_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, sort_keys=True))


def _read_whatsapp_config(service: Any, connection_id: str) -> dict[str, Any] | None:
    path = _whatsapp_config_path(service, connection_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _drive_config_path(service: Any, connection_id: str) -> Path:
    """Picker-selected file sidecar lives with intake state, outside the vault and Git."""
    return service.path.parent / "drive_connections" / f"{connection_id}.json"


def _write_drive_config(service: Any, connection_id: str, config: dict[str, Any]) -> None:
    path = _drive_config_path(service, connection_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, sort_keys=True))


def _read_drive_config(service: Any, connection_id: str) -> dict[str, Any] | None:
    path = _drive_config_path(service, connection_id)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def _run_drive_ingestion(vault, service: Any, args):
    if not args.confirm_ingestion or not args.confirm_selection:
        raise CliError("confirmation_required",
                       "explicit --confirm-ingestion and --confirm-selection are required", EXIT_INVALID)
    if args.intake_action == "drive-search" and (not args.search_enabled or not args.search_scope):
        raise CliError("invalid_usage", "--search-enabled and --search-scope are required", EXIT_INVALID)
    connection, policy, config_data = _read_connection_file(vault, args.connection_file)
    if connection.provider != "google_drive":
        raise CliError("invalid_input", "Drive ingestion requires a google_drive connection")
    file_ids, content_trial, publish_urls = _drive_config(config_data, allow_empty=True)
    from vex.connectors.gmail import GwsCliGmailClient
    from vex.connectors.google_drive import (
        DriveClientError,
        DriveProtocolError,
        DriveSearchAuthorization,
        GwsCliDriveClient,
        GwsCliDriveSearchClient,
        IngestionConfirmationRequired,
        MalformedMetadata,
        ingest_drive_link,
        ingest_drive_search,
    )
    try:
        auth_client = GwsCliGmailClient()
        drive_client = GwsCliDriveClient()
    except ValueError as exc:
        raise CliError("gwscli_unavailable",
                       "install the pinned gwscli executable", EXIT_FAILURE) from exc
    try:
        if args.intake_action == "drive-link":
            result = ingest_drive_link(
                service,
                connection=connection,
                policy=policy,
                client=drive_client,
                url=args.url,
                file_ids=file_ids,
                confirm_selection=True,
                confirm_ingestion=True,
                session_status=auth_client.session_status,
            )
        else:
            authorization = DriveSearchAuthorization(
                enabled=True,
                scope=args.search_scope,
                account_ref=connection.account_ref or "",
                vault_id=vault.vault_id,
                connection_id=connection.connection_id,
            )
            search_client = GwsCliDriveSearchClient(
                authorization=authorization,
                connection=connection,
                client=drive_client,
                session_status=auth_client.session_status,
            )
            result = ingest_drive_search(
                service,
                connection=connection,
                policy=policy,
                client=search_client,
                query=args.query,
                selected_ids=args.select or None,
                file_ids=file_ids,
                confirm_selection=True,
                confirm_ingestion=True,
                page_size=args.page_size,
            )
    except IngestionConfirmationRequired as exc:
        raise CliError(exc.code, str(exc), EXIT_INVALID) from exc
    except (DriveProtocolError, DriveClientError, MalformedMetadata) as exc:
        raise CliError("provider_poll_failed", str(exc), EXIT_FAILURE) from exc
    if result["status"] == "queued":
        _write_drive_config(service, connection.connection_id,
            {"file_ids": list(result["file_ids"]), "content_trial_file_ids": content_trial,
             "publish_urls": publish_urls})
    public = {key: value for key, value in result.items() if key not in {"file_ids", "job_ids"}}
    public["review_candidates"] = len(service.review_queue())
    public["queue"] = service.status()["counts"]
    return public


def _scheduled_adapter_factory(service: Any):
    """Build configured provider adapters for scheduled runs; credentials stay in the client."""

    def factory(connection_id: str):
        connection, policy = service.configured_connection(connection_id)
        if connection.provider == "gmail":
            from vex.connectors.gmail import GwsCliGmailClient, GmailAdapter
            client = GwsCliGmailClient(allow_thread_metadata_reads=True,
                content_mode=policy.capture_review_evidence)
            return GmailAdapter(client, connection, policy_version=policy.version,
                lookback_days=7, page_size=2)
        if connection.provider == "google_calendar":
            from vex.connectors.google_calendar import GwsCliCalendarClient, GwsCliSnapshotAdapter
            if not connection.collection_ref:
                raise CliError("invalid_input", "Calendar connection requires an allowlisted collection")
            client = GwsCliCalendarClient()
            return GwsCliSnapshotAdapter(client, connection,
                calendar_ids={connection.collection_ref}, policy_version=policy.version,
                time_zone="Asia/Manila", days_back=2, days_forward=14, page_size=2)
        if connection.provider == "google_drive":
            from vex.connectors.google_drive import DriveAdapter, GwsCliDriveClient
            config = _read_drive_config(service, connection_id)
            if not config or not config.get("file_ids"):
                raise CliError("invalid_input",
                    "Drive connection has no saved Picker selection; run intake poll --connection-file first")
            client = GwsCliDriveClient()
            return DriveAdapter(client, connection, file_ids=frozenset(config["file_ids"]),
                policy_version=policy.version,
                content_trial_files=frozenset(config.get("content_trial_file_ids") or ()),
                publish_urls=bool(config.get("publish_urls", False)), page_size=2)
        if connection.provider == "whatsapp":
            from vex.connectors.whatsapp import (
                IdentityMapper, MacOSKeychainSecret, SyncSupervisor,
                WacliCliClient, WhatsAppAdapter)
            config = _read_whatsapp_config(service, connection_id)
            if not config:
                raise CliError("invalid_input",
                    "WhatsApp connection has no saved provider config; run intake poll --connection-file first")
            client = WacliCliClient(store_dir=config["store_dir"])
            secret = MacOSKeychainSecret().get_secret(connection.vault_id, connection.connection_id)
            identity = IdentityMapper(secret, self_jid=connection.account_ref)
            return WhatsAppAdapter(client, sync_supervisor=SyncSupervisor(client),
                identity=identity, connection=connection, chat_ids=frozenset(config["chat_ids"]),
                policy_version=policy.version, window_days=int(config.get("window_days", 30)),
                page_size=2)
        raise CliError("unsupported_provider",
                       "scheduled polling supports configured Gmail, Calendar, Drive, and WhatsApp")

    return factory


def _credential_resolver(service: Any):
    """Check local account binding before a scheduled run invokes I01."""

    def resolve(connection_id: str) -> bool:
        connection, _ = service.configured_connection(connection_id)
        if connection.provider == "whatsapp":
            config = _read_whatsapp_config(service, connection_id)
            if not config:
                return False
            from vex.connectors.whatsapp import WacliCliClient
            try:
                health = WacliCliClient(store_dir=config["store_dir"]).doctor()
            except Exception:  # noqa: BLE001 - any store/auth failure blocks the run
                return False
            if health.get("authenticated") is not True or health.get("session_revoked") is True:
                return False
            if connection.account_ref is not None and health.get("linked_jid") != connection.account_ref:
                return False
            return True
        if connection.account_ref is None:
            return True
        from vex.connectors.gmail import GwsCliGmailClient
        try:
            auth_client = GwsCliGmailClient()
        except ValueError:
            return False
        return active_google_account(auth_client, (connection.provider,)) == connection.account_ref

    return resolve


def _render_task_view(view: Any) -> list[str]:
    lines = [f"open tasks as of {view.as_of.isoformat()} ({view.time_zone}): {view.total}"]
    for group in ("overdue", "due_today", "upcoming", "missing_date", "review_due", "review_future"):
        entries = view.groups[group]
        lines.append(f"== {group} ({len(entries)})")
        for entry in entries:
            marker = entry.due_on or entry.review_on
            lines.append(f"- {entry.record_id} | {entry.title} | owner {entry.owner_id} | {marker.isoformat() if marker else 'no date'}")
    return lines


def _render_pipeline(view: Any) -> list[str]:
    lines = [f"pipeline exceptions as of {view.as_of.isoformat()}: {view.total}"]
    for owner, entries in sorted(view.by_owner.items()):
        lines.append(f"== owner {owner}")
        for entry in entries:
            lines.append(f"- [{entry.kind}] {entry.record_id} | {entry.title} | {entry.detail}")
    for item in view.unknown_coverage:
        lines.append(f"- [coverage unknown] {item.record_id} | {item.title} | {item.detail}")
    return lines


def _run_ops(vault: Any, args: argparse.Namespace) -> tuple[Any, int, bool]:
    action = args.ops_action
    time_zone = getattr(args, "time_zone", None) or "Asia/Manila"
    service = WorkflowService(vault, time_zone=time_zone)
    actor = _ops_actor()
    try:
        if action == "tasks":
            view = service.task_list(
                today=_ops_date(args.as_of, "--as-of"), owner_id=args.owner_id, status=args.status,
                related_to=args.related_to, date_from=_ops_date(args.date_from, "--from"),
                date_to=_ops_date(args.date_to, "--to"),
            )
            return {"view": view.model_dump(mode="json"), "rendered": _render_task_view(view)}, EXIT_OK, False
        if action == "task-complete":
            result = service.complete_task(args.record_id, args.expected_revision, operation_id=args.operation_id, actor_id=actor)
            return {**result, "rendered": [f"completed {args.record_id}"]}, EXIT_OK, False
        if action == "task-wait":
            result = service.wait_task(args.record_id, args.expected_revision, _ops_date(args.review_on, "--review-on"),
                                       operation_id=args.operation_id, actor_id=actor)
            return {**result, "rendered": [f"waiting {args.record_id} until {args.review_on}"]}, EXIT_OK, False
        if action == "task-reschedule":
            result = service.reschedule_task(args.record_id, args.expected_revision,
                                             due_on=_ops_date(args.due_on, "--due-on"),
                                             review_on=_ops_date(args.review_on, "--review-on"),
                                             operation_id=args.operation_id, actor_id=actor)
            return {**result, "rendered": [f"rescheduled {args.record_id}"]}, EXIT_OK, False
        if action == "task-reassign":
            result = service.reassign_task(args.record_id, args.expected_revision, args.owner_id,
                                           operation_id=args.operation_id, actor_id=actor)
            return {**result, "rendered": [f"reassigned {args.record_id} to {args.owner_id}"]}, EXIT_OK, False
        if action == "task-reuse":
            request = _ops_request(TaskReuseRequest, args.file)
            result = service.reuse_or_create_task(request, actor_id=actor)
            return {**result, "rendered": [f"{result['outcome']}: {result.get('task_id', result.get('reason', ''))}"]}, EXIT_OK, False
        if action == "activity":
            request = _ops_request(ActivityLogRequest, args.file)
            result = service.log_activity(request, actor_id=actor)
            return {**result, "rendered": [f"{result['outcome']}: {result.get('activity_id', result.get('proposal_id', ''))}"]}, EXIT_OK, False
        if action == "transfer-preview":
            preview = service.preview_transfer(args.owner_from, args.owner_to)
            lines = [f"transfer {args.owner_from} -> {args.owner_to}: {len(preview['records'])} records, {len(preview['open_tasks'])} open tasks"]
            lines += [f"- {row['record_id']} | {row['title']}" for row in preview["records"] + preview["open_tasks"]]
            return {"preview": preview, "rendered": lines}, EXIT_OK, False
        if action == "transfer-apply":
            request = _ops_request(TransferApplyRequest, args.file)
            result = service.apply_transfer(request, actor_id=actor)
            return {**result, "rendered": [f"transferred {len(request.record_ids)} records to {request.owner_to}"]}, EXIT_OK, False
        if action == "convert":
            request = _ops_request(LeadConversionRequest, args.file)
            result = service.convert_lead(request, actor_id=actor)
            return {**result, "rendered": [f"{result['outcome']}: lead {request.lead_id}"]}, EXIT_OK, False
        if action in {"opportunity-stage", "opportunity-pause", "opportunity-reopen"}:
            try:
                data = _read_json(args.file)
            except (OSError, json.JSONDecodeError) as exc:
                raise CliError("invalid_input", "request file is unreadable") from exc
            if not isinstance(data, dict) or not data.get("opportunity_id") or not data.get("operation_id"):
                raise CliError("invalid_input", "request requires opportunity_id and operation_id")
            evidence_ids = data.get("evidence_ids") or []
            reason = data.get("reason") or ""
            if action == "opportunity-stage":
                if not data.get("target_stage") or not reason:
                    raise CliError("invalid_input", "opportunity-stage requires target_stage and reason")
                result = service.stage_opportunity(data["opportunity_id"], data["target_stage"], reason,
                                                   evidence_ids, operation_id=data["operation_id"], actor_id=actor)
            elif action == "opportunity-pause":
                review_on = _ops_date(data.get("review_on"), "review_on")
                if review_on is None or not reason:
                    raise CliError("invalid_input", "opportunity-pause requires review_on and reason")
                result = service.pause_opportunity(data["opportunity_id"], review_on, reason,
                                                   evidence_ids, operation_id=data["operation_id"], actor_id=actor)
            else:
                if not reason:
                    raise CliError("invalid_input", "opportunity-reopen requires reason")
                result = service.reopen_opportunity(data["opportunity_id"], reason, evidence_ids,
                                                   target_stage=data.get("target_stage", "discovery"),
                                                   operation_id=data["operation_id"], actor_id=actor)
            return {**result, "rendered": [f"staged for review: {result['proposal_id']}"]}, EXIT_OK, False
        if action == "opportunity-close":
            request = _ops_request(OpportunityCloseRequest, args.file)
            result = service.close_opportunity(request, actor_id=actor)
            return {**result, "rendered": [f"staged for review: {result['proposal_id']}"]}, EXIT_OK, False
        if action == "pipeline":
            view = service.pipeline_exceptions(today=_ops_date(args.as_of, "--as-of"),
                                               stale_after_days=args.stale_after_days, owner_id=args.owner_id)
            return {"view": view.model_dump(mode="json"), "rendered": _render_pipeline(view)}, EXIT_OK, False
        raise CliError("invalid_usage", f"unknown ops action: {action}")
    except VaultFailure as exc:
        raise _ops_failure(exc) from exc


def _run(args: argparse.Namespace) -> tuple[Any, int, bool]:
    command = args.subcommand
    if command == "init":
        vault = initialize_vault(args.path, args.vault_id)
        return {"vault_id": vault.vault_id, "root": str(vault.root)}, EXIT_OK, False
    if command == "setup":
        return setup_personal(args.path), EXIT_OK, False
    if command == "doctor":
        # U03: completed diagnostic exits 0 even with issues; vault selection is handled
        # inside the diagnostic so an absent or invalid vault reports instead of failing.
        from vex.cli.doctor import run_doctor
        return run_doctor(args.vault), EXIT_OK, False
    vault = _selected_vault(args.vault)
    if command == "brief":
        return _run_brief(vault, args), EXIT_OK, False
    if command == "ops":
        return _run_ops(vault, args)
    if command == "case":
        return run_case(vault, args, _ops_actor())
    if command == "intake":
        service = IntakeService(vault)
        if args.intake_action == "takeover":
            return service.takeover(args.connection_id), EXIT_OK, False
        if args.intake_action == "health":
            schedules = ScheduleStore(schedule_path(vault))
            results = connection_health(vault, intake=service, schedules=schedules,
                                         evidence_counter=_evidence_counter(vault, service),
                                         index_reader=index_status)
            lines = []
            for entry in results:
                age = entry["oldest_item_age_seconds"]
                lines.append(
                    f"- {entry['provider']} {entry['connection_id']} | {entry['health']}"
                    f" | actionable {entry['actionable']}"
                    + (f" | oldest {age}s" if age is not None else "")
                    + (" | coverage gap" if entry["coverage_gap"] else "")
                )
            return {"connections": results, "rendered": lines}, EXIT_OK, False
        if args.intake_action == "schedule":
            schedules = ScheduleStore(schedule_path(vault))
            if args.schedule_action == "show":
                entries = []
                for row in service._all_connections():
                    config = schedules.get(row["id"])
                    if config is None:
                        continue
                    entries.append({"connection_id": row["id"], "provider": row["provider"],
                                    "schedule": config.model_dump(),
                                    "state": schedules.state(row["id"])})
                return {"schedules": entries}, EXIT_OK, False
            service.configured_connection(args.connection)
            if args.schedule_action == "enable":
                config = schedules.get(args.connection) or ScheduleConfig(connection_id=args.connection)
                if args.interval is not None:
                    config.interval_seconds = args.interval
                if args.page_budget is not None:
                    config.page_budget = args.page_budget
                if args.backlog_limit is not None:
                    config.backlog_limit = args.backlog_limit
                config.enabled = True
                config.paused = False
                schedules.upsert(config)
                return {"schedule": config.model_dump()}, EXIT_OK, False
            if args.schedule_action == "pause":
                config = schedules.set_enabled(args.connection, enabled=True, paused=True)
                return {"schedule": config.model_dump()}, EXIT_OK, False
            config = schedules.set_enabled(args.connection, enabled=True, paused=False)
            return {"schedule": config.model_dump()}, EXIT_OK, False
        if args.intake_action == "run-schedule":
            runner = ScheduledRunner(vault, intake=service,
                                     schedules=ScheduleStore(schedule_path(vault)),
                                     adapter_factory=_scheduled_adapter_factory(service),
                                     credential_resolver=_credential_resolver(service))
            results = runner.run_due()
            lines = [f"- {run['connection_id']} | {run['outcome']}"
                     + (f" | accepted {run['accepted']}" if "accepted" in run else "")
                     for run in results]
            return {"runs": results, "rendered": lines}, EXIT_OK, False
        if args.intake_action == "catch-up":
            runner = ScheduledRunner(vault, intake=service,
                                     schedules=ScheduleStore(schedule_path(vault)),
                                     adapter_factory=_scheduled_adapter_factory(service))
            return runner.catch_up(args.connection, max_pages=args.max_pages), EXIT_OK, False
        if args.intake_action == "review":
            TriageService(vault).recover_private_candidates()
            return {"items": service.review_queue()}, EXIT_OK, False
        if args.intake_action in {"drive-link", "drive-search"}:
            return _run_drive_ingestion(vault, service, args), EXIT_OK, False
        if args.intake_action == "poll":
            from vex.connectors.gmail import GwsCliGmailClient
            if args.provider:
                connection, policy = service.configured_connection(google_connection_id(args.provider))
                try:
                    auth_client = GwsCliGmailClient()
                except ValueError as exc:
                    raise CliError("gwscli_unavailable",
                                   "install the pinned gwscli executable", EXIT_FAILURE) from exc
                if active_google_account(auth_client, (args.provider,)) != connection.account_ref:
                    raise CliError("account_binding_changed", "active Google account differs from the vault binding",
                                   EXIT_FORBIDDEN)
                if args.provider == "google_drive":
                    saved = _read_drive_config(service, google_connection_id(args.provider)) or {}
                    if not saved.get("file_ids"):
                        raise CliError("invalid_input",
                            "Drive connection has no saved Picker selection; run intake poll --connection-file first")
                    config_data = {"file_ids": saved["file_ids"],
                                   "content_trial_file_ids": saved.get("content_trial_file_ids") or [],
                                   "publish_urls": bool(saved.get("publish_urls", False))}
                else:
                    config_data = {"calendar_ids": [connection.collection_ref]}
            else:
                connection, policy, config_data = _read_connection_file(vault, args.connection_file)
                service.configure(connection, policy)
                if connection.provider == "gmail" and not connection.account_ref:
                    raise CliError("invalid_input",
                                   "Gmail connection requires the explicitly authorized mailbox account_ref")
                if connection.account_ref and connection.provider in {
                        "gmail", "google_calendar", "google_drive"}:
                    # U04: verify the active session mailbox and read grants before the first poll.
                    try:
                        auth_client = GwsCliGmailClient()
                    except ValueError as exc:
                        raise CliError("gwscli_unavailable",
                                       "install the pinned gwscli executable", EXIT_FAILURE) from exc
                    try:
                        active = active_google_account(auth_client, (connection.provider,))
                    except IntakeFailure as exc:
                        raise CliError(exc.code, str(exc), EXIT_FAILURE) from exc
                    if active != connection.account_ref:
                        raise CliError("account_binding_changed",
                                       "active Google account differs from the vault binding",
                                       EXIT_FORBIDDEN)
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
                try:
                    client = GwsCliCalendarClient()
                except ValueError as exc:
                    raise CliError("gwscli_unavailable",
                                   "install the pinned gwscli executable", EXIT_FAILURE) from exc
                adapter = GwsCliSnapshotAdapter(client, connection,
                    calendar_ids={connection.collection_ref}, policy_version=policy.version,
                    time_zone=str(config_data.get("time_zone", "Asia/Manila")),
                    days_back=int(config_data.get("days_back", 2)),
                    days_forward=int(config_data.get("days_forward", 14)),
                    page_size=int(config_data.get("page_size", 2)))
            elif connection.provider == "whatsapp":
                from vex.connectors.whatsapp import (
                    AuthorizationError, IdentityMapper, MacOSKeychainSecret, StoreUnavailableError,
                    SyncSupervisor, WacliCliClient, WacliClientError, WhatsAppAdapter)
                chat_ids = config_data.get("chat_ids")
                if not isinstance(chat_ids, list) or not chat_ids:
                    raise CliError("invalid_input",
                                   "WhatsApp connection requires an explicit chat allowlist")
                store_dir = config_data.get("store_dir")
                if not isinstance(store_dir, str) or not store_dir.startswith("/"):
                    raise CliError("invalid_input",
                                   "WhatsApp connection requires an absolute private store directory")
                try:
                    client = WacliCliClient(store_dir=store_dir)
                except ValueError as exc:
                    raise CliError("wacli_unavailable",
                                   "install the pinned wacli executable", EXIT_FAILURE) from exc
                # U04: verify the linked account and store health before any content read.
                try:
                    health = client.doctor()
                except AuthorizationError as exc:
                    raise CliError("wacli_pairing_required",
                                   "pair the intended WhatsApp account before polling",
                                   EXIT_FAILURE) from exc
                except StoreUnavailableError as exc:
                    raise CliError("whatsapp_store_unavailable",
                                   "the bound WhatsApp store is missing or unreadable",
                                   EXIT_FAILURE) from exc
                except WacliClientError as exc:
                    raise CliError("provider_poll_failed",
                                   "WhatsApp health check failed", EXIT_FAILURE) from exc
                if health.get("session_revoked") is True:
                    raise CliError("wacli_session_revoked",
                                   "the linked WhatsApp session was revoked", EXIT_FAILURE)
                if health.get("authenticated") is not True:
                    raise CliError("wacli_pairing_required",
                                   "the WhatsApp session is not authenticated; pairing was "
                                   "cancelled or incomplete", EXIT_FAILURE)
                if connection.account_ref is not None and health.get("linked_jid") != connection.account_ref:
                    raise CliError("account_binding_changed",
                                   "linked WhatsApp account differs from the vault binding",
                                   EXIT_FORBIDDEN)
                secret = MacOSKeychainSecret().get_secret(vault.vault_id, connection.connection_id)
                identity = IdentityMapper(secret, self_jid=connection.account_ref)
                adapter = WhatsAppAdapter(client, sync_supervisor=SyncSupervisor(client),
                    identity=identity, connection=connection, chat_ids=frozenset(chat_ids),
                    policy_version=policy.version,
                    window_days=int(config_data.get("window_days", 30)),
                    page_size=int(config_data.get("page_size", 25)))
                _write_whatsapp_config(service, connection.connection_id,
                    {"chat_ids": list(chat_ids), "store_dir": store_dir,
                     "window_days": int(config_data.get("window_days", 30))})
            elif connection.provider == "google_drive":
                from vex.connectors.google_drive import DriveAdapter, GwsCliDriveClient
                file_ids, content_trial, publish_urls = _drive_config(config_data)
                try:
                    client = GwsCliDriveClient()
                except ValueError as exc:
                    raise CliError("gwscli_unavailable",
                                   "install the pinned gwscli executable", EXIT_FAILURE) from exc
                adapter = DriveAdapter(client, connection, file_ids=frozenset(file_ids),
                    policy_version=policy.version, content_trial_files=frozenset(content_trial),
                    publish_urls=publish_urls, page_size=int(config_data.get("page_size", 25)))
                _write_drive_config(service, connection.connection_id,
                    {"file_ids": list(file_ids), "content_trial_file_ids": list(content_trial),
                     "publish_urls": publish_urls})
            else:
                raise CliError("unsupported_provider",
                               "intake poll supports configured Gmail, Calendar, Drive, and WhatsApp")
            from vex.connectors.gmail.adapter import GmailProtocolError
            from vex.connectors.google_calendar.snapshot import SnapshotProtocolError
            from vex.connectors.google_drive import DriveProtocolError
            from vex.connectors.whatsapp import WhatsAppProtocolError
            from vex.source_contract import AuthorizationAdapterError, RetryableAdapterError
            try:
                result = service.run_poll(adapter, page_budget=args.page_budget,
                                          connection_id=connection.connection_id)
            except (GmailProtocolError, SnapshotProtocolError, DriveProtocolError, WhatsAppProtocolError,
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
        source_filtered = any(
            (args.source_kind, args.provider, args.source_connection, args.source_object_id)
        )
        try:
            response = search(
                vault,
                args.query,
                filters=SearchFilters(
                    types=(typ,) if typ else (("source_artifact",) if source_filtered else ()),
                    product_category=category,
                    product_availability=availability,
                    related_id=related,
                    source_kinds=(args.source_kind,) if args.source_kind else (),
                    providers=(args.provider,) if args.provider else (),
                    connection_id=args.source_connection,
                    object_id=args.source_object_id,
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
        result = (
            receive_sync(vault, args.remote, branch)
            if args.receive_only
            else sync(vault, args.remote, branch)
        )
        payload = {
            **_jsonable(result),
            "git_status": _git(vault.root, "status", "--short", "--branch"),
        }
        if result.status in {"dirty_worktree", "conflict", "remote_advanced", "receive_refused"}:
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
    except (CliError, CaseCliError) as exc:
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
