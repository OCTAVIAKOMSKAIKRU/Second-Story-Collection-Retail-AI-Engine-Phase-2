-- Confirms a retail Dataform build (read-only). Run after every build; the facts must match the source.
-- Grain: one row per check or fact. status is what to read:
--   PASS        0 violations out of N (N = checked, counted in unit)
--   FAIL        at least one violation: open the view of that name to see the rows
--   NOT TESTED  0 violations out of 0: there was nothing to check, so it proves nothing
-- A row that breaks two rules counts as two violations.
-- First run: 2026-12-22, project gtm-5vw2v855-zgezz, source ssc_shop_synthetic -> 17/17 checks 0, 0 of 75 columns
-- undescribed, 37 events / 6 visits / 2 buyers, paid R1 840 = 184 000 paid cents in reconcile.sql.
WITH checks AS (
  SELECT 'retail_behaviour_meets_money' AS chk, (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_behaviour_meets_money`) AS violations,
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_events` WHERE event_type = 'order_placed') AS checked, 'order_placed events' AS unit
  UNION ALL SELECT 'retail_funnel_matches_sessions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_funnel_matches_sessions`),
    (SELECT COUNT(DISTINCT session_date) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_sessions`), 'days with visits'
  UNION ALL SELECT 'retail_ledger_order_totals', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_order_totals`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`), 'orders'
  UNION ALL SELECT 'retail_ledger_paid_amounts', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_paid_amounts`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`), 'orders'
  UNION ALL SELECT 'retail_ledger_piece_sold_once', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_piece_sold_once`),
    (SELECT COUNT(DISTINCT i.item_id) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.order_items` i JOIN `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders` o USING (order_id) WHERE o.status != 'cancelled'), 'pieces in live orders'
  UNION ALL SELECT 'retail_ledger_refunds_within_paid', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_refunds_within_paid`),
    (SELECT COUNT(DISTINCT payment_id) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.refunds` WHERE status IN ('requested', 'approved', 'pending', 'complete')), 'payments with a refund'
  UNION ALL SELECT 'retail_ledger_returns_were_sold', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_returns_were_sold`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.returns`), 'returns'
  UNION ALL SELECT 'retail_orders_have_one_event', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_orders_have_one_event`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders` WHERE created_at >= TIMESTAMP('2026-01-01')), 'orders'
  UNION ALL SELECT 'retail_event_types_known', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_event_types_known`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_events`), 'events'
  UNION ALL SELECT 'retail_source_matches_core', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_source_matches_core`),
    (SELECT 4), 'totals compared'
  UNION ALL SELECT 'events_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_events_assertions_uniqueKey_0`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_events`), 'events'
  UNION ALL SELECT 'events_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_events_assertions_rowConditions`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_events`), 'events'
  UNION ALL SELECT 'sessions_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_sessions_assertions_uniqueKey_0`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_sessions`), 'visits'
  UNION ALL SELECT 'sessions_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_sessions_assertions_rowConditions`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_sessions`), 'visits'
  UNION ALL SELECT 'users_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_users_assertions_uniqueKey_0`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_users`), 'buyers'
  UNION ALL SELECT 'users_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_users_assertions_rowConditions`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_users`), 'buyers'
  UNION ALL SELECT 'assistant_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_assistant_daily_assertions_uniqueKey_0`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_marts.retail_assistant_daily`), 'day and language rows'
  UNION ALL SELECT 'assistant_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_assistant_daily_assertions_rowConditions`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_marts.retail_assistant_daily`), 'day and language rows'
  UNION ALL SELECT 'funnel_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_daily_funnel_assertions_uniqueKey_0`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_marts.retail_daily_funnel`), 'days'
  UNION ALL SELECT 'funnel_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_daily_funnel_assertions_rowConditions`),
    (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_marts.retail_daily_funnel`), 'days'
),
readable AS (
  SELECT 'core columns without description' AS chk, COUNTIF(IFNULL(description, '') = '') AS violations, COUNT(*) AS checked
  FROM `gtm-5vw2v855-zgezz.ssc_retail_core.INFORMATION_SCHEMA.COLUMN_FIELD_PATHS`
  UNION ALL SELECT 'marts columns without description', COUNTIF(IFNULL(description, '') = ''), COUNT(*)
  FROM `gtm-5vw2v855-zgezz.ssc_retail_marts.INFORMATION_SCHEMA.COLUMN_FIELD_PATHS`
),
facts AS (
  SELECT 'events' AS chk, (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_events`) AS n
  UNION ALL SELECT 'visits', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_sessions`)
  UNION ALL SELECT 'buyers', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_users`)
  UNION ALL SELECT 'paid_zar (users)', (SELECT SUM(paid_value_zar) FROM `gtm-5vw2v855-zgezz.ssc_retail_core.retail_users`)
  -- Reconcile against an independent total: paid cents straight from the payments snapshot.
  UNION ALL SELECT 'paid_zar (payments)', (SELECT CAST(SUM(amount_cents) / 100 AS INT64)
    FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.payments` WHERE status = 'paid')
  UNION ALL SELECT 'paid_zar (dashboard)', (SELECT SUM(paid_value_zar) FROM `gtm-5vw2v855-zgezz.ssc_retail_marts.retail_daily_funnel`)
),
results AS (
  SELECT 'check' AS kind, chk, violations, checked, unit FROM checks
  UNION ALL SELECT 'readable', chk, violations, checked, 'columns' FROM readable
)
SELECT kind, chk, violations, checked, unit,
  CASE WHEN violations > 0 THEN 'FAIL' WHEN checked = 0 THEN 'NOT TESTED' ELSE 'PASS' END AS status,
  FORMAT('%d violations out of %d %s', violations, checked, unit) AS result,
  CAST(NULL AS INT64) AS value
FROM results
UNION ALL SELECT 'fact', chk, NULL, NULL, NULL, NULL, NULL, n FROM facts
ORDER BY kind, chk
