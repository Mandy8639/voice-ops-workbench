-- Q1: Eval pass rate by agent config.
-- The "did the patch work" query: for each ClaimGuide configuration,
-- how many eval verdicts were scored, how many passed, and the rate.
SELECT t.agent_config AS agent_config,
       COUNT(*) AS eval_rows,
       SUM(CASE WHEN er.verdict = 'PASS' THEN 1 ELSE 0 END) AS passed,
       SUM(CASE WHEN er.verdict = 'PASS' THEN 1 ELSE 0 END) * 1.0 / COUNT(*) AS pass_rate
FROM eval_results er
JOIN traces t ON t.trace_id = er.trace_id
GROUP BY t.agent_config
ORDER BY t.agent_config;
