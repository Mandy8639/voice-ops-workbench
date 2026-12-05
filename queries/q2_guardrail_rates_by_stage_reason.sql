-- Q2: Guardrail hold/block counts by stage and reason.
-- Which guardrail stopped what, and why. (The guardrail workflow is
-- Phase 3; against Phases 0-2 traffic this returns no rows.)
SELECT stage, reason, COUNT(*) AS events
FROM guardrail_events
GROUP BY stage, reason
ORDER BY stage, reason;
