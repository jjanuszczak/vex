# Search projection compatibility

## Runtime pins

| Component | Pin | Contract |
| --- | --- | --- |
| LanceDB Python | 0.42.1 | Local embedded database; record and chunk tables, FTS index, vector search |
| Chunker | `atx-paragraph-v1` | ATX sections outside fenced blocks, paragraph packing, 1,500 character chunks |
| Embedding adapter | fastembed 0.10.0 (`semantic` extra) | Lazy import; missing extra degrades to keyword retrieval |
| Embedding model | `BAAI/bge-small-en-v1.5` (Qdrant/bge-small-en-v1.5-onnx-Q, commit `aa8f8b060edb00e03bfdd08813a2949946c8ba55`) | 384 dimensions; `model_optimized.onnx` sha256 `51f1bd0addd6e859e42c2c8021a5e5461385bb676a649f4b269aa445449f2431` |

The index lives under the local Vex state directory, keyed by vault marker ID and resolved checkout path. `VEX_STATE_DIR` can select a machine-local state base. It is never written into the Markdown vault or this code repository. Each generation contains a compatible `records` table, `chunks` table and full-text index; the manifest records the LanceDB release and changes only after both tables and the FTS index are available. Corrupt or version-mismatched generations rebuild from canonical files.

The implementation uses only local LanceDB APIs. It makes no network requests. Without an embedding adapter it performs deterministic keyword retrieval. If an adapter fails, search reports the reason and returns keyword results. Rebuilds use the same canonical snapshot and chunker version.

## Compatibility spike status

The pinned embedded API is `connect`, `create_table`, `create_index(..., config=FTS())`, `search(..., query_type="fts")`, `search(..., vector_column_name=...)` and Arrow materialization. The 9 L03 tests in place at commit `63d8da3` pass on Apple Silicon macOS 15.0 with Python 3.12.12 and LanceDB 0.42.1, and the same suite passed on ubuntu-latest in CI run 51898800009. The extended suite (14 search tests) is re-verified on both platforms by the next CI run after commit.

## Provisioned model

Model provisioning is separate from search and happens once per machine:

```sh
uv sync --locked --all-groups --extra semantic
uv run --locked --extra semantic python -c "from vex.search import provision_model; provision_model()"
```

Assets land under `<state base>/models/BAAI-bge-small-en-v1.5` (the state base follows `VEX_STATE_DIR`, defaulting to `~/.local/share/vex`). After provisioning, refresh, rebuild and search run fully offline: the opt-in smoke test blocks every non-loopback socket connection and still returns hybrid results with exact citations. With the extra absent (CI and fresh checkouts) the smoke tests skip and ordinary retrieval is deterministic keyword mode; with the extra present but assets absent and the network blocked, retrieval degrades to keyword with a reported reason. `VEX_MODEL_CACHE_DIR` overrides the smoke-test cache location.

## Acceptance measurements

On the named local synthetic corpus, 123 records and 239 chunks (the fixture vault plus 100 synthetic notes), initial refresh took 1,190 ms. Ten keyword queries had a median latency of 78.7 ms and a p95 of 84.4 ms. The exact-phrase query returned the expected record. These measurements are a local baseline, not a product latency target.

The deterministic fake adapter verifies vector storage, vector distance search, vector reuse after a one-record edit and keyword fallback when model assets are unavailable. The provisioned pilot model is `BAAI/bge-small-en-v1.5` at 384 dimensions via fastembed 0.10.0; its offline smoke run and asset-absent fallback are proven by `tests/search/test_search.py`.
