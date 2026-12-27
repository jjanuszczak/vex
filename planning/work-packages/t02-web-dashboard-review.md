# T02 Web dashboard and review

Planned. Start after F02 against published command fixtures and a mock T01 API. Accept after T01. Own a browser client for browsing, reviewing and editing the published vault. Hosted data access and accepted writes belong to T01. Use the same versioned commands and queries as CLI workflows. Feature availability follows service capabilities.

## Operator views

| View | First release behavior |
| --- | --- |
| Workspace and freshness | Choose an authorized vault. Show accepted revision, projection revision or lag, and pending operations. Reset all vault-scoped client state when switching. |
| Home | Show authorized relationships needing attention, recent changes and pending published proposals. Add due, overdue, waiting-review and pipeline exception views as O01 queries stabilize. Keep daily brief and meeting prep behind compatible K01 capabilities. |
| Relationship detail | Show typed linked records, timeline and Tasks. Keep observation, scheduled activity and inferred recommendations identifiable. Open the cited version where available, or indicate that it has changed. |
| Record edit | Load the current record and editable fields from the contract. Protect unrelated Markdown. Show validation and revision conflicts, preserve the user's authorized unsaved input, and require an explicit resubmit against the current revision. |
| Proposal review | Inspect exact changes, rationale, allowed evidence, dependencies and expected revisions. Show which effects the service allows the reviewer to select, and honor dependent selections. Apply or dismiss through the current service operation and report the accepted decision. Keep device-private intake review local. |

Use server-side pagination and typed filters. Keep shareable navigation scoped to authorized vaults and omit sensitive query text from URLs, telemetry and durable client caches. Empty states distinguish no records, insufficient evidence, denied access and temporarily unavailable data as allowed by the API. Design for keyboard navigation, accessible form errors, visible focus and small screens. Render Markdown as untrusted content and contain external links.

## Client write states

On submission generate one operation ID for the exact payload, then reuse it for transport retry. Keep form state pending while acceptance is unresolved. Display success only when T01 confirms acceptance and show when the projection catches up. On stale revision reload the current record or proposal and show a safe comparison to the authorized original draft. Require renewed review of a changed decision. On losing access discard affected client state and reject further fetches. Recover unresolved operation state on reload through the scoped operation-status endpoint. Use service authorization for every action. UI role checks govern affordances only.

## Implementation and acceptance

1. Publish mock fixtures for each view, role and write state. Build browse and review first. Wire T01 before adding optional O01 and K01 views.
2. Exercise keyboard-only review, small viewport, empty vault, pending and delayed projection, validation, session expiry and rejected or stale proposals in browser tests.
3. Run with two authorized vaults and a revoked actor. Confirm a workspace switch, back navigation or cached response never renders another vault's content.
4. Demonstrate a reviewer applying a published change and an operator making a supported record edit. Confirm the accepted commit pulls into a separate clone, validates and opens in Obsidian or Markdown. Test a same-field race and a network interruption after submission.
5. Hand G03 the deployed build, role/access fixtures, a repeatable browser-to-clone walkthrough and any unavailable optional workflow capabilities.
