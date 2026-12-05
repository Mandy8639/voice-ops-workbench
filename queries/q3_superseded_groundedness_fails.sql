-- Q3: Groundedness FAILs attributable to superseded document versions.
-- Counts traces that failed groundedness AND retrieved at least one
-- superseded document — the stale-index defect, attributed by query
-- rather than by assertion.
SELECT COUNT(DISTINCT er.trace_id) AS superseded_groundedness_fails
FROM eval_results er
JOIN spans s ON s.trace_id = er.trace_id AND s.span_type = 'retrieval'
JOIN documents d ON d.superseded_by IS NOT NULL
  AND EXISTS (
      SELECT 1
      FROM json_each(json_extract(s.attributes_json, '$."retrieval.doc_ids"')) je
      WHERE je.value = d.doc_id)
WHERE er.eval_name = 'groundedness' AND er.verdict = 'FAIL';
