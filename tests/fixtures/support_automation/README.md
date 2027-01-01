# CS07 support automation fixtures

Credential-free fixtures for the CS07 internal-reminder and engineering-observation
slice. All IDs are synthetic; no vault data, credentials, or provider payloads.

## Layout

- `rules/` — versioned `ReminderRule` documents (schema below). Tests load them, swap in
  the fixture vault id, and exercise save/activate/rollback/pause/sign-off.
- `destinations.json` — internal destination specs: one approved deduplicating operator
  queue, one approved non-deduplicating board, and one prohibited destination.
- `systems/engineering_systems.json` — the approved read-only engineering system and one
  prohibited system.

## ReminderRule schema

```json
{
  "contract_version": 1,
  "rule_id": "rule-...",            // stable, versioned separately
  "version": 1,                     // immutable version number
  "name": "...",
  "vault_id": "vault-fixture",      // tests replace with the fixture vault id
  "trigger": {
    "measure": "next_update",       // CS03 clock measure
    "state": "warning",             // warning | breached
    "threshold_seconds": 3600       // warning only: remaining <= threshold; omitted = policy band
  },
  "conditions": {"statuses": [], "severities": [], "priorities": [],
                 "queue_keys": [], "account_ids": []},   // empty = no constraint
  "action": "operator_reminder",    // the only allowed action; "page" is rejected
  "destination_id": "dest-operator-queue",
  "eligible_actors": ["subject-..."],
  "precedence": 10,
  "effective_from": null,
  "notes": "..."
}
```

The stable action key is built at runtime from case, milestone cycle, rule version, and
threshold; fixtures pin the rule inputs, not the keys.

## Destination schema

```json
{"destination_id": "...", "kind": "operator_queue|support_channel|internal_board",
 "dedup_support": true, "approved": true}
```

An unapproved or unlisted destination is prohibited. `dedup_support` declares that the
destination honors the idempotency key, so an uncertain delivery may be safely retried;
without it, an uncertain delivery is held for operator reconciliation.

## Engineering system schema

```json
{"system_id": "...", "namespace": "...", "credential_id": "...",
 "read_only": "only", "approved": true, "max_observation_age_seconds": 3600}
```

Only approved systems may be observed; observations are read-only and freshness is
measured against `max_observation_age_seconds`.