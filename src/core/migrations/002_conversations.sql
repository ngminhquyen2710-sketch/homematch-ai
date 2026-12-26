-- Migration 002: Additive Conversational Redesign Schema
-- Drop legacy check constraint on schema_version
ALTER TABLE schema_version DROP CONSTRAINT IF EXISTS schema_version_version_check;

-- 1. Customer credentials table
CREATE TABLE IF NOT EXISTS customer_credentials (
    token_hash text PRIMARY KEY,
    session_id text NOT NULL REFERENCES customer_sessions(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);

-- 2. Conversations table
CREATE TABLE IF NOT EXISTS conversations (
    id text PRIMARY KEY,
    session_id text NOT NULL REFERENCES customer_sessions(id) ON DELETE CASCADE,
    ticket_id text NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN', 'CLOSED')),
    responder_mode text NOT NULL DEFAULT 'HUMAN' CHECK (responder_mode IN ('HUMAN', 'AI')),
    responder_version integer NOT NULL DEFAULT 1,
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    last_message_seq integer NOT NULL DEFAULT 0,
    entry_unit_id text REFERENCES units(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 3. Messages table (Durable ordered conversation timeline)
CREATE TABLE IF NOT EXISTS messages (
    id text PRIMARY KEY,
    conversation_id text NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    seq integer NOT NULL,
    sender_role text NOT NULL CHECK (sender_role IN ('CUSTOMER', 'SALE', 'ASSISTANT', 'SYSTEM')),
    sender_sale_id text REFERENCES sales(id),
    kind text NOT NULL CHECK (kind IN ('TEXT', 'CRITERIA_PROPOSAL', 'CRITERIA_CONFIRMED', 'RECOMMENDATION', 'INTEREST', 'CALLBACK_REQUEST', 'SYSTEM')),
    text text NOT NULL DEFAULT '',
    payload jsonb NOT NULL DEFAULT '{}',
    client_message_id text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (conversation_id, seq)
);

-- 4. Criteria proposals table
CREATE TABLE IF NOT EXISTS criteria_proposals (
    id text PRIMARY KEY,
    conversation_id text NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    version integer NOT NULL DEFAULT 1,
    profile jsonb NOT NULL,
    source_message_seq integer NOT NULL DEFAULT 0,
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING', 'CONFIRMED', 'SUPERSEDED')),
    created_by_sale_id text NOT NULL REFERENCES sales(id),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 5. Private assistant search runs table
CREATE TABLE IF NOT EXISTS assistant_runs (
    id text PRIMARY KEY,
    conversation_id text NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    requested_by_sale_id text NOT NULL REFERENCES sales(id),
    state text NOT NULL DEFAULT 'QUEUED' CHECK (state IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED', 'STALE')),
    phase text CHECK (phase IN ('FILTERING', 'RANKING', 'PREPARING')),
    requirement_version integer NOT NULL DEFAULT 1,
    inventory_version integer NOT NULL DEFAULT 1,
    input_message_seq integer NOT NULL DEFAULT 0,
    ticket_version integer NOT NULL DEFAULT 1,
    idempotency_key text NOT NULL UNIQUE,
    error_code text,
    started_at timestamptz,
    finished_at timestamptz
);

-- 6. Recommendation drafts table
CREATE TABLE IF NOT EXISTS recommendation_drafts (
    id text PRIMARY KEY,
    run_id text NOT NULL REFERENCES assistant_runs(id) ON DELETE CASCADE UNIQUE,
    ticket_id text NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
    version integer NOT NULL DEFAULT 1,
    status text NOT NULL DEFAULT 'EDITABLE' CHECK (status IN ('EDITABLE', 'SENT', 'STALE')),
    requirement_version integer NOT NULL DEFAULT 1,
    inventory_version integer NOT NULL DEFAULT 1,
    items jsonb NOT NULL DEFAULT '[]',
    introduction text NOT NULL DEFAULT '',
    edit_reason text
);

-- 7. Recommendation publications table (Customer-visible approved cards)
CREATE TABLE IF NOT EXISTS recommendation_publications (
    id text PRIMARY KEY,
    conversation_id text NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    draft_id text NOT NULL REFERENCES recommendation_drafts(id) ON DELETE CASCADE UNIQUE,
    draft_version integer NOT NULL DEFAULT 1,
    approved_by_sale_id text NOT NULL REFERENCES sales(id),
    requirement_version integer NOT NULL DEFAULT 1,
    inventory_version integer NOT NULL DEFAULT 1,
    snapshot jsonb NOT NULL DEFAULT '{}',
    status text NOT NULL DEFAULT 'CURRENT' CHECK (status IN ('CURRENT', 'SUPERSEDED', 'WITHDRAWN')),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 8. Conversation events table (Real-time SSE event log)
CREATE TABLE IF NOT EXISTS conversation_events (
    id bigserial PRIMARY KEY,
    conversation_id text NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    audience text NOT NULL CHECK (audience IN ('PUBLIC', 'SALE')),
    type text NOT NULL,
    resource_id text NOT NULL,
    payload jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);

-- 9. Idempotency receipts table
CREATE TABLE IF NOT EXISTS idempotency_receipts (
    actor_scope text NOT NULL,
    operation text NOT NULL,
    key text NOT NULL,
    request_hash text NOT NULL,
    response jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (actor_scope, operation, key)
);

-- Indices for rapid event replay and sequence retrieval
CREATE INDEX IF NOT EXISTS idx_messages_conv_seq ON messages(conversation_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_conv_id ON conversation_events(conversation_id, id);
CREATE INDEX IF NOT EXISTS idx_conversations_ticket ON conversations(ticket_id);
CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id);

-- Backfill conversations for existing tickets (ensuring zero data loss)
INSERT INTO conversations (id, session_id, ticket_id, status, created_at)
SELECT t.id, t.session_id, t.id, CASE WHEN t.state = 'CLOSED' THEN 'CLOSED' ELSE 'OPEN' END, t.created_at
FROM tickets t
WHERE NOT EXISTS (SELECT 1 FROM conversations c WHERE c.ticket_id = t.id)
ON CONFLICT (id) DO NOTHING;

-- Record migration version 2
INSERT INTO schema_version VALUES (2) ON CONFLICT DO NOTHING;
