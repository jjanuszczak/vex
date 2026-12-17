# Local intake

For a beginner-friendly guide to vault setup, provider configuration, polling, and review decisions, see the [Vex user manual](user-manual.md).

I01 stores provider checkpoints, replay markers, queued normalized inputs and write intents in a private SQLite database under `$XDG_STATE_HOME/vex/intake/<vault-id>/state.sqlite3` (or `~/.local/state` when unset). The database, WAL and other intake state stay outside the vault and its Git checkout. Keep this directory in the device's encrypted backup. Git alone cannot restore intake state.

An adapter is configured for a selected vault with a matching `PolicyRule`. A rule names the provider and pseudonymous connection, allowed source kinds, record owner, policy version, the fields that may be published, and explicit vault audience confirmation. Missing or mismatched policy holds publication for review. Provider URLs are withheld unless `origin.url` is explicitly allowed. Source titles are generic, and evidence pointers are never written into Markdown.

`IntakeService.accept_batch()` commits normalized jobs and a polling checkpoint in one SQLite transaction. Webhook receipts use `accept_webhook()` and do not advance a polling checkpoint. Duplicate delivery IDs with changed content fail. Poll pages are fenced by a renewable connection lease, and a page must make progress when it advertises more results. `run_poll()` accepts a page budget. Cursor expiry clears the checkpoint and marks reconciliation required; accepted heads remain available to compare during resync.

`process_next()` leases work, applies a rule, checks the provider revision head, writes through `vex.vault.apply_batch()`, and finalizes the SQLite job. The exact L01 changes and precondition are saved before the vault write so a retry can replay the same operation receipt. Unknown or tied ordering goes to policy review. Transient stale-vault failures replan from a fresh snapshot. Processed payloads are cleared except for the metadata-only row retained during the bounded `source_published` follow-up state; raw source content remains only in encrypted EvidenceStore. Diagnostics expose counts and reason codes, not payloads or checkpoint values.

Manual capture is available as:

```sh
vex --vault /path/to/vault capture manual /path/to/file \
  --capture-id capture_123 --owner-id user_local \
  --summary-file /path/to/approved-summary.md --confirm-vault-audience
```

The capture reads a regular non-symlink file under the 10 MiB default size limit, hashes it, and publishes only the approved summary and minimal file metadata. It does not persist raw file bytes or provide a raw-evidence backend. Reuse the capture ID only with identical file, summary, owner and publication inputs. An optional `--provenance-url` is published only for that manually confirmed capture.

Inspect status with `vex --vault /path/to/vault intake status`. The output reports queue counts, policy review count, connection health, configured collection scope and whether a checkpoint exists. It never prints the checkpoint token.

Use `vex --vault /path/to/vault intake review` to list queued source metadata and opaque private-evidence references. Open a captured item only with `vex --vault /path/to/vault evidence open REF --revision REV --connection CONNECTION_ID`. That command checks vault, connection, local actor, current revision and expiry before printing text. Set `VEX_EVIDENCE_DIR` only for an explicitly managed local store outside repositories; production defaults to the user's local Vex evidence directory and obtains its key from macOS Keychain.

Run a configured provider connection with `vex --vault /path/to/vault intake poll --connection-file /path/outside-repositories/connection.json --page-budget 2`. The JSON file contains `connection` (F03 scope), `policy` (I01 `PolicyRule` including explicit review-capture actor/audience), plus `page_size` and provider-specific bounded-window settings. Calendar requires `calendar_ids` to equal the single `connection.collection_ref`; Gmail requires the exact approved mailbox in `connection.account_ref`. The command reports counts and sanitized status only. Review-capture jobs remain queued for triage and are not published as canonical Markdown by the poll command.

Private candidate review uses the decision flow in [the private-candidate decision specification](../planning/private-candidate-decisions.md). `vex triage --source candidate_ID` stages the source-publication diff and optional validated CRM effects from an encrypted local proposal. `vex review PROPOSAL_ID` displays the current review revision and exact diff. A combined apply writes the Source Artifact and selected effects in one L01 batch. Source-only approval publishes the Source Artifact but keeps unselected CRM effects and encrypted evidence available offline until the evidence's original expiry; the candidate remains `source_published` and can receive a later, separate CRM-effects decision. Dismissal after source publication affects only the remaining CRM effects and purges private evidence; it does not remove the already-published Source Artifact. Deferral leaves it visible. Every decision requires the current review revision and a unique operation ID.

The current Source Artifact projection contains approved metadata and an empty Markdown body. It does not store the captured email text or event description, and its provider identifier does not ensure that the source can be fetched later. Full or edited source-body publication with a content diff is a documented future requirement, not an available CLI option. See the [user manual](user-manual.md) for the distinction between current behavior and the desired flow.

The G02 local review slice includes an encrypted restricted-evidence backend, revision-pinned offline reads, expiry metadata and explicit purge. Disconnect revokes the connection and blocks candidate reads; automated purge/revocation reconciliation across every copy, canonical erasure and hosted runner takeover remain separate acceptance work. Upstream deletion creates a local tombstone and marks the accepted source as deleted where present; previously approved Markdown remains available. Treat erasure requests as requiring operator review until the L01 reference-safe removal and search-index cleanup path is connected.
