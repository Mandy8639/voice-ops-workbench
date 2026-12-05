-- Q5: Pre-guardrail PII blocks by PII type.
-- (The pre-guardrail is Phase 3; against Phases 0-2 traffic this
-- returns no rows.)
SELECT reason, COUNT(*) AS blocks
FROM guardrail_events
WHERE stage = 'pre'
GROUP BY reason
ORDER BY reason;
