# CS04 support intake fixtures — public contract for the reviewed intake suite

Synthetic fixtures only. No private vault data, credentials, or restricted
evidence handles appear here. Every message is a Gmail-shaped metadata envelope
consumed by I02's mapper through an injected fake client; `plaintextBody` is the
restricted content that I01 captures into the encrypted evidence store. All
addresses use `example.test`; all timestamps are fixed epoch milliseconds so
replays are deterministic.

## Scenario map (tests/support/test_support_intake.py)

| Fixture | Scenario | Expected match outcome |
| --- | --- | --- |
| `messages/new-request.json` | New inbound support question from a verified Contact | `open_case` (one primary source claim) |
| `messages/reply-same-thread.json` | Reply inside the claimed thread | `attach_reply` via positive provider reply link |
| `messages/late-older-reply.json` | Reply with an older receipt time arriving late | `attach_reply`; receipt time stays separate from capture time |
| `messages/forwarded-copy.json` | Forwarded copy from an unrelated sender | `private_review` (`forwarded_copy`) |
| `messages/spoofed-reference.json` | Message quoting another Account's stable case reference | `private_review` (`account_conflict`); no false attachment |
| `messages/two-requests.json` | One message containing two distinct requests | `open_case` once; second request flagged for reviewed secondary reference |
| `messages/auto-receipt.json` | Automatically sent receipt | `no_case_effect`; never a first-response event |
| `messages/specialist-privacy.json` | Suspected privacy/data-deletion item | specialist escalation through the approved channel |
| `messages/cross-account-same-thread.json` | Reply in a claimed thread from a different Account's sender | `private_review` (`account_conflict`) |
| `messages/identical-subject.json` | Identical subject line across Accounts, no link | new case in the sender's own Account; no false attachment |
| `messages/rfi-reply.json` | Reply to an open request-for-information case | `close_request_for_information`; closes only after the reviewer confirms the relevant evidence |
| `messages/reopen-reply.json` | Reply on a resolved case | `reopen`; the original receipt time is preserved |
| `messages/redaction-canary.json` | Message carrying a confidential filename and summary canary | published records contain neither canary; raw text stays in the encrypted store |

Revised copies of one message reuse the same fixture with a different
`historyId`/`internalDate` in the test; I01 holds or supersedes them by revision
freshness, and the support matcher never creates a second primary claim.

Fixture results are recorded separately from authorized mailbox results, which
remain pending operator action in CS06.