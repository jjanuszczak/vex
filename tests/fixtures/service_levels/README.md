# CS03 service-level fixtures

Fixed-clock inputs and expected outputs for the service-level clocks. These are
the contract CS02 (policy binding) and CS05 (deadline views) consume. All times
are RFC 3339 UTC instants; the evaluation instant is supplied, never read from a
live clock.

## Layout

- `policies/` — versioned, validated policy definitions (see schema below).
- `scenarios/<name>/input.json` — one clock scenario: policy activation steps,
  the case record, its event stream, the evaluation instant, and any external
  help-desk observation.
- `scenarios/<name>/expected.json` — expected clock results, binding state,
  evidence flags, and trace entries.
- `reporting/examples.json` — reporting worked examples with stated
  denominators, each referencing a clock scenario.

## Policy definition schema (`policies/*.json`)

```json
{
  "contract_version": 1,
  "policy_id": "pol-standard",
  "version": 1,
  "name": "Standard business-hours support",
  "applies_as": "contract",            // or "internal_default" (applies under its own label)
  "target": {                          // entitlement scope; account_id "*" matches every Account
    "account_id": "acct-acme",
    "product_id": null,                // optional; narrows precedence when terms distinguish
    "engagement_id": null,
    "tier": null,
    "clock_owner": null                // or {"mode": "external", "system": "helpdesk-alpha"}
  },
  "calendar": {
    "calendar_id": "cal-business-east",
    "version": 1,                      // frozen at binding together with the policy version
    "timezone": "America/New_York",    // IANA
    "continuous": false,               // true = 24/7 where entitled; windows/holidays ignored
    "weekly_windows": [{"weekday": "mon", "start": "09:00", "end": "17:00"}],
    "holidays": ["2026-12-24"]         // date-specific closures
  },
  "clocks": {
    "first_response": {"target_seconds": 14400, "pause_allowed": false},
    "next_update": {"target_seconds": 86400, "pause_allowed": true,
                    "customer_wait_reasons": ["awaiting_customer_response"]},
    "resolution": {"target_seconds": 172800, "pause_allowed": false},
    "qualifying_update_kinds": ["substantive_contact", "restoration"],
    "completion_kinds": ["restoration", "resolution"],
    "enhancement_goal": {"contractual": false, "target_seconds": 259200}
  },
  "priority_mapping_version": 1
}
```

An authorized policy owner activates an immutable version; the activation
decision (actor, time, evidence) is recorded by the store. Only activated
versions resolve bindings. The highest activated version of a policy is the
candidate; a binding freezes policy and calendar versions at bind time.

## Scenario input schema

```json
{
  "policy_steps": [{"path": "policies/standard-business.json", "activate": true,
                    "actor_id": "policy-owner", "decided_at": "..."}],
  "bind_after_step": 1,
  "evaluated_at": "2026-12-23T17:00:00+00:00",
  "case": { "...": "a valid CaseRecord frontmatter dict" },
  "events": [ { "...": "valid CaseEventRecord frontmatter dicts" } ],
  "binding_external": null
}
```

`bind_after_step` resolves the binding after that many activation steps, which
is how the policy-change scenario freezes an earlier version.

## Result schema (what `evaluate_case` returns per case)

Top level: `contract_version`, `case_id`, `account_id`, `priority`,
`intake_channel`, `status`, `received_at`, `resolved_at`, `reopened_after`,
`binding`, `clocks`, `evidence_flags`, `trace`, `evaluated_at`,
`evidence_freshness`. Freshness is shown separately from the service clock.

Each entry in `clocks` (`first_response`, `next_update`,
`restoration_resolution`, `enhancement_goal`) carries: `measure`,
`policy_source` (policy id/version/calendar version, source, binding state),
`clock_owner` (`vex` or `external:<system>`), `clock` (kind, calendar id and
version, or external observation time), `target`, `start_at`,
`receipt_time_known`, `due_at`, `completed_at`, `completed_by_event_id`,
`duration_seconds`, `remaining_seconds`, `state`
(`on_track | warning | breached | completed | unknown_coverage | pending`),
`breached`, `pause_allowed`, `pause_history`, `cycles` (update and resolution
clocks record each completed or breached cycle), `evidence_ids`, `evaluated_at`.

Boundary behavior pinned by fixtures:

- DST gap (`dst-gap`): a wall-clock window spanning the spring-forward gap
  yields only its real hours; remaining target time carries into the next
  window at its real instant.
- DST repeat (`dst-repeat`): a window spanning the fall-back repeat yields the
  repeated real hours (5 real hours for a 00:00-04:00 window on the repeat day).
- Closed days (`closed-day`, `business-hours`): holidays and weekends contribute
  no service time; due instants land in the next open window.
- `on-time-exactly-due`: completion exactly at the due instant is on time.
- `breach-without-poll`: an overdue open cycle is breached even with no poll or
  UI running at the breach instant.
- `reopen-keeps-prior-breach`: reopening keeps prior outcomes and breaches and
  starts a new cycle.
- `pause-rules`: only documented customer waits named by the pinned policy pause
  the update clock; internal wait never pauses; first response is unpaused.
- `duplicate-events`, `correction-recalculation`, `contradictory-timestamp`:
  duplicated events are ignored and flagged; corrections supersede while the
  originals stay in the trace; contradictory timestamps are flagged.
- `entitlement-pending`, `entitlement-default`, `entitlement-ambiguous`: missing,
  default, and ambiguous entitlements yield visible pending states or the
  internal default under its own label.
- `external-clock`: the linked help-desk system is named as clock owner and its
  verified deadline is displayed with the observation time.
- `unknown-receipt`: an unverified receipt time is distinguished from a missed
  target (contractual calculation deferred).