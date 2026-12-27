# Vex CLI

Install the checkout with `uv sync`, then run `vex`. The CLI calls the vault, search and sync services directly. Keep private vaults in separate data repositories.

For a step-by-step guide for new users, see the [Vex user manual](user-manual.md). In the current private-candidate flow, the Source Artifact diff is metadata-only and its Markdown body is empty; captured provider text stays in encrypted local evidence. Full-source publication with editing or redaction is not implemented.

Global options go before the command:

```sh
vex --vault /path/to/vault --json list --type product
vex --json validate
```

Without `--vault`, Vex selects the nearest parent containing `vex-vault.json`. It never switches to another configured vault. `init` always takes its destination explicitly.

## Commands

| Command | Behavior |
| --- | --- |
| `vex setup PATH --use-default-google` | Initialize or resume a personal macOS vault and bind the active gwscli mailbox and primary calendar for private capture. |
| `vex init PATH --vault-id ID` | Initialize a vault. Repeating the same initialization succeeds. |
| `vex new TYPE --title TITLE --owner-id ID [--id ID] [--fields FILE] [--body FILE] [--operation-id ID]` | Create a schema v1 record. Fields are a JSON object; body is Markdown. An explicit operation ID requires an explicit record ID. |
| `vex get ID` | Return type, fields, relative path, byte revision and body. |
| `vex list [--type TYPE] [--related-to ID] [--category CATEGORY] [--availability STATUS]` | List valid records in type, title and ID order. Product filters select Products. Invalid drafts appear in `invalid_drafts` and are omitted. |
| `vex execute FILE` | Execute one F02 v1 JSON command. Use `-` to read stdin. Create and update use L01; `propose_changes` and `apply_proposal` use the I05 proposal service. |
| `vex validate` | Validate records, references and graph rules in the current working tree. |
| `vex search QUERY [filters] [--limit N]` | Refresh the projection and return ranked results with exact byte revisions and citations. |
| `vex brief relationship SUBJECT_ID [--as-of TS] [--time-zone TZ]` | Relationship brief: latest verified change, active Lead/Opportunity and Product context, previous interactions, open commitments, and contradictions. Claims cite exact byte revisions pinned to one snapshot. Degrades to extractive fallback when no model is provisioned. |
| `vex brief meeting --occurrence OCC [--subject ID] [--as-of TS]` | Meeting prep for one captured occurrence: participants, open commitments, quiet-hours flag, and missing pre-reads. Cancelled occurrences stay distinct from scheduled ones. |
| `vex brief daily [--as-of TS]` | Daily brief: overdue and due commitments, waiting reviews, upcoming meetings, and items requiring a decision. |
| `vex brief answer QUESTION [--as-of TS] [--limit N] [--semantic]` | Cited answer over keyword retrieval (hybrid when an embedding adapter is provisioned and `--semantic` is set). Returns ranked cited evidence, or an `insufficient_evidence` outcome when nothing matches. |

