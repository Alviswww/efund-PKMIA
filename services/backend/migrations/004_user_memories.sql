CREATE TABLE user_memories (
 id uuid PRIMARY KEY,
 owner_id uuid NOT NULL REFERENCES users(id),
 kind text NOT NULL CHECK(kind IN ('preference', 'verified_fact')),
 memory_key text NOT NULL,
 content text NOT NULL,
 source_document_id uuid REFERENCES documents(id) ON DELETE SET NULL,
 source_version_id uuid,
 source_session_id uuid REFERENCES sessions(id) ON DELETE SET NULL,
 status text NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'stale')),
 stale_reason text,
 created_at timestamptz NOT NULL DEFAULT now(),
 updated_at timestamptz NOT NULL DEFAULT now(),
 UNIQUE(owner_id, memory_key)
);
CREATE INDEX user_memories_owner_idx ON user_memories(owner_id, status, updated_at DESC);
CREATE INDEX user_memories_doc_idx ON user_memories(source_document_id) WHERE source_document_id IS NOT NULL;
