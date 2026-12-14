/* FORENSIC JOURNEY TIMELINE: hardened version
   Status: WRITTEN, NOT RUN. Untested against the real schema.
   Grain: one row per logged interaction per player session.

   Parameters (pass with `bq query --use_legacy_sql=false --parameter=...`):
     @campaign_id       STRING
     @window_start      TIMESTAMP  inclusive, e.g. '2026-01-28 00:00:00+02:00' (SAST)
     @window_end_excl   TIMESTAMP  exclusive, e.g. '2026-02-21 00:00:00+02:00'
     @hash_key          STRING     fetched from Secret Manager at run time; never stored in code

   Assumptions to confirm before first run:
     A1. createdat columns are TIMESTAMP (UTC). If they are DATETIME, compare with DATETIME(@window_start, 'Africa/Johannesburg').
     A2. The dashboard counts sessions by session createdat in SAST.
     A3. Every page/game/form table has a primary key column `id`.
   Replace <PROJECT>.<DATASET> with the client project and dataset.
*/

WITH target_sessions AS (
    -- Universe: the only population every other CTE may use.
    SELECT ps.id AS playersessionid, ps.campaignversionid
    FROM `<PROJECT>.<DATASET>.main_playersessions` ps
    JOIN `<PROJECT>.<DATASET>.main_campaignversions` cv
      ON ps.campaignversionid = cv.id
    WHERE cv.campaignid = @campaign_id
      AND ps.createdat >= @window_start
      AND ps.createdat <  @window_end_excl          -- half-open: no lost sub-second rows
),

form_fields AS (
    SELECT cf.id AS form_id, cf.playersessionid, cf.createdat,
           LOWER(TRIM(JSON_VALUE(field, '$.Name')))  AS field_name,
           TRIM(JSON_VALUE(field, '$.Value'))        AS field_value
    FROM `<PROJECT>.<DATASET>.main_playersessioncustomforms` cf
    JOIN target_sessions ts USING (playersessionid),
    UNNEST(JSON_QUERY_ARRAY(cf.inputfieldvalues)) AS field
),

identity AS (
    -- Deterministic: the latest submitted email wins, not MAX() over strings.
    -- Output is a keyed pseudonym; the raw email never leaves this CTE.
    SELECT
        playersessionid,
        TO_HEX(SHA256(CONCAT(@hash_key, LOWER(
            ARRAY_AGG(IF(field_name = 'email', field_value, NULL) IGNORE NULLS
                      ORDER BY createdat DESC, form_id DESC LIMIT 1)[SAFE_OFFSET(0)]
        )))) AS user_key,
        COUNT(DISTINCT IF(field_name = 'email', form_id, NULL)) AS email_submissions,
        LOGICAL_OR(field_name = 'code' AND field_value IS NOT NULL) AS form_has_code
    FROM form_fields
    GROUP BY playersessionid
),

activity_meta AS (
    SELECT
        cva.id AS activity_id,
        cva.campaignversionid,
        cva.index AS step_order,
        -- Entry/exit derived from the campaign config, not hard-coded 1 and 5.
        MIN(cva.index) OVER (PARTITION BY cva.campaignversionid) AS first_step,
        MAX(cva.index) OVER (PARTITION BY cva.campaignversionid) AS last_step,
        COALESCE(
            REGEXP_EXTRACT(TO_JSON_STRING(cva.theme.frameuidata), r'"framelabel":"([^"]+)"'),
            cva.theme.activitytype
        ) AS activity_label,
        -- HEURISTIC: first regex match only. Hit rate is checked in V8.
        REGEXP_EXTRACT(TO_JSON_STRING(cva.theme.pagesdata),
            r'"(?:heading_text|headingtext|titletext|words)":"([^"\\]*(?:\\.[^"\\]*)*)"') AS heuristic_heading,
        REGEXP_EXTRACT(TO_JSON_STRING(cva.theme.pagesdata),
            r'"(?:body_text|bodytext|instructionstext|description)":"([^"\\]*(?:\\.[^"\\]*)*)"') AS heuristic_copy
    FROM `<PROJECT>.<DATASET>.main_campaignversionactivities` cva
    JOIN `<PROJECT>.<DATASET>.main_campaignversions` cv ON cva.campaignversionid = cv.id
    WHERE cv.campaignid = @campaign_id
),

