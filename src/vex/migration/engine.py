"""Conservative, manifest-driven importer for crm-logic Markdown records."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

import yaml

from vex.vault import (
    apply_batch,
    canonical_record_path,
    initialize_vault,
    load_snapshot,
    open_vault,
    render_new_document,
    revision_for,
    validate_snapshot,
)

VERSION = 1
DIR_TYPES = {
    "Organizations": "organization",
    "Accounts": "account",
    "Contacts": "contact",
    "Leads": "lead",
    "Opportunities": "opportunity",
    "Deal-Flow": "product",
    "Deals": "product",
    "Activities": "activity",
    "Tasks": "task",
    "Notes": "note",
    "Inbox": "inbox_item",
    "Source-Artifacts": "source_artifact",
    "Engagements": "engagement",
    "Workstreams": "workstream",
    "Retainers": "retainer",
    "Invoices": "invoice",
    "Payments": "payment",
}


def _valid_id(value: Any) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and not any(char.isspace() for char in value)
        and value not in {".", ".."}
        and "/" not in value
        and "\\" not in value
    )


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def _yaml_front(path: Path) -> tuple[dict[str, Any], str]:
    raw = path.read_bytes().decode("utf-8")
    match = re.match(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n|\Z)(.*)\Z", raw, re.S)
    if not match:
        raise ValueError("missing YAML frontmatter")

    class Loader(yaml.SafeLoader):
        pass

    def mapping(loader: Loader, node: yaml.MappingNode, deep: bool = False) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key_node, val_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in out or key == "<<":
                raise ValueError("invalid or duplicate YAML mapping key")
            out[key] = loader.construct_object(val_node, deep=deep)
        return out

    Loader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    return yaml.load(match.group(1), Loader=Loader) or {}, match.group(2)


def _plain(value: Any) -> Any:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(x) for x in value]
    return value


def _legacy_title(source: dict[str, Any], rel: str) -> Any:
    return (
        source.get("title")
        or source.get("name")
        or source.get("full-name")
        or source.get("organization-name")
        or source.get("account-name")
        or source.get("lead-name")
        or source.get("opportunity-name")
        or source.get("startup-name")
        or source.get("activity-name")
        or source.get("task-name")
        or source.get("note-name")
        or source.get("engagement-name")
        or source.get("retainer-name")
        or source.get("invoice-name")
        or source.get("payment-name")
        or Path(rel).stem
    )


def _parse_amount(value: Any) -> Decimal | None:
    """Parse numeric scalar text with decimal semantics; None when ambiguous."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return Decimal(text)
        except InvalidOperation:
            return None
    return None


def _money(
    value: Any,
    currency: str | None,
    *,
    required: bool,
    field: str,
    legacy: dict[str, Any],
) -> tuple[dict[str, Any] | None, list[str]]:
    """Build a Money value, or keep it in legacy and report the failure."""
    blockers: list[str] = []
    amount = _parse_amount(value)
    if amount is None:
        if value not in (None, ""):
            legacy[field] = _plain(value)
            if required:
                blockers.append(f"ambiguous amount syntax for {field}")
            else:
                legacy.setdefault("migration_warnings", []).append(
                    f"{field} kept in legacy: amount syntax ambiguous"
                )
        return None, blockers
    if not currency:
        legacy[field] = _plain(value)
        if required:
            blockers.append(f"required {field} lacks a currency")
        else:
            legacy.setdefault("migration_warnings", []).append(
                f"{field} kept in legacy: currency absent"
            )
        return None, blockers
    return {"amount": str(amount), "currency": currency}, blockers


