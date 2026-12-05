-- Q7: Span totals by span type.
-- Span counts and total recorded duration per span type. Durations
-- are seeded attributes (deterministic), not measured wall-clock.
SELECT span_type,
       COUNT(*) AS spans,
       SUM(json_extract(attributes_json, '$.duration_ms')) AS total_duration_ms
FROM spans
GROUP BY span_type
ORDER BY total_duration_ms DESC, span_type ASC;
