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

## Implementation evidence (2026-12-31)

### Delivered

- `.agents/skills/vex-source-search/SKILL.md` — the source search skill with email, event, message, and file examples. Covers vault path resolution (no silent vault/account fallback), source kind/provider, text or exact native reference, optional collection/date window/time zone/limit, `vex search` canonical source filters and `vex get` verified metadata, post-filtering only within the bounded candidate set with partial-coverage reporting, exact thread/event-occurrence/message/file IDs, K01 `vex brief answer` for cited answers, the four-source vault-vs-provider table, provider-mode authorization rules, the evidence command for private text, grouped origin output with scope/freshness/outcome, and the no-content-inference and no-silent-fallback rules.
- `tests/search/test_u05_source_search.py` — 10 credential-free fixture tests (no network, no live providers) over synthetic Source Artifacts and the existing `tests/fixtures/local_vault` fixtures.

### Commands and results (repository root)

- `uv run --locked pytest tests/search -q` — 23 passed, 2 skipped (the two skips are the pre-existing provisioned-model smoke tests).
- `uv run --locked pytest tests/search tests/intake -q` — 66 passed, 2 skipped (intake run confirms the evidence store and checkpoint service behave unchanged under search).
- `uv run --locked ruff check src tests` — All checks passed.

### Acceptance mapping

| Spec requirement | Evidence |
| --- | --- |
| Four source kinds scopeable | `test_four_source_kinds_are_scopeable` (email_message/gmail, calendar_event/google_calendar, chat_message/whatsapp, file/google_drive; no cross-kind mixing) |
| Same-name files | `test_same_name_files_require_exact_object_identity` (same `details.name`, disambiguated by connection + exact `object_id`) |
| Recurring event, series vs occurrence | `test_recurring_event_keeps_series_and_occurrences_distinct` (shared `series_ref`, distinct `occurrence_ref`; confirmed vs sparse cancellation; unrelated series not merged) |
| Repeated chat subjects | `test_repeated_chat_subjects_stay_per_message_and_text_search_is_unsupported` (repeated metadata resolves per message identity; body canary unindexed) |
| Mixed Gmail thread results | `test_mixed_gmail_thread_results_keep_native_identity` (thread members resolve individually; `thread_ref`/`reply_to_ref`/message IDs preserved) |
| Unselected/not-authorized objects excluded | `test_unselected_and_other_connection_objects_are_excluded` (other-connection objects never appear; installed CLI `--source-connection` wiring proven end to end) |
| Missing body coverage reported | `test_missing_body_coverage_is_reported_not_inferred` (source bodies never indexed; citation pins revision and carries evidence references for the evidence command) |
| Offline fallback | `test_offline_fallback_returns_keyword_results_without_network` (non-loopback sockets blocked; unavailable embedding degrades to keyword with `degraded_reason`) |
| Search leaves selection, vault, evidence store, checkpoints unchanged | `test_search_leaves_selection_vault_evidence_and_checkpoints_unchanged` (vault tree digests, logical checkpoint/authorization/jobs, Drive selection sidecar bytes, and evidence store digests compared before/after three scoped searches) |
| Bounded candidate set for post-filtering | `test_limit_bounds_the_candidate_set_for_post_filtering` (limit bounds results; date-window post-filtering uses verified `vex get` metadata) |
| Query/output rules, four-source table, provider-mode gating, evidence command, K01 answers, grouped output | `SKILL.md` sections 1-6, citing [CLI search](../../docs/cli.md), [K01](k01-relationship-briefs-cited-answers.md), [pilot data flows](../../docs/connectors/pilot-data-flows.md), and [provider coverage](../../docs/connectors/provider-coverage.md) |
| U06 cited source lookup example | `SKILL.md` section "Cited source lookup (U06 handoff)" |

### WhatsApp text-search limits (recorded)

The qualified bounded WhatsApp store captures metadata only (send time, pseudonymous conversation/sender refs, reply links); quoted bodies, message text, and media stay in the local archive and never enter F03, the vault, or the search index. The pinned `wacli` read boundary exposes only `doctor`, `messages changes`, `messages list`, and `messages show` — no search action — so the skill reports text search as unsupported and resolves messages by metadata identity. Message text is reachable only through `vex evidence open` when review-evidence capture is enabled. Provider-mode text lookup needs a C04-qualified read interface before it can be offered.

### Drive items awaiting C03

- The canonical vault search path works against fixtures using the committed scoped filters (`--source-kind file --provider google_drive`, connection and object-ID scoping, file name/media-type metadata).
- Live Drive lookup awaits C03's remaining live criteria: Picker consent UI recording, edit/replay on a real file, access removal and restore, temporary-file cleanup verification, and one exact live Meet/Drive match.
- Provider Drive discovery is gated on C03 merge and qualification; until then the skill directs a discovery-only path. The exact-ID transport probe (read-only metadata for an operator-supplied file ID) is transport evidence only.

### Provider lookup qualification

Gmail and Calendar provider lookup is offered only where the existing read interface, authorization, and data flow support it, per [pilot data flows](../../docs/connectors/pilot-data-flows.md): bounded thread-ID search and metadata enumeration for Gmail under the qualified read grant, and bounded time-window event reads on allowlisted calendars with recurrence and cancellation distinction. A lookup never approves ingestion, changes selections, starts a poll, or syncs an archive.

### Missing interfaces — proposed owning-package changes (not implemented here)

1. **L03/L04 — no date-window or source-date filter on `vex search`.** The skill post-filters within the bounded candidate set via `vex get` metadata and reports partial coverage. Proposed change for the owning package: an optional source-date window filter on canonical Source Artifact search.
2. **C04 — no qualified WhatsApp text-search interface.** The pinned command boundary has no search action and message text stays behind the evidence command. Proposed change for C04: qualify a bounded text-search read interface (or keep metadata-only and document the limit) before offering message-content lookup.
3. **C03 — provider Drive discovery not yet merged/qualified.** Gated per the C03 scoped search handoff; no change filed here beyond recording the dependency.

### Unresolved criteria

- Live Drive lookup items above (C03).
- WhatsApp live account qualification and any text-search interface (C04).
- Gmail/Calendar live provider lookup qualification remains gated by F04/pilot data flows; fixtures prove the routing rules, not live accounts.
- Full-suite and build checks run by the orchestrator on the integrated branch.