def _mapping(
    kind: str,
    source: dict[str, Any],
    rid: str,
    owner: str,
    rel: str,
    resolve: Any,
    currency: str | None = None,
    title_by_id: dict[str, str] | None = None,
) -> tuple[dict[str, Any], str, list[str]]:
    title = _legacy_title(source, rel)
    blockers: list[str] = []
    record_currency = str(source.get("currency")).strip() if source.get("currency") else currency
    aliases = {
        "date-created": "created_at",
        "date-modified": "updated_at",
        "primary-parent": "primary_parent_id",
        "parent": "primary_parent_id",
    }
    legacy = {}
    source_owner = source.get("owner")
    owner_id = str(source_owner or owner)
    if (
        not owner_id
        or owner_id != owner_id.strip()
        or any(c.isspace() for c in owner_id)
        or "/" in owner_id
        or "\\" in owner_id
    ):
        legacy["owner"] = _plain(source_owner)
        owner_id = owner
    front: dict[str, Any] = {
        "schema_version": 1,
        "id": rid,
        "type": kind,
        "title": str(title),
        "owner_id": owner_id,
    }
    for old, new in aliases.items():
        val = source.get(old)
        if val is None:
            continue
        if old in {"primary-parent", "parent"}:
            resolved = resolve(val)
            if resolved:
                front[new] = resolved
            else:
                legacy[old] = _plain(val)
        elif isinstance(val, datetime) and val.tzinfo is not None:
            front[new] = val.isoformat()
        else:
            # Date-only or naive values are preserved for review, not mapped.
            legacy[old] = _plain(val)
            legacy.setdefault("migration_warnings", []).append(
                f"{old} kept in legacy: date-only or naive value lacks an offset"
            )
    for key in ("related_ids", "evidence_ids"):
        front[key] = []
    for key in ("secondary-links", "evidence-links"):
        if key in source:
            legacy[key] = _plain(source[key])
    related = source.get("secondary-links") or []
    evidence = source.get("evidence-links") or []
    if not isinstance(related, list):
        related = [related]
    if not isinstance(evidence, list):
        evidence = [evidence]
    front["related_ids"] = list(dict.fromkeys(x for x in (resolve(v) for v in related) if x))
    front["evidence_ids"] = list(dict.fromkeys(x for x in (resolve(v) for v in evidence) if x))
    source_ref = source.get("source-ref")
    if source_ref:
        evidence_id = resolve(source_ref, {"source_artifact", "note", "activity"})
        if evidence_id:
            front["evidence_ids"].append(evidence_id)
    if kind == "organization":
        front["domain"] = source.get("domain")
    elif kind == "account":
        org = source.get("organization")
        if org:
            front["organization_id"] = resolve(org, {"organization"})
        if not any(source.get(k) for k in ("title", "name", "account-name")):
            org_id = front.get("organization_id")
            if org_id and title_by_id and org_id in title_by_id:
                front["title"] = title_by_id[org_id]
    elif kind == "contact":
        front["email_addresses"] = [str(source["email"])] if source.get("email") else []
        front["phone_identifiers"] = [str(source["mobile"])] if source.get("mobile") else []
        refs = source.get("organization") or source.get("organizations") or []
        if not isinstance(refs, list):
            refs = [refs]
        front["organization_ids"] = [x for x in (resolve(v, {"organization"}) for v in refs) if x]
    elif kind == "lead":
        front["status"] = source.get("status", "new")
        for contact_key in ("converted-contact", "contact"):
            if source.get(contact_key):
                target = resolve(source[contact_key], {"contact"})
                if target:
                    front["contact_id"] = target
                    break
        for org_key in ("converted-organization", "organization"):
            if source.get(org_key):
                target = resolve(source[org_key], {"organization"})
                if target:
                    front["organization_id"] = target
                    break
        extra_related = []
        for key in ("converted-account", "converted-opportunities"):
            val = source.get(key)
            if val is None:
                continue
            if not isinstance(val, list):
                val = [val]
            for v in val:
                linked = resolve(v)
                if linked:
                    extra_related.append(linked)
        front["related_ids"] = list(dict.fromkeys(front["related_ids"] + extra_related))
    elif kind == "opportunity":
        stages = {
            "discovery",
            "qualified",
            "proposal",
            "negotiation",
            "paused",
            "closed-won",
            "closed-lost",
        }
        raw_stage = str(source.get("stage", "discovery"))
        front["stage"] = raw_stage if raw_stage in stages else "discovery"
        if raw_stage not in stages:
            legacy["stage"] = raw_stage
            legacy.setdefault("migration_warnings", []).append(
                "unknown opportunity stage mapped to discovery"
            )
        for old, new in (
            ("account", "account_id"),
            ("organization", "organization_id"),
            ("primary-contact", "contact_id"),
        ):
            if source.get(old):
                expected = (
                    {"account"}
                    if new == "account_id"
                    else {"organization"}
                    if new == "organization_id"
                    else {"contact"}
                )
                target = resolve(source[old], expected)
                if target:
                    front[new] = target
        deal = source.get("deal")
        if deal:
            target = resolve(deal, {"product"})
            if target:
                line: dict[str, Any] = {"product_id": target}
                # Buyer-specific offer/mandate terms stay on the Opportunity line.
                product_service = source.get("product-service")
                if product_service:
                    line["terms"] = str(product_service)
                front["product_lines"] = [line]
        source_lead = source.get("source-lead") or source.get("lead")
        if source_lead:
            lead_id = resolve(source_lead, {"lead"})
            if lead_id:
                front["related_ids"].append(lead_id)
        influencers = source.get("influencers") or []
        if not isinstance(influencers, list):
            influencers = [influencers]
        front["related_ids"].extend(x for x in (resolve(v) for v in influencers) if x)
        commercial = source.get("commercial-value")
        deal_value = source.get("deal-value")
        commercial_amount = _parse_amount(commercial)
        deal_amount = _parse_amount(deal_value)
        if (
            commercial_amount is not None
            and deal_amount is not None
            and commercial_amount != deal_amount
        ):
            legacy.setdefault("migration_warnings", []).append(
                "commercial-value and deal-value disagree; commercial-value wins"
            )
        val = commercial if commercial not in (None, "") else deal_value
        money, money_blockers = _money(
            val, record_currency, required=False, field="commercial_value", legacy=legacy
        )
        blockers.extend(money_blockers)
        if money:
            front["commercial_value"] = money
    elif kind == "product":
        availability = {"active": "available", "archived": "archived"}.get(
            str(source.get("coverage-status", "")).lower(), "unavailable"
        )
        attrs: dict[str, Any] = {}
        for old, new in (
            ("sector", "sector"),
            ("fundraising-stage", "fundraising_stage"),
            ("stage", "fundraising_stage"),
            ("traction-metrics", "traction_metrics"),
            ("location", "location"),
            ("pitch-deck-url", "pitch_deck_url"),
            ("google-drive-url", "data_room_url"),
        ):
            if source.get(old) is not None and new not in attrs:
                attrs[new] = str(_plain(source[old]))
        for old, new in (("target-raise", "target_raise"), ("valuation-cap", "valuation_cap")):
            money, money_blockers = _money(
                source.get(old), record_currency, required=False, field=new, legacy=legacy
            )
            blockers.extend(money_blockers)
            if money:
                attrs[new] = money
        for old, new in (
            ("founder-contacts", "founder_contact_ids"),
            ("related-accounts", "related_account_ids"),
            ("related-opportunities", "related_opportunity_ids"),
        ):
            vals = source.get(old) or []
            if not isinstance(vals, list):
                vals = [vals]
            expected = (
                {"contact"}
                if new == "founder_contact_ids"
                else {"account"}
                if new == "related_account_ids"
                else {"opportunity"}
            )
            attrs[new] = [x for x in (resolve(v, expected) for v in vals) if x]
        front.update(
            category="investment_offering", availability_status=availability, attributes=attrs
        )
        org = source.get("organization")
        if org:
            front["issuer_or_seller_id"] = resolve(org, {"organization", "account", "contact"})
        legacy.update(
            {k: _plain(v) for k, v in source.items() if k not in {"title", "name", "startup-name"}}
        )
    elif kind == "activity":
        front.update(activity_kind=str(source.get("activity-type", "other")), status="completed")
        when = source.get("date") or source.get("activity-date")
        if isinstance(when, datetime) and when.tzinfo is not None:
            front["occurred_at"] = when.isoformat()
        elif isinstance(when, date):
            front["occurred_on"] = when.isoformat()
        for key in ("account", "contact", "organization", "opportunity", "task", "lead"):
            target = resolve(source[key]) if source.get(key) else None
            if target:
                front["related_ids"].append(target)
    elif kind == "task":
        raw_status = str(source.get("status", "todo")).lower()
        front["status"] = {"done": "completed", "in-progress": "todo", "blocked": "waiting"}.get(
            raw_status, raw_status
        )
        for old, new in (
            ("due-date", "due_on"),
            ("review-on", "review_on"),
            ("review-date", "review_on"),
        ):
            val = source.get(old)
            if isinstance(val, date):
                front[new] = val.isoformat()
        if front["status"] == "waiting" and not front.get("review_on"):
            legacy["status"] = _plain(source.get("status"))
            blockers.append("waiting task lacks a review date; requires review")
        elif front["status"] not in {"todo", "waiting", "completed"}:
            legacy["status"] = _plain(source.get("status"))
            blockers.append(f"unknown task status; requires review: {source.get('status')!r}")
        for key in ("account", "contact", "organization", "opportunity", "lead", "activity"):
            target = resolve(source[key]) if source.get(key) else None
            if target:
                front["related_ids"].append(target)
    elif kind == "note":
        front["note_kind"] = source.get("note-type")
        derived = source.get("derived-from")
        if derived:
            evidence_id = resolve(derived)
            if evidence_id:
                front["evidence_ids"].append(evidence_id)
    elif kind == "inbox_item":
        front["status"] = source.get("status", "new")
        captured = source.get("captured-at")
        if isinstance(captured, datetime) and captured.tzinfo is not None:
            front["captured_at"] = captured.isoformat()
    elif kind == "source_artifact":
        for old, new in (
            ("source-system", "source_system"),
            ("source-type", "source_type"),
            ("source-ref", "source_ref"),
            ("url", "url"),
            ("external-id", "external_id"),
            ("revision", "revision"),
        ):
            if source.get(old) is not None:
                front[new] = str(source[old])
        container = source.get("container-source-artifact")
        if container:
            target = resolve(container, {"source_artifact"})
            if target:
                front["related_ids"].append(target)
        summary = source.get("summary-note")
        if summary:
            target = resolve(summary, {"note"})
            if target:
                front["related_ids"].append(target)
    elif kind == "engagement":
        front["status"] = source.get("status", "active")
        opp = source.get("source-opportunity")
        if opp:
            front["opportunity_id"] = resolve(opp, {"opportunity"})
        for old, new in (("start-date", "start_date"), ("end-date", "end_date")):
            val = source.get(old)
            if isinstance(val, date) and not isinstance(val, datetime):
                front[new] = val.isoformat()
            elif isinstance(val, str) and val.strip():
                front[new] = val.strip()
        money, money_blockers = _money(
            source.get("contracted-value"), record_currency, required=False,
            field="contracted_value", legacy=legacy,
        )
        blockers.extend(money_blockers)
        if money:
            front["contracted_value"] = money
        for key in ("organization", "account", "primary-contact"):
            target = resolve(source[key]) if source.get(key) else None
            if target:
                front["related_ids"].append(target)
    elif kind == "workstream":
        front["status"] = source.get("status", "active")
        parent = source.get("engagement")
        if parent:
            front["engagement_id"] = resolve(parent, {"engagement"})
    elif kind == "retainer":
        front["status"] = source.get("status")
        engagement = source.get("engagement")
        if engagement:
            front["engagement_id"] = resolve(engagement, {"engagement"})
        money, money_blockers = _money(
            source.get("amount"), record_currency, required=True, field="amount", legacy=legacy
        )
        blockers.extend(money_blockers)
        if money:
            front["amount"] = money
        if source.get("cadence"):
            front["cadence"] = str(source["cadence"])
        for old, new in (("period-start", "period_start"), ("period-end", "period_end")):
            val = source.get(old)
            if isinstance(val, date) and not isinstance(val, datetime):
                front[new] = val.isoformat()
            elif isinstance(val, str) and val.strip():
                front[new] = val.strip()
    elif kind == "invoice":
        front["status"] = source.get("status")
        engagement = source.get("engagement")
        if engagement:
            front["engagement_id"] = resolve(engagement, {"engagement"})
        for key in ("workstream", "retainer"):
            target = resolve(source[key]) if source.get(key) else None
            if target:
                front["related_ids"].append(target)
        money, money_blockers = _money(
            source.get("amount"), record_currency, required=True, field="amount", legacy=legacy
        )
        blockers.extend(money_blockers)
        if money:
            front["amount"] = money
        for old, new in (("issue-date", "issue_date"), ("due-date", "due_date")):
            val = source.get(old)
            if isinstance(val, date) and not isinstance(val, datetime):
                front[new] = val.isoformat()
            elif isinstance(val, str) and val.strip():
                front[new] = val.strip()
    elif kind == "payment":
        front["status"] = source.get("status")
        invoice = source.get("invoice")
        if invoice is not None:
            refs = invoice if isinstance(invoice, list) else [invoice]
            ids = [x for x in (resolve(v, {"invoice"}) for v in refs) if x]
            if ids:
                front["invoice_ids"] = ids
        engagement = source.get("engagement")
        if engagement:
            target = resolve(engagement, {"engagement"})
            if target:
                front["related_ids"].append(target)
        money, money_blockers = _money(
            source.get("amount"), record_currency, required=True, field="amount", legacy=legacy
        )
        blockers.extend(money_blockers)
        if money:
            front["amount"] = money
        received = source.get("received-date")
        if isinstance(received, date) and not isinstance(received, datetime):
            front["received_date"] = received.isoformat()
        elif isinstance(received, str) and received.strip():
            front["received_date"] = received.strip()
        if source.get("payment-method"):
            front["payment_method"] = str(source["payment-method"])
    else:
        legacy.update({k: _plain(v) for k, v in source.items() if k not in {"title", "name"}})
    front["related_ids"] = list(dict.fromkeys(front["related_ids"]))
    front["evidence_ids"] = list(dict.fromkeys(front["evidence_ids"]))
    if legacy:
        front["legacy"] = legacy
    body = ""
    return front, body, blockers


