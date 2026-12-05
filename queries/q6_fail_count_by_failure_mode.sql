-- Q6: Eval FAIL count by failure mode.
-- The findings-loop input, shown as a query: which failure modes
-- dominate the customer's traffic.
SELECT failure_mode, COUNT(*) AS fails
FROM eval_results
WHERE verdict = 'FAIL'
GROUP BY failure_mode
ORDER BY fails DESC, failure_mode ASC;
