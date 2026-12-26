# Vex architecture

Status: Architecture baseline agreed. Implementation choices remain subject to the spike.

## System of record

Use separate Git repositories for Vex code and vault data. The Markdown files in the local working tree are the editable CRM. Local Git commits capture offline versions. In a shared vault, the accepted commit on the designated remote branch identifies the version published to teammates and hosted clients. A personal vault can run entirely in a local checkout and add a remote on demand.

A local operational database stores cursors, job leases, retries and temporary processing state on the machine running intake. A separate evidence store is available for permitted short-lived raw inputs. LanceDB is a rebuildable projection. The local index covers valid working-tree records, including unpushed edits. The hosted index covers accepted commits.

```mermaid
flowchart LR
    E["Obsidian and text editors"] --> M["Local Markdown working tree"]
    C["CLI and local agents"] --> M
    M --> L["Local LanceDB projection"]
    L --> C
    M --> G["Git branch and validation"]
    G --> V["Accepted private Git branch"]
    V -->|"Fetch and sync"| M
    S["Scheduled connectors and Vex automation"] --> D["Shared record and policy code"]
    A["Web app and remote agents"] --> D
    D --> G
    V --> R["Hosted LanceDB projection"]
    R --> A
```

## Canonical record contract

Use a versioned envelope with stable ID, record type, title, workspace membership, owner, timestamps and type-specific validated fields. Store relationship and evidence references as stable IDs. Render Obsidian wikilinks in bodies and compatibility exports where useful. Keep one file per entity and one file per interaction or decision. Use a title slug and stable ID-derived suffix at creation. Resolve canonical references by frontmatter ID and discover their current paths from the vault snapshot. Title edits preserve the path. Preserve human Markdown body and comments on structured edits where the editor supports them. Parse YAML with safe types, reject duplicate keys and validate cross-record constraints before accepting a batch. Derived scores, briefs and search chunks carry lineage and can be regenerated. Durable human-approved notes and decisions remain canonical.

Store Products in `Products/` as YAML and Markdown records. Each Product has a stable ID, title, category and availability status. Optional fields can cover SKU, seller or issuer, listed price and currency, where applicable. Allow category-specific attributes for details such as an investment offering's target raise. Opportunities reference Products by ID and hold the proposed terms for that buyer. Index Products and their links so agents can retrieve available inventory with evidence and build the sales context for a specific buyer.

A typical Task could look like this:

```markdown
---
schema_version: 1
id: task_01example
type: task
title: Review updated diligence materials
owner_id: user_principal
status: waiting
review_on: 2026-12-14
primary_parent_id: opp_01example
evidence_ids:
  - act_01example
---
The CFO expects to send the updated forecast on Monday.
Check for the forecast before scheduling the diligence call.
```

## Local editing and Git sync

Put schema, lifecycle, provenance and mutation rules in one Python package usable by the standalone CLI, hosted API and Git validation. The CLI supports `init`, `new`, `validate`, `get`, `search`, `propose`, `review` and `sync`, with JSON output for scripts and agents. Publish the command and schema contracts with the code, along with examples and agent instructions for vault discovery and edits. Generate valid starter files and IDs through `new`. Users can also create and edit canonical files directly and run `validate` when ready. Missing or malformed fields return a file and field diagnostic. A bare checkout remains usable with a text editor and Git.

