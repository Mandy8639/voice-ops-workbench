-- Q4: Correction-loop outcomes.
-- Repair rate and holds after the retry limit, over the full A-C
-- workflow store (dataset v2).
SELECT outcome, COUNT(*) AS attempts
FROM correction_attempts
GROUP BY outcome
ORDER BY outcome;
