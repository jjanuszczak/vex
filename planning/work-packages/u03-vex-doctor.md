# U03 Diagnose a Vex installation

Deliver `vex doctor` and `vex --vault PATH --json doctor`. Start from L04. Accept with O02. Own a diagnostic module under `src/vex/cli/` and its unit tests. The orchestrator integrates parser wiring after the active C03 changes. Read [L04](l04-developer-agent-cli.md) and [O02](o02-intake-health-scheduling.md).

## Interface and behavior

- Use the existing CLI JSON envelope. The result has `report_version: 1` and an ordered `checks` list. Each check has a stable `id`, a `status` from `ok, needs_attention, unavailable, skipped`, a stable `reason`, and optional bounded safe details and a supported next action. Include sanitized vault ID when loaded. A completed diagnostic returns exit 0 even when it finds issues. Preserve standard usage and internal failure exits.
- Order checks as Vex runtime, vault selection and validity, Git branch/upstream/worktree, relevant tool presence/version, configured connection health and schedule state, then index status. If vault selection is absent or invalid, run independent checks and mark dependent ones skipped. A connector-free vault has no missing-provider failure.
- Reuse installed version and pin definitions, L01/L02 reads, O02 health/schedule reads, and L03 status. An offline pass may report last observed health and unverified remote or grant state. Apply bounded local probes. Preserve absent stores and indexes by checking existence before opening readers that initialize state.
- The command performs no poll, fetch, login, installation, checkout write, or index rebuild. Emit no credentials, token-bearing remotes, raw identifiers, provider text, checkpoint values, evidence paths, or underlying command output. Check errors independently so one unavailable component does not suppress the rest.

## Acceptance

Use injected probes and synthetic vaults. Cover no vault, wrong vault, missing or wrong version, wrong bound account status when already known, absent index, stale schedule, and timeout. Snapshot filesystem and Git state before and after; intercept provider and network calls. Assert the ordered JSON contract and safe reason details in `tests/cli`. Publish the report contract early for U04 and U08. Update the installed CLI reference after integration.
