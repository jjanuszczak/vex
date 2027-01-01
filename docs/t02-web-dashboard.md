# T02 Web dashboard and review

T02 is complete. This document records the operator views, the client write states,
how to run the dashboard, the repeatable browser-to-clone walkthrough, and the G03
handoff. Hosted data access and accepted writes belong to T01; this is the browser
client and transport surface, built on the same versioned commands and queries as the
CLI workflows. Feature availability follows service capabilities. `/api/search` accepts
the same optional source/provenance filters as the hosted service; diagnostic logs omit
query strings so source object IDs and search terms are not written to logs.

## Operator views

| View | Behavior |
| --- | --- |
| Workspace and freshness | Choose an authorized vault; show the accepted revision, projection revision or lag, and pending operations. Switching a vault resets all vault-scoped client state. |
| Home | Authorized records and pending published proposals; daily brief and meeting prep stay behind compatible K01 capabilities. |
| Relationship detail | Typed linked records, timeline, and Tasks; observation, scheduled activity, and inferred recommendations stay identifiable; the cited version is opened where available or marked changed. |
| Record edit | Load the current record and editable fields from the contract; protect unrelated Markdown; show validation and revision conflicts; preserve the user's authorized unsaved input; require an explicit resubmit against the current revision. |
| Proposal review | Inspect exact changes, rationale, allowed evidence, dependencies, and expected revisions; apply or dismiss through the current service operation and report the accepted decision. Device-private intake review stays local. |

Server-side pagination and typed filters are used. Shareable navigation is scoped to
authorized vaults and sensitive query text is omitted from URLs, telemetry, and durable
client caches. Empty states distinguish no records, insufficient evidence, denied
access, and temporarily unavailable data. The client is built for keyboard navigation,
accessible form errors, visible focus, and small screens; Markdown renders as untrusted
content with contained external links.

## Client write states

- One operation ID is generated for the exact payload and reused for transport retry; a
  changed payload under the same ID is a new operation.
- Form state stays pending while acceptance is unresolved; success is shown only when
  T01 confirms acceptance, and the client reports when the projection catches up.
- On a stale revision the current record or proposal is reloaded and a safe comparison
  to the authorized original draft is shown; a changed decision requires renewed review.
- On losing access, affected client state is discarded and further fetches are rejected.
- Unresolved operation state is recovered on reload through the scoped operation-status
  endpoint.
- Service authorization governs every action; UI role checks govern affordances only.

## Running the dashboard

```sh
export VEX_VAULT_ROOT=/path/to/git-backed-vault
export VEX_MEMBERSHIP_STATE=/path/to/membership.sqlite3
export VEX_OPERATIONS_STATE=/path/to/operations.sqlite3
export VEX_WEB_PORT=8765
python -m vex.web
```

Identity resolves through GitHub OAuth with the verified runtime token; the client
supplies the bearer token. The server serves the static client and the T01 operations
over HTTP, mapping authorization failures to a consistent non-enumerating denial.

## Browser-to-clone walkthrough (repeatable)

1. Open the dashboard, connect with an authorized token, and choose the vault.
2. A reviewer opens a pending proposal, inspects the exact diff, and applies the
   decision; the client reports the accepted commit.
3. An operator opens a record, edits an authorized field, and submits; the client holds
   the form pending until T01 confirms acceptance.
4. Pull the accepted commit into a separate clone: `git clone --branch accepted <vault>`;
   the clone validates (`vex` whole-tree validation) and opens in Obsidian or Markdown.
5. A same-field race and a network interruption after submission are exercised: the race
   resolves to a stale-revision reload and renewed review; the interruption recovers the
   pending outcome through the operation-status endpoint.

## G03 handoff

- **Deployed build**: the static client and server run from the installed package; the
  deployment configuration, access matrix, and recovery commands are in
  `docs/t01-hosted-api.md`.
- **Role/access fixtures**: `tests/fixtures/web/v1/` publishes mock fixtures for each
  view, role, and write state; `tests/fixtures/hosted/v1/` publishes the T01 HTTP
  fixtures T02 builds against.
- **Credential-free CI**: `uv run --locked pytest tests/web` — 11 passed; full suite
  369 passed; ruff clean; build OK.
- **Unavailable optional capabilities**: O01 due/overdue/waiting-review/pipeline views
  wait for query stabilization; K01 daily brief and meeting prep wait for compatible
  context capabilities; projection generation reporting and hybrid embeddings are owned
  by L03/provisioning.
- **Open actions for G03**: exercise keyboard-only review, small viewport, empty vault,
  pending and delayed projection, validation, session expiry, and rejected or stale
  proposals in browser tests against the deployed build; confirm a workspace switch,
  back navigation, or cached response never renders another vault's content with two
  authorized vaults and a revoked actor; prove concurrent edits, cross-vault isolation,
  and recovery from accepted Git history; require zero unauthorized metadata or excerpts.

## CS05 Cases view (additive)

The dashboard adds a keyboard-accessible Cases queue view over the T01 case
routes:

- Queue views (active, unassigned, my cases, waiting, approaching deadline,
  breached) with an Account filter, a live-region status line, and per-view
  counts. List items are buttons in the tab order; selecting one opens the
  case detail.
- Case detail shows responsibility, the service clock source and state,
  internal summaries separate from recorded customer communications, open
  Tasks, the timeline, outcome, and safe external references (withheld-link
  counts reported).
- Case commands submit through `/api/case-commands` reusing the same
  write-state machine as record edits: one operation ID per exact payload,
  pending recovery through the operation-status endpoint on reload, stale
  submissions reload the case for re-review, and denials show the safe code
  and hint. Supervisor-only operations are denied for operators without the
  `case_supervise` grant.
- Narrow screens stack the queue and command forms (the existing
  `max-width: 40rem` breakpoint); the skip link, focus outlines, and live
  regions follow the existing accessibility structure.