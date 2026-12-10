"""Provider adapter handoff types; queue durability and retry policy belong to I01."""

from __future__ import annotations

from typing import Annotated, Literal, Protocol, TypeAlias, Union

from pydantic import Field, model_validator

from .models import (
    ConnectionId,
    OpaqueText,
    SourceKind,
    SourceModel,
    SourceInput,
)


class AdapterCapabilities(SourceModel):
    polling: bool = False
    webhook_intake: bool = False
    backfill: bool = False
    edits: bool = False
    deletions: bool = False
    attachments: bool = False


class AdapterDescriptor(SourceModel):
    provider: OpaqueText
    source_kinds: list[SourceKind] = Field(min_length=1)
    capabilities: AdapterCapabilities

    @model_validator(mode="after")
    def reject_duplicate_source_kinds(self) -> AdapterDescriptor:
        if len(set(self.source_kinds)) != len(self.source_kinds):
            raise ValueError("source_kinds must be unique")
        return self


class ConnectionConfig(SourceModel):
    """Non-secret connection scope; credentials are injected into a provider client."""

    vault_id: OpaqueText
    provider: OpaqueText
    connection_id: ConnectionId
    account_ref: OpaqueText | None = None
    collection_ref: OpaqueText | None = None


class PollRequest(SourceModel):
    connection: ConnectionConfig
    checkpoint: str | None = None
    limit: int | None = Field(default=None, gt=0)


class AdapterBatch(SourceModel):
    """One page of normalized inputs; runner commits its checkpoint only after persist."""

    connection_id: ConnectionId
    items: list[SourceInput]
    delivery_id: OpaqueText | None = None

    @model_validator(mode="after")
    def keep_items_in_connection_scope(self) -> AdapterBatch:
        if any(item.origin.connection_id != self.connection_id for item in self.items):
            raise ValueError("all batch items must belong to the batch connection")
        return self


class PollBatch(SourceModel):
    outcome: Literal["batch"] = "batch"
    batch: AdapterBatch
    proposed_checkpoint: str | None = None
    has_more: bool = False


class CursorExpired(SourceModel):
    outcome: Literal["cursor_expired"] = "cursor_expired"
    connection_id: ConnectionId
    expired_checkpoint: str | None = None
    reason: OpaqueText


PollResult: TypeAlias = Annotated[Union[PollBatch, CursorExpired], Field(discriminator="outcome")]


class VerifiedWebhookDelivery(SourceModel):
    """A provider-specific verifier must construct this before adapter normalization."""

    delivery_id: OpaqueText
    payload: dict[str, object]


class RetryableAdapterError(Exception):
    """Temporary provider or transport failure; I01 owns retry limits and backoff."""


class AuthorizationAdapterError(Exception):
    """Connection authorization failure requiring connection-level intervention."""


class SourceAdapter(Protocol):
    """Small synchronous contract implemented by provider adapters and fake fixtures."""

    @property
    def descriptor(self) -> AdapterDescriptor: ...

    def poll(self, request: PollRequest) -> PollResult: ...

    def normalize_webhook(
        self, connection: ConnectionConfig, delivery: VerifiedWebhookDelivery
    ) -> AdapterBatch: ...
