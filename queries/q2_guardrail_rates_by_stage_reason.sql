-- Q2: Guardrail hold/block counts by stage and reason.
-- Which guardrail stopped what, and why: every screen decision
-- (allow / hold / block) by stage and reason, over the full A-C
-- workflow store (dataset v2).
SELECT stage, reason, COUNT(*) AS events
FROM guardrail_events
GROUP BY stage, reason
ORDER BY stage, reason;
