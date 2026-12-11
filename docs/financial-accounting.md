# Financial reporting model

The profit pages aggregate the bot's append-only `sales` rows. `amount` is an
integer number of Toman. A positive ledger amount is recognized sales revenue
unless its method is in `db.NOT_SALES`; `bf_discount` and `debt_waiver` are negative adjustments
that reduce recognized revenue. `grant` traffic is recorded at zero revenue and
is included in traffic cost. An approved delayed-credit purchase is recognized
when traffic is granted (`weekly`); the later `settlement` row records payment
and is excluded from sales revenue.

## Metric contract

The dashboard uses these definitions consistently across daily, monthly,
per-panel, and ranking views:

| Metric | Definition | Important boundary |
| --- | --- | --- |
| Recognized sales revenue | Positive revenue-bearing ledger amounts, less dated `bf_discount` and `debt_waiver` adjustments | Accrual for `weekly`; payment-triggered for legacy paid invoices |
| Gross sales | Sum of positive sale-ledger amounts before later ledger adjustments | Sale-time Black Friday prices are already net of that promotion; this is not a total of every historical promotion |
| Gross discounts | Later negative discount/waiver ledger adjustments (`bf_discount` and `debt_waiver`) | Do not label this as all promotions or subtract sale-time Black Friday pricing a second time |
| Cash received (recorded) | `cash_received_recorded`: source-linked cash-receipt rows currently present | Not interchangeable with recognized revenue; this is source-recorded only and does not fall back to historical approval/“mark paid” flags |
| Credit sales | Revenue recognized by a delayed-credit purchase | Creates receivable; its later `settlement` is collection only |
| Ordinary-credit receivable collection | `settlement` that clears an already-recognized delayed-credit sale | Adds cash and reduces receivable, but adds zero sales GB and zero new revenue |
| Usage/manual invoice revenue | A paid invoice whose usage or manual-sale event is first recognized at payment under the current model | It can be new revenue; do not classify every paid invoice as collection |
| Wallet deposit | Money credited to a wallet before a purchase | A liability until spent; it is not a traffic sale |
| Paid traffic sold | Positive GB on revenue-bearing sales rows | Do not substitute consumed GB or gifted GB |
| Free traffic granted | Net GB on `grant` and `grant_reversal` rows (`grant` minus reversals) | Costed traffic, never sales revenue |
| Actual traffic consumed | Metering/consumption records when available | A usage measure, not purchased volume |
| Average realized price | Net traffic revenue divided by paid GB sold in the same period | `service_revenue` is separate; only unclassified zero-GB revenue is `unknown_gb_revenue` |
| Traffic cost | Paid/free traffic GB multiplied by `cost_per_gb / traffic_multiplier` | Current settings restate historical reports because rows have no cost snapshot |
| Gross profit | Recognized revenue minus traffic cost | Fixed operating cost is not included |
| Net profit | Gross profit minus current fixed monthly cost | Company-level fixed cost is not a per-panel traffic cost |
| Gross/net margin | Gross or net profit divided by recognized revenue | Null/undefined when recognized revenue is zero |

The sum of daily recognized revenue reconciles to the selected monthly
recognized revenue after applying the same Tehran-local period boundaries.
Revenue concentration, purchased-traffic ranking, profitability ranking, and
consumption ranking are separate views; “largest panel” means paid GB only.

## Volume and price

`gb_sold` is the sum of GB on revenue-bearing ledger rows. `gb_free` is the net
of GB on `grant` rows less `grant_reversal` rows. `traffic_revenue_gross`
includes only revenue-bearing rows whose GB quantity is positive.
`unknown_gb_revenue` is unclassified revenue from rows with no positive GB
quantity; this is an uncertainty bucket, not a claim that the amount is
non-traffic revenue. `service_revenue` is a separately classified non-traffic
amount and is not part of `unknown_gb_revenue`. The per-admin fields use the
same split, so a panel's volume and zero-GB amount can be reconciled with its
total revenue.

