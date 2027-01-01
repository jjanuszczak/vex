# CS03 Service levels and metrics

Planned. Start after CS01. Accept after CS02. Own the offline service policy, priority and clock evaluator, and support reporting functions. Publish fixed-clock fixtures for CS02 and CS05. Store versioned, validated policy definitions in a configured vault policy location using the existing validated configuration boundary. Require an authorized policy owner to activate an immutable version and record the decision. Coordinate with CS01 for candidate validation and with CS02 for the operation that binds a case to a policy. Policy editing UI and scheduled actions belong to later work.

## Policy binding and priority

Resolve policy by matched Account and, where the terms distinguish them, Product or Engagement and service tier. Use a unique match with explicit precedence. A missing, ambiguous or unsupported entitlement yields a visible pending state for contract timing. An approved internal default can still apply under its own label. Freeze policy and calendar versions at binding, and preserve the original receipt timestamp when entitlement is confirmed later. Changing an existing binding requires an audited supervisor decision and preserves completed cycle outcomes and prior due times. In linked help-desk mode, identify the external system as the clock owner and display its verified deadlines with their observation time. Missing data yields unknown coverage.

Use a versioned deterministic mapping of impact and urgency to priority. Document inputs and give P1 to critical production loss or imminent transaction integrity risk, P2 to major degradation or no practical workaround, P3 to limited impact or routine service, and P4 to planned guidance or enhancements unless urgency raises priority. Keep unknown impact in assessment and flag the queue. Contract tier changes response goals and may influence routing. A supervisor can override priority with a reason and existing audit trail.

## Clock contract

| Measure | Start and completion |
| --- | --- |
| First meaningful response | Start at verified receipt. Stop at the first qualifying customer response event. Exclude receipt-only acknowledgments. Keep the first result across reopenings and distinguish unknown receipt time. |
| Next customer update | Start when required by policy, including an agreed due time or a recurring interval from the last qualifying update. Stop or renew on a qualifying update. Record each completed or breached cycle. |
| Restoration or resolution | Start at receipt or the explicitly contracted milestone. Stop at verified restoration or evidenced resolution, as the policy defines. Reopening creates a new resolution cycle and keeps prior breaches and outcomes. |

Compute business time over explicit weekly service windows, IANA timezone and date-specific holidays or exceptions. Use UTC instants for comparison and define boundary behavior with fixed-clock fixtures covering daylight-saving gaps, repeats and closed days. Support continuous 24/7 calendars where a staffed entitlement calls for them. Compute with a supplied evaluation instant. A completion exactly at the due time is on time. Record a breach for an overdue open cycle even if no poll or UI was running at the breach instant.

Measure the pilot enhancement goal using a separate internal disposition milestone. It completes when an operator acknowledges the request and records its approved routing to Product. A mailbox auto-reply satisfies neither condition. Exclude this goal from contractual attainment unless the approved service policy defines it as contractual.

Pause only a clock whose pinned policy explicitly allows it, on documented customer wait with a recorded start and end. Internal or engineering wait never pauses the update clock. Leave first response unpaused in the pilot. Ignore duplicated events, flag contradictory or incomplete timestamps, and recalculate from accepted evidence when late input or authorized corrections arrive. Keep original accepted events and expose corrections in the trace. Projections and caches can be rebuilt from canonical events and their pinned policy versions.

Return the policy source, target, applicable clock, due instant, remaining time, warning or breach state, allowed pause history, evaluated time and evidence IDs. Test that local and hosted callers using the same snapshot and instant get identical results. Show schedule or ingestion freshness separately from the service clock.

## Acceptance and reporting

Emit median and nearest-rank p90 response and resolution time, attainment, aging backlog, missed updates and reopen rate. Filter by Account only for authorized audiences and aggregate by priority and intake channel. Use observed closed cycles for duration percentiles. Report attainment among eligible due or terminal cycles, with numerator, denominator, exclusions and unknown coverage. Report reopen rate using cases resolved in the selected observation period, with the window and cutoff stated. Publish worked examples, including empty denominators, pending entitlements, external-clock coverage, earlier arrivals backfilled late, unevidenced replies, reopened cases, policy changes, business hours, after-hours, and restart. The support lead approves the live policy values during CS06.