`vex brief` synthesis uses an operator-provisioned model when `VEX_MODEL_BASE_URL` and `VEX_MODEL_ID` are set (OpenAI-compatible chat completions; `VEX_MODEL_API_KEY` optional). Without a provisioned model, or with `--no-model`, briefs use the deterministic extractive fallback and report a `degraded_reason`. Synthesized claims must cite assembled passages; uncitable claims are dropped. Brief output never prints captured source text, credentials, or local evidence paths.
| `vex index status` / `vex index rebuild` | Inspect or explicitly rebuild the local projection. |
| `vex intake poll --provider gmail\|google_calendar --page-budget N` | Poll one default connection configured by setup. Recheck account and read grants before polling. |
| `vex intake poll --connection-file FILE --page-budget N` | Poll one explicitly configured Gmail or Calendar connection through I01. Review capture requires per-connection opt-in and stores text outside the vault. The command returns safe counts and reason codes. |
| `vex intake review` | List queued, deferred, policy-review and `source_published` follow-up candidates with metadata, source revisions, proposal IDs and opaque evidence references. |
| `vex evidence open REF --revision REV --connection ID` | Open one local evidence item after vault, connection, actor, expiry and revision checks. This is the only CLI command that prints captured source text. |
| `vex review [PROPOSAL_ID]` | Read a published or private proposal and its exact diff. Private candidate payloads stay encrypted outside the vault. Read-only review does not change state. |
| `vex review ID --apply --expected-revision REV --operation-id ID [--include-effect EFFECT_ID]` | Apply a published proposal or approve a private candidate. A combined Source Artifact and selected CRM approval uses one L01 batch. Source-only approval publishes the Source Artifact and keeps unselected effects plus encrypted evidence available offline until the original evidence expiry; the candidate remains `source_published` for a later, separately revision-checked CRM approval. |
| `vex review ID --dismiss --expected-revision REV --operation-id ID --reason CODE` | Dismiss a private candidate, remove it from the active queue, retain deduplication state and purge its captured evidence. Published proposal dismissal still uses the existing proposal writer. |
| `vex review ID --defer --expected-revision REV --operation-id ID [--reason CODE]` | Mark a private candidate deferred while leaving it visible in the queue. Deferral creates no Markdown or provider call. |
| `vex triage --source ID [--policy-file FILE] [--effects-file FILE]` | Accept an accepted Source Artifact ID or private `candidate_ID` from `intake review`. Candidate triage checks current access/evidence/policy, assembles I04 context and can stage selectable CRM effects from a private JSON file outside the repository. It never applies effects. Existing accepted-source routing and explicit routine Activity policy behavior remain separate. |
| `vex sync [--remote NAME] [--branch BRANCH]` | Sync the current branch's configured upstream. Supply remote and branch when the checkout has no configured upstream. A vault with no remote returns `local_only`. |
| `vex conflict show ID` | Read saved base, local and incoming versions for a conflict. |
| `vex conflict resolve ID --from DIR` | Apply the explicit path resolutions described in the conflict bundle. |

For `execute`, JSON mode writes the native F02 result to stdout. Other commands use `{"cli_version":1,"command":"...","result":{...}}` or the matching `error` object. Diagnostics stay on stderr. The exit codes are:

| Code | Meaning |
| --- | --- |
| 0 | Success, including no results, local-only sync or usable degraded keyword search |
| 1 | I/O, recovery, unavailable dependency or remote failure |
| 2 | Invalid usage/input, unsupported operation or failed validation |
| 3 | Requested record or pending proposal absent |
| 4 | Stale revision, operation conflict, merge conflict, dirty worktree or remote advance |
| 5 | Forbidden request or vault identity mismatch |

## First workflow

Initialize a private data repository and create an Organization:

```sh
vex init /path/to/private-vault --vault-id vault_private
vex --vault /path/to/private-vault new organization \
  --id org_acme --title "Acme Energy" --owner-id user_local
```

Create one shared Product, then link it from two Opportunities using explicit IDs. The Product ID stays stable across both pursuits.

```json
{"category":"energy technology","availability_status":"available"}
```

Save that object as `product-fields.json`, then:

```sh
vex --vault /path/to/private-vault new product --id product_storage \
  --title "Grid storage platform" --owner-id user_local --fields product-fields.json
```

Create each Opportunity with `--fields` JSON containing its buyer link and `product_lines`, for example:

```json
{"stage":"discovery","organization_id":"org_acme","product_lines":[{"product_id":"product_storage"}]}
```

Read a record to obtain its current revision before preparing an update. Save the entire command JSON so an agent can replay it unchanged:

```json
{
  "command_version": 1,
  "vault_id": "vault_private",
  "operation_id": "op_update_001",
  "operation": "update_record",
  "payload": {
    "record_id": "opp_acme_storage",
    "expected_revision": "sha256:replace-with-the-revision-from-get",
    "field_changes": {"stage": "qualified"}
  }
}
```

Run `vex --vault /path/to/private-vault --json execute update.json`. Review suggestions with `vex --vault /path/to/private-vault review`. Applying or dismissing requires the proposal's current byte revision and a fresh operation ID. Use `vex triage --source SOURCE_ID` to inspect accepted message context. Routine automatic Activity logging requires an explicit local policy file; unmatched or duplicate Contact identities go to review.

Obsidian and other Markdown editors can edit the same records offline. Run `vex validate` after edits, inspect citations with `vex search`, then commit the changes explicitly before `vex sync`. Sync refuses a dirty worktree and preserves conflicts for review.

## JSON examples

List output:

```json
{"cli_version":1,"command":"list","result":{"records":[],"invalid_drafts":[]}}
```

Search result fields include the cited vault, record, relative path, exact byte revision, heading path, line coordinates and evidence IDs. `mode` reports `keyword` or `hybrid`; `refresh_state` and `validation_warnings` describe projection freshness.
