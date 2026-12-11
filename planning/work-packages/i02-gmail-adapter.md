# I02 Gmail adapter

Start after F03. Accept after F01, I01 and F04. Deliver a local, read-only polling adapter for one explicitly authorized mailbox. Record credential-free and live acceptance separately.

## Implementation review and ownership

Own `src/vex/connectors/gmail/`, `tests/connectors/test_gmail.py`, and sanitized Gmail fixtures under `tests/fixtures/connectors/gmail/`. Coordinate reusable Google CLI transport with I03. I01 owns queue durability, retention and checkpoint promotion. [Source fixtures](../../tests/fixtures/sources/replay/) · [Provider coverage](../../docs/connectors/provider-coverage.md)

## Client and authorization

- Use an injected `GmailClient` with read-only message search and message retrieval. Attachment IDs are references; do not fetch attachment bytes in the polling path.
- The production transport must use Google's official `gwscli`, an absolute configured binary, fixed read methods and argument allowlists, direct subprocess argument vectors, a timeout, bounded output, and explicit session configuration. Pin the tested CLI release and contract-test sanitized JSON and error shapes. Use IDs-only `search_threads` followed by `get_thread --messageFormat METADATA_ONLY` for per-message timestamps and labels. Require an explicit client opt-in for the metadata read. Drop snippets immediately. Never log raw stdout, message bodies, tokens or provider error bodies.
- Bind the configured account to one pseudonymous F03 connection. `account_ref` is required, but the currently observed CLI surface does not provide a profile read to verify the signed-in account. Keep live capture gated on operator verification until a supported identity read exists.
- `GmailAdapter.poll(PollRequest)` declares polling and backfill only. Timestamp search does not provide reliable edits or deletions, so `edits` and `deletions` remain false. Keep webhook intake off.

## Timestamp polling and checkpoints

1. With no checkpoint, freeze a bounded initial window from `now - lookback_days` to `now` (30 days by default, at most 180 days). Keep bounds in Unix seconds. Since the pinned CLI returned no results for numeric `after:` in the live check, the transport pads the range to date-form Gmail search bounds and filters returned metadata against the frozen second-level window. Exclude drafts.
2. After bootstrap, each poll starts at `max(0, completed_before - overlap_seconds)` (five minutes by default) and freezes its upper bound at poll start. The overlap covers delayed visibility and boundary races. Intake deduplicates repeated results by provider, connection and native Gmail message ID.
3. Store the committed timestamp watermark, fixed window bounds, page token and scoped policy version in a versioned opaque checkpoint. Keep the same bounds across every page. Propose the upper-bound watermark only after the terminal page; I01 commits each page and checkpoint together. If a page fails or its shape is unknown, do not propose progress. Reject a repeated page token.
4. Gmail search finds messages by received time. It does not report later label changes or deletions of older messages. Do not infer deletion from an absent search result. Any future support for changes to older messages requires a separately approved change feed or reconciliation design.
5. Map 429, transient server failures and timeouts to retryable errors. Map revoked credentials and denied mailbox access to authorization failure. Fail closed on malformed metadata, query errors and pagination failures.

Google documents date search operators and precise Unix-second time bounds in the Gmail API query parameter. The installed CLI help observed so far advertises date-form `after:` syntax; verify that the pinned `gwscli` accepts epoch-second values before enabling live polling. [Gmail search operators](https://support.google.com/mail/answer/7190) · [Gmail API filtering](https://developers.google.com/workspace/gmail/api/guides/filtering)

## Normalize one message

| Field | Rule |
| --- | --- |
| `origin` | Provider `gmail`, configured connection, object kind `message`, actual Gmail message `id`. Keep Gmail ID distinct from RFC Message-ID. The CLI metadata-only mode omits a provider revision, so leave it unset. |
| `details.sent_at` | Convert Gmail CLI RFC3339 metadata date to aware UTC. Set `captured_at` from the injected clock. |
| `direction` | `SENT` label membership determines sent versus received, including alias/self-send cases. |
| `subject`, `sender`, `recipients`, `cc` | Parse headers case-insensitively. Do not publish Bcc. Fail if required sender/recipient metadata is missing. |
| `thread_ref`, `reply_to_ref` | Preserve native thread ID. Resolve reply references only when unambiguous in this mailbox. |
| Body and attachments | Do not publish MIME body, quoted text, snippet or attachment bytes. Keep safe opaque attachment IDs only when permitted. |

## Acceptance evidence

- Contract-test the production CLI transport with sanitized search and thread metadata JSON, padded date-query encoding, exact local timestamp filtering, empty and paginated results, splitting and resuming a thread page larger than the message batch, malformed output, timeout, authorization denial and rate limiting. Tests must run without credentials, provider access or network.
- Exercise bootstrap and incremental windows, frozen bounds across pages, overlap replay, deduplication by native message ID, a message arriving during pagination, terminal-page watermark promotion, and failure before checkpoint persistence.
- Verify sent/received mapping, aliases, self-send, duplicate labels, body/Bcc/snippet exclusion, attachments, draft/ineligible messages and malformed required headers.
- Before live capture, verify the authenticated mailbox identity, effective OAuth grant, local processor and retention, one sent and one received test message, date-bound query behavior, multi-page continuation, overlap replay and the leak check. Record remaining Google policy or consent gates in [pilot data flows](../../docs/connectors/pilot-data-flows.md) and the tracker.

## Implementation evidence (2026-12-11)

- Implemented injected-client timestamp-window polling with a frozen lookback, overlap, paginated scoped checkpoints and native-message mapping. Descriptor declares edits and deletions unsupported.
- Implemented a bounded `gwscli` subprocess transport with IDs-only `search_threads` and metadata-only `get_thread`. It validates the CLI version, caps output, applies a timeout, fails closed on omitted/malformed/truncated results, discards message bodies and supports message-level continuation inside a thread page.
- Verified `gwscli` version `1.0.6.1026726559`. Live checks showed that numeric `after:` returns no matches while date-form bounds return recent mail; the transport pads date bounds and filters timestamps locally. A live Vex adapter page returned 10 received messages with a continuation cursor. Sent-message verification, mailbox identity, retention and remaining F04 review remain open, so I02 stays in progress. See [Gmail adapter status](../../docs/connectors/gmail.md).
