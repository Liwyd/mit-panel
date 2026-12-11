# Customer performance and retention in Profit Analytics

Open **محاسبه سود → تحلیل عملکرد و ریزش مشتریان** as a superadmin. The Profit month selector sets the selected Jalali month. The section compares it with the previous month by default. Choose any earlier or later calendar month through the current month as the baseline. The series selector shows 3, 6, or 12 calendar months ending in the selected month.

Significant changes are shown by default. Combine customer search, metric, severity, health, and sorting controls, or choose **همه مشتریان** to include stable and unassessed rows. The CSV contains the complete filtered result across all pages. Open a row for its source coverage, both values and changes, financial contribution, operational and purchasing history, and follow-up. The chart controls show the selected metric, revenue or profit contribution in Toman, an activity heatmap, and monthly trends for up to five customers selected at a time. The table and chart pages have no overall customer cap.

## Accounting and historical evidence

This feature uses the existing audited profit ledger and booking rules. [Financial accounting](financial-accounting.md) and [financial regression coverage](financial-test-coverage.md) describe those rules and their verified historical limits. Two fully captured Jalali months were checked on a disposable copy of the corrected production snapshot from 2026-12-11. The customer report and existing Profit report agreed on recognized monthly revenue and the change in overall gross profit. Production SSH timed out before authentication during this task, so the latest live data and installed Marzban version could not be rechecked. The earlier production snapshot was inspected read-only. No production service or data changed during this work.

| Data in the corrected snapshot | What the report can derive |
| --- | --- |
| 288 corrected ledger rows beginning September 2026, including sales, grants, credit, settlements, and adjustments | Monthly recognized revenue, discounts, recorded traffic quantities, credit sales and collections, cost, and gross profit. The earliest partial ledger month can show its transactions but provides no percentage baseline. |
| No entries in the source-recorded cash receipts table at capture time | Verified receipts are shown when their sources exist. Historical total cash and historical cash coverage cannot be inferred. Deposits are funding and settlements are collections, each outside recognized sales. |
| 2,120 date-only balance readings | The last stored raw credit reading on an applicable boundary date can be shown as context. Its time and billing-mode adjustments are unavailable, so it is excluded from boundary-balance changes. |
| 29,592 hourly observations from the legacy Analytics recorder | Historic activity context exists. The recorder used an in-memory per-admin sum, so resets, removed users and restarts can hide traffic deltas. Those readings cannot establish exact monthly consumption for this report. |
| 2,106 rows in the current Marzban billing ownership table and about one month of quota charge/refund history | Useful for billing reconciliation. The local timestamp records ledger enrollment and the rows can change or disappear. They cannot establish historical creation, deletion, reset, renewal, active-user, or owner-transfer counts. |
| Current debt and pending invoices | Attributed receivables can be sampled going forward. A present debt record does not establish historical receivables. Unattributed invoices remain outside a customer's assigned balance. |

Financial comparisons use the existing recognition and Toman cost calculations. Gross sales are shown before recorded adjustments, and net recognized revenue reflects those adjustments. Traffic purchased counts positively priced traffic purchases, excluding explicitly identified invoices for actual usage. Gifted traffic is net of grant reclassifications. Older zero-volume invoices or other sales of unknown allocation increase recognized revenue, but cannot supply a missing purchased quantity. Realized price follows Profit Analytics' price for GB with known ledger quantities and adjustments. Gross profit deducts traffic cost using the currently configured credit cost. Historic comparisons restate with that setting. The report measures MIT's contribution before fixed business overhead using the ledger, and has no access to the reseller's own retail prices or earnings. Legacy named rows follow unambiguous aliases when available. Amounts that cannot be attributed safely remain visible under an unresolved historical identity or the unassigned row.

## Periods, metrics, and coverage

Full calendar months use Tehran midnight on the first Jalali day through, and excluding, Tehran midnight of the next month. When either compared month is in progress, both sides use the same number of completed Tehran calendar days, capped by the shorter month. The UI shows those dated cutoffs. Intraday financial and operational data from today enter together on the next local day. Day one has no matched days. The current point in the trend is labeled as partial and receives no month-over-month heatmap color. No projected results enter comparisons.