events AS (
    -- stage_rank is the tie-breaker when two events share a timestamp.
    SELECT inf.playersessionid, inf.createdat AS event_at, 'page' AS event_source, CAST(inf.id AS STRING) AS event_id,
           CASE WHEN m.step_order IS NULL THEN 'NAV: Unmapped Page'
                WHEN m.step_order = m.first_step THEN '1. ENTRY: Landing Page'
                WHEN m.step_order = m.last_step  THEN '6. EXIT: Final Page'
                ELSE 'NAV: Page Transition' END AS journey_step,
           CASE WHEN m.step_order = m.first_step THEN 1 WHEN m.step_order = m.last_step THEN 6 ELSE 2 END AS stage_rank,
           m.activity_label, m.heuristic_heading, m.heuristic_copy,
           CAST(NULL AS BOOL) AS code_success, CAST(NULL AS STRING) AS voucher_ref
    FROM `<PROJECT>.<DATASET>.main_playersessioninfopages` inf
    JOIN target_sessions ts USING (playersessionid)
    LEFT JOIN activity_meta m ON inf.campaignversionactivityid = m.activity_id

    UNION ALL
    -- Code entry. The session-level form code is NOT copied onto each attempt (it misattributed retries).
    SELECT psce.playersessionid, psce.createdat, 'code_entry', CAST(psce.id AS STRING),
           IF(psce.campaigncodesetcodeid IS NOT NULL, '2. ACTION: Code Entry (Success)', '2. ACTION: Code Entry (Failed)'),
           3, 'Unlock Attempt', NULL, NULL,
           psce.campaigncodesetcodeid IS NOT NULL, NULL
    FROM `<PROJECT>.<DATASET>.main_playersessioncodeentries` psce
    JOIN target_sessions ts USING (playersessionid)

    UNION ALL
    SELECT g.playersessionid, g.createdat, 'word_search', CAST(g.id AS STRING),
           '3. ENGAGEMENT: Game Played', 4, COALESCE(m.activity_label, 'Word Search'), m.heuristic_heading, NULL, NULL, NULL
    FROM `<PROJECT>.<DATASET>.main_playersessionwordsearches` g
    JOIN target_sessions ts USING (playersessionid)
    LEFT JOIN activity_meta m ON g.campaignversionactivityid = m.activity_id

    UNION ALL
    SELECT g.playersessionid, g.createdat, 'memory_game', CAST(g.id AS STRING),
           '3. ENGAGEMENT: Game Played', 4, COALESCE(m.activity_label, 'Memory Game'), m.heuristic_heading, NULL, NULL, NULL
    FROM `<PROJECT>.<DATASET>.main_playersessionmemorygames` g
    JOIN target_sessions ts USING (playersessionid)
    LEFT JOIN activity_meta m ON g.campaignversionactivityid = m.activity_id

    UNION ALL
    SELECT cf.playersessionid, cf.createdat, 'form', CAST(cf.id AS STRING),
           '4. FORM: Identity Capture', 5, 'Form Submitted', NULL, NULL, NULL, NULL
    FROM `<PROJECT>.<DATASET>.main_playersessioncustomforms` cf
    JOIN target_sessions ts USING (playersessionid)

    UNION ALL
    -- LEFT JOIN so a voucher with no code row is kept and flagged, not silently dropped.
    -- The live voucher code is restricted data: only a masked suffix leaves the query.
    SELECT v.playersessionid, v.createdat, 'voucher', CAST(v.id AS STRING),
           IF(c.id IS NULL, '5. REWARD: Voucher Issued (CODE MISSING)', '5. REWARD: Voucher Issued'), 5,
           'Prize Fulfilment', NULL, NULL, NULL,
           CONCAT('****', RIGHT(CAST(c.code AS STRING), 4))
    FROM `<PROJECT>.<DATASET>.main_playersessionuniquevouchers` v
    JOIN target_sessions ts USING (playersessionid)
    LEFT JOIN `<PROJECT>.<DATASET>.main_campaigncodesetcodes` c ON v.campaigncodesetcodeid = c.id
)

SELECT
    i.user_key,
    e.playersessionid AS session_id,
    ROW_NUMBER() OVER w AS event_seq,
    e.event_at,
    e.event_source,
    e.journey_step,
    e.activity_label,
    e.heuristic_heading,
    e.heuristic_copy,
    e.code_success,
    e.voucher_ref,
    -- NULL for the last event: unknown is not zero.
    -- Measures time until the next LOGGED event, not true time on screen.
    TIMESTAMP_DIFF(LEAD(e.event_at) OVER w, e.event_at, SECOND) AS seconds_to_next_event
FROM events e
LEFT JOIN identity i USING (playersessionid)
WINDOW w AS (PARTITION BY e.playersessionid ORDER BY e.event_at, e.stage_rank, e.event_source, e.event_id)
ORDER BY session_id, event_seq;
