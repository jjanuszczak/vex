from __future__ import annotations

import hashlib
import os
import shutil
import socket
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from vex.search import SearchFilters, index_status, rebuild, refresh, search
from vex.vault import initialize_vault, load_snapshot


@pytest.fixture
def vault(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VEX_STATE_DIR", str(tmp_path / "state"))
    root = tmp_path / "vault"
    vault = initialize_vault(root, "vault_search_test")
    fixture_root = Path(__file__).parents[1] / "fixtures" / "local_vault"
    for source in fixture_root.iterdir():
        if source.is_dir():
            shutil.copytree(source, root / source.name)
    note = root / "Notes" / "note-search-edit.md"
    note.write_text(
        "---\nschema_version: 1\nid: note_search_edit\ntype: note\ntitle: Search test note\n"
        "owner_id: user_test\n---\n# Diligence\n\nquasar-uncommitted-phrase lives here.\n",
        encoding="utf-8",
    )
    assert load_snapshot(vault).valid
    return vault


def test_search_indexes_uncommitted_text_with_exact_citation(vault):
    response = search(vault, "quasar-uncommitted-phrase")
    hit = next(result for result in response.results if result.record_id == "note_search_edit")
    assert hit.citation.relative_path == "Notes/note-search-edit.md"
    assert hit.citation.start_line == 10
    assert hit.citation.revision == load_snapshot(vault).documents["note_search_edit"].revision
    assert hit.citation.heading_path == ("Diligence",)

    path = vault.root / "Notes" / "note-search-edit.md"
    path.write_text(path.read_text().replace("quasar-uncommitted-phrase", "orion-revised-phrase"))
    refreshed = search(vault, "orion-revised-phrase")
    revised = next(result for result in refreshed.results if result.record_id == "note_search_edit")
    assert revised.citation.revision == load_snapshot(vault).documents["note_search_edit"].revision
    assert not search(vault, "quasar-uncommitted-phrase").results


def test_rename_delete_isolation_and_rebuild(vault, tmp_path: Path, monkeypatch):
    original = vault.root / "Notes" / "note-search-edit.md"
    moved = vault.root / "Notes" / "note-renamed.md"
    original.rename(moved)
    result = search(vault, "quasar-uncommitted-phrase")
    hit = next(row for row in result.results if row.record_id == "note_search_edit")
    assert hit.citation.relative_path == "Notes/note-renamed.md"
    moved.unlink()
    assert not search(vault, "quasar-uncommitted-phrase").results

    other_root = tmp_path / "other"
    other = initialize_vault(other_root, "vault_other")
    assert not search(other, "quasar-uncommitted-phrase").results
    status = rebuild(vault)
    assert status.generation and status.record_count > 0
    assert search(vault, "quasar-uncommitted-phrase").results == ()


def test_filters_and_exact_id(vault):
    exact = search(vault, "note_search_edit")
    assert exact.results[0].record_id == "note_search_edit"
    assert not search(
        vault, "quasar-uncommitted-phrase", filters=SearchFilters(types=("product",))
    ).results
    assert index_status(vault).refresh_state == "ready"


def test_drive_file_search_is_scoped_and_metadata_only(vault):
    filters = SearchFilters(source_kinds=("file",), providers=("google_drive",))
    response = search(vault, "Product specification.pdf", filters=filters)
    assert [hit.record_id for hit in response.results] == ["src-drive-product-sheet"]
    assert response.results[0].citation.relative_path == "Source-Artifacts/src-drive-product-sheet.md"

    exact = search(
        vault, "drive_file_045", filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",),
            connection_id="conn_sales_drive", object_id="drive_file_045"
        )
    )
    assert [hit.record_id for hit in exact.results] == ["src-drive-product-sheet"]
    assert not search(
        vault,
        "Product specification.pdf",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",), connection_id="other_connection"
        ),
    ).results
    assert not search(
        vault,
        "Product specification.pdf",
        filters=SearchFilters(
            source_kinds=("file",), providers=("google_drive",), object_id="other_file"
        ),
    ).results
    assert not search(vault, "Request for a product proposal", filters=filters).results

    source_path = vault.root / "Source-Artifacts" / "src-drive-product-sheet.md"
    source_path.write_text(
        source_path.read_text(encoding="utf-8") + "\nRaw Drive canary raw-drive-canary-7319\n",
        encoding="utf-8",
    )
    assert not search(vault, "raw-drive-canary-7319").results