| Metric scope | Available values |
| --- | --- |
| User management | Created accounts and unique created generations, confirmed MIT resets and unique reset accounts, confirmed MIT deletions, observed expiration extensions, quota extensions, disabled/reactivated/expired transitions, and observed owner transfers. A reset is an operation, not evidence that a renewal was paid. |
| End-user population | Active accounts and total accounts near the period boundaries, net user growth, unique accounts with recorded usage, daily creation and reset rates, and consumption per active account at the end of the period. Multiple protocols for one account count once. |
| Traffic | Observed lifetime-counter consumption, paid purchased traffic, free traffic, paid-plus-free traffic, opening and closing available balance, average daily consumption, purchase-to-consumption ratio, and a runway estimate after at least seven comparable days with recorded consumption. |
| Finance | Gross and net recognized revenue, verifiable cash receipts, weekly credit and settlements, attributed closing receivables, discounts, realized price, traffic cost, gross profit and margin, business shares, purchase count, average purchase size and recency, and historical monthly averages. |

A population or balance at a boundary requires a sample in the preceding 20 minutes. Flow comparisons also need a baseline at the start, at least 98% covered time, and no known gap over 20 minutes. Missing population, counter gaps, or partial periods remain unavailable for comparisons. Observed events and observed bytes can still be displayed separately as partial context. Traffic deltas are attributed to the sample time and can straddle a Tehran boundary by one observation interval during normal operation. Missing values use JSON `null` and an em dash in the view. Zero denotes a real zero in that metric's stated source scope.

A positive baseline uses `(selected − comparison) / comparison × 100`. The default ±10% band includes exactly ±10%. Beyond the configurable primary threshold (1–24%), a change is significant. The strong thresholds are ±25%, with a severe decline at −50%. A positive value after zero is new activity, zero after a positive baseline is −100%, two zeros are inactive, and a negative baseline has absolute change only. Filters evaluate each metric independently. Financial loss sorting defaults to largest absolute revenue loss. High percentages on small amounts remain accessible alongside larger monetary changes.

## Health rules

Health combines creation, MIT resets, active accounts and consumption with purchased traffic, purchase frequency, revenue, profit, credit and receivables. There is no statistical churn probability.

- **Strong growth** requires three operational increases, no operational decrease and at least two financial increases. Two or more operational increases with more increases than decreases indicate growth.
- **Decline** uses at least two operational decreases, or three for significant decline, with decreases outnumbering increases. High churn risk requires at least three operational decreases and zero operational increases, together with a severe decline supported by at least two falling financial indicators, or a run of at least two completed-month operational declines.
- **Potential inactivity** requires observed zeros for creation, resets, consumption and purchases, adequate comparable operational coverage, and independently evidenced prior activity in at least two complete months. Reactivation requires an inactive completed month and older observed activity. Newly active requires an inactive completed month and earlier observed inactivity. A history gap cannot establish inactivity.
- **Stable** requires at least two comparable operational indicators and no evidence that matches the other health rules. Insufficient comparable indicators produce **insufficient data**, even when a financial change can be shown. Confidence reflects supporting operational coverage and sustained trends.
- Multiple indicators can add signals for use of existing balance, a purchasing opportunity, weakened acquisition, pricing or cost erosion, and collection risk. A purchase drop with steady consumption and active accounts and at least 14 estimated days of balance suggests inventory drawdown. It does not by itself trigger churn. Consecutive trends compare finished calendar months. Future purchase patterns and seasonality are not asserted from these rules.

Health and historical averages use the same twelve-month reporting window regardless of the trend chart's display length.

## Collection, storage, and API

`GET /superadmin/profit/customers?month=1405-09&comparison=1405-08&trend=12` uses existing superadmin authorization. The response includes both half-open UTC period bounds, matched-day status, coverage and collection dates, summary, identities, metric values and changes, evidence, and recent activity. Omit the comparison to use the previous month. The section loads without polling.

The existing inventory recorder already walks each active Marzban panel after startup, roughly every five minutes, using 500-row pages and existing pacing. Each page read has its own 30-second bound, so the background walk is not aborted by the shorter interactive timeout; interactive panel calls keep that shorter bound. Customer analytics reuses that response. It adds no Marzban requests or per-user fetches. Changing totals, duplicate usernames, missing identity, malformed ownership/status, and invalid or incomplete pages cannot advance the inventory baseline. MIT records upstream success for its own create/reset/delete operations. Expiration, status, quota and ownership changes detected by polling are identified as observations. A missing user is not a deletion, and a falling lifetime counter is a coverage gap, not a reset. If an account disappears or changes owners between samples, only trustworthy counter deltas remain usable. A crash between an upstream success and the local acknowledgement record can leave an unobserved operation.

