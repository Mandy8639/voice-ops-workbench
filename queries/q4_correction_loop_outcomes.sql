-- Q4: Correction-loop outcomes.
-- Repair rate and holds after the retry limit. (The correction loop
-- is Phase 3; against Phases 0-2 traffic this returns no rows.)
SELECT outcome, COUNT(*) AS attempts
FROM correction_attempts
GROUP BY outcome
ORDER BY outcome;
