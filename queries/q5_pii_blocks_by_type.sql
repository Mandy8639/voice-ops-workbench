-- Q5: Pre-guardrail PII blocks by PII type.
-- Every pre-stage guardrail event by reason, over the full A-C
-- workflow store (dataset v2): the PII block types (pii_ssn,
-- pii_card, pii_policy_dob) appear alongside the injection and
-- allow rows the query's GROUP BY produces.
SELECT reason, COUNT(*) AS blocks
FROM guardrail_events
WHERE stage = 'pre'
GROUP BY reason
ORDER BY reason;