The public Marzban models report creation, owner, status, quota, expiration and lifetime usage where supported. The documented webhook interface is optional and its payload depends on version and configuration. It is not a historical backfill and was not enabled as part of this feature. Verified event collection for direct external resets and deletes would require a separately verified upstream source. Public contract references include [Marzban user routes](https://github.com/Gozargah/Marzban/blob/master/app/routers/user.py), [user models](https://github.com/Gozargah/Marzban/blob/master/app/models/user.py), and [webhook configuration](https://gozargah.github.io/marzban/en/docs/configuration).

| SQLite structure | Purpose |
| --- | --- |
| `retention_customers`, `retention_aliases` | Immutable local customer keys across admin rename, deletion, and numeric ID reuse. |
| `retention_sale_owners`, `retention_cash_owners` | Customer attribution attached transactionally to financial source rows. The existing financial tables and reader shapes remain compatible with older code. |
| `retention_polls`, `retention_users` | Durable complete-poll checkpoints and latest per-panel generation/status/lifetime baselines. Username and generation identifiers are pseudonymous. |
| `retention_days`, `retention_event_days` | Compact per-customer daily rollups that compose into full and matched calendar months. Daily slices and distinct-user months are kept for 770 days. |
| `retention_events`, `retention_unique_users` | Bounded recent activity for 90 days and indexed distinct-per-month identities for creations, resets, and consumers. Retry identity is retained while the event detail is kept. |

Stock Marzban exposes usernames as route identifiers. When a stable upstream ID is present it is used with creation time. Otherwise the fallback uses username and creation generation. A unique matching creation time can carry the identity across an observed rename. Ambiguous changes cannot be attributed safely. Snapshots can miss changes completed entirely between polls. The tables store no subscription URL, protocol credential, configuration secret, or VPN payload.

On a disposable copy of the corrected production snapshot, a synthetic counter replay used 2,105 user accounts and ran 20 samples at five-minute timestamps with roughly 20% of counters advancing each sample. SQLite collection took about 14 ms median and 16 ms maximum. With 91 admins, 24 months of synthetic daily data and about 53,000 monthly distinct user keys, a 12-month report took about 75 ms median and 188 ms maximum over 12 runs. Customer analytics tables and indexes used about 11 MiB in that workload, excluding a high-volume recent event stream. Report range scans use the day/month keys, and ledger reads use timestamp indexes. The benchmark excludes upstream HTTP latency and makes no live server performance claim.

## Verification

- `uv run --with pytest pytest -q` passed 844 tests. New coverage includes Tehran calendar cutoffs, unequal and leap months, exactly ±10%, missing and negative baselines, lifecycle and ownership changes, restart and retry deduplication, cash and settlement accounting, tracked-source scope, health rules, permissions, and CSV and filtering checks with more qualifying customers than a single page.
- Frontend type-check and production build passed. ESLint remained at the pre-existing 3 errors and 46 warnings.
- The production frontend build was exercised against synthetic data in Chrome. The smoke check covered rendering inside Profit Analytics, pagination, the customer detail panel, charts, changing the trend interval, and 390-pixel mobile layout.

## Release and rollback

1. Obtain approval for a separate, reviewed release. Validate the existing verified database backup and restore plan, then stage the new build on an isolated copy using its normal startup. Check authenticated Profit Analytics, comparison, and CSV on that copy.
2. Use the approved production release process with the current mounted data and persistent runtime configuration. Preserve the existing session-signing key and all runtime secrets. Confirm existing authenticated sessions and the new read-only endpoint after release, and check that the collector completes a full pass. Do not remake runtime configuration as part of releasing this feature.
3. If rollback is needed, return to the last approved audited application revision while preserving the database, runtime configuration, and signing key. The additive SQLite analytics tables and indexes can remain in place. Earlier audited readers can continue using the financial tables. Restoring an old database would lose intervening transactions and is outside ordinary application rollback.

No production deployment, settings change, or database write was performed for this feature.