For shared vaults, use short-lived branches or a Vex sync command that submits local commits through the same protected acceptance path. Ordinary Git commands remain a supported route. The CLI can run checks locally for feedback. Enforce checks at the remote boundary on the candidate tree against current accepted state, using trusted validator code. Check schema, links, lifecycle, source uniqueness and branch actor permissions. Keep multi-record transitions in one accepted batch. A personal vault can use the same validator without setting up a server. [Git hooks](https://git-scm.com/docs/githooks), [GitHub protected branches](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-protected-branches/about-protected-branches)

Fetch before publishing. Preserve pending edits, including untracked record drafts, and report what blocked sync. Compare parsed frontmatter by record ID and field across the base, local and incoming versions before accepting a Git merge, including merges that Git can resolve textually. Treat delete-versus-edit, divergent changes to the same field, and overlapping body edits as conflicts. Show the competing values and keep both versions recoverable. Validate the resolution before publishing. Recheck editable files before writing through the CLI and report changed-on-disk conflicts. Use record revisions or content hashes to reject stale changes through managed writers. [Git three-way file merge](https://git-scm.com/docs/git-merge-file)

The web app, remote agents and hosted ingestion use typed commands with record revisions and idempotency keys. A hosted writer creates a candidate Git change through the same validation path as a local branch. Return a pending operation until Git accepts it. Record actor, operation ID and evidence in the audit trail. On retry, look up that operation ID in accepted history. Use the authenticated account or credential for submission attribution. Git author text is display metadata.

The normal sync path never force-pushes a shared branch. Obsidian reads files directly. Use the CLI or ordinary Git branch workflow to sync. Poll or watch local edits for indexing, including files saved by Obsidian and files updated by Git. Validate before indexing. Report invalid drafts as pending validation and identify any last-good indexed revision.

## Ingestion and agent workflows

Each provider has its own adapter for authorization, fetching, checkpointing and mapping. The shared pipeline consumes a versioned source envelope with a typed payload for email messages, chat messages, calendar events, meeting notes, files and app entries. Source type controls shared intake behavior. Provider identity supplies provenance and stays available for diagnostics and reconciliation. See the [adapter contract and gold standard source records](source-ingestion.md).

1. Fetch from authorized collections using the narrowest supported access. Persist normalized inputs to the durable queue before acknowledging a webhook or advancing a cursor. Keep provider-specific recovery inside the adapter. For example, Gmail history expiration and Calendar sync-token invalidation trigger replay-safe reconciliation. [Gmail synchronization](https://developers.google.com/workspace/gmail/api/guides/sync), [Calendar synchronization](https://developers.google.com/workspace/calendar/api/guides/sync)
2. Validate normalized data, deduplicate source identities and revisions, and apply capture and sharing policy. Correlate different artifacts that describe the same event. Persist approved evidence as canonical Source Artifacts. Derive or propose CRM records from that evidence and stage weak identity matches for review.
3. Fetch authorized relationship context, extract structured observations with evidence, and compare them with existing facts. Vex produces a typed proposal with the subject, suggested patch, rationale, evidence and confidence. Deterministic policy validates or routes the proposal. Preserve source date, event date and ingestion date separately.
4. Refresh the relationship brief and task candidates after accepted mutations. Trigger bounded public research from configured events or a user request. Use public identifiers and approved context for outbound queries. Store research links, observed dates and cited claims. Treat retrieved content as evidence and enforce tool permissions outside the model. [OWASP prompt injection guidance](https://genai.owasp.org/llmrisk/llm01-prompt-injection/)

Track each proposal from pending to applied, dismissed or superseded. Save the expected record revision and policy version. Approval applies once against that revision. If new evidence or another edit changes the basis for the proposal, show the difference and request a fresh decision. Keep tentative or rejected proposals out of ordinary RAG results. Record model and prompt versions in run metadata so reviewers can reproduce the conditions that produced a suggestion.

## Human and agent interfaces

Local developers and agents operate on the vault directly or use the standalone CLI. Provide deterministic commands for relationship lookup, filtered retrieval, record creation and review. Give an autonomous local agent a scoped tool or isolated checkout when it needs less access than its host user. A process with direct access to an editable vault can read and edit its files.

The web app and remote agent API provide the same workflows over the published vault. Start remote agent scopes with search, read, capture and propose. Permission to apply a change is a distinct grant. Introduce MCP as a thin adapter once clients need it and the underlying tool contracts stabilize. [MCP Python authorization](https://py.sdk.modelcontextprotocol.io/run/authorization/)

## Search and dashboards

Use embedded LanceDB for the local and hosted indexes, with one writer for each index directory. Coalesce local file events and reconcile the working tree on demand so saves missed by a watcher are indexed. Support offline hybrid retrieval using a provisioned local embedding model. Offline answer generation requires a configured local model. A client can always return ranked evidence and citations. Maintain a typed record projection for lists and aggregates and a separate chunk projection for RAG. Keep each workspace's tables inside its own authorized index directory. Resolve workspace authorization before opening the projection and before returning citations, counts or detail views. Hosted clients call the API. The index worker publishes compatible table versions together. Hosted citations identify the accepted Git revision. Local citations identify the file, heading and working-tree content hash for uncommitted text. On failure, keep the last good generation and expose its commit and age.

For a routine write, show the accepted revision and index lag until projection catches up. When privacy or access changes, enforce the current restriction before using older generations. Withhold the affected projection until it is safe to read if its rows cannot be filtered reliably.

For the hosted projection, poll the accepted Git ref even if webhooks are enabled. Diff the last published commit against the current commit, handle adds, updates, removals and renames, and rebuild if ancestry or index integrity cannot be established. Pin the embedding model and chunker version. Embed changed text by content hash. Chunk Markdown by section and keep record ID, Git revision, heading and source links for citations. Filter by workspace and structured metadata before combining full-text and vector candidates. Expand linked records as needed and apply authorization to each expansion. Use keyword retrieval if the embedding service is unavailable and show the degraded mode. Benchmark freshness, query latency and search quality on a representative corpus. Use FastEmbed as a candidate adapter with explicit embedding generation. Validate hybrid search, per-table version pinning and cross-process reader freshness in the pinned OSS package before selecting the deployment pattern. [LanceDB OSS](https://github.com/lancedb/lancedb), [LanceDB Python SDK](https://lancedb.github.io/lancedb/python/python/)

## Access and retention

Use the vault as the access boundary. Give authorized clone holders access to the full published vault, its history and local index. Use separate vaults where membership differs. Hosted readers, editors, reviewers, administrators, agents and connectors have scoped operations within each authorized vault. The CLI can select among separately configured vaults. Avoid automatic record copying or cross-vault retrieval. Keep tokens, raw mailbox bodies, attachments, embeddings and processing state outside Git. Commit approved summaries and links fit for everyone with vault access. A clone can retain historical content after revocation. Keep sensitive evidence in revocable storage and test deletion across the index, caches and retained copies. [GitHub history and clone behavior](https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/removing-sensitive-data-from-a-repository)

Check the intended Gmail deployment against Google's restricted-scope and Limited Use requirements before enabling remote ingestion for other users. Establish consent and permitted data flows for sharing, retention and model processing. Start the pilot with only approved sources and flows. [Gmail scopes](https://developers.google.com/workspace/gmail/api/auth/scopes), [Google Workspace user data policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy)