def test_legacy_payload_is_excluded_but_record_remains_searchable(vault):
    note = vault.root / "Notes" / "note-legacy-search.md"
    note.write_text(
        "---\nschema_version: 1\nid: note_legacy_search\ntype: note\n"
        "title: Canonical glacier prospect\nowner_id: user_test\n"
        "legacy:\n  old_summary: legacy-only-needle-7319\n---\n"
        "Canonical body text.\n",
        encoding="utf-8",
    )
    assert load_snapshot(vault).valid

    assert any(
        hit.record_id == "note_legacy_search" for hit in search(vault, "glacier prospect").results
    )
    assert not search(vault, "legacy-only-needle-7319").results


def test_invalid_record_retains_only_labeled_last_good(vault):
    refresh(vault)
    path = vault.root / "Notes" / "note-search-edit.md"
    path.write_text("---\nid: [broken\n---\n")
    response = search(vault, "quasar-uncommitted-phrase")
    hit = next(row for row in response.results if row.record_id == "note_search_edit")
    assert hit.citation.historical
    assert hit.excerpt.startswith("[Last good indexed revision; current file is invalid]")
    assert response.validation_warnings


class FakeEmbedding:
    model_id = "fake-semantic-v1"
    dimensions = 3

    def __init__(self):
        self.batch_sizes: list[int] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.batch_sizes.append(len(texts))
        vectors = []
        for text in texts:
            lowered = text.lower()
            vectors.append(
                [
                    float("quasar" in lowered or "meteor" in lowered),
                    float("diligence" in lowered),
                    1.0,
                ]
            )
        return vectors


def test_hybrid_vectors_and_keyword_fallback(vault):
    embedding = FakeEmbedding()
    refresh(vault, embedding=embedding)
    response = search(vault, "meteor", embedding=embedding)
    assert response.mode == "hybrid"
    assert any(hit.record_id == "note_search_edit" for hit in response.results)
    initial_batch = embedding.batch_sizes[0]
    note = vault.root / "Notes" / "note-search-edit.md"
    note.write_text(note.read_text().replace("quasar-uncommitted-phrase", "meteor-updated-phrase"))
    refresh(vault, embedding=embedding)
    assert embedding.batch_sizes[-1] < initial_batch

    class OfflineModel(FakeEmbedding):
        model_id = "offline-missing-model"

        def embed(self, texts: list[str]) -> list[list[float]]:
            raise RuntimeError("model assets are not provisioned")

    degraded = search(vault, "meteor", embedding=OfflineModel())
    assert degraded.mode == "keyword"
    assert "model assets are not provisioned" in (degraded.degraded_reason or "")
    assert degraded.results


def test_duplicate_identity_and_pending_proposal_are_withheld(vault):
    duplicate = vault.root / "Notes" / "duplicate-note.md"
    duplicate.write_text((vault.root / "Notes" / "note-search-edit.md").read_text())
    response = search(vault, "quasar-uncommitted-phrase")
    assert not any(hit.record_id == "note_search_edit" for hit in response.results)
    proposals = search(vault, "advisory opportunity value")
    assert not any(hit.record_id == "proposal-update-opportunity" for hit in proposals.results)


def test_concurrent_readers_and_refresh(vault):
    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [
            pool.submit(search, vault, "quasar"),
            pool.submit(search, vault, "delivery"),
            pool.submit(refresh, vault),
        ]
    assert all(future.result() for future in futures)


def test_corrupt_manifest_rebuilds_from_vault(vault):
    before = refresh(vault)
    manifest = (
        Path(os.environ["VEX_STATE_DIR"])
        / "indexes"
        / vault.vault_id
        / hashlib.sha256(str(vault.root.resolve()).encode()).hexdigest()
        / "manifest.json"
    )
    manifest.write_text("{broken", encoding="utf-8")
    response = search(vault, "quasar")
    assert response.results
    assert response.generation != before.generation
    assert index_status(vault).refresh_state == "ready"


def test_interrupted_publish_serves_last_good_and_suppresses_deletions(vault, monkeypatch):
    import vex.search.engine as engine

    before = search(vault, "quasar-uncommitted-phrase")
    assert any(hit.record_id == "note_search_edit" for hit in before.results)

    # Delete the note so a successful build would drop it, then fail the table write.
    (vault.root / "Notes" / "note-search-edit.md").unlink()

    def fail_write(temp: Path, projection):
        raise OSError("simulated interrupted publish")

    monkeypatch.setattr(engine, "_write_tables", fail_write)
    degraded = search(vault, "quasar-uncommitted-phrase")
    assert degraded.refresh_state == "refresh_failed"
    # The known deletion is withheld from the prior generation.
    assert not any(hit.record_id == "note_search_edit" for hit in degraded.results)
    assert "simulated interrupted publish" in (degraded.degraded_reason or "")
    assert "ago" in (degraded.degraded_reason or "")
    assert index_status(vault).refresh_state == "refresh_failed"

    # A successful refresh clears the failure and indexes the new tree.
    monkeypatch.undo()
    fresh = vault.root / "Notes" / "note-after-failure.md"
    fresh.write_text(
        "---\nschema_version: 1\nid: note_after_failure\ntype: note\ntitle: After failure\n"
        "owner_id: user_test\n---\n# Recovery\n\nphoenix-recovered-phrase lives here.\n",
        encoding="utf-8",
    )
    recovered = search(vault, "phoenix-recovered-phrase")
    assert recovered.refresh_state == "ready"
    assert any(hit.record_id == "note_after_failure" for hit in recovered.results)


