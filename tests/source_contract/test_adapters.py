import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from vex.source_contract.adapters import (
    AdapterBatch,
    AdapterCapabilities,
    AdapterDescriptor,
    ConnectionConfig,
    CursorExpired,
    PollBatch,
    PollRequest,
    RetryableAdapterError,
    VerifiedWebhookDelivery,
)
from vex.source_contract.models import validate_source_input


FIXTURES = Path(__file__).parents[1] / "fixtures" / "sources"


class FakeAdapter:
    """Provider-free adapter used to check the handoff and durability ordering."""

    descriptor = AdapterDescriptor(
        provider="gmail",
        source_kinds=["email_message"],
        capabilities=AdapterCapabilities(polling=True, webhook_intake=True, backfill=True, edits=True),
    )

    def __init__(self) -> None:
        self.poll_checkpoints: list[str | None] = []
        self.batch = AdapterBatch(
            connection_id="conn_sales_mail",
            items=[validate_source_input(json.loads((FIXTURES / "valid" / "email-message.json").read_text()))],
        )

    def poll(self, request: PollRequest):
        self.poll_checkpoints.append(request.checkpoint)
        if request.checkpoint == "expired-cursor":
            return CursorExpired(
                connection_id=request.connection.connection_id,
                expired_checkpoint=request.checkpoint,
                reason="Provider cursor expired; reconcile this connection.",
            )
        # The same page is returned until the runner commits its proposed checkpoint.
        return PollBatch(batch=self.batch, proposed_checkpoint="cursor-page-1", has_more=True)

    def normalize_webhook(self, connection: ConnectionConfig, delivery: VerifiedWebhookDelivery) -> AdapterBatch:
        return AdapterBatch(
            connection_id=connection.connection_id,
            items=self.batch.items,
            delivery_id=delivery.delivery_id,
        )


class FakeRunner:
    """Test-only runner model; I01 owns the production persistence implementation."""

    def __init__(self, connection: ConnectionConfig) -> None:
        self.connection = connection
        self.checkpoint: str | None = "cursor-before-page"
        self.events: list[str] = []
        self.acknowledged: list[str] = []

    def accept_poll_page(self, adapter: FakeAdapter, *, fail_write: bool = False):
        result = adapter.poll(PollRequest(connection=self.connection, checkpoint=self.checkpoint))
        if isinstance(result, CursorExpired):
            return result
        if fail_write:
            self.events.append("persist_failed")
            raise RetryableAdapterError("synthetic durable write failure")
        self.events.append("persist")
        self.checkpoint = result.proposed_checkpoint
        self.events.append("checkpoint")
        return result

    def accept_webhook(self, adapter: FakeAdapter, delivery: VerifiedWebhookDelivery, *, fail_write: bool = False):
        batch = adapter.normalize_webhook(self.connection, delivery)
        if fail_write:
            self.events.append("persist_failed")
            raise RetryableAdapterError("synthetic durable write failure")
        self.events.append("persist")
        self.acknowledged.append(delivery.delivery_id)
        self.events.append("ack")
        return batch


def connection() -> ConnectionConfig:
    return ConnectionConfig(
        vault_id="vault_fixture",
        provider="gmail",
        connection_id="conn_sales_mail",
        account_ref="mailbox_primary",
    )


def test_poll_write_failure_keeps_previous_checkpoint_and_replays_batch() -> None:
    adapter = FakeAdapter()
    runner = FakeRunner(connection())
    previous = runner.checkpoint
    with pytest.raises(RetryableAdapterError):
        runner.accept_poll_page(adapter, fail_write=True)
    assert runner.checkpoint == previous
    assert runner.events == ["persist_failed"]

    result = runner.accept_poll_page(adapter)
    assert adapter.poll_checkpoints == [previous, previous]
    assert runner.events == ["persist_failed", "persist", "checkpoint"]
    assert runner.checkpoint == result.proposed_checkpoint == "cursor-page-1"
    assert result.has_more is True


def test_webhook_acknowledgment_waits_for_durable_persistence_and_replay() -> None:
    adapter = FakeAdapter()
    runner = FakeRunner(connection())
    delivery = VerifiedWebhookDelivery(delivery_id="gmail-delivery-001", payload={"message_id": "msg_001"})
    with pytest.raises(RetryableAdapterError):
        runner.accept_webhook(adapter, delivery, fail_write=True)
    assert runner.acknowledged == []

    batch = runner.accept_webhook(adapter, delivery)
    assert batch.delivery_id == delivery.delivery_id
    assert runner.acknowledged == [delivery.delivery_id]
    assert runner.events == ["persist_failed", "persist", "ack"]


def test_successful_pages_advance_only_after_persist_and_keep_pagination_state() -> None:
    adapter = FakeAdapter()
    runner = FakeRunner(connection())
    result = runner.accept_poll_page(adapter)
    assert runner.events == ["persist", "checkpoint"]
    assert runner.checkpoint == result.proposed_checkpoint
    assert result.has_more


def test_expired_cursor_is_a_typed_reset_signal() -> None:
    adapter = FakeAdapter()
    request = PollRequest(connection=connection(), checkpoint="expired-cursor")
    result = adapter.poll(request)
    assert isinstance(result, CursorExpired)
    assert result.expired_checkpoint == "expired-cursor"


def test_descriptor_and_batch_reject_bad_scopes() -> None:
    with pytest.raises(ValidationError, match="unique"):
        AdapterDescriptor(
            provider="gmail", source_kinds=["email_message", "email_message"], capabilities=AdapterCapabilities()
        )
    source = validate_source_input(json.loads((FIXTURES / "valid" / "email-message.json").read_text()))
    with pytest.raises(ValidationError, match="batch connection"):
        AdapterBatch(connection_id="conn_other", items=[source])
