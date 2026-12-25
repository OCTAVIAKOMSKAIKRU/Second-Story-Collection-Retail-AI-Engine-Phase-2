-- Ledger reconciliation for one export run. Read-only. Every check returns got/want; any FAIL stops the run being trusted.
-- Replace the dataset and the run's manifest numbers (want values) before running.
-- First run: 2026-12-15, gtm-5vw2v855-zgezz.ssc_shop_synthetic, run bq-20261215T142216Z-805925 -> 16/16 PASS.
-- 2026-12-24: 3 refunds and 2 returns were added to that run by hand (docs/data/ERD.md section 6), so their counts are 3 and 2, not the manifest's 0.
WITH c AS (
  -- 1. Counts match manifest.json (nothing lost or doubled in transit)
  SELECT 'events_rows' AS chk, (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.events` WHERE DATE(ts) = '2026-12-15') AS got, 37 AS want
  UNION ALL SELECT 'events_distinct_ids', (SELECT COUNT(DISTINCT event_id) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.events` WHERE DATE(ts) = '2026-12-15'), 37
  UNION ALL SELECT 'orders_rows', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`), 3
  UNION ALL SELECT 'order_items_rows', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.order_items`), 4
  UNION ALL SELECT 'payments_rows', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.payments`), 2
  UNION ALL SELECT 'fulfilments_rows', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.fulfilments`), 2
  UNION ALL SELECT 'refunds_rows', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.refunds`), 3
  UNION ALL SELECT 'returns_rows', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.returns`), 2
  -- 2. Control totals match manifest.json (the money arrived whole)
  UNION ALL SELECT 'sum_total_zar', (SELECT SUM(total) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`), 2180
  UNION ALL SELECT 'sum_paid_cents', (SELECT SUM(amount_cents) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.payments` WHERE status = 'paid'), 184000
  -- 3. Ledger: subtotal = sum(items) and total = subtotal + fee
  UNION ALL SELECT 'orders_subtotal_ne_items', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders` o
      LEFT JOIN (SELECT order_id, SUM(price_zar) s FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.order_items` GROUP BY 1) i USING (order_id)
      WHERE o.subtotal != IFNULL(i.s, -1) OR o.total != o.subtotal + o.delivery_fee), 0
  -- 4. Ledger: a paid order is paid exactly total*100 cents; an unpaid order has no paid cents
  UNION ALL SELECT 'paid_amount_mismatch', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders` o
      LEFT JOIN (SELECT order_id, SUM(amount_cents) p FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.payments` WHERE status = 'paid' GROUP BY 1) p USING (order_id)
      WHERE (o.status = 'paid' AND IFNULL(p.p, 0) != o.total * 100) OR (o.status != 'paid' AND IFNULL(p.p, 0) != 0)), 0
  -- 5. Referential: no child row without its order
  UNION ALL SELECT 'orphan_children', (SELECT
      (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.order_items` WHERE order_id NOT IN (SELECT order_id FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`))
    + (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.payments` WHERE order_id NOT IN (SELECT order_id FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`))
    + (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.fulfilments` WHERE order_id NOT IN (SELECT order_id FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`))), 0
  -- 6. Stock: a one-of-one piece is sold at most once
  UNION ALL SELECT 'item_sold_twice', (SELECT COUNT(*) FROM (SELECT item_id FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.order_items` GROUP BY 1 HAVING COUNT(*) > 1)), 0
  -- 7. Behaviour meets money: every order_placed event names a real order with the same total
  UNION ALL SELECT 'order_event_mismatch', (SELECT COUNT(*) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.events` e
      LEFT JOIN `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders` o USING (order_id)
      WHERE DATE(e.ts) = '2026-12-15' AND e.event_type = 'order_placed' AND (o.order_id IS NULL OR o.total != e.value_zar)), 0
  -- 8. Identity: the same person typed two ways collapses to one keyed hash (synthetic run: 2 people, 3 orders)
  UNION ALL SELECT 'distinct_customer_keys', (SELECT COUNT(DISTINCT customer_key) FROM `gtm-5vw2v855-zgezz.ssc_shop_synthetic.orders`), 2
)
SELECT chk, got, want, IF(got = want, 'PASS', 'FAIL') AS result FROM c ORDER BY result, chk;
