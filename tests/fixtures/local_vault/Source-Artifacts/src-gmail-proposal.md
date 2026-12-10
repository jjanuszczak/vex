---
schema_version: 1
id: src-gmail-proposal
type: source_artifact
title: Request for a product proposal
owner_id: user_operator
source_kind: email_message
origin:
  provider: gmail
  connection_id: conn_sales_mail
  object_kind: message
  object_id: msg_001
  revision: '1'
  source_updated_at: '2026-12-08T09:00:00+08:00'
  url: https://mail.example.test/message/msg_001
captured_at: '2026-12-08T10:00:00+08:00'
details:
  sent_at: '2026-12-08T09:00:00+08:00'
  direction: received
  subject: Request for a product proposal
  sender: buyer@example.test
  recipients:
  - sales@example.test
  thread_ref: thread_010
visibility: vault
---
Synthetic source summary. Raw provider content remains outside the repository.
