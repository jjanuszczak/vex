# Foundation implementation review

Reviewed on 2026-12-10 at commit `0f3b5ab347c7107276f498cb13c98f262e312acf`. The five local-vault packages can start against the current fixtures. The review found a typed Source Artifact gap in the public command contract, version validation that disagrees with the published schemas, and a replay edge case for intake to resolve before live use.

## F01 Repository and CI

**Acceptance evidence is available.** The project declares Python 3.12, a locked uv environment, Hatchling, Ruff and pytest. The CI matrix installs the project and runs the README checks on Ubuntu and macOS. Both jobs for the foundation commit passed dependency setup, lint, tests and build. [GitHub Actions run](https://github.com/jjanuszczak/vex/actions/runs/48522351714)

A fresh archive of the commit and a new environment reproduced the checks on macOS with Python 3.12.12 and uv 0.9.18. Dependency setup used a copy of the local uv cache in offline mode.

| Check | Result |
| --- | --- |
| `uv lock --offline --check` | Lock checked, 14 packages resolved |
| `uv sync --offline --locked --all-groups` | New environment, Vex installed |
| `uv run --offline --locked ruff check src tests` | Passed |
| `uv run --offline --locked pytest` | 51 passed, including bootstrap import |
| `uv build --offline` | Source distribution and wheel built |

The tracker still lists F01 as **In progress**, with an acceptance run pending. This review records the evidence without changing the workbook's status. [Tracker](../../outputs/01a25de0-f1f9-7763-ad3e-e881b6cc6b17/vex-implementation-tracker.xlsx)

## F02 CRM record and command contracts

**28 contract tests passed.** The fixture set covers every canonical record type, two Opportunities sharing a Product on different terms, typed delivery and finance records, versioned requests and success/error examples. The checked-in request schema matches the Pydantic request union. Graph validation, stale-write enforcement and replay of mutations belong to L01. Proposal policy and execution belong to I05. [CRM contract](../../docs/contracts/crm-v1.md)

1. **Typed Source Artifact fields cannot round-trip through F02 v1.** The Gmail gold artifact validates through F03's complete Markdown validator. The same frontmatter in an F02 `create_record` fails on `source_kind`, `origin`, `captured_at`, `visibility` and `details`. The F02 success result also types its record as the CRM-only union. L01 and L04 should support F03 on the disk/document interfaces and use the F02 wrapper projection for F02 read results. Before a generic public command can round-trip the entire artifact, F02 and F03 owners need to agree on a versioned payload and result extension and regenerate the schema and fixtures. [F02 request and result models](../../src/vex/record_contract/commands.py) · [F03 artifact validator](../../src/vex/source_contract/models.py#L319)
2. **Version validation disagrees with the JSON schema.** Changing `command_version` to JSON `true` in the read fixture passes Python validation and normalizes to `1`. The schema's integer contract rejects the boolean. F03 has the same issue with `intake_version`. The contract owners should reject wrong types before coercion and test the same malformed versions through the Python and published schema boundaries. L04 should inherit that fix through the shared validator. [F02 command model](../../src/vex/record_contract/commands.py) · [Published command schema](../../docs/contracts/command-v1.schema.json)

## F03 Source and adapter contracts

**22 contract tests passed.** The six input types, seven typed Markdown artifacts, synthetic sent and received mail, sparse cancellation, scoped threads, and fake poll/webhook persistence ordering are covered. The fake harness proves call ordering. Durable persistence, checkpoint recovery and full conversation correlation remain I01/I04 work. [Source contract and fixture index](../../docs/contracts/sources-v1.md)

1. **Reusing an opaque revision can hide a delete.** A synthetic delete made from the received Gmail upsert, with the same origin and opaque revision and no details, validates and compares as `same`. Any adapter that reuses a provider revision for a tombstone could therefore cause I01 to discard a real deletion as a duplicate. Have the F03/I01 owners compare operation and normalized change content before returning `same`, or define and test an adapter contract that guarantees operation-distinct revision tokens. Until then, intake must reconcile this case instead of dropping it. The L01 vault uses the F03 identity tuple for uniqueness and leaves upstream ordering to intake. [Revision and freshness functions](../../src/vex/source_contract/models.py#L360)
2. **The fake batch boundary checks only the connection ID.** The batch can contain an item with the expected `connection_id` and a different `origin.provider`. I01 must verify the batch's provider and connection against the polling or verified webhook context before durable intake, and cover the mismatch in integration tests. The adapter is also responsible for its provider-specific collection allowlist. [Adapter batch model](../../src/vex/source_contract/adapters.py)

## F04 Provider access and data flows

**The documentation deliverables are present.** The coverage matrix includes ten source/provider rows with capture modes, access boundaries, evidence and fallbacks. The pilot document covers local and shared flows, retention and three walkthroughs. These deliverables support synthetic fixture work. Live OAuth, account entitlement, scope fit, linked-device policy and processor approval are still open for the nominated connector and platform roles. The review checked the repository documents and their internal consistency. Its conclusions do not rest on fresh provider-account validation. [Coverage matrix](../../docs/connectors/provider-coverage.md) · [Pilot data flows](../../docs/connectors/pilot-data-flows.md)

**Resolve one revocation ambiguity before the live pilot.** The procedure permits retaining an approved summary that remains valid, then says to remove approved content that entered Git and follow the sensitive-data history-rewrite process. The local retention table limits history rewrite to mistakenly published sensitive data. F04 and the policy owner should name the conditions for retaining a summary, removing it from the current tree and invoking the separate incident process. L02 uses ordinary non-forced sync, and L03 removes current projection rows when canonical content is removed. [Revocation procedure](../../docs/connectors/pilot-data-flows.md#approval-revocation-deletion)

## Handoff

L01 publishes the shared file, graph and mutation interfaces first. L02, L03 and L05 can work from fixture trees while L01 is in progress. L04 can lock down the JSON and exit-code behavior with service doubles and then run the installed CLI across the real components. G01 owns the two-clone Obsidian/CLI/search integration demonstration. [Local-vault implementation specs](../implementation-plan.md#local-vault-handoff-specs)
