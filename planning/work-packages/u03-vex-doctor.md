# U03 Diagnose a Vex installation

Deliver `vex doctor` and `vex --vault PATH --json doctor`. Start from L04. Accept with O02. Own a diagnostic module under `src/vex/cli/` and its unit tests. The orchestrator integrates parser wiring after the active C03 changes. Read [L04](l04-developer-agent-cli.md) and [O02](o02-intake-health-scheduling.md).

## Interface and behavior

- Use the existing CLI JSON envelope. The result has `report_version: 1` and an ordered `checks` list. Each check has a stable `id`, a `status` from `ok, needs_attention, unavailable, skipped`, a stable `reason`, and optional bounded safe details and a supported next action. Include sanitized vault ID when loaded. A completed diagnostic returns exit 0 even when it finds issues. Preserve standard usage and internal failure exits.
- Order checks as Vex runtime, vault selection and validity, Git branch/upstream/worktree, relevant tool presence/version, configured connection health and schedule state, then index status. If vault selection is absent or invalid, run independent checks and mark dependent ones skipped. A connector-free vault has no missing-provider failure.
- Reuse installed version and pin definitions, L01/L02 reads, O02 health/schedule reads, and L03 status. An offline pass may report last observed health and unverified remote or grant state. Apply bounded local probes. Preserve absent stores and indexes by checking existence before opening readers that initialize state.
- The command performs no poll, fetch, login, installation, checkout write, or index rebuild. Emit no credentials, token-bearing remotes, raw identifiers, provider text, checkpoint values, evidence paths, or underlying command output. Check errors independently so one unavailable component does not suppress the rest.

## Report contract v1 (published 2026-12-31 for U04/U08 consumption)

`vex doctor` and `vex --vault PATH --json doctor` emit the standard CLI envelope
`{"cli_version":1,"command":"doctor","result":{...}}`. The `result` object is:

```json
{
  "report_version": 1,
  "vault_id": "<sanitized vault id, or null when no vault loaded>",
  "checks": [ { "id": "...", "status": "...", "reason": "...", "details": {...}, "next_action": "..." } ]
}
```

Field semantics:

- `report_version`: always `1` for this contract; consumers reject other values.
- `vault_id`: the sanitized vault identifier when a vault loaded; `null` otherwise. Sanitization keeps `[A-Za-z0-9_-]` ids of at most 64 characters and replaces anything else with a stable `vault_<sha256 prefix>` token.
- `checks`: ordered list, exactly one entry per check ID below, in this order. Consumers may rely on the order and on the stability of IDs and reason codes within report version 1.
- Each check carries `id` (stable), `status` from `ok`, `needs_attention`, `unavailable`, `skipped`, and a stable `reason` code. `details` and `next_action` are optional; `details` is bounded, safe (no credentials, token-bearing remote URLs, raw account emails, provider text, checkpoint values, evidence paths, or underlying command output), and `next_action` names a supported command or operator step.
- Exit code is 0 for a completed diagnostic even when checks report `needs_attention`. `skipped` means the check depends on a vault that was absent or invalid. `unavailable` means the component could not be probed (for example a probe timeout); one unavailable component never suppresses the others.

Check IDs, in order:

| # | id | Depends on vault | Reason codes |
| --- | --- | --- | --- |
| 1 | `vex_runtime` | no | `runtime_ok`, `runtime_python_unsupported` |
| 2 | `vault` | n/a (it is the selection check) | `vault_loaded`, `vault_missing`, `vault_invalid` |
| 3 | `git_state` | yes | `git_ok`, `git_local_only`, `git_detached_head`, `git_dirty_worktree`, `git_upstream_missing`, `git_upstream_diverged`, `git_not_a_repository`, `probe_timeout`, `probe_failed` |
| 4 | `provider_tools` | yes | `tools_ok`, `tools_missing`, `tools_version_mismatch`, `no_configured_providers`, `probe_timeout`, `probe_failed` |
| 5 | `connection_health` | yes | `connections_healthy`, `connections_attention`, `account_binding_changed`, `no_configured_connections`, `probe_timeout`, `probe_failed` |
| 6 | `index_status` | yes | `index_ready`, `index_missing`, `index_refresh_failed`, `probe_timeout`, `probe_failed` |

Status mapping notes:

