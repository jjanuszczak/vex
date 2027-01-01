# Customer service delivery plan

Add an internal Cases queue and make Vex responsible for tracking each customer's request through an evidenced outcome. Start with one support team, one approved mailbox and manual capture. If an existing help desk owns the conversation or contractual clock, use the linked-summary mode until the support lead approves a cutover. The engineering tracker owns fixes and backlog decisions. The incident channel owns restoration, paging and incident command. Vex records the customer impact, owner, commitments and communications for each case.

## Dispatch and dependencies

Start dependencies identify the first work package that must hand off. Acceptance dependencies are additional to the start dependency. A downstream engineer may build against a published fixture contract before its producer completes implementation. The tracker marks a row Ready only after its start dependency is Complete. The [implementation plan](../implementation-plan.md#parallel-work-packages) and tracker use the same dependencies.

| Package | Start after | Accept after | First handoff |
| --- | --- | --- | --- |
| [CS01 Case contract and vault integrity](cs01-case-contract.md) | F02 | L01, L02 | Case, event, source-claim and transition fixtures |
| [CS02 Manual case operations](cs02-case-operations.md) | CS01 | L04, O01, I05 | Versioned operations and case snapshot fixtures |
| [CS03 Service levels and metrics](cs03-service-levels.md) | CS01 | CS02 | Policy, calendar, clock and reporting fixtures |
| [CS04 Reviewed support intake](cs04-support-intake.md) | CS01 | CS02, I01, I02, I04, I05, F04 | Source match and private proposal fixtures |
| [CS05 Shared case queue and account context](cs05-case-queue.md) | CS01 | CS02, CS03, L03, T01, T02, K01 | Queue, permission and context fixtures |
| [CS06 Customer service pilot](cs06-support-pilot.md) | CS02 | CS03, CS04, CS05, G03, O02 | Integration scenarios and operator scorecard |
| [CS07 Internal reminders and engineering integration](cs07-support-automation.md) | CS06 | X09 | Reminder and external-work delivery contracts |

1. Assign CS01 first and publish the fixture handoff before extending consumers. Coordinate any change to canonical fields or event meaning through CS01.
2. Assign CS02, CS03, CS04 and CS05 to independent owners. CS03 fixes the clock semantics and publishes input/output fixtures. CS02 adds the minimal event inputs needed by CS03. CS04 and CS05 consume the CS02 command interface. CS05 consumes CS03 clock results. These interfaces allow implementation in parallel without a cycle in the acceptance graph.
3. Integrate CS01 and CS02 and run the local manual workflow. Connect CS03, CS04 and CS05 in any order that satisfies their inputs. CS06 may build integration fixtures during that work. Shared live rollout requires current deployment proof and approval of its specific support data flow.
4. Assign CS07 only after the pilot identifies recurring work and an owner for delivery. CS07 is a follow-on and carries no pilot acceptance requirement.

Keep one owner per package, use its ID in worktree and PR names, and keep edits inside the assigned ownership scope. Agree shared interfaces in a focused change before consumers use them. Each PR records checks and unresolved acceptance criteria in the spec and tracker. The coordinating owner updates the workbook to avoid parallel binary edits.

## Decisions for the pilot

- Use separate cases for separate customer obligations. Cases can point to one incident, defect or enhancement by approved opaque reference. Ending an incident or shipping a fix leaves each case owner responsible for confirming the customer outcome.
- Use the institution's Account and record verified reporter authority separately. An end-user report can stay in private review until support identifies the institution and authorized contact. Keep raw evidence in the restricted source system or the approved local evidence store. Everything in an accepted case, event, search projection or brief must be suitable for the vault's clone audience.
- Start with suggested internal goals of four business hours for routine first response and one business day for enhancement acknowledgment and routing. Version the calendar and service policy, and use the signed support terms for any contractual clock. The published benchmarks inform sizing and staffing. [Freshworks software ticketing cohorts](https://www.freshworks.com/assets/resources/Customer-Service-Benchmark-Report-2025.pdf#page=37), [AWS response targets by severity and plan](https://docs.aws.amazon.com/awssupport/latest/user/case-management.html).
- Keep urgent notification with the staffed incident channel. The customer portal, automatic outbound replies, regulated complaint management and additional intake providers require separate scope and approval. X08 owns broader retention and export administration. Use existing authorized evidence and retention procedures at the pilot.
