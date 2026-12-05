-- Q8: Interactions by outcome, per agent config.
-- Released / held / blocked distribution for each configuration.
SELECT agent_config, outcome, COUNT(*) AS interactions
FROM traces
GROUP BY agent_config, outcome
ORDER BY agent_config, outcome;
