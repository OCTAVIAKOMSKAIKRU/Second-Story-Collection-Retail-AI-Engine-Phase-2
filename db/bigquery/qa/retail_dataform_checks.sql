-- Confirms a retail Dataform build (read-only). Run after every build; every row of kind 'check' and 'readable'
-- must be 0, and the facts must match the source.
-- Grain: one row per check or fact.
-- First run: 2026-12-22, project gtm-5vw2v855-zgezz, source ssc_shop_synthetic -> 17/17 checks 0, 0 of 75 columns
-- undescribed, 37 events / 6 visits / 2 buyers, paid R1 840 = 184 000 paid cents in reconcile.sql.
WITH checks AS (
  SELECT 'retail_behaviour_meets_money' AS chk, (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_behaviour_meets_money`) AS n
  UNION ALL SELECT 'retail_funnel_matches_sessions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_funnel_matches_sessions`)
  UNION ALL SELECT 'retail_ledger_order_totals', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_order_totals`)
  UNION ALL SELECT 'retail_ledger_paid_amounts', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_paid_amounts`)
  UNION ALL SELECT 'retail_ledger_piece_sold_once', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_piece_sold_once`)
  UNION ALL SELECT 'retail_ledger_refunds_within_paid', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_refunds_within_paid`)
  UNION ALL SELECT 'retail_ledger_returns_were_sold', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_ledger_returns_were_sold`)
  UNION ALL SELECT 'retail_orders_have_one_event', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_orders_have_one_event`)
  UNION ALL SELECT 'retail_event_types_known', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_event_types_known`)
  UNION ALL SELECT 'retail_source_matches_core', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.retail_source_matches_core`)
  UNION ALL SELECT 'events_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_events_assertions_uniqueKey_0`)
  UNION ALL SELECT 'events_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_events_assertions_rowConditions`)
  UNION ALL SELECT 'sessions_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_sessions_assertions_uniqueKey_0`)
  UNION ALL SELECT 'sessions_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_sessions_assertions_rowConditions`)
  UNION ALL SELECT 'users_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_users_assertions_uniqueKey_0`)
  UNION ALL SELECT 'users_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_core_retail_users_assertions_rowConditions`)
  UNION ALL SELECT 'assistant_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_assistant_daily_assertions_uniqueKey_0`)
  UNION ALL SELECT 'assistant_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_assistant_daily_assertions_rowConditions`)
  UNION ALL SELECT 'funnel_uniqueKey', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_daily_funnel_assertions_uniqueKey_0`)
  UNION ALL SELECT 'funnel_rowConditions', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_retail_assertions.ssc_retail_marts_retail_daily_funnel_assertions_rowConditions`)
),
readable AS (
  SELECT 'core columns without description' AS chk, COUNTIF(IFNULL(description, '') = '') AS n
  FROM `gtm-5vw2v855-zgezz.ssc_retail_core.INFORMATION_SCHEMA.COLUMN_FIELD_PATHS`
  UNION ALL SELECT 'marts columns without description', COUNTIF(IFNULL(description, '') = '')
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
)
SELECT 'check' AS kind, chk, n FROM checks
UNION ALL SELECT 'readable', chk, n FROM readable
UNION ALL SELECT 'fact', chk, n FROM facts
ORDER BY kind, chk
