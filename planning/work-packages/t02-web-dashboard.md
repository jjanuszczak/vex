
## Implementation evidence

Complete 2026-12-27. Commands and results:

- **Browser client**: `src/vex/web/static/` ships a dependency-free client (HTML/CSS/vanilla
  JS) implementing the workspace, home, relationship, record-edit, and proposal-review
  views, with keyboard navigation, visible focus, live-region status, accessible form
  errors, and small-screen layout. Markdown renders as untrusted content.
- **Client write states**: one operation ID per exact payload reused for retry; pending
  held while acceptance is unresolved; success only on T01 confirmation with projection
  catch-up reported; stale revision reloads and requires renewed review; access loss
  discards vault-scoped state; unresolved operations recover through the operation-status
  endpoint. The pure write-state machine is exposed for testing.
- **Server transport**: `src/vex/web/server.py` serves the static client and exposes the
  T01 operations over HTTP using the same versioned commands and queries as the CLI; it
  maps authorization failures to a consistent non-enumerating denial and is runnable via
  `python -m vex.web` with environment configuration and GitHub OAuth identity.
- **Fixtures**: `tests/fixtures/web/v1/` publishes mock fixtures for each view, role, and
  write state; T01 HTTP fixtures are consumed as published.
- **Credential-free CI**: `uv run --locked pytest tests/web` — 11 passed (browse, record
  edit acceptance, proposal stage-and-apply, stale revision, non-enumerating denial,
  revoked actor, two-vault isolation, accepted-commit clone pull with validation, static
  serving over real HTTP, client accessibility structure). Full suite 369 passed; ruff
  clean; build OK.
- **Handoff**: `docs/t02-web-dashboard.md` records the views, write states, run
  instructions, the repeatable browser-to-clone walkthrough, and the G03 open actions.

Unresolved and owned: browser-only exercises (keyboard-only review, small viewport, empty
vault, delayed projection, session expiry) run against the deployed build in G03; O01 and
K01 optional views await their query and capability stabilization; projection generations
and hybrid embeddings are owned by L03/provisioning.

## Scoped search transport evidence (2026-12-30)

- `/api/search` forwards the hosted service's optional source/provenance filters, including exact Drive object identity.
- Web diagnostic logging now records only the URL path, not query strings, to avoid persisting source object IDs or sensitive search terms.
- Credential-free hosted/web tests pass, including scoped Drive transport and authorization behavior; full repository verification passed (536 passed, 2 skipped), with Ruff, lock check, and build green.
