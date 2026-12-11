# Gmail adapter

`vex.connectors.gmail.GmailAdapter` polls a configured mailbox through an injected, read-only `GmailClient`. It uses Gmail search time windows rather than the Gmail history API. The adapter supports bounded bootstrap and repeated polling with a configurable overlap (five minutes by default).

## Polling contract

- The first poll searches a frozen lookback window (30 days by default, capped at 180 days).
- Later polls keep second-level bounds in the checkpoint, starting at `watermark - overlap_seconds` and ending at a frozen current upper bound. Numeric `after:` queries returned no results in the live CLI check, although the same period returned recent mail via relative search. The transport pads each exact interval to a broader calendar-day query, then filters metadata timestamps against the checkpoint seconds locally.
- Each page carries the same frozen query bounds and a bounded cursor. Gmail paginates threads, while Vex batches messages, so the transport can split one CLI thread page into message pages and resume within that page. It refetches metadata for the same thread page when resuming. The adapter advances its timestamp watermark only on the terminal page. The intake runner persists each page before promoting its proposed checkpoint.
- The overlap catches delayed visibility and boundary races. Repeated results are expected; intake deduplicates by provider, connection and Gmail message ID.
- A malformed response, failed message read, or failed page returns no proposed checkpoint. A repeated page token fails closed.
- Draft, Spam and Trash messages are excluded by query/default Gmail behavior and by the message mapper when those labels are present.

This is **new-message polling**, not full mailbox synchronization. A timestamp query does not report arbitrary later label changes or deletions to older messages. Accordingly, the adapter descriptor advertises `edits=false` and `deletions=false`. Reconciliation of older state requires a separate approved mechanism.

## Scope and privacy

- A connection must name one explicitly authorized `account_ref`. The account reference scopes the checkpoint and connection, but the current `gwscli` command surface does not expose a profile read to verify that the authenticated CLI account matches it. Live activation therefore still requires an operator account check.
- One Gmail message maps to one `email_message`; native message ID and thread ID remain separate. `SENT` label membership determines direction.
- The mapper publishes permitted headers and timestamp. It discards body bytes, MIME content, snippet, Bcc and raw provider response. The CLI summary view does not expose attachment IDs; the transport does not fetch attachment bytes or construct a Gmail URL.
- Never log raw CLI stdout, message bodies, access tokens or error response bodies.

## CLI transport and live gate

The installed official CLI was verified as `gwscli` version `1.0.6.1026726559`. A live IDs-only comparison found that `after:<Unix seconds>` returned no results while date-form queries returned recent results. The transport uses padded date bounds, then calls `get_thread --messageFormat METADATA_ONLY` to obtain per-message timestamps and labels. It never requests body or full-content formats. The user enabled gwscli's persistent “Always allow this tool” rule for `get_thread`; the client defaults to refusing this read unless `allow_thread_metadata_reads=True` is configured. The live adapter smoke returned a bounded page of 10 received messages and a resumable cursor.

The authenticated session reports Gmail message-read scopes, along with other granted scopes. The transport calls only `search_threads` in IDs-only mode and `get_thread` with `METADATA_ONLY`; it does not establish profile verification or change-feed access. The current metadata response omits subject and attachment IDs, so the adapter leaves subject empty and does not capture attachment references. The persistent CLI rule is tool-wide, but this client fixes the call to metadata-only. Do not request broader OAuth scopes as part of this timestamp-polling implementation.

Before live capture, complete the F04 account, scope, local-retention and account-owner checks. Verify one received and one sent test message, local date filtering, multi-page continuation and overlap replay, mailbox identity in the local CLI session, and the leak check. The current smoke covered a received-message page and continuation token; sent-message verification and the remaining operator checks are open. This adapter does not capture older label changes or deletions.

Run the credential-free adapter tests with:

```sh
uv run --locked pytest tests/connectors
```

Run the combined fake intake path with:

```sh
uv run --locked pytest tests/connectors tests/intake tests/source_contract tests/vault
```
