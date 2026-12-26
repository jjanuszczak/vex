---
name: vex-setup
description: Set up a personal Vex vault and test Gmail and Calendar intake from the default gwscli account.
---

# Set up a personal Vex pilot

Use a private vault destination outside the Vex checkout. Reuse the active
supported gwscli session. Confirm the active mailbox and primary calendar
are authorized for bounded capture under the
[pilot data flow](../../../docs/connectors/pilot-data-flows.md).

On macOS, configure or resume the vault and queue:

```sh
uv run --locked vex setup PATH --use-default-google
uv run --locked vex --vault PATH intake poll --provider gmail --page-budget 1
uv run --locked vex --vault PATH intake poll --provider google_calendar --page-budget 1
uv run --locked vex --vault PATH --json intake review
```

Rerunning setup with the same account preserves existing vault identity,
Keychain key, queue, and checkpoints. Stop the affected provider if access or
provider policy blocks a read. Preserve any successful capture from the other
provider. If the account changes, restore the bound session or use a separate
vault. Report safe reason codes and keep provider output out of diagnostics.

Use [vex-triage](../vex-triage/SKILL.md) for selected evidence, connected-model
proposals, and revision-checked approval. Verify the receipt, readable Markdown
paths, vault validation, and cited search after approval. Resume an existing
queued candidate without refetching its source.
