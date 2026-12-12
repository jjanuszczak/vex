# Vex CLI

Install the checkout with `uv sync`, then run `vex`. The CLI calls the vault, search and sync services directly. Keep private vaults in separate data repositories.

Global options go before the command:

```sh
vex --vault /path/to/vault --json list --type product
vex --json validate
```

Without `--vault`, Vex selects the nearest parent containing `vex-vault.json`. It never switches to another configured vault. `init` always takes its destination explicitly.

## Commands

| Command | Behavior |
| --- | --- |
| `vex init PATH --vault-id ID` | Initialize a vault. Repeating the same initialization succeeds. |
| `vex new TYPE --title TITLE --owner-id ID [--id ID] [--fields FILE] [--body FILE] [--operation-id ID]` | Create a schema v1 record. Fields are a JSON object; body is Markdown. An explicit operation ID requires an explicit record ID. |
| `vex get ID` | Return type, fields, relative path, byte revision and body. |
| `vex list [--type TYPE] [--related-to ID] [--category CATEGORY] [--availability STATUS]` | List valid records in type, title and ID order. Product filters select Products. Invalid drafts appear in `invalid_drafts` and are omitted. |
| `vex execute FILE` | Execute one F02 v1 JSON command. Use `-` to read stdin. Create and update use L01; `propose_changes` and `apply_proposal` use the I05 proposal service. |
| `vex validate` | Validate records, references and graph rules in the current working tree. |
| `vex search QUERY [filters] [--limit N]` | Refresh the projection and return ranked results with exact byte revisions and citations. |
| `vex index status` / `vex index rebuild` | Inspect or explicitly rebuild the local projection. |
| `vex review [PROPOSAL_ID]` | Read pending proposal rationale, evidence and typed suggestions. This command does not change state. |
| `vex review ID --apply --expected-revision REV --operation-id ID` | Apply a proposal as the local reviewer. The service rechecks proposal, evidence, target and policy revisions and writes all suggested changes with the terminal proposal status in one vault operation. |
| `vex review ID --dismiss --expected-revision REV --operation-id ID --reason TEXT` | Dismiss a pending proposal and persist its effect dismissal. |
| `vex triage --source ID [--policy-file FILE]` | Assemble current accepted-source context and route it. Without an explicit policy, triage returns a review-required result. A policy can authorize routine received-email Activity logging after an exact, unique Contact match. |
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
