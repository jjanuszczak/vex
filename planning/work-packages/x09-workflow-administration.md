# X09 Workflow administration

Planned. Start after O02 when the team has recurring manual assignments or alerts. Accept after G03, O01, O02 and T01. Own versioned configuration and review workflows for routing, alerts and permitted scheduled actions. Existing services own grants, polling, validation and writes. Use weekly review observations to choose the first use case.

## Configuration and execution

Start with a bounded owner-routing or reminder rule. A rule records trigger, allowed typed conditions, action, vault, eligible actors, precedence, version and effective time. Produce a dry-run set with target IDs, reason, policy decision, exclusions and proposed resulting changes. Prevent overlapping rule activation with ambiguous precedence. Require an authorized reviewer to activate or roll back an exact version. Keep existing pending decisions bound to their rule version and re-evaluate revisions and authorization before apply. A disallowed action stops or enters human review regardless of rule contents.

Use stable trigger identity and action keys to deduplicate retries. Emit safe operational metrics, pause controls, backlog and errors. A failed rule cannot escalate privileges, weaken review or turn private content into a public action. Routine automated writes require explicit workspace policy and use existing services. Sequences and real outbound provider actions require dedicated product scope, purpose checks from X08, authorization, and independent provider qualification.

## Acceptance

Demonstrate preview and activation for a real operator use case using fixtures. Exercise ambiguity, default owner, disabled rule, stale target, duplicate trigger, capacity limits, revoked actor and failed delivery. Verify rollback restores prior configuration, preserves already approved writes and stops future actions under the replaced rule. Document routing policy and review the actual correction burden before enabling additional rules.
