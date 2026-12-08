CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE TABLE users (
 id uuid PRIMARY KEY, username text UNIQUE NOT NULL, password_hash text NOT NULL, active boolean NOT NULL DEFAULT true
);
CREATE TABLE auth_tokens (
 token_hash text PRIMARY KEY, user_id uuid NOT NULL REFERENCES users, expires_at timestamptz NOT NULL
);
CREATE TABLE knowledge_bases (
 id uuid PRIMARY KEY, owner_id uuid NOT NULL REFERENCES users, name text NOT NULL
);
CREATE TABLE folders (
 id uuid PRIMARY KEY, knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases,
 parent_id uuid, name text NOT NULL, UNIQUE(id, knowledge_base_id),
 FOREIGN KEY(parent_id, knowledge_base_id) REFERENCES folders(id, knowledge_base_id)
);
CREATE TABLE embedding_profiles (
 id text PRIMARY KEY, model text NOT NULL, dimensions integer NOT NULL CHECK(dimensions > 0), preprocessing_version text NOT NULL
);
CREATE TABLE documents (
 id uuid PRIMARY KEY, knowledge_base_id uuid NOT NULL REFERENCES knowledge_bases, folder_id uuid,
 name text NOT NULL, content_sha256 text NOT NULL, storage_key text NOT NULL,
 media_type text NOT NULL, size_bytes bigint NOT NULL, current_version_id uuid,
 status text NOT NULL CHECK(status IN ('queued','processing','ready','failed','deleted')),
 deleted_at timestamptz, created_at timestamptz NOT NULL DEFAULT now(),
 FOREIGN KEY(folder_id, knowledge_base_id) REFERENCES folders(id, knowledge_base_id)
);
CREATE UNIQUE INDEX documents_live_hash ON documents(knowledge_base_id,content_sha256) WHERE deleted_at IS NULL;
CREATE TABLE document_versions (
 id uuid PRIMARY KEY, document_id uuid NOT NULL REFERENCES documents, version_no integer NOT NULL,
 parser_version text NOT NULL, embedding_profile_id text NOT NULL REFERENCES embedding_profiles,
 metadata jsonb NOT NULL DEFAULT '{}', error_code text,
 UNIQUE(document_id,version_no), UNIQUE(id,document_id)
);
ALTER TABLE documents ADD FOREIGN KEY(current_version_id,id) REFERENCES document_versions(id,document_id);
CREATE TABLE source_blocks (
 id uuid PRIMARY KEY, version_id uuid NOT NULL REFERENCES document_versions,
 ordinal integer NOT NULL, block_type text NOT NULL, text text NOT NULL, locator jsonb NOT NULL,
 UNIQUE(version_id,ordinal)
);
CREATE TABLE chunks (
 id uuid PRIMARY KEY, version_id uuid NOT NULL REFERENCES document_versions,
 ordinal integer NOT NULL, start_block integer NOT NULL, end_block integer NOT NULL,
 text text NOT NULL, retrieval_text text NOT NULL, search_vector tsvector NOT NULL,
 embedding vector(__DIMENSIONS__) NOT NULL, UNIQUE(version_id,ordinal)
);
CREATE INDEX chunks_fts ON chunks USING gin(search_vector);
CREATE INDEX chunks_trgm ON chunks USING gin(retrieval_text gin_trgm_ops);
CREATE TABLE ingestion_jobs (
 id uuid PRIMARY KEY, version_id uuid NOT NULL REFERENCES document_versions,
 state text NOT NULL CHECK(state IN ('queued','running','done','failed','cancelled')),
 attempts integer NOT NULL DEFAULT 0, available_at timestamptz NOT NULL DEFAULT now(),
 lease_until timestamptz, claim_token uuid, last_error_code text
);
CREATE UNIQUE INDEX jobs_active_version ON ingestion_jobs(version_id) WHERE state IN ('queued','running');
CREATE INDEX jobs_poll ON ingestion_jobs(available_at) WHERE state IN ('queued','running');
CREATE TABLE sessions (id uuid PRIMARY KEY, owner_id uuid NOT NULL REFERENCES users);
CREATE TABLE messages (
 id uuid PRIMARY KEY, session_id uuid NOT NULL REFERENCES sessions, ordinal integer NOT NULL,
 role text NOT NULL CHECK(role IN ('user','assistant')), content text NOT NULL, status text NOT NULL,
 UNIQUE(session_id,ordinal)
);
CREATE TABLE agent_runs (
 id uuid PRIMARY KEY, session_id uuid NOT NULL REFERENCES sessions,
 state text NOT NULL CHECK(state IN ('running','completed','failed')),
 started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
 error_code text, usage jsonb, knowledge_base_ids uuid[] NOT NULL
);
CREATE UNIQUE INDEX session_active_run ON agent_runs(session_id) WHERE state='running';
CREATE TABLE run_events (
 run_id uuid NOT NULL REFERENCES agent_runs, sequence integer NOT NULL,
 payload jsonb NOT NULL, PRIMARY KEY(run_id,sequence)
);
CREATE TABLE citations (
 id uuid PRIMARY KEY, message_id uuid NOT NULL REFERENCES messages,
 document_id uuid NOT NULL REFERENCES documents, version_id uuid NOT NULL REFERENCES document_versions,
 block_id uuid NOT NULL, snapshot jsonb NOT NULL
);
CREATE TABLE audit_events (
 id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, actor_id uuid REFERENCES users,
 action text NOT NULL, resource_id uuid, version_id uuid, result text NOT NULL,
 run_id uuid, created_at timestamptz NOT NULL DEFAULT now()
);
