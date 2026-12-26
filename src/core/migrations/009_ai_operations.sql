ALTER TABLE sales DROP CONSTRAINT IF EXISTS sales_role_check;
ALTER TABLE sales ADD CONSTRAINT sales_role_check CHECK (role IN ('ADMIN','SALE','DEV'));

CREATE TABLE IF NOT EXISTS ai_runtime_settings (
    singleton integer PRIMARY KEY CHECK (singleton=1),
    assistance_enabled boolean NOT NULL DEFAULT true,
    daily_call_limit integer NOT NULL CHECK (daily_call_limit>=0),
    version integer NOT NULL DEFAULT 1,
    updated_by text NOT NULL DEFAULT 'operator',
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ai_quota_attempts (
    id text PRIMARY KEY, day date NOT NULL, service text NOT NULL,
    trace_id text, model text NOT NULL, settings_version integer NOT NULL,
    state text NOT NULL CHECK (state IN ('DISPATCHED','SUCCEEDED','FAILED','UNKNOWN')),
    input_tokens bigint, output_tokens bigint,
    started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS ai_quota_day ON ai_quota_attempts(day);
CREATE TABLE IF NOT EXISTS ai_traces (
    id text PRIMARY KEY, service text NOT NULL, operation text NOT NULL,
    conversation_id text, actor_role text NOT NULL DEFAULT 'SYSTEM',
    environment text NOT NULL, deployment text NOT NULL DEFAULT 'unknown',
    settings_version integer, outcome text NOT NULL DEFAULT 'RUNNING',
    started_at timestamptz NOT NULL DEFAULT now(), finished_at timestamptz,
    duration_ms double precision, error_category text,
    attributes jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ai_traces_time ON ai_traces(started_at DESC,id);
CREATE TABLE IF NOT EXISTS ai_spans (
    id text PRIMARY KEY, trace_id text NOT NULL REFERENCES ai_traces(id) ON DELETE CASCADE,
    parent_id text, service text NOT NULL, operation text NOT NULL,
    started_at timestamptz NOT NULL, duration_ms double precision NOT NULL,
    outcome text NOT NULL, attributes jsonb NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS ai_spans_trace ON ai_spans(trace_id,started_at);
CREATE TABLE IF NOT EXISTS ai_product_events (
    id text PRIMARY KEY, name text NOT NULL, source text NOT NULL,
    actor_key text NOT NULL, actor_role text NOT NULL,
    conversation_id text, trace_id text, publication_id text, unit_id text,
    page_view_id text, displayed_rank integer,
    occurred_at timestamptz NOT NULL DEFAULT now(), received_at timestamptz NOT NULL DEFAULT now(),
    properties jsonb NOT NULL DEFAULT '{}', dedup_key text UNIQUE NOT NULL
);
CREATE INDEX IF NOT EXISTS ai_events_time ON ai_product_events(received_at DESC,id);
CREATE INDEX IF NOT EXISTS ai_events_publication ON ai_product_events(publication_id,name);
CREATE TABLE IF NOT EXISTS ai_output_feedback (
    id text PRIMARY KEY, target_type text NOT NULL CHECK (target_type IN ('TRACE','PUBLICATION')),
    target_id text NOT NULL, actor_key text NOT NULL, actor_role text NOT NULL,
    helpful boolean NOT NULL, reason text NOT NULL DEFAULT '', comment text NOT NULL DEFAULT '',
    version integer NOT NULL DEFAULT 1, created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(), UNIQUE(target_type,target_id,actor_key)
);
CREATE TABLE IF NOT EXISTS ai_feedback_history (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    feedback_id text NOT NULL, version integer NOT NULL, helpful boolean NOT NULL,
    reason text NOT NULL, comment text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS ai_release_lineage (
    publication_id text PRIMARY KEY, conversation_id text NOT NULL,
    run_id text, requirement_version integer, inventory_version integer,
    generated_items jsonb NOT NULL, approved_items jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE recommendation_drafts ADD COLUMN IF NOT EXISTS ai_original_items jsonb;
ALTER TABLE recommendation_drafts ADD COLUMN IF NOT EXISTS ai_trace_id text;
CREATE TABLE IF NOT EXISTS ai_diagnostic_access (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    actor_id text NOT NULL, action text NOT NULL, target text NOT NULL DEFAULT '',
    created_at timestamptz NOT NULL DEFAULT now()
);
