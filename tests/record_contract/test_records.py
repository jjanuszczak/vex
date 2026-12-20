import json
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from vex.record_contract.models import RECORD_ADAPTER, OpportunityRecord, ProductRecord, validate_record


FIXTURE_ROOT = Path(__file__).parents[1] / "fixtures" / "crm" / "vault"


def load_yaml_records() -> list[dict]:
    """Read every frontmatter fixture as parsed data, matching L01's model boundary."""
    return [
        yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in sorted(FIXTURE_ROOT.rglob("*.yaml"))
    ]


def test_each_entity_fixture_validates() -> None:
    records = [validate_record(item) for item in load_yaml_records()]
    assert len(records) == 18
    assert {record.type for record in records} == {
        "organization", "account", "contact", "lead", "product", "opportunity",
        "source_artifact", "activity", "task", "note", "inbox_item", "proposal",
        "engagement", "workstream", "retainer", "invoice", "payment",
    }


def test_two_opportunities_can_reference_shared_product_with_distinct_terms() -> None:
    parsed = [validate_record(item) for item in load_yaml_records()]
    opportunities = [record for record in parsed if isinstance(record, OpportunityRecord)]
    assert len(opportunities) == 2
    assert all(line.product_id == "product-series-a-offering" for opp in opportunities for line in opp.product_lines)
    assert opportunities[0].product_lines[0].unit_price != opportunities[1].product_lines[0].unit_price


@pytest.mark.parametrize(
    ("changes", "expected_error"),
    [
        ({"schema_version": 2}, "unsupported_schema_version"),
        ({"id": "../outside"}, "value_error"),
        ({"id": "has whitespace"}, "value_error"),
        ({"type": "account"}, "missing"),
        ({"type": "opportunity", "stage": "prospecting"}, "literal_error"),
        ({"type": "task", "status": "waiting", "review_on": None}, "value_error"),
        ({"created_at": "2026-12-01T09:00:00"}, "value_error"),
    ],
)
def test_invalid_record_shapes_are_rejected(changes: dict, expected_error: str) -> None:
    organization = {
        "schema_version": 1,
        "id": "org-example-capital",
        "type": "organization",
        "title": "Example Capital",
        "owner_id": "user_fixture",
    }
    data = {**organization, **changes}
    with pytest.raises(ValidationError) as error:
        validate_record(data)
    assert expected_error in {item["type"] for item in error.value.errors()}


def test_required_relationships_and_calendar_dates_are_validated() -> None:
    with pytest.raises(ValidationError, match="contact_id or organization_id"):
        validate_record({
            "schema_version": 1, "id": "lead-empty", "type": "lead", "title": "Empty lead",
            "owner_id": "user_fixture", "status": "new",
        })
    bad_date = {
        "schema_version": 1, "id": "task-bad-date", "type": "task", "title": "Bad date",
        "owner_id": "user_fixture", "status": "todo", "due_on": "2026-99-99",
    }
    with pytest.raises(ValidationError):
        validate_record(bad_date)


def test_lead_score_and_method_are_optional_together() -> None:
    lead = next(item for item in load_yaml_records() if item["type"] == "lead")
    assert validate_record(lead).lead_score is None
    for score in (0, 100):
        scored = validate_record({**lead, "lead_score": score, "lead_score_method": "b2b-v1"})
        assert (scored.lead_score, scored.lead_score_method) == (score, "b2b-v1")
    for invalid in (
        {"lead_score": 5},
        {"lead_score_method": "b2b-v1"},
        *({"lead_score": score, "lead_score_method": "b2b-v1"} for score in (-1, 101, "5", True)),
    ):
        with pytest.raises(ValidationError):
            validate_record({**lead, **invalid})


def test_json_round_trip_keeps_ids_decimal_amounts_and_dates() -> None:
    raw_product = next(item for item in load_yaml_records() if item["type"] == "product")
    product = validate_record(raw_product)
    assert isinstance(product, ProductRecord)
    encoded = RECORD_ADAPTER.dump_json(product)
    restored = validate_record(json.loads(encoded))
    assert isinstance(restored, ProductRecord)
    assert restored.id == product.id
    assert restored.listed_price is not None
    assert restored.listed_price.amount == Decimal("1250.00")
    assert restored.attributes is not None
    assert restored.attributes.target_raise is not None
    assert restored.attributes.target_raise.amount == Decimal("5000000.00")
    assert json.loads(encoded)["listed_price"]["amount"] == "1250.00"


def test_missing_or_wrong_type_graph_references_are_documented_for_l01() -> None:
    # Shape validation accepts IDs; resolving existence and target entity types needs the vault graph.
    opportunity = validate_record({
        "schema_version": 1, "id": "opp-unresolved", "type": "opportunity", "title": "Unresolved",
        "owner_id": "user_fixture", "stage": "discovery", "organization_id":"missing-organization",
        "product_lines":[{"product_id":"missing-product"}],
    })
    assert isinstance(opportunity, OpportunityRecord)


def test_published_record_schema_matches_pydantic_models() -> None:
    schema_path = Path(__file__).parents[2] / "docs" / "contracts" / "crm-v1.schema.json"
    import json

    published = json.loads(schema_path.read_text(encoding="utf-8"))
    assert published == RECORD_ADAPTER.json_schema()

