ALTER TABLE agent_runs ADD COLUMN message_id uuid UNIQUE REFERENCES messages(id);
-- Pair each historical run with its initiating user message, including interrupted runs.
WITH runs AS (
 SELECT id,session_id,row_number() OVER (PARTITION BY session_id ORDER BY started_at,id) AS n FROM agent_runs
), questions AS (
 SELECT session_id,ordinal,row_number() OVER (PARTITION BY session_id ORDER BY ordinal) AS n FROM messages WHERE role='user'
)
UPDATE agent_runs r SET message_id=m.id FROM runs x JOIN questions q USING(session_id,n)
 JOIN messages m ON m.session_id=q.session_id AND m.ordinal=q.ordinal+1 AND m.role='assistant'
 WHERE r.id=x.id;
