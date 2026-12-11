# Financial regression coverage

This is the current 20-item contract matrix for the November 11–December 11,
2026 Tehran-time audit scope. “Partial” means the test protects one rule in
that area but does not establish the full lifecycle or production behavior.
Tests use isolated SQLite databases and do not verify the production database;
the matrix does not claim that older periods were exhaustively reconciled.

| # | Requirement | Coverage | Test location / remaining gap |
|---:|---|---|---|
| 1 | 5,000 GB prepaid at 2,000 Toman/GB | Covered | `tests/test_financial_accounting_contract.py::test_prepaid_sale_uses_the_recorded_price_and_paid_volume` asserts revenue, paid GB, average price, cost and profit. |
| 2 | Credit sale plus later collection counts once | Covered | `tests/test_financial_accounting_contract.py::test_credit_sale_and_later_collection_recognize_revenue_once`. |
| 3 | Cross-month settlement stays out of new sales | Covered | `tests/test_financial_accounting_contract.py::test_cross_month_collection_stays_out_of_new_month_sales`. |
| 4 | Partial settlement reduces receivable without new sale | Covered | `tests/test_weekly_settlement.py::test_partial_settlement_and_wallet_excess_replay_as_one_event` verifies the regular settlement path, partial debt reduction, wallet excess, and exact replay; proportional Black Friday and metered/consumption cases are covered separately in `tests/test_black_friday_bot.py`, `tests/test_consumption_ledger.py`, and `tests/test_metering.py`. |
| 5 | Wallet deposit then traffic purchase counts once | Covered | `tests/test_sales_ledger.py::test_concurrent_wallet_receipt_approval_then_wallet_purchase` approves one cash wallet receipt under concurrency, spends it on traffic, and asserts one `wallet_charge` non-sale, one wallet sale, one cash receipt, and no inferred second cash receipt; `tests/test_profit_report.py::test_takings_count_and_non_takings_do_not` checks report classification. |
| 6 | Duplicate payment callback | Covered | BF callback replay, card approval replay, BF invoice replay and atomic manual wallet adjustment replay are tested in `tests/test_black_friday_bot.py`, `tests/test_sales_ledger.py`, and `tests/test_manual_invoice_flow.py`. |
| 7 | Concurrent approval | Covered | Two SQLite connections racing the same wallet offer and card approval are covered by `tests/test_sales_ledger.py::test_concurrent_replays_of_same_offer_apply_only_one_topup` and `test_concurrent_card_approval_commits_quota_cash_and_ledger_once`; weekly invoice uniqueness also has a concurrent settlement test in `tests/test_consumption_ledger.py`. |
| 8 | Weekly settlement scheduler retry | Covered | Once-per-week, failure/retry, Friday settlement and repeated settlement behavior are covered in `tests/test_metering.py::test_the_same_week_is_never_billed_twice`, `test_friday_settles_once_and_reports_deferrals_once`, `tests/test_consumption_ledger.py::test_friday_failure_retries_and_after_cutoff_allocations_wait`, and `test_concurrent_settlement_creates_one_invoice`. |
| 9 | Consumption billing recognized once; collection is not a new sale | Covered | Allocation and retry behavior is covered in `tests/test_consumption_ledger.py`; paid metered invoice metadata is covered in `tests/test_metering_integration.py::test_a_paid_metered_invoice_is_booked_under_the_panel_with_its_gb`; revenue and collection distinction is covered by accounting contract tests 2–3. |
| 10 | Metered billing offsets, carry, final settlement and payment | Covered | `tests/test_metering.py` covers prepaid offsets, carried tiny balances, credit offsets, disable/finalization and retries; `tests/test_metering_integration.py` covers invoice/report integration and `tests/test_consumption_ledger.py` covers allocation rollback and concurrency. |
| 11 | Discounts and waivers reduce revenue once | Covered | BF discounts, debt waivers, exact/proportional settlement and no-double-discount behavior are covered in `tests/test_black_friday_bot.py`, `tests/test_profit_report.py::test_bf_discount_reduces_revenue_and_is_reported_positive`, and accounting contract tests for net traffic. |
| 12 | Free traffic is zero revenue and costs traffic | Covered | `tests/test_profit_report.py::test_granted_gb_costs_money_without_revenue`; BF paid/gift split and atomic rollback in `tests/test_black_friday_bot.py`; manual free grant/replay and invoice reclassification in `tests/test_manual_invoice_flow.py`. |
| 13 | Current price changes do not reprice completed sales | Covered | `tests/test_financial_accounting_contract.py::test_recorded_sale_price_survives_a_current_price_change` approves a 5,000 GB sale at its saved amount, changes the current price, and checks the historical report. |
| 14 | Historical backfill is idempotent and keeps event date | Covered | `tests/test_sales_ledger.py::test_backfill_seeds_the_ledger_once`, `test_backfill_source_identity_survives_a_retried_backfill`, `test_backfill_refuses_to_guess_against_legacy_source_less_sales`, and timestamp normalization tests cover stable source identity and preservation. |
| 15 | Purchased-GB ranking differs from revenue ranking | Covered | `tests/test_financial_accounting_contract.py::test_per_panel_data_distinguishes_paid_volume_from_revenue_ranking` verifies backend order inputs, while `test_frontend_ranking_and_signed_bar_math_run_with_node_typescript` executes the pure frontend ranking helper and signed-bar geometry under Node/TypeScript. |
| 16 | Tehran day/month boundaries | Covered | `tests/test_financial_accounting_contract.py::test_transactions_at_tehran_midnight_land_in_the_correct_day_and_month` verifies 23:59/00:00 assignment and daily/monthly reconciliation; `tests/test_profit_report.py::test_the_jalali_month_follows_tehran_time_not_utc` and `tests/test_sales_ledger.py::test_naive_ledger_timestamps_are_interpreted_as_utc` cover month boundary and legacy timestamp normalization. |
| 17 | Revenue without GB does not distort average traffic price; services and unknown rows are distinct | Covered | `tests/test_profit_report.py::test_unknown_gb_revenue_counts_as_revenue_with_no_cost`, accounting contract no-volume/discount/service tests, and source-linked delivered-traffic/service cases in `tests/test_manual_invoice_flow.py`. |
| 18 | Daily, monthly, panel, revenue, cost and profit reconcile | Covered | `tests/test_financial_accounting_contract.py::test_month_daily_panel_and_volume_revenue_totals_reconcile`. |
| 19 | Pending, rejected, failed and cancelled requests are not completed sales | Covered | `tests/test_financial_accounting_contract.py::test_pending_rejected_and_cancelled_requests_do_not_become_sales` now asserts all four request states and an empty sales ledger; failed invoice/BF requests and uncertain external shop provisioning are covered in `tests/test_invoice_ledger.py` and `tests/test_black_friday_bot.py`. |
| 20 | Historical repair dry-run/apply is idempotent and auditable | Covered | `tests/test_reconcile_sales_ledger.py` covers read-only dry run, backup/report requirement, apply-once and guarded rollback; `tests/test_invoice_ledger.py::test_the_correction_script_attributes_only_sure_matches` covers conservative matching. |

## Remaining high-value test work

- Add real process-restart recovery tests around external panel provisioning
  and operation finalization. A pending operation deliberately requires manual
  verification when the remote outcome is uncertain; current tests verify the
  pending state and guard against a second external creation.
- Cash receipts are source-recorded only and the historic coverage flag is
  incomplete by design; no test or report claims a complete historical cash
  reconstruction.
- There is no configured frontend component-test command; the ranking contract
  therefore runs the pure sorting and signed-bar helpers directly through the
  repository's existing Node/TypeScript runtime from pytest.
- Test historical repair on a consistent database copy, including required
  backup handling and apply/re-run behavior, before any live repair is approved.
