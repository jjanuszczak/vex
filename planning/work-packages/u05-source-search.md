# U05 Find source evidence

Deliver `.agents/skills/vex-source-search/SKILL.md` with examples for email, events, messages and files. Start against L03. Accept the baseline with F04, I02, I03 and C04. Review the final C03 interface before enabling any Drive provider lookup. Read [CLI search](../../docs/cli.md), [K01](k01-relationship-briefs-cited-answers.md), and [provider coverage](../../docs/connectors/provider-coverage.md).

## Query and output

Resolve the vault path, source kind/provider, requested text or exact native reference, and optional collection, date window, time zone and result limit. Use `vex search` with supported canonical source filters and `vex get` for verified metadata. Apply supported bounds before returning results. For an absent CLI filter, post-filter authorized metadata only if the bounded candidate set supports it, and report partial coverage when it does not. Preserve exact thread, event occurrence, message and file IDs where safely citable. Use K01 to answer from retrieved vault evidence when requested.

| Source | Vault mode | Optional provider mode |
| --- | --- | --- |
| Gmail | Published metadata and linked CRM evidence | Bounded mailbox/thread lookup through the qualified read grant and installed gwscli shape. |
| Calendar | Published event metadata and linked records | Bounded time window and approved calendars. Distinguish recurrence instances and cancellation. |
| WhatsApp | Published allowlisted metadata and linked CRM evidence | Qualified, bounded lookup of an approved existing store if the C04 policy and read interface support the requested fields. Report unsupported text search. |
| Drive | Published file metadata and verified links | C03-approved scoped, metadata-only discovery or authorized exact-link lookup once merged and qualified. Use a discovery-only path when the user is searching. |

Use provider mode only with a requested search and explicit bound connection/collection and authorized data flow. A lookup does not approve ingestion or change connection selections, start a poll, or sync an archive. Keep private evidence behind the existing evidence command and access checks. Return results grouped by origin, each with kind, permitted label/date and citation or safe source reference. State searched scope, time/freshness, and complete, partial, denied, unavailable, or no-match outcome. Do not infer content from metadata or silently fall back to another vault or account.

## Acceptance

Fixture cases cover four kinds, same-name files, a recurring event, repeated chat subjects, mixed Gmail thread results, unselected/not-authorized objects, missing body coverage, and offline fallback. Prove that a search leaves selection, vault, evidence store and checkpoints unchanged. Run `tests/search` and relevant connector suites when exercising code. If a required capability has no supported interface, file a separate change against its owning package before expanding the skill. Hand U06 a cited source lookup example.