def test_source_citation_expansion_uses_same_visibility(vault):
    note = vault.root / "Notes" / "note-cites-source.md"
    note.write_text(
        "---\nschema_version: 1\nid: note_cites_source\ntype: note\ntitle: Note citing a source\n"
        "owner_id: user_test\nnote_kind: context\nevidence_ids:\n- src-gmail-proposal\n---\n"
        "# Context\n\nBody discussing the proposal thread.\n",
        encoding="utf-8",
    )
    response = search(vault, "Body discussing the proposal thread")
    hit = next(row for row in response.results if row.record_id == "note_cites_source")
    # The hit expands to its cited source under the same visibility rules.
    assert "src-gmail-proposal" in hit.citation.evidence_ids

    # Source artifacts are searchable by identity metadata only.
    source = search(vault, "Request for a product proposal")
    assert any(row.record_id == "src-gmail-proposal" for row in source.results)

    # Raw source body content stays out of ordinary retrieval.
    source_path = vault.root / "Source-Artifacts" / "src-gmail-proposal.md"
    source_path.write_text(
        source_path.read_text().replace(
            "Synthetic source summary.",
            "Raw provider payload zzz-raw-payload-4482 must not be indexed.",
        ),
        encoding="utf-8",
    )
    assert not search(vault, "zzz-raw-payload-4482").results
    refreshed = search(vault, "Request for a product proposal")
    assert any(row.record_id == "src-gmail-proposal" for row in refreshed.results)


def test_stable_ordering_and_citations(vault):
    first = search(vault, "diligence")
    assert len(first.results) > 1
    second = search(vault, "diligence")
    assert [hit.record_id for hit in first.results] == [hit.record_id for hit in second.results]
    assert [hit.citation for hit in first.results] == [hit.citation for hit in second.results]
    rebuild(vault)
    third = search(vault, "diligence")
    assert [hit.record_id for hit in third.results] == [hit.record_id for hit in first.results]
    assert [hit.citation for hit in third.results] == [hit.citation for hit in first.results]


SMOKE_MODEL_CACHE = Path(
    os.environ.get(
        "VEX_MODEL_CACHE_DIR",
        str(Path.home() / ".local" / "share" / "vex" / "models" / "BAAI-bge-small-en-v1.5"),
    )
)


def _disable_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Block every non-loopback connection so smoke runs prove offline behavior."""
    original_connect = socket.socket.connect

    def guarded_connect(self, address):
        host = address[0] if isinstance(address, tuple) and address else None
        if (
            host
            and host not in {"127.0.0.1", "::1", "localhost"}
            and not str(host).startswith("/")
        ):
            raise OSError(f"network disabled for smoke run: {host}")
        return original_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)


def test_provisioned_model_runs_offline(vault, monkeypatch):
    pytest.importorskip("fastembed")
    from vex.search import FastEmbedAdapter

    adapter = FastEmbedAdapter(cache_dir=SMOKE_MODEL_CACHE)
    if not adapter.provisioned:
        pytest.skip("provisioned model assets are absent; run provision_model once with network")
    _disable_network(monkeypatch)
    refresh(vault, embedding=adapter)
    response = search(vault, "quasar-uncommitted-phrase", embedding=adapter)
    assert response.mode == "hybrid"
    assert response.refresh_state == "ready"
    hit = next(result for result in response.results if result.record_id == "note_search_edit")
    assert hit.citation.relative_path == "Notes/note-search-edit.md"
    assert hit.citation.revision == load_snapshot(vault).documents["note_search_edit"].revision


def test_provisioned_model_assets_absent_degrade_to_keyword(vault, tmp_path, monkeypatch):
    pytest.importorskip("fastembed")
    from vex.search import FastEmbedAdapter

    adapter = FastEmbedAdapter(cache_dir=tmp_path / "empty-model-cache")
    _disable_network(monkeypatch)
    refresh(vault, embedding=adapter)
    response = search(vault, "quasar-uncommitted-phrase", embedding=adapter)
    assert response.mode == "keyword"
    assert response.degraded_reason
    assert any(hit.record_id == "note_search_edit" for hit in response.results)
