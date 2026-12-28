# G03 next-session checklist

Everything below is pending the human operator session. The credential-free proofs and the
API-level deployed proofs are already recorded in `docs/g03-deployed-build.md`, the G03 spec,
and the tracker — do not redo them. This checklist covers only what a person must do on the
deployed build.

## Already proven (do not repeat)

- Concurrent-edit stale → renewed review → accepted (credential-free + deployed API).
- Cross-vault isolation and revocation (credential-free + deployed membership lifecycle).
- Recovery from accepted Git history (fresh clone validates; local-clone fast-forward + `vex validate`).
- Replay/fingerprint dedup, pending crash recovery across restart, projection lag reporting.
- Privacy scan of 72 deployed surfaces — zero unauthorized metadata or excerpts.
- Session-expiry and unknown-vault non-enumerating denials.

## Prerequisites

1. The deployed build is running and reachable. Start it if needed:

   ```sh
   export VEX_WEB_CONFIG=/tmp/g03-deploy/config.json
   export VEX_WEB_HOST=0.0.0.0
   export VEX_WEB_DIAG_LOG=/tmp/g03-deploy/requests.log   # optional request observation
   uv run --locked python -m vex.web
   ```

   The config currently lists `g03-vault-a`, `g03-vault-b`, and `g03-vault-empty`. Identity
   resolves through GitHub OAuth; supply your bearer token in the browser client.

2. Confirm the repo checks are green before relying on new behavior:

   ```sh
   uv run --locked ruff check src tests
   uv run --locked pytest
   ```

## Operator browser exercises (open items)

Work through each in the browser on the deployed build and record the outcome:

- [ ] **Open each vault** (`g03-vault-a`, `g03-vault-b`, `g03-vault-empty`) and confirm
      isolation in the UI: the canary `note-g03-live` is visible in A and absent in B; the
      empty vault shows the empty state.
- [ ] **Keyboard-only review** — complete a proposal review using only the keyboard; focus is
      visible and every control is reachable.
- [ ] **Small viewport** — the dashboard remains usable at a narrow width.
- [ ] **Pending / delayed projection** — observe a write held as pending and the projection
      status (`/api/projection` reports `degraded: true` until L03 wiring lands).
- [ ] **Stale proposal review** — open `proposal-update-opportunity` in the UI and confirm the
      stale decision reloads and requires renewed review.
- [ ] **Session expiry** — an expired/invalid session is denied consistently (identical
      `403 access_denied`).
- [ ] **Daily ops scenario (O01)** — on the deployed build, run `vex ops tasks` against the
      pilot vault, attempt a denied reassignment (`vex ops task-reassign` with an unknown
      owner must exit 5 and leave state unchanged after reload), stage one Opportunity
      transition with `vex ops opportunity-stage`, and apply it through `vex review --apply`;
      confirm the committed receipt and cited readback. Gate dependencies are unchanged.
- [ ] **Intake health and schedule scenario (O02)** — on the deployed build, run
      `vex intake health`, enable and then pause one connection's schedule
      (`vex intake schedule enable/pause --connection ID`), confirm `run-schedule` reports
      `paused` for it, resume cleanly, and verify health output contains no cursor token or
      private text. Gate dependencies are unchanged.

## Measurement (open item)

- [ ] **Active review-time measurement** — time your active review in the browser session. This
      is the human measure K03 left open; record it against the K03 scenarios in
      `docs/k03-g03-handoff.md`.

## Optional

- [ ] **Two-live-identity concurrent-edit walkthrough** — requires a second GitHub account on
      the deployed build. Revision-level concurrency is already proven credential-free
      (`tests/integration/test_team_pilot.py::test_concurrent_edit_stale_requires_review`) and at
      the API level; this adds a second live identity only.

## Closing G03

G03 is accepted only when the operator items above have evidence. After the session:

1. Record outcomes against the K03 scenarios in `docs/k03-g03-handoff.md`.
2. Update `docs/g03-deployed-build.md` (mark completed open actions), the G03 work-package spec,
   and the G03 tracker row with exact results and the gate decision.
3. Keep incomplete runs pending and name the failed or missing condition.

## After G03

The next gate is **G04 (packaged release)**, which depends on G03 and C01–C05. See
`planning/implementation-plan.md` and the implementation tracker before starting it.