def _source_records(
    root: Path,
) -> tuple[list[tuple[str, Path, dict[str, Any], str]], list[dict[str, str]]]:
    records, exclusions = [], []
    for dirname, kind in DIR_TYPES.items():
        directory = root / dirname
        if not directory.exists():
            continue
        if directory.is_symlink():
            exclusions.append({"path": dirname, "reason": "symlinked managed directory"})
            continue
        for path in sorted(directory.rglob("*.md")):
            rel = path.relative_to(root).as_posix()
            if path.is_symlink() or any(
                part.startswith(".") for part in path.relative_to(root).parts
            ):
                exclusions.append({"path": rel, "reason": "symlink or hidden path"})
                continue
            try:
                front, body = _yaml_front(path)
                records.append((rel, path, front, body))
            except Exception as exc:
                exclusions.append({"path": rel, "reason": f"parse failure: {type(exc).__name__}"})
    return records, exclusions


def _rewrite_body_links(
    body: str, source_root: Path, id_for_path: dict[str, str], target_for_path: dict[str, str]
) -> tuple[str, list[str]]:
    """Rewrite resolvable wikilinks outside fenced code; report unresolved targets."""
    by_key: dict[str, list[str]] = {}
    for rel in id_for_path:
        rel_lower = rel.casefold()
        keys = {rel_lower, Path(rel).name.casefold(), Path(rel).stem.casefold()}
        if rel_lower.endswith(".md"):
            keys.add(rel_lower[:-3])
        for key in keys:
            by_key.setdefault(key, []).append(rel)
    unresolved: list[str] = []

    def replace(match: re.Match[str]) -> str:
        prefix, content = match.group(1), match.group(2)
        target, sep, alias = content.partition("|")
        path, hash_sep, anchor = target.partition("#")
        normalized = path.removesuffix(".md")
        path_hits = by_key.get(normalized.casefold(), [])
        if path_hits:
            unique = set(path_hits)
        else:
            candidates = []
            for key in (Path(normalized).name.casefold(), Path(normalized).stem.casefold()):
                candidates.extend(by_key.get(key, []))
            unique = set(candidates)
        if len(unique) != 1:
            unresolved.append(target)
            return match.group(0)
        rel = next(iter(unique))
        destination = target_for_path[rel].removesuffix(".md")
        tail = ("#" + anchor) if hash_sep else ""
        if sep:
            alias_part = "|" + alias
        elif Path(destination).name != Path(normalized).name:
            # Keep readable display text when the destination basename differs.
            alias_part = "|" + Path(normalized).name
        else:
            alias_part = ""
        return f"{prefix}{destination}{tail}{alias_part}]]"

    pattern = re.compile(r"(!?\[\[)([^\]]+)\]\]")
    out: list[str] = []
    in_fence = False
    for line in body.splitlines(keepends=True):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            out.append(line)
            continue
        out.append(pattern.sub(replace, line) if not in_fence else line)
    return "".join(out), unresolved


