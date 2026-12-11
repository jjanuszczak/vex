# Local intake

I01 stores provider checkpoints, replay markers, queued normalized inputs and write intents in a private SQLite database under `$XDG_STATE_HOME/vex/intake/<vault-id>/state.sqlite3` (or `~/.local/state` when unset). The database, WAL and other intake state stay outside the vault and its Git checkout. Keep this directory in the device's encrypted backup. Git alone cannot restore intake state.

An adapter is configured for a selected vault with a matching `PolicyRule`. A rule names the provider and pseudonymous connection, allowed source kinds, record owner, policy version, the fields that may be published, and explicit vault audience confirmation. Missing or mismatched policy holds publication for review. Provider URLs are withheld unless `origin.url` is explicitly allowed. Source titles are generic, and evidence pointers are never written into Markdown.

`IntakeService.accept_batch()` commits normalized jobs and a polling checkpoint in one SQLite transaction. Webhook receipts use `accept_webhook()` and do not advance a polling checkpoint. Duplicate delivery IDs with changed content fail. Poll pages are fenced by a renewable connection lease, and a page must make progress when it advertises more results. `run_poll()` accepts a page budget. Cursor expiry clears the checkpoint and marks reconciliation required; accepted heads remain available to compare during resync.

`process_next()` leases work, applies a rule, checks the provider revision head, writes through `vex.vault.apply_batch()`, and finalizes the SQLite job. The exact L01 changes and precondition are saved before the vault write so a retry can replay the same operation receipt. Unknown or tied ordering goes to policy review. Transient stale-vault failures replan from a fresh snapshot. Processed job payloads are cleared. Diagnostics expose counts and reason codes, not payloads or checkpoint values.

Manual capture is available as:

```sh
vex --vault /path/to/vault capture manual /path/to/file \
  --capture-id capture_123 --owner-id user_local \
  --summary-file /path/to/approved-summary.md --confirm-vault-audience
```

The capture reads a regular non-symlink file under the 10 MiB default size limit, hashes it, and publishes only the approved summary and minimal file metadata. It does not persist raw file bytes or provide a raw-evidence backend. Reuse the capture ID only with identical file, summary, owner and publication inputs. An optional `--provenance-url` is published only for that manually confirmed capture.

Inspect status with `vex --vault /path/to/vault intake status`. The output reports queue counts, policy review count, connection health, configured collection scope and whether a checkpoint exists. It never prints the checkpoint token.

This local slice does not include an encrypted restricted-evidence backend, evidence expiry/purge jobs, canonical deletion markers or hosted runner takeover. Raw evidence is disabled. Upstream deletion creates a local tombstone and marks the accepted source as deleted where present; previously approved Markdown remains available. Treat erasure requests as requiring operator review until the L01 reference-safe removal and search-index cleanup path is connected.
