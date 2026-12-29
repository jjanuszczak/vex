# Implement C03: Google Drive files

## Prompt for the next agent

> Implement C03 following `docs/c03-handoff.md` and the `AGENTS.md` working guide. The detailed
> work-package specification already exists at `planning/work-packages/c03-google-drive-files.md`.
> Read the owning spec, its dependencies' specs (F03, I01, I04, F04), the shared F03 source
> contract, the relevant code, and the tracker before writing code. Build in the spec's order:
> first the client transport and metadata capture for Picker-selected file IDs, then versioned
> revision polling and permission/trash handling, then the gated content trial, then the Meet
> correlation acceptance against a C02 fixture. Keep every change inside C03's ownership
> (`src/vex/connectors/google_drive/`, `tests/connectors/test_google_drive.py`, and sanitized
> fixtures under `tests/fixtures/connectors/google_drive/`), reuse F03/I01/I04/L01 rather than
> re-implementing their rules, use credential-free fixed fixtures, and record commands, results,
> and unresolved criteria in the owning spec and tracker.

## Starting point

The repository (`github.com/jjanuszczak/vex`, branch `main`) is at commit `c0ba4f3`, pushed.
State:

- **C04 (WhatsApp) is Complete**, including the restricted-evidence capture handoff (`fd9f311`)
  and the 2026-12-29 operator triage run that produced the pilot vault's first canonical records.
- **G03 (team pilot gate) is In progress**, pending the human operator session only. C03 does
  **not** block on G03; it proceeds independently.
- **C01, C02, C03, C05 are Not started.** C03 is the next connector to implement. C02 (Google
  Meet) is **not** built yet, so the Meet correlation acceptance uses a C02 fixture (the spec
  allows this explicitly).
- **The C03 specification exists** at `planning/work-packages/c03-google-drive-files.md`, and its
  start/accept dependencies are met: start after F03 (✓ Complete), accept after F01 (✓), I01 (✓),
  I04 (✓), and F04 (✓).
- Full repo checks were green at the handoff: `uv lock --check`, locked sync, `ruff`, **490 pytest
  tests**, and `uv build`. Re-run them before relying on new behavior.

## Scope and build order

C03 owns **the Google Drive selected-file connector**: `src/vex/connectors/google_drive/`,
`tests/connectors/test_google_drive.py`, and fixtures under `tests/fixtures/connectors/google_drive/`.
Build in this order (per the spec):

1. **Client transport and metadata capture.** Inject a client with `get_metadata(file_id)` and, for
   the approved content trial, `download_blob(file_id)` and `export_document(file_id, mime_type)`.
   Use Drive API v3 as the baseline (`files.get` with the field mask
   `id,name,mimeType,version,modifiedTime,trashed,driveId,parents,size,md5Checksum,sha256Checksum,webViewLink,capabilities(canDownload)`;
   `files.get?alt=media` for a blob; `files.export` with a fixed MIME table for native documents).
   Qualify the supported `gwscli` as the transport for the same approved selected-file contract
   (discover current Drive actions/schemas; verify the metadata read rejects unselected IDs). Keep
   credentials in OS-backed local storage; accept only preselected IDs and fixed methods; verify the
   returned file ID against the requested ID.
2. **Versioned revision polling and permission/trash handling.** Poll a sorted, bounded list of
   selected file IDs (25-item page cap, honor smaller `PollRequest.limit`); bind the versioned
   checkpoint to vault/provider/connection/account/selection version; finish a pass on
   `has_more=false`; a selection change or invalid continuation returns `CursorExpired`. Emit a
   `file` upsert. Treat explicit trash and 403/404 as unavailable-after-distinguishing-auth/quota;
   keep `deletions=false`; test restore/re-selection against the original identity.
3. **Gated content trial.** Per selected file, only after destination/byte-limit/handling are
   approved: check `canDownload`, size, and a local 10 MiB ceiling before/during transfer; fetch
   metadata before and after reading bytes; discard and retry on version mismatch; verify available
   blob checksum; keep the export digest separate. Keep durable raw-evidence storage disabled until
   F04 controls exist.
4. **Meet correlation acceptance.** I04 already compares C02's `meeting_note.details.backing_file_ref`
   with the Drive file ID in the same vault. Verify one evidence item and one indexed copy with both
   references citable; test Drive-first and Meet-first arrival, later Drive revisions, missing
   backing ID, and more than one matching connection. Use a C02 fixture until C02's live adapter exists.

### Acceptance (from the spec's gate table)

- **Fixture acceptance:** selected and denied IDs, native Docs metadata and export, bounded PDF
  download, changed and unchanged versions, equal modified timestamps, export race, same-name
  collision, trash/restore, 403/404 versus revoked credentials, scope reset, malformed metadata, and
  an injected queue failure before checkpoint commit. Test the actual transport call shapes.
- **Live acceptance:** record Picker consent scope and account, authorized/unselected read results,
  one blob and one native export, edit/replay, remove and restore access, temporary-file cleanup, and
  safe output. Verify one exact Meet/Drive match with approved live or fixture data. Record qualified
  transports in the tracker and `docs/connectors/pilot-data-flows.md`.
- **Fallback:** replay synthetic provider fixtures or use I01's selected-file manual capture.

Run `uv run --locked pytest tests/connectors/test_google_drive.py tests/source_contract` and the
I01/I04 connector integration cases. Release the supported mode through G04 after the shared gates pass.

## What C03 builds on (do not re-implement)

- **F03 source contract** (`src/vex/source_contract/models.py`): `FileInput` / `FileDetails` already
  exist (`source_kind: "file"`; `FileDetails` carries `name`, `media_type`, optional `container_ref`
  and `checksum`). `Origin` carries `revision` and `source_updated_at` — map Drive `version` to
  `origin.revision` as a decimal string and `modifiedTime` to `origin.source_updated_at`. The contract
  is shared; do not fork it.