def plan_import(
    source_root: str | Path, vault: str | Path, options: dict[str, Any] | None = None
) -> dict[str, Any]:
    source = Path(source_root).expanduser().resolve(strict=True)
    dest = Path(vault).expanduser().resolve()
    if source == dest or source in dest.parents or dest in source.parents:
        raise ValueError("source and destination must be distinct, non-overlapping trees")
    options = options or {}
    overrides = options.get("overrides", {})
    if isinstance(overrides, (str, Path)):
        overrides = json.loads(Path(overrides).read_text(encoding="utf-8"))
    if not isinstance(overrides, dict):
        raise ValueError("overrides must be a JSON object keyed by exact source path")
    root_owner = str(options.get("default_owner", "owner_migration_review"))
    default_currency = options.get("default_currency")
    default_currency = str(default_currency).strip() if default_currency else None
    records, exclusions = _source_records(source)
    by_legacy: dict[str, list[str]] = {}
    by_path: dict[str, list[tuple[str, str]]] = {}
    by_title: dict[str, list[tuple[str, str]]] = {}
    id_for_path: dict[str, str] = {}
    type_for_path: dict[str, str] = {}
    for rel, _, front, _ in records:
        typ = DIR_TYPES[Path(rel).parts[0]]
        override = overrides.get(rel, {})
        if not isinstance(override, dict) or set(override) - {"id", "legacy_fields"}:
            raise ValueError(f"invalid override entry for {rel}")
        original_id = front.get("id")
        proposed = f"{typ.upper()}_{hashlib.sha256(rel.encode()).hexdigest()}"
        rid = str(override.get("id") or (original_id if _valid_id(original_id) else proposed))
        if not _valid_id(rid):
            raise ValueError(f"override ID is invalid for {rel}")
        id_for_path[rel] = rid
        type_for_path[rel] = typ
        by_path.setdefault(rel.casefold(), []).append((rel, typ))
        if rel.casefold().endswith(".md"):
            by_path.setdefault(rel.casefold()[:-3], []).append((rel, typ))
        by_path.setdefault(Path(rel).name.casefold(), []).append((rel, typ))
        by_path.setdefault(Path(rel).stem.casefold(), []).append((rel, typ))
        title = _legacy_title(front, rel)
        if title:
            by_title.setdefault(str(title).strip().casefold(), []).append((rel, typ))
        if front.get("id") is not None:
            by_legacy.setdefault(str(front["id"]), []).append(rel)
    unknown_overrides = set(overrides) - set(id_for_path)
    if unknown_overrides:
        raise ValueError("overrides contain unknown source paths")

    def resolve(value: Any, expected: set[str] | None = None) -> str | None:
        if value is None:
            return None
        raw = str(value).strip()
        direct = by_legacy.get(raw, [])
        if len(direct) == 1 and (expected is None or type_for_path[direct[0]] in expected):
            return id_for_path[direct[0]]
        link = raw.strip("[]")
        link = link.split("|", 1)[0].split("#", 1)[0].strip()
        link = link.removesuffix(".md")
        path_hits = by_path.get(link.casefold(), [])
        candidates = list(path_hits)
        if not path_hits:
            for key in (Path(link).name.casefold(), Path(link).stem.casefold()):
                candidates.extend(by_path.get(key, []))
            candidates.extend(by_title.get(link.casefold(), []))
        prefix_map = {
            "organization": "organization",
            "org": "organization",
            "account": "account",
            "contact": "contact",
            "lead": "lead",
            "opportunity": "opportunity",
            "product": "product",
            "deal": "product",
            "activity": "activity",
            "task": "task",
            "note": "note",
            "engagement": "engagement",
            "workstream": "workstream",
            "retainer": "retainer",
            "invoice": "invoice",
            "payment": "payment",
        }
        prefix, dash, suffix = link.partition("-")
        prefixed_type = prefix_map.get(prefix.casefold()) if dash else None
        if not path_hits and prefixed_type and (expected is None or prefixed_type in expected):
            candidates.extend(
                x for x in by_path.get(suffix.casefold(), []) if x[1] == prefixed_type
            )
            candidates.extend(
                x for x in by_path.get(Path(suffix).stem.casefold(), []) if x[1] == prefixed_type
            )
            candidates.extend(
                x for x in by_title.get(suffix.casefold(), []) if x[1] == prefixed_type
            )
        unique = {rel: typ for rel, typ in candidates if expected is None or typ in expected}
        if len(unique) == 1:
            return id_for_path[next(iter(unique))]
        return None

    snapshot = None
    if (dest / "vex-vault.json").exists():
        snapshot = load_snapshot(open_vault(dest))
    existing = snapshot.documents if snapshot else {}
    title_by_id = {id_for_path[rel]: str(_legacy_title(front, rel)) for rel, _, front, _ in records}
    rows, changes = [], []
    candidate_files = {doc.path: doc.raw for doc in existing.values()}
    target_for_path = {
        rel: (
            existing[id_for_path[rel]].path if id_for_path[rel] in existing
            else canonical_record_path(type_for_path[rel], id_for_path[rel], str(_legacy_title(old, rel)))
        )
        for rel, _, old, _ in records
    }
    for rel, path, old, body in records:
        kind = DIR_TYPES[Path(rel).parts[0]]
        legacy_id = str(old.get("id", ""))
        rid = id_for_path[rel]
        blockers = []
        if legacy_id and not _valid_id(legacy_id) and rel not in overrides:
            blockers.append(
                "invalid explicit legacy ID; review proposed deterministic ID or supply override"
            )
        if legacy_id and len(by_legacy[legacy_id]) > 1 and rel not in overrides:
            blockers.append("duplicate legacy ID requires override")
        fm, mapped_body, mapping_blockers = _mapping(
            kind, old, rid, root_owner, rel, resolve, default_currency, title_by_id
        )
        blockers.extend(mapping_blockers)
        fm["legacy"] = {
            **fm.get("legacy", {}),
            **{k: _plain(v) for k, v in old.items() if k not in fm and k not in {"id"}},
        }
        if legacy_id and legacy_id != rid:
            fm["legacy"]["legacy_id"] = legacy_id
        override = overrides.get(rel, {})
        fm["legacy"].update(_plain(override.get("legacy_fields", {})))
        rewritten_body, unresolved_links = _rewrite_body_links(
            body or mapped_body, source, id_for_path, target_for_path
        )
        rendered = render_new_document(fm, rewritten_body)
        target = target_for_path[rel]
        disposition = "create"
        if rid in existing:
            disposition = "identical" if existing[rid].raw == rendered else "conflict"
        if blockers:
            disposition = "blocked"
        if disposition == "conflict":
            blockers.append("destination has a different record with this ID")
        row = {
            "source_path": rel,
            "source_hash": _digest(path.read_bytes()),
            "legacy_id": legacy_id or None,
            "type": kind,
            "id": rid,
            "target_path": target,
            "proposed_revision": revision_for(rendered),
            "disposition": disposition,
            "warnings": (["proposed deterministic ID because the source ID is absent or invalid"]
                           if not legacy_id or not _valid_id(legacy_id) else []),
            "blocking_issues": blockers,
            "frontmatter": fm,
            "body": rewritten_body,
        }
        if not any(old.get(k) for k in ("title", "name", "full-name")) and str(fm["title"]) == Path(rel).stem:
            row["warnings"].append("title fell back to the source basename")
        for unresolved in dict.fromkeys(unresolved_links):
            row["warnings"].append(f"unresolved body link kept for review: [[{unresolved}]]")
        rows.append(row)
        if target:
            candidate_files[target] = rendered
    # Every explicit Deal-to-Opportunity link contributes a deduplicated Product line
    # to that Opportunity, including links recorded only on the Deal side.
    rows_by_id = {row["id"]: row for row in rows}
    affected: set[int] = set()
    for row in rows:
        if row["type"] != "product":
            continue
        attrs = row["frontmatter"].get("attributes") or {}
        for opp_id in attrs.get("related_opportunity_ids", []):
            opp_row = rows_by_id.get(opp_id)
            if opp_row is None or opp_row["type"] != "opportunity":
                continue
            lines = opp_row["frontmatter"].setdefault("product_lines", [])
            if not any(line.get("product_id") == row["id"] for line in lines):
                lines.append({"product_id": row["id"]})
                affected.add(id(opp_row))
    for row in rows:
        if id(row) not in affected:
            continue
        rendered = render_new_document(row["frontmatter"], row["body"])
        candidate_files[row["target_path"]] = rendered
        if row["disposition"] == "blocked" or row["id"] not in existing:
            continue
        disposition = "identical" if existing[row["id"]].raw == rendered else "conflict"
        if disposition != row["disposition"]:
            row["disposition"] = disposition
            conflict_note = "destination has a different record with this ID"
            if disposition == "conflict" and conflict_note not in row["blocking_issues"]:
                row["blocking_issues"].append(conflict_note)
            elif disposition == "identical":
                row["blocking_issues"] = [
                    note for note in row["blocking_issues"] if note != conflict_note
                ]
    candidate = validate_snapshot(
        snapshot.vault_id if snapshot else "vault_migration_test", candidate_files
    )
    parseable = candidate.documents
    # Optional links are kept only when the target will actually be written; links
    # to skipped rows are dropped so otherwise-valid records are not cascade-blocked.
    writable_ids = {row["id"] for row in rows if row["disposition"] != "blocked"}
    for row in rows:
        fm = row["frontmatter"]
        if fm.get("primary_parent_id") not in writable_ids:
            fm.pop("primary_parent_id", None)
        for field in ("related_ids", "evidence_ids", "organization_ids"):
            if field in fm:
                fm[field] = [rid for rid in fm[field] if rid in writable_ids]
        for field in (
            "account_id",
            "organization_id",
            "contact_id",
            "opportunity_id",
            "issuer_or_seller_id",
        ):
            rid = fm.get(field)
            if (
                rid
                and rid not in parseable
                and not (
                    (row["type"] == "account" and field == "organization_id")
                    or (row["type"] == "lead" and field in {"contact_id", "organization_id"})
                )
            ):
                fm.pop(field, None)
        if "product_lines" in fm:
            fm["product_lines"] = [
                line for line in fm["product_lines"] if line.get("product_id") in writable_ids
            ]
        attrs = fm.get("attributes")
        if isinstance(attrs, dict):
            for field in ("founder_contact_ids", "related_account_ids", "related_opportunity_ids"):
                attrs[field] = [rid for rid in attrs.get(field, []) if rid in writable_ids]
        if row["blocking_issues"]:
            continue
        rewritten = render_new_document(fm, row["body"])
        row["proposed_revision"] = revision_for(rewritten)
        candidate_files[row["target_path"]] = rewritten
    candidate = validate_snapshot(
        snapshot.vault_id if snapshot else "vault_migration_test", candidate_files
    )
    target_rows = {row["target_path"]: row for row in rows}
    for issue in candidate.diagnostics:
        row = target_rows.get(issue.source_file or "")
        if row:
            message = f"{'.'.join(map(str, issue.path))}: {issue.message}"
            if message not in row["blocking_issues"]:
                row["blocking_issues"].append(message)
    for row in rows:
        if row["blocking_issues"] and row["disposition"] != "conflict":
            row["disposition"] = "blocked"
    # If the operator elects to skip blocked rows, validate exactly the clean subset
    # that apply_batch would receive. Remove any records whose links only resolve
    # through a skipped row, repeating until the remaining candidate is valid.
    clean_rows = [row for row in rows if row["disposition"] == "create"]
    existing_files = {doc.path: doc.raw for doc in existing.values()}
    while clean_rows:
        selected = dict(existing_files)
        for row in clean_rows:
            selected[row["target_path"]] = render_new_document(row["frontmatter"], row["body"])
        subset = validate_snapshot(
            snapshot.vault_id if snapshot else "vault_migration_test", selected
        )
        if subset.valid:
            break
        bad_paths = {issue.source_file for issue in subset.diagnostics if issue.source_file}
        newly_blocked = [row for row in clean_rows if row["target_path"] in bad_paths]
        if not newly_blocked:
            manifest_issues = [str(issue) for issue in subset.diagnostics]
            for row in clean_rows:
                row["blocking_issues"].extend(manifest_issues)
            clean_rows = []
            break
        for row in newly_blocked:
            row["disposition"] = "blocked"
            row["blocking_issues"].extend(
                f"candidate subset: {issue.message}"
                for issue in subset.diagnostics
                if issue.source_file == row["target_path"]
            )
        clean_rows = [row for row in clean_rows if row not in newly_blocked]
    for row in clean_rows:
        changes.append(
            {"operation": "create", "frontmatter": row["frontmatter"], "body": row["body"]}
        )
    for row in rows:
        if row["disposition"] == "blocked":
            row["blocking_issues"] = list(dict.fromkeys(row["blocking_issues"]))
    commit = subprocess.run(
        ["git", "-C", str(source), "rev-parse", "HEAD"], capture_output=True, text=True
    )
    manifest = {
        "manifest_version": VERSION,
        "mapping_version": "l05-v1",
        "source_root": str(source),
        "source_commit": commit.stdout.strip() if commit.returncode == 0 else None,
        "destination_root": str(dest),
        "destination_snapshot": snapshot.fingerprint if snapshot else None,
        "options": options,
        "records": rows,
        "exclusions": exclusions,
        "counts": {},
        "warnings": [],
        "blocking_issues": [x for row in rows for x in row["blocking_issues"]],
        "changes": changes,
    }
    for row in rows:
        manifest["counts"][row["type"]] = manifest["counts"].get(row["type"], 0) + 1
    payload = {k: v for k, v in manifest.items() if k != "manifest_digest"}
    manifest["manifest_digest"] = _digest(
        json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode()
    )
    return manifest


