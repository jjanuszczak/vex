# Search projection compatibility

## Runtime pins

| Component | Pin | Contract |
| --- | --- | --- |
| LanceDB Python | 0.42.1 | Local embedded database; record and chunk tables, FTS index, vector search |
| Chunker | `atx-paragraph-v1` | ATX sections outside fenced blocks, paragraph packing, 1,500 character chunks |
| Embedding model | supplied by adapter | Adapter declares `model_id` and `dimensions`; asset provisioning is separate |

The index lives under the local Vex state directory, keyed by vault marker ID and resolved checkout path. `VEX_STATE_DIR` can select a machine-local state base. It is never written into the Markdown vault or this code repository. Each generation contains a compatible `records` table, `chunks` table and full-text index; the manifest records the LanceDB release and changes only after both tables and the FTS index are available. Corrupt or version-mismatched generations rebuild from canonical files.

The implementation uses only local LanceDB APIs. It makes no network requests. Without an embedding adapter it performs deterministic keyword retrieval. If an adapter fails, search reports the reason and returns keyword results. Rebuilds use the same canonical snapshot and chunker version.

## Compatibility spike status

The pinned embedded API is `connect`, `create_table`, `create_index(..., config=FTS())`, `search(..., query_type="fts")`, `search(..., vector_column_name=...)` and Arrow materialization. All 8 L03 tests pass on Apple Silicon macOS 15.0 with Python 3.12.12 and LanceDB 0.42.1. The repository CI also targets Ubuntu, but that platform was not available in this run.

## Acceptance measurements

On the named local synthetic corpus, 123 records and 239 chunks (the fixture vault plus 100 synthetic notes), initial refresh took 1,190 ms. Ten keyword queries had a median latency of 78.7 ms and a p95 of 84.4 ms. The exact-phrase query returned the expected record. These measurements are a local baseline, not a product latency target.

The deterministic fake adapter verifies vector storage, vector distance search, vector reuse after a one-record edit and keyword fallback when model assets are unavailable. A production model ID, asset checksum and provisioned-model smoke run remain to be selected for the pilot; the adapter is the boundary for that deployment choice.
