-- Preserve private-worker replay evidence for the newly admitted bot adapter.
ALTER TABLE worker_dispatches DROP CONSTRAINT worker_dispatches_operation_check;
ALTER TABLE worker_dispatches ADD CONSTRAINT worker_dispatches_operation_check
 CHECK(operation IN ('copilot','find','find_relaxed','semantic_scores','index_property','commercial_analysis','assistant'));
INSERT INTO schema_version VALUES(39) ON CONFLICT DO NOTHING;
