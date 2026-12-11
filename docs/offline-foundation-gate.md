# G01 offline foundation gate

G01 checks the local operator workflow across migration, Markdown editing, the
installed CLI, cited search, Git sync and receive-side validation. The automated
run uses synthetic CRM data and local services only. It needs no provider
credentials or network connection.

## Automated run

From a clean checkout with Python 3.12 and the locked environment installed:

```sh
uv run --locked pytest tests/integration/test_offline_foundation.py -q
```

The test invokes the installed `vex` entry point from the active environment.
It creates every vault and Git repository in pytest's temporary directory,
isolates Git configuration, sets `GIT_TERMINAL_PROMPT=0`, and stores LanceDB
under a separate machine-state directory. The test actor is
`g01-test-operator`. The bare receive hook authorizes only that actor.

The fixture under `tests/fixtures/offline_foundation/legacy/` contains one
synthetic Organization, one Deal imported as an investment Product, and one
buyer Opportunity linked to that Product and Organization. The migration plan
is written outside the vault, must have no blockers, and is applied with the
explicit test actor. Applying that manifest twice must return the same receipt.
A newly generated plan must contain no record changes. These are separate
checks: retry reuses the original receipt, while the new empty plan does not
create another record batch.

The test then seeds a local gated remote and clones it twice. It renames the
bare remote during the offline portion. Clone A edits a Markdown body directly
and searches for a unique token. The test checks the returned vault and record
IDs, relative path, heading, source line and byte-based revision against the
file. Clone B performs a typed update against the revision reported by `get`;
a second request with that old revision must exit 4 and leave bytes intact.
Both clones run CLI reads and validation while disconnected.

After restoring the same remote, the test verifies that sync preserves a dirty
draft, its bytes, the staging index and `HEAD`. It removes only its own draft,
then synchronizes both offline commits and checks the merge parents and remote
tip. It next creates competing edits to the Opportunity stage. The conflict
command must show base, local and incoming file contents plus the conflicting
field. A reviewed resolution is written to the reported relative path; both
clones then validate and converge while retaining both former heads.

Finally, a fresh clone attempts an ordinary Git push containing a valid Note
with a dangling relationship. The test requires the hook to reject the push,
keep the accepted SHA fixed and leave the invalid commit available locally. It
rebuilds LanceDB from a clean clone and compares citation identity, path,
heading, lines and byte revision for the gate queries. The manifest, index and
conflict data must not appear in tracked repository paths.

## Human acceptance: Obsidian

Run this against the same synthetic clone used for the automated flow. Keep its
remote unavailable while editing.

1. Open clone A as a folder vault in Obsidian.
2. Edit a synthetic note body under a heading and save it. Run
   `vex --vault PATH --json get RECORD_ID`, `validate`, and
   `search UNIQUE_BODY_TOKEN`. Confirm the CLI reads the saved text and the
   citation points to the exact relative path, heading, source lines and current
   byte revision.
3. Apply a revision-checked CLI update to another field in the same note. Reopen
   the note in Obsidian. Confirm the new field, original body and a linked
   synthetic record are visible.
4. Record OS version, Obsidian version, tested Git revision, commands, record
   ID, cited path and revision, and the resulting commit IDs below.

## Human acceptance: provisioned embedding model

Provision the L03-approved local model and its assets before disconnecting.
Use the same synthetic vault and query as the keyword check. Run the Python
search entry point with an adapter implementing the L03 `EmbeddingAdapter`
contract, or use the CLI if model configuration has since been added:

```python
from vex.search import search
from vex.vault import open_vault

response = search(open_vault("/path/to/clone-a"), "UNIQUE_BODY_TOKEN", embedding=adapter)
assert response.mode == "hybrid"
```

Record model ID, asset checksum, OS, Python and LanceDB versions, query,
returned citation and tested Git revision. Run the CLI keyword check separately.
If the model is unavailable on the acceptance machine, record that run as
missing. The deterministic adapter in the automated search suite is supplemental
hybrid coverage; it does not count as provisioned-model acceptance.

## Gate record

Record each environment's exact commands and outcome here, then copy the
evidence and any blocker into the G01 row of the implementation tracker. The
user has tentatively accepted the current L04/L05 baselines for G01. Keep those
package rows In progress until their own acceptance criteria are complete. G01
remains in progress until its provisioned-model check is recorded.

| Run | Revision / environment | Outcome | Evidence |
| --- | --- | --- | --- |
| Automated integration | macOS 15.0, Python 3.12.12, revision `cca03c1` | Passed | Focused gate: 1 passed. Full suite: 96 passed. Lock check, locked sync, Ruff and build passed. |
| Obsidian save and reopen | Obsidian 1.15.1, macOS 15.0, revision `cca03c1` | Passed | Opened `/tmp/vex-g01-obsidian`; saved `obsidian-g01-saved-marker` in `Notes/note_g01_obsidian.md`. `vex get`, keyword search and validation passed. Revision after body edit and CLI title update: `sha256:b2d64a35461f604fbf53fe4014078d2a4667abb9fad6bd482f12d98dc5017309`. Obsidian reopened the note with its body, updated title, and linked Organization. |
| Provisioned local model | macOS 15.0, revision `cca03c1` | Not run | No approved model ID or model assets are selected/provisioned. Repository `assets/` contains only the wordmark. |
| L04 and L05 baselines | User review, 2026-12-11 | Tentatively accepted for G01 | L04 and L05 package rows remain In progress pending their own acceptance criteria. |
