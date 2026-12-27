# X07 Reporting, forecasting and saved views

Planned. Start after O01. Accept after G03, L03 and O01. Own reusable report definitions, saved typed filters, pipeline analysis and forecast calculations. T02 presents results. K01 can interpret report outputs with citations. O01 remains the owner of operational risk and task queues.

## Saved views and reporting

Persist a versioned typed filter with name, vault, creator, visibility, criteria, sort and personal or shared ownership. Use permitted fields, explicit limits and deterministic sorting. Authorize list membership and counts on every evaluation. Recompute from the selected projection and report revision, coverage and time zone. Support filter changes and removal with revision checks. Lead criteria and account segments remain internal views. Sharing a definition grants no data access.

Publish definitions and fixture datasets for open pipeline by stage and owner, wins/losses by close-period cohort, stage progression, conversion and activity. Specify period boundaries, inclusion rules, eligible population, missing-date behavior, reopened deals and duplicate handling. Compute rates from explicit numerator and denominator. Stage duration and historical segmentation require accepted typed events or another trusted history source. Use missing status and report coverage when history is incomplete. Return underlying record IDs and snapshot references to authorized viewers. Use the same query for CLI JSON and dashboards.

## Forecast contract

Read a pinned set of open Opportunities with typed amounts, currencies, effective dates and stage probability or approved per-deal weights. Publish the weighting method and version, as-of date, projection revision and period. Compute unweighted and weighted sums with decimal arithmetic, separately by currency. Show excluded counts for missing value, date or weight. Keep closed outcomes and open estimates distinct. Activate probability or currency conversion policies through a reviewed configuration path. Currency roll-ups require supplied FX source and as-of date. Forecasts are analytical outputs and do not modify source records.

## Acceptance

- Check filter reuse, per-user visibility, revised criteria and cross-vault denial for counts and rows.
- Hand-reconcile one synthetic dataset including mixed currencies, an actual zero, missing close dates, reopened pursuits, duplicate source activities and incomplete stage history.
- Verify identical CLI and web results for a pinned revision. Exercise index lag and limited coverage. Verify written interpretations cite the report and remain traceable to the authorized source records.
