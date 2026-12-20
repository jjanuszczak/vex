# Gmail adapter

`vex.connectors.gmail.GmailAdapter` polls a configured mailbox through an injected, read-only `GmailClient`. It uses Gmail search time windows rather than the Gmail history API. The adapter supports bounded bootstrap and repeated polling with a configurable overlap (five minutes by default).

I02 uses the supported `gwscli`. The [Gmail implementation spec](../../planning/work-packages/i02-gmail-adapter.md) governs the packaged skills, current provider contract, code changes and qualification. This page records existing code behavior and earlier smoke evidence.

## Polling contract

- The first poll searches a frozen lookback window (30 days by default, capped at 180 days).
- Later polls keep second-level bounds in the checkpoint, starting at `watermark - overlap_seconds` and ending at a frozen current upper bound. Numeric `after:` queries returned no results in the live CLI check, although the same period returned recent mail via relative search. The transport pads each exact interval to a broader calendar-day query, then filters metadata timestamps against the checkpoint seconds locally.
- Each page carries the same frozen query bounds and a bounded cursor. Gmail paginates threads, while Vex batches messages, so the transport can split one CLI thread page into message pages and resume within that page. It refetches metadata for the same thread page when resuming. The adapter advances its timestamp watermark only on the terminal page. The intake runner persists each page before promoting its proposed checkpoint.
- The overlap catches delayed visibility and boundary races. Repeated results are expected; intake deduplicates by provider, connection and Gmail message ID.
- A malformed response, failed message read, or failed page returns no proposed checkpoint. A repeated page token fails closed.
- Draft, Spam and Trash messages are excluded by query/default Gmail behavior and by the message mapper when those labels are present.

This is **new-message polling**, not full mailbox synchronization. A timestamp query does not report arbitrary later label changes or deletions to older messages. Accordingly, the adapter descriptor advertises `edits=false` and `deletions=false`. Reconciliation of older state requires a separate approved mechanism.

## Scope and privacy

- A connection must name one explicitly authorized `account_ref`. Verify the active mailbox through the operator’s scoped OAuth session and known test messages. On the first Gmail read, Vex uses `gwscli auth status` to require `gmail.messages.readonly` or `gmail.readonly`. Extra grants can coexist on the session. Vex invokes only its fixed read commands. Its optional user profile alone may not identify the mailbox.
- One Gmail message maps to one `email_message`; native message ID and thread ID remain separate. `SENT` label membership determines direction.
- Default mode remains metadata-only. The mapper discards body bytes, MIME content, snippet, Bcc and raw provider response.
- Optional content mode is disabled by default. Set `content_mode=True` on `GwsCliGmailClient` to enable Vex's bundled deterministic local action extractor. It enumerates search results and thread messages with `METADATA_ONLY`, then calls `get_message --messageFormat PLAIN_TEXT` only for selected messages in the current page. It caps a body at 512 KiB, passes it directly to the extractor in process memory, and removes the body from the normalized message. The extractor returns up to 20 concise action strings and a small set of commercial signals. No model or extra service needs configuration. Deployments may supply a replacement local callable.
- Intake carries only extracted action strings and the Gmail message/thread URL. The original body never enters the queue, vault, logs or index. Do not include quotes, full paragraphs, signatures or attachment contents in action strings. The URL requires the reader's Gmail access.
- There is no durable raw-body store or temporary body file. A process crash can leave response bytes in memory until the operating system releases them; Vex does not write them to a cache, queue, log or vault. Disable content mode when process dumps or CLI tracing capture stdout/stderr.
- Never log raw CLI stdout, message bodies, access tokens or error response bodies.

## CLI transport and live gate

The installed Google-sponsored CLI was verified as `gwscli` version `1.0.6.1026726559`. The global `gwscli` skill identifies that binary; the separate `gws` binary is the older community CLI. Live help confirms `get_message` supports single-message `PLAIN_TEXT`, while `get_thread` can return every message in a conversation. Vex therefore reads threads as `METADATA_ONLY` and requests the body only for page-selected message IDs. A live seven-day smoke found 10 matching threads on the first search page; a Vex page-size-one poll captured one message, returned a continuation checkpoint, produced zero action candidates and signals for that sample, retained a Gmail link, and excluded the raw body from its typed input. The user enabled persistent `get_message` approval after the CLI's explicit confirmation prompt. This validates one message path only; it does not establish sent/received reconciliation, full pagination, checkpoint durability or pilot coverage.

The authenticated session reports Gmail message-read scopes, along with other granted scopes. The transport calls only `search_threads` in IDs-only mode and `get_thread` with `METADATA_ONLY`; it does not establish profile verification or change-feed access. The current metadata response omits subject and attachment IDs, so the adapter leaves subject empty and does not capture attachment references. The persistent CLI rule is tool-wide, but this client fixes the call to metadata-only. Do not request broader OAuth scopes as part of this timestamp-polling implementation.

See [the sanitized gwscli live findings](gwscli-live-findings.md) for the full Gmail smoke history, Calendar refusal investigation, and crm-logic comparison.

Before live capture, complete the F04 account, scope, local-retention and account-owner checks. Verify one received and one sent test message, local date filtering, multi-page continuation and overlap replay, mailbox identity in the local CLI session, and the leak check. Content mode additionally requires an approved local extractor, approved action-string publication, and checking that the source URL opens the matching message. The current smoke covered a received-message page and continuation token; sent-message verification and the remaining operator checks are open. This adapter does not capture older label changes or deletions.

Run the credential-free adapter tests with:

```sh
uv run --locked pytest tests/connectors
```

Run the combined fake intake path with:

```sh
uv run --locked pytest tests/connectors tests/intake tests/source_contract tests/vault
```