def apply_import(
    source_root: str | Path,
    vault: str | Path,
    manifest: dict[str, Any],
    *,
    actor_id: str,
    skip_blocked: bool = False,
) -> Any:
    if manifest.get("manifest_version") != VERSION:
        raise ValueError("unsupported migration manifest version")
    supplied = manifest.get("manifest_digest")
    payload = {k: v for k, v in manifest.items() if k != "manifest_digest"}
    digest = _digest(
        json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")).encode()
    )
    if supplied != digest:
        raise ValueError("manifest digest does not match")
    if manifest.get("blocking_issues") and not skip_blocked:
        raise ValueError("manifest contains blocking issues")
    dest = Path(vault).expanduser().resolve()
    operation = "l05-import-" + hashlib.sha256(supplied.encode()).hexdigest()[:32]
    receipt = dest / ".vex-audit" / f"{hashlib.sha256(operation.encode()).hexdigest()}.json"
    # Let L01 verify an existing receipt before comparing the changed post-import snapshot.
    if (dest / "vex-vault.json").exists():
        service_vault = open_vault(dest)
        if receipt.exists():
            return apply_batch(
                service_vault,
                manifest["changes"],
                actor_id=actor_id,
                operation_id=operation,
                expected_snapshot=manifest["destination_snapshot"],
                preserve_timestamps=True,
            )
        fresh = plan_import(source_root, vault, manifest.get("options", {}))
        if fresh["manifest_digest"] != supplied:
            raise ValueError("source or destination changed; regenerate plan")
    else:
        fresh = plan_import(source_root, vault, manifest.get("options", {}))
        if fresh["manifest_digest"] != supplied:
            raise ValueError("source or destination changed; regenerate plan")
        initialize_vault(dest, "vault_migration_test")
        service_vault = open_vault(dest)
    return apply_batch(
        service_vault,
        manifest["changes"],
        actor_id=actor_id,
        operation_id=operation,
        expected_snapshot=manifest["destination_snapshot"],
        preserve_timestamps=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m vex.migration")
    sub = parser.add_subparsers(dest="command", required=True)
    plan = sub.add_parser("plan")
    plan.add_argument("--source", required=True)
    plan.add_argument("--vault", required=True)
    plan.add_argument("--manifest", required=True)
    plan.add_argument("--default-owner", default="owner_migration_review")
    plan.add_argument("--default-currency")
    plan.add_argument("--overrides")
    apply = sub.add_parser("apply")
    apply.add_argument("--source", required=True)
    apply.add_argument("--vault", required=True)
    apply.add_argument("--manifest", required=True)
    apply.add_argument("--actor-id", required=True)
    apply.add_argument("--skip-blocked", action="store_true")
    args = parser.parse_args()
    if args.command == "plan":
        options = {"default_owner": args.default_owner, "default_currency": args.default_currency}
        if args.overrides:
            options["overrides"] = json.loads(Path(args.overrides).read_text(encoding="utf-8"))
        result = plan_import(args.source, args.vault, options)
        Path(args.manifest).write_text(
            json.dumps(result, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8"
        )
        print(
            json.dumps(
                {
                    "records": len(result["records"]),
                    "blocking_issues": len(result["blocking_issues"]),
                    "exclusions": len(result["exclusions"]),
                }
            )
        )
    else:
        result = apply_import(
            args.source,
            args.vault,
            json.loads(Path(args.manifest).read_text()),
            actor_id=args.actor_id,
            skip_blocked=args.skip_blocked,
        )
        print(result.model_dump_json())


if __name__ == "__main__":
    main()