- `vex_runtime` is `ok` on a supported runtime; `unavailable` only if Python is below 3.12. `details` may carry `python` and `vex_version`.
- `vault` is `needs_attention` with `vault_missing` (no `--vault` and no marker in ancestors) or `vault_invalid` (explicit or discovered path fails L01 open); dependent checks are then `skipped` with reason `vault_unavailable`.
- `git_state` reports only local, read-only Git facts: branch name, remote names, upstream branch name, dirty flag, and local ahead/behind counts. Remote URLs are never emitted, so token-bearing remotes stay out of the report. A connector-free or remote-free vault is not a failure (`git_local_only` is `ok`).
- `provider_tools` checks only tools required by configured connections (pinned `gwscli` for Gmail/Calendar/Drive, pinned `wacli` for WhatsApp), reusing the connector pin definitions. With no configured connections the check is `ok` with `no_configured_providers`; an absent tool or version mismatch against the pin is `needs_attention` with the expected and installed versions in `details`.
- `connection_health` reuses the O02 `connection_health` read. Per-connection `details` carry `connection_id`, `provider`, `health`, `schedule_enabled`, and `account_status` (`matched`, `mismatch`, or `unverified`). An unreadable session (offline pass) leaves remote/grant state `unverified` and reports last observed health without failing. `account_binding_changed` is reported when the known bound account differs from the active session account.
- `index_status` reuses the L03 `index_status` read, which checks projection existence before opening anything; an absent index is `needs_attention` with `index_missing` and next action `vex index rebuild`. Doctor never rebuilds.

## Acceptance

Use injected probes and synthetic vaults. Cover no vault, wrong vault, missing or wrong version, wrong bound account status when already known, absent index, stale schedule, and timeout. Snapshot filesystem and Git state before and after; intercept provider and network calls. Assert the ordered JSON contract and safe reason details in `tests/cli`. Publish the report contract early for U04 and U08. Update the installed CLI reference after integration.

## Implementation evidence (2026-12-31)

`src/vex/cli/doctor.py` implements report contract v1 with injectable `DoctorProbes`; `vex doctor` and `vex --vault PATH --json doctor` are wired in `src/vex/cli/main.py` with a minimal parser registration and dispatch before vault selection, so an absent or invalid vault reports instead of failing. A completed diagnostic exits 0 even with issues; usage and internal-failure exits are preserved by the existing envelope.

Checks run in the published order (vex_runtime, vault, git_state, provider_tools, connection_health, index_status), each guarded independently so one unavailable component never suppresses the rest. The diagnostic reuses the connector pin definitions (`DEFAULT_CLI_VERSION`, `PINNED_WACLI_VERSION`), L01 `open_vault`, local read-only Git facts, the O02 `connection_health`/`ScheduleStore` reads, and the L03 `index_status` read. Store and index existence is checked before opening readers: the intake state path is computed without `_state_path`'s mkdir side effect, an absent schedule store uses a read-only stand-in, and the index status read checks projection existence first. No poll, fetch, login, install, checkout write, or index rebuild occurs. The report carries no credentials, remote URLs (so token-bearing remotes stay out), account emails, provider text, checkpoint values, evidence paths, or underlying command output; the vault ID is sanitized.

Acceptance coverage in `tests/cli/test_doctor.py` (11 tests, credential-free, injected probes and synthetic vaults):

- No vault: independent runtime check runs, vault is `vault_missing`, dependents `skipped`, exit 0, filesystem unchanged.
- Wrong vault: non-vault directory and malformed marker both report `vault_invalid` with dependents skipped.
- Missing/wrong tool version: unit tests with injected `tool_version` cover `tools_missing`, `tools_version_mismatch`, and `tools_ok` against the pinned gwscli definition; a connector-free vault reports `no_configured_providers` with no failure.
- Wrong bound account when already known: injected session status yields `account_binding_changed` with `account_status` mismatch (and no email in the report); matched and unverified (offline) states are covered separately.
- Absent index: `index_missing` with next action `vex index rebuild`; the projection root is never created.
- Stale schedule: an enabled schedule with an old run classifies `delayed` and reports `connections_attention`.
- Timeout: an injected `TimeoutError` probe yields `probe_timeout` `unavailable` while the remaining checks still run.
- Filesystem and Git snapshots before/after prove no writes and no state initialization; intercepted `socket` calls and recorded subprocess commands prove zero network calls and git-only local probes.
- Ordered JSON contract assertions and safe reason details: envelope keys, `report_version: 1`, check order, allowed statuses, and absence of URLs, emails, state paths, and local evidence paths in the serialized report; exit 0 with multiple independent issues.

Commands (repository worktree, Python 3.12, uv):

- `uv run --locked pytest tests/cli/test_doctor.py` — 11 passed.
- `uv run --locked pytest tests/cli` — 36 passed (25 pre-existing + 11 new).
- `uv run --locked ruff check src tests` — all checks passed.
- Manual smoke: `vex --json doctor` with no vault emits the contract envelope and exits 0.

Open criteria: the full repository suite, Ruff, lock check, and build run on the integrated branch after U02's parser change lands. `docs/cli.md` integration is proposed by this package (orchestrator-owned); the installed-command reference is updated only after integration.
