-- Run with psql against the private database. Counts all retained Standard events.
\set ON_ERROR_STOP on
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

WITH per_event AS (
    SELECT t.id, t.starts_at, count(*) AS lists
    FROM tournaments t
    JOIN entries e ON e.tournament_id = t.id
    JOIN decks d ON d.entry_id = e.id
    WHERE t.format = 'STANDARD' AND e.eligible
      AND d.validation_status = 'valid' AND d.total_quantity = 60
    GROUP BY t.id
), queue AS (
    -- Optimistic bound for known, as yet unstored candidates only.
    SELECT count(*) AS candidates, coalesce(sum(w.players), 0) AS seats
    FROM event_work w JOIN event_windows v ON v.id = w.window_id
    WHERE v.format = 'STANDARD' AND v.completed_at IS NULL AND NOT w.done
      AND NOT EXISTS (
          SELECT FROM tournaments t
          WHERE t.source = 'limitless' AND t.source_id = w.source_id
      )
), coverage AS (
    SELECT coalesce(sum(lists), 0) AS valid, count(*) AS events,
           count(DISTINCT (starts_at AT TIME ZONE 'UTC')::date) AS event_days,
           round(100.0 * max(lists) / nullif(sum(lists), 0), 1) AS largest_event_pct
    FROM per_event
)
SELECT coverage.*, queue.*, greatest(10000 - valid, 0) AS gap,
       greatest(10000 - valid - seats, 0) AS minimum_extra_seats_needed
FROM coverage CROSS JOIN queue;

SELECT count(DISTINCT d.source_hash) AS distinct_submitted_lists,
       count(*) FILTER (WHERE e.dropped) AS drops,
       count(*) FILTER (WHERE e.archetype IS NULL) AS missing_archetype,
       count(*) FILTER (WHERE e.wins IS NULL OR e.losses IS NULL OR e.ties IS NULL)
           AS missing_record
FROM tournaments t JOIN entries e ON e.tournament_id = t.id
JOIN decks d ON d.entry_id = e.id
WHERE t.format = 'STANDARD' AND e.eligible
  AND d.validation_status = 'valid' AND d.total_quantity = 60;

SELECT e.archetype, count(*) AS lists, count(DISTINCT t.id) AS events,
       sum(e.wins) AS wins, sum(e.losses) AS losses, sum(e.ties) AS ties
FROM tournaments t JOIN entries e ON e.tournament_id = t.id
JOIN decks d ON d.entry_id = e.id
WHERE t.format = 'STANDARD' AND e.eligible
  AND d.validation_status = 'valid' AND d.total_quantity = 60
GROUP BY e.archetype ORDER BY lists DESC, e.archetype LIMIT 10;
COMMIT;
