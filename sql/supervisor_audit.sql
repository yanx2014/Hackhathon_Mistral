CREATE TABLE IF NOT EXISTS supervisor_audit (
 event_id String, event_time DateTime64(3, 'UTC'), recommendation_id String,
 agent_id String, status LowCardinality(String), actor String, payload String
) ENGINE = ReplacingMergeTree ORDER BY event_id;
