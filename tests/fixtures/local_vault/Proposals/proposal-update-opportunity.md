---
schema_version: 1
owner_id: user_fixture
created_at: '2026-12-01T09:00:00+08:00'
updated_at: '2026-12-02T10:30:00+08:00'
id: proposal-update-opportunity
type: proposal
title: Update advisory opportunity value
status: pending
rationale: A synthetic proposal backed by the introductory call.
evidence_ids:
- act-intro-call
suggested_commands:
- operation: update_record
  payload:
    record_id: opp-advisory-mandate
    expected_revision: sha256:fixture-rev-1
    field_changes:
      commercial_value:
        amount: '20000.00'
        currency: USD
---
Synthetic CRM record fixture.
