/* VALIDATION SUITE for the forensic timeline (standards S2, S4, S7)
   Status: WRITTEN, NOT RUN.
   Same parameters as forensic_timeline_hardened.sql (@campaign_id, @window_start, @window_end_excl).
   Each check returns one row: check_id, observed, expected/threshold, passed.
   A check whose expected value is a business rule stays a MONITOR until the client confirms the rule.
*/

WITH target_sessions AS (
    SELECT ps.id AS playersessionid
    FROM `<PROJECT>.<DATASET>.main_playersessions` ps
    JOIN `<PROJECT>.<DATASET>.main_campaignversions` cv ON ps.campaignversionid = cv.id
    WHERE cv.campaignid = @campaign_id
      AND ps.createdat >= @window_start AND ps.createdat < @window_end_excl
),
code_ok AS (
    SELECT playersessionid, COUNTIF(campaigncodesetcodeid IS NOT NULL) AS ok_entries, COUNT(*) AS entries
    FROM `<PROJECT>.<DATASET>.main_playersessioncodeentries` JOIN target_sessions USING (playersessionid)
    GROUP BY 1
),
vouchers AS (
    SELECT v.playersessionid, COUNT(*) AS n, COUNTIF(c.id IS NULL) AS missing_code
    FROM `<PROJECT>.<DATASET>.main_playersessionuniquevouchers` v
    JOIN target_sessions USING (playersessionid)
    LEFT JOIN `<PROJECT>.<DATASET>.main_campaigncodesetcodes` c ON v.campaigncodesetcodeid = c.id
    GROUP BY 1
),
pages AS (
    SELECT inf.playersessionid, inf.createdat, inf.campaignversionactivityid
    FROM `<PROJECT>.<DATASET>.main_playersessioninfopages` inf JOIN target_sessions USING (playersessionid)
),
activity_ids AS (
    SELECT cva.id FROM `<PROJECT>.<DATASET>.main_campaignversionactivities` cva
    JOIN `<PROJECT>.<DATASET>.main_campaignversions` cv ON cva.campaignversionid = cv.id
    WHERE cv.campaignid = @campaign_id
)

-- V1 PARITY (S7): fill expected from the client dashboard for the same window and time zone.
SELECT 'V1_session_universe_vs_dashboard' AS check_id,
       CAST(COUNT(*) AS STRING) AS observed, '<DASHBOARD_SESSIONS>' AS expected, CAST(NULL AS BOOL) AS passed
FROM target_sessions

UNION ALL -- V2 MONITOR: vouchers issued in sessions with no successful code entry
SELECT 'V2_voucher_without_successful_code', CAST(COUNT(*) AS STRING), '0 (if rule confirmed)', COUNT(*) = 0
FROM vouchers v LEFT JOIN code_ok c USING (playersessionid)
WHERE COALESCE(c.ok_entries, 0) = 0

UNION ALL -- V3: more than one voucher per session
SELECT 'V3_multiple_vouchers_per_session', CAST(COUNTIF(n > 1) AS STRING), '0', COUNTIF(n > 1) = 0 FROM vouchers

UNION ALL -- V4: vouchers whose code row is missing (dropped by the original INNER JOIN)
SELECT 'V4_voucher_code_missing', CAST(COALESCE(SUM(missing_code), 0) AS STRING), '0', COALESCE(SUM(missing_code), 0) = 0 FROM vouchers

UNION ALL -- V5: duplicate page events (same session, same activity, same timestamp)
SELECT 'V5_duplicate_page_events', CAST(COUNT(*) AS STRING), '0', COUNT(*) = 0
FROM (SELECT playersessionid, campaignversionactivityid, createdat
      FROM pages GROUP BY 1, 2, 3 HAVING COUNT(*) > 1)

UNION ALL -- V6: sessions with no events at all (bot traffic, broken tracking or a window mismatch)
SELECT 'V6_sessions_without_page_events',
       CAST(COUNT(*) AS STRING), '< 2% of universe', NULL
FROM target_sessions ts WHERE NOT EXISTS (SELECT 1 FROM pages p WHERE p.playersessionid = ts.playersessionid)

UNION ALL -- V7: code-entry success rate (trend monitor, no pass/fail)
SELECT 'V7_code_entry_success_rate',
       CAST(ROUND(SAFE_DIVIDE(SUM(ok_entries), SUM(entries)), 4) AS STRING), 'trend', NULL FROM code_ok

UNION ALL -- V8: metadata join miss rate (page events whose activity is not in this campaign's config)
SELECT 'V8_page_activity_join_miss_rate',
       CAST(ROUND(SAFE_DIVIDE(COUNTIF(a.id IS NULL), COUNT(*)), 4) AS STRING), '<= 0.01',
       SAFE_DIVIDE(COUNTIF(a.id IS NULL), COUNT(*)) <= 0.01
FROM pages p LEFT JOIN activity_ids a ON p.campaignversionactivityid = a.id

UNION ALL -- V9: events earlier than their own session start (clock or time-zone defect)
SELECT 'V9_events_before_session_start', CAST(COUNT(*) AS STRING), '0', COUNT(*) = 0
FROM pages p JOIN `<PROJECT>.<DATASET>.main_playersessions` ps ON p.playersessionid = ps.id
WHERE p.createdat < ps.createdat;
