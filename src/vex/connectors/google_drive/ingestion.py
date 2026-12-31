"""Review-gated, one-off Drive ingestion through the shared intake service."""

from __future__ import annotations

from collections.abc import Iterable

from vex.intake import IntakeFailure, IntakeService, PolicyRule
from vex.source_contract import ConnectionConfig

from .adapter import DriveAdapter, DriveProtocolError
from .client import DriveClient
from .links import SessionStatus, authorize_drive_link, parse_drive_file_url
from .search import GwsCliDriveSearchClient


class IngestionConfirmationRequired(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _selection(values: Iterable[str]) -> frozenset[str]:
    if isinstance(values, str):
        raise DriveProtocolError("invalid_file_selection")
    try:
        selected = frozenset(values)
    except TypeError as exc:
        raise DriveProtocolError("invalid_file_selection") from exc
    if any(not isinstance(value, str) or not value for value in selected):
        raise DriveProtocolError("invalid_file_selection")
    return selected


def _check_existing_binding(service: IntakeService, connection: ConnectionConfig, policy: PolicyRule) -> None:
    try:
        configured_connection, configured_policy = service.configured_connection(connection.connection_id)
    except IntakeFailure as exc:
        if exc.code == "connection_unknown":
            return
        raise
    if configured_connection != connection or configured_policy != policy:
        raise IntakeFailure("account_binding_changed", "connection or policy binding changed")


def _prepare_service(service: IntakeService, connection: ConnectionConfig, policy: PolicyRule) -> None:
    _check_existing_binding(service, connection, policy)
    service.configure_default(connection, policy)
    configured_connection, configured_policy = service.configured_connection(connection.connection_id)
    if configured_connection != connection or configured_policy != policy:
        raise IntakeFailure("account_binding_changed", "connection or policy binding changed")


def _result(outcome: dict, current: frozenset[str], selected: frozenset[str], **extra) -> dict:
    changed = bool(selected - current)
    if outcome.get("status") == "no_results":
        # Do not imply that an inaccessible file was ingested or added to the
        # persisted selection. The operator can retry after access is restored.
        return {**outcome, "file_ids": tuple(sorted(current)), "selection_changed": False, **extra}
    updated = current | selected
    return {**outcome, "file_ids": tuple(sorted(updated)), "selection_changed": changed, **extra}


def ingest_drive_link(
    service: IntakeService,
    *,
    connection: ConnectionConfig,
    policy: PolicyRule,
    client: DriveClient,
    url: str,
    file_ids: Iterable[str] = (),
    confirm_selection: bool = False,
    confirm_ingestion: bool = False,
    session_status: SessionStatus,
    clock=None,
) -> dict:
    """Ingest one exact Drive link into the private review queue.

    No canonical record is published by this function. The normal intake review
    and approval path remains authoritative.
    """
    if confirm_ingestion is not True:
        raise IngestionConfirmationRequired("ingestion_confirmation_required")
    file_id = parse_drive_file_url(url)
    current = _selection(file_ids)
    if file_id not in current and confirm_selection is not True:
        raise IngestionConfirmationRequired("selection_confirmation_required")
    authorize_drive_link(connection, session_status)
    _prepare_service(service, connection, policy)
    adapter = DriveAdapter(
        client,
        connection,
        file_ids=frozenset({file_id}),
        policy_version=policy.version,
        publish_urls=False,
        clock=clock,
    )
    outcome = service.accept_one_off(adapter, connection_id=connection.connection_id, limit=1)
    return _result(outcome, current, frozenset({file_id}))


def ingest_drive_search(
    service: IntakeService,
    *,
    connection: ConnectionConfig,
    policy: PolicyRule,
    client: GwsCliDriveSearchClient,
    query: str,
    selected_ids: Iterable[str] | None = None,
    file_ids: Iterable[str] = (),
    confirm_selection: bool = False,
    confirm_ingestion: bool = False,
    page_size: int = 10,
    clock=None,
) -> dict:
    """Search for candidates, then ingest only explicitly selected file IDs.

    Search authorization is enforced by ``client`` before any provider call.
    If no IDs are supplied, all candidates from the single bounded page are
    selected only after the operator confirms both ingestion and selection.
    """
    if confirm_ingestion is not True:
        raise IngestionConfirmationRequired("ingestion_confirmation_required")
    current = _selection(file_ids)
    if selected_ids is not None:
        selected = _selection(selected_ids)
        if not selected:
            raise DriveProtocolError("selection_required")
        if len(selected) > 25:
            raise DriveProtocolError("selection_too_large")
        if selected - current and not confirm_selection:
            raise IngestionConfirmationRequired("selection_confirmation_required")
    else:
        if confirm_selection is not True:
            raise IngestionConfirmationRequired("selection_confirmation_required")
        selected = None

    _check_existing_binding(service, connection, policy)
    search_result = client.search(query, page_size=page_size)
    if selected is None and search_result.has_more:
        raise DriveProtocolError("search_page_incomplete")
    candidate_ids = {item.origin.object_id for item in search_result.items}
    if selected is None:
        selected = candidate_ids
    if selected - current and confirm_selection is not True:
        raise IngestionConfirmationRequired("selection_confirmation_required")
    if not selected <= candidate_ids:
        raise DriveProtocolError("selection_not_in_search_results")
    if not selected:
        return _result(
            {"accepted": 0, "duplicate": False, "job_ids": [], "item_count": 0,
             "status": "no_results"},
            current,
            selected,
            candidate_count=0,
            selected_count=0,
            has_more=search_result.has_more,
            unavailable_count=0,
        )

    _prepare_service(service, connection, policy)
    client.authorize()
    adapter = DriveAdapter(
        client,
        connection,
        file_ids=selected,
        policy_version=policy.version,
        publish_urls=False,
        page_size=len(selected),
        clock=clock,
    )
    outcome = service.accept_one_off(adapter, connection_id=connection.connection_id, limit=len(selected))
    return _result(
        outcome,
        current,
        selected,
        candidate_count=len(search_result.items),
        selected_count=len(selected),
        has_more=search_result.has_more,
        unavailable_count=len(selected) - outcome["item_count"],
    )
