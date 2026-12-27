"""RemoteSynthesizer parses bounded claims without any live network in tests."""

from __future__ import annotations

import json


from vex.context import RemoteSynthesizer, build_context, ContextRequest
from vex.vault import initialize_vault


def _openai_response(claims: list[dict]) -> bytes:
    return json.dumps(
        {"choices": [{"message": {"content": json.dumps(claims)}}]}
    ).encode("utf-8")


def test_from_env_requires_base_url_and_model(monkeypatch):
    monkeypatch.delenv("VEX_MODEL_BASE_URL", raising=False)
    monkeypatch.delenv("VEX_MODEL_ID", raising=False)
    assert RemoteSynthesizer.from_env() is None
    monkeypatch.setenv("VEX_MODEL_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("VEX_MODEL_ID", "local-model")
    monkeypatch.setenv("VEX_MODEL_API_KEY", "secret")
    synthesizer = RemoteSynthesizer.from_env()
    assert synthesizer is not None
    assert synthesizer.model_id == "local-model"


def test_synthesize_parses_valid_claims():
    def transport(url, headers, payload):
        assert url.endswith("/chat/completions")
        assert headers["Authorization"] == "Bearer secret"
        return _openai_response(
            [
                {"text": "A supported claim.", "classification": "inference", "citation_ids": ["k1"]},
                {"text": "", "classification": "observation", "citation_ids": ["k1"]},
                {"text": "Bad classification kept as inference.", "classification": "made-up", "citation_ids": ["k1"]},
                "not-a-dict",
            ]
        )

    synthesizer = RemoteSynthesizer("https://example.invalid/v1", model_id="m", api_key="secret", transport=transport)
    claims = synthesizer.synthesize([{"text": "passage", "citation_ids": ["k1"]}], "question", 4000)
    assert claims is not None
    assert len(claims) == 2
    assert claims[1]["classification"] == "inference"


def test_synthesize_returns_none_on_unusable_response():
    def transport(url, headers, payload):
        return b"not json"

    synthesizer = RemoteSynthesizer("https://example.invalid/v1", model_id="m", transport=transport)
    assert synthesizer.synthesize([{"text": "p", "citation_ids": ["k1"]}], "q", 1000) is None


def test_transport_failure_falls_back_to_none():
    def transport(url, headers, payload):
        raise OSError("connection refused")

    synthesizer = RemoteSynthesizer("https://example.invalid/v1", model_id="m", transport=transport)
    assert synthesizer.synthesize([{"text": "p", "citation_ids": ["k1"]}], "q", 1000) is None


def test_end_to_end_synthesis_stays_inside_citation_boundary(tmp_path, monkeypatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    vault = initialize_vault(tmp_path / "vault", "vault_synth_e2e")
    (vault.root / "Notes").mkdir(parents=True, exist_ok=True)
    (vault.root / "Notes" / "note-synth-e2e.md").write_text(
        "---\nschema_version: 1\nid: note-synth-e2e\ntype: note\ntitle: Synth target\nowner_id: user_fixture\n---\nThe zephyr-quasar certification covers diligence review.\n",
        encoding="utf-8",
    )
    from vex.vault import load_snapshot

    assert load_snapshot(vault).valid

    def transport(url, headers, payload):
        request = json.loads(json.loads(payload.decode("utf-8"))["messages"][1]["content"])
        first_ids = request["passages"][0]["citation_ids"]
        return _openai_response(
            [{"text": "The certification covers diligence review.", "classification": "inference", "citation_ids": first_ids}]
        )

    synthesizer = RemoteSynthesizer("https://example.invalid/v1", model_id="m", transport=transport)
    response = build_context(
        vault,
        ContextRequest(
            contract_version=1,
            view="answer",
            vault_id="vault_synth_e2e",
            question="what does the zephyr-quasar certification cover",
            as_of=__import__("datetime").datetime(2026, 12, 10, 9, 0, tzinfo=__import__("datetime").timezone.utc),
        ),
        synthesizer=synthesizer,
    )
    assert any(claim.classification == "inference" for claim in response.claims)
    valid_ids = {citation.id for citation in response.citations}
    for claim in response.claims:
        assert claim.citation_ids
        assert all(cid in valid_ids for cid in claim.citation_ids)