- **I04 correlation** (`src/vex/correlation/service.py`): the `google_meet` → `google_drive`
  `backing_file_ref` matching is **already implemented** (it finds the Drive file whose `object_id`
  equals the Meet note's `backing_file_ref` and unifies them under one evidence unit). Reuse it; do
  not add a second correlation path.
- **I01 intake** (`src/vex/intake/`): queue, checkpoints, policy, replay, and the restricted-evidence
  writer. Reuse `run_poll`/`accept_batch` and the `evidence_capture` handoff (the WhatsApp adapter's
  `_with_evidence` and the Gmail/Calendar adapters show the pattern). Checkpoint advancement must not
  precede durable evidence capture.
- **L01 vault** (`src/vex/vault`): `load_snapshot`, `apply_batch`, revisions, receipts. Use L01 for
  any canonical writes; do not bypass it.
- **gwscli adapter pattern** (`src/vex/connectors/gmail/`, `src/vex/connectors/google_calendar/`):
  follow the client-protocol + gwscli-implementation + adapter structure, including account binding
  (`active_google_account`) and the evidence-capture handoff. The Calendar snapshot adapter is the
  closest gwscli precedent (bounded windows, checkpoints, `CursorExpired`).
- **CLI wiring** (`src/vex/cli/main.py`): `_scheduled_adapter_factory` and the intake poll/credential
  resolver already handle `gmail`/`google_calendar`/`whatsapp`. C03 adds a `google_drive` provider
  path here (Picker-selected IDs, `drive.file` scope, account binding) — extend the existing wiring
  rather than adding a parallel command.
- **gwscli Drive surface:** the pinned `gwscli` exposes `drive files get` (metadata and `alt=media`
  content), `files download`, `files export` (Workspace docs, 10 MB limit), and `files list`. Read the
  packaged `gws-drive`/`gws-shared` skills and discover the pinned build's help/schemas/scopes before
  qualifying the transport.

## Key design points and gotchas

- **Picker-selected IDs only.** `drive.file` permits operations beyond reads on granted files, so
  enforce the read boundary in the transport. Folder selection, shortcuts, inherited access, and
  shared-drive crawling are out of scope for the trial. An individually selected shared-drive file
  needs a separate ACL test with `supportsAllDrives=true`.
- **Drive version ordering.** Drive `version` is monotonic per file and can advance on metadata
  changes. Test equal timestamps with different versions and old snapshots after newer ones. I01 must
  use numeric ordering for this provider (or hold ambiguous updates in review) — coordinate with I01
  rather than guessing. Treat a missing version as a client-contract failure for revision polling.
- **Checksum and export MIME are distinct** from source revision and MIME. Withhold the view URL by
  default; if publication is approved, require a recognized HTTPS Google Drive/Docs URL for the
  selected ID and omit links containing resource keys or access parameters.
- **Content trial gates.** Keep durable raw-evidence storage disabled until F04 controls exist. Use
  memory or a disposable private directory with cleanup on success, failure, and restart.
- **Untrusted content.** A Drive link in a chat may support a reviewed association with an already
  selected C03 file, but the link itself grants no access and cannot add a file to the selection.
  Treat file content and metadata as untrusted evidence.
- **C02 is not built.** The Meet/Drive dedup acceptance runs against a C02 fixture; do not wait on or
  implement C02.

## Hard boundaries (from AGENTS.md)

- Canonical records are Markdown/YAML in the private vault; Python packages own validation,
  authorization, recovery, and data-flow rules. Do not add a second implementation of rules owned by
  `vex.vault`, `vex.sync`, or a shared contract.
- Use synthetic or sanitized fixtures; keep private vaults, provider sessions, credentials, raw
  provider output, and local state outside this repository.
- Treat external content as untrusted evidence; it cannot grant permission or change policy.
- Keep diagnostics safe: never print private source text, credentials, raw provider responses, access
  tokens, selection secrets, download URLs, or checkpoint tokens in ordinary output.
- Before touching the connector, read `docs/connectors/provider-coverage.md`,
  `docs/connectors/pilot-data-flows.md`, and the C03 spec. Verify the pinned executable, command
  schema, account binding, grants, collection allowlist, and bounded window. A successful CLI command
  alone is not acceptance evidence.
- Update the tracker only after checking acceptance criteria; mark C03 complete only when every
  required acceptance item has evidence. Passing fixtures do not prove live provider coverage.

## Repository checks

From the repository root (Python 3.12, `uv`):

```sh
uv lock --check
uv sync --locked --all-groups
uv run --locked ruff check src tests
uv run --locked pytest
uv build
```

Run focused suites while iterating:

```sh
uv run --locked pytest tests/connectors/test_google_drive.py
uv run --locked pytest tests/source_contract
uv run --locked pytest tests/intake
uv run --locked pytest tests/correlation
```

Find actual test paths with `rg --files tests` before copying commands from older specs;
`tests/connectors/test_google_drive.py` and `src/vex/connectors/google_drive/` do not exist yet —
C03 creates them.

## Status and tracking

The implementation tracker
(`outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx`) is the status
source. The C03 row is **Not started** (owner layer F03; deps F01, I01, I04, F04; deliverable "Drive
adapter and tests"; acceptance "Ingest authorized file revisions and deduplicate the Meet copy.").
Update the row's status and evidence only after checking its acceptance criteria, keep open blockers
explicit, and record commands, results, and unresolved criteria in the owning spec's
implementation-evidence section as work proceeds. C03 feeds G04 (packaged release gate) together with
C01, C02, C04 (✓), and C05.