`traffic_discount` is the positive amount of recognized BF discounts or debt
waivers posted in the reporting period. `traffic_revenue_net` is gross traffic
revenue minus those traffic debt adjustments. `avg_price_per_gb` is net traffic
revenue divided by positive-GB traffic recorded in the same period; it is null
when that period has no positive-GB sales. Discounts remain dated when the
settlement/waiver occurred and reduce that period's revenue; they do not move
the original purchase into a later day or month. Zero-GB revenue is excluded
from the numerator and reported separately. Black Friday purchases record the
discounted amount at purchase time, while gifted volume is kept separately as
free traffic.

## Cash, credit and receivables

Recognized sales revenue is not the same as cash received. `weekly` rows are
credit sales, wallet purchases spend a previously funded customer balance, and
invoice payments may arrive by card, wallet, or outside the bot. `settlement`
rows represent collection of delayed credit. Wallet deposits are liabilities
until spent. The legacy sales ledger does not carry sufficient source/payment
timestamps to reconstruct all cash collections or historic receivable balances;
reports must not relabel its method totals as cash received.

Consumption-based and metered billing create invoices for billable usage and
prepaid offsets. The current sales ledger records invoice revenue when an
invoice is marked paid. This is a cash-triggered recognition point, unlike
delayed-credit purchases, which are recorded when traffic is granted. Any future
change to accrual recognition must add a stable invoice source reference and
record the invoice once at issue, with its later payment recorded as collection.
Do not infer this history from invoice descriptions or amounts.

Cash history is intentionally marked partial for legacy data. The current API
field is `cash_received_recorded` and reads source-linked cash-receipt rows; it
does not use historical approval or “mark paid” flags as a fallback. The old
ledger does not retain a receipt foreign key or a complete bank settlement
timestamp, so `cash_receipts_complete=false` must not be interpreted as zero
cash. A manual paid flag establishes what the application recorded, not
independent bank proof. Wallet balance history is likewise not a cash-receipt
journal.

## Costs and historical reports

Traffic cost uses the current settings: `cost_per_gb / traffic_multiplier` per
sold or granted GB. Changing either setting changes historical cost and profit
reports because per-sale cost snapshots are not stored. Fixed monthly cost is
also read from the current setting. This is a restatement model, not a historical
cost ledger. Per-admin displayed cost is rounded to whole Toman and can differ
from the sum of aggregate rounded costs by rounding fractions.

Reporting periods use Asia/Tehran calendar boundaries. Stored timestamps are
UTC; legacy naive SQLite timestamps are interpreted as UTC. Unknown or malformed
dates remain unassigned rather than being replaced with the current date.

## Scale and operational boundary

The audited database contains 272 sales rows. The current overview path reads
the ledger in memory (`O(history)`), which is appropriate at this size and
still reasonable for roughly 10x–100x growth, but it is not a bounded query.
At around one million rows, replace full-history reads with SQL period
aggregation and a separate first-purchase/statistics query while retaining the
same classification contract. Do not add an event store, queue, or cache
without measured evidence that this simpler query change is insufficient.

## Deployment and rollback safety

No production mutation or deployment is implied by this document. Before an
authorized release, pin and review the exact image/revision, set the existing
`bot_enabled` setting to false (the settings store default is defined in
`DEFAULTS`; no `.env` edit is needed), and freeze all customer write paths
during cutover and verification. With writes quiescent, create a separate
mode-0600 SQLite online-backup snapshot, run `PRAGMA integrity_check`, hash the
snapshot, and verify the migration and financial reports on a disposable clone.
Keep the backup outside the live data mount and retain it through acceptance.
Do not trigger schedulers or restart services as part of an audit.

The historical reconciliation utility has its own guarded, manifest-based
rollback; that is not an application rollback. The old `ab89c52` image is not
safe to run against a migrated database: its `SELECT *` dataclass mapping does
not tolerate added columns and it does not understand newer ledger methods such
as `grant_reversal` and `debt_waiver`. If a smoke test fails before customer
writes resume, restore the exact quiescent snapshot and the old image is safe
to use. After writes resume, never restore that snapshot blindly over new
transactions: use a forward compatibility fix or a reviewed compatibility
image that preserves the new schema and ledger methods, then verify reports and
health on a clone before the approved maintenance window.

## Production evidence

Production evidence and transaction-level reconciliation artifacts are stored
outside the repository. The repository contains only the accounting model and
synthetic regression fixtures; production records must not be copied into source
control.
