CREATE TABLE IF NOT EXISTS schema_version (
    version integer PRIMARY KEY CHECK (version = 1)
);
INSERT INTO schema_version VALUES (1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS projects (
    id text PRIMARY KEY,
    name text NOT NULL,
    district text NOT NULL,
    developer text NOT NULL,
    legal_status text NOT NULL,
    description text NOT NULL
);
CREATE TABLE IF NOT EXISTS units (
    id text PRIMARY KEY,
    project_id text NOT NULL REFERENCES projects(id),
    price bigint NOT NULL CHECK (price > 0),
    bedrooms integer NOT NULL CHECK (bedrooms BETWEEN 1 AND 6),
    area numeric(8,2) NOT NULL CHECK (area > 0),
    floor integer NOT NULL CHECK (floor BETWEEN 0 AND 80),
    balcony text CHECK (balcony IN ('N','S','E','W')),
    view text,
    amenities jsonb,
    availability text NOT NULL CHECK (availability IN ('AVAILABLE','HELD','SOLD')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0)
);
CREATE TABLE IF NOT EXISTS sales (
    id text PRIMARY KEY,
    username text UNIQUE NOT NULL,
    password_hash text NOT NULL,
    active boolean NOT NULL DEFAULT true
);
CREATE TABLE IF NOT EXISTS auth_sessions (
    token_hash text PRIMARY KEY,
    sale_id text NOT NULL REFERENCES sales(id),
    expires_at timestamptz NOT NULL
);
CREATE TABLE IF NOT EXISTS customer_sessions (
    id text PRIMARY KEY,
    origin text NOT NULL DEFAULT 'SALE' CHECK (origin IN ('SALE','CUSTOMER')),
    intake text NOT NULL DEFAULT '',
    pending jsonb NOT NULL DEFAULT '{}',
    revision integer NOT NULL DEFAULT 0,
    extraction_rounds integer NOT NULL DEFAULT 0,
    public_hash text UNIQUE,
    public_expires timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS requirements (
    session_id text NOT NULL REFERENCES customer_sessions(id),
    version integer NOT NULL,
    profile jsonb NOT NULL,
    confirmed_by text REFERENCES sales(id),
    customer_confirmed boolean NOT NULL DEFAULT false,
    CHECK ((confirmed_by IS NOT NULL AND NOT customer_confirmed) OR (confirmed_by IS NULL AND customer_confirmed)),
    confirmation_note text NOT NULL,
    confirmed_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (session_id, version)
);
CREATE TABLE IF NOT EXISTS tickets (
    id text PRIMARY KEY,
    session_id text UNIQUE NOT NULL REFERENCES customer_sessions(id),
    assigned_sale text REFERENCES sales(id),
    state text NOT NULL DEFAULT 'DRAFT' CHECK (state IN
      ('DRAFT','AWAITING_REVIEW','NEEDS_CLARIFICATION','RELEASED','FOLLOW_UP_REQUESTED','CLOSED')),
    version integer NOT NULL DEFAULT 1,
    requirement_version integer,
    inventory_version integer,
    publication jsonb,
    question text,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (session_id, requirement_version) REFERENCES requirements(session_id, version)
);
CREATE TABLE IF NOT EXISTS recommendation_items (
    ticket_id text NOT NULL REFERENCES tickets(id),
    unit_id text NOT NULL REFERENCES units(id),
    unit_version integer NOT NULL,
    original_rank integer,
    sale_rank integer NOT NULL CHECK (sale_rank BETWEEN 1 AND 3),
    evidence jsonb NOT NULL,
    PRIMARY KEY (ticket_id, unit_id),
    UNIQUE (ticket_id, sale_rank)
);
CREATE TABLE IF NOT EXISTS financial_scenarios (
    ticket_id text NOT NULL,
    unit_id text NOT NULL,
    result jsonb NOT NULL,
    PRIMARY KEY (ticket_id, unit_id),
    FOREIGN KEY (ticket_id, unit_id) REFERENCES recommendation_items(ticket_id, unit_id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS feedback (
    id text PRIMARY KEY,
    ticket_id text NOT NULL REFERENCES tickets(id),
    unit_id text REFERENCES units(id),
    kind text NOT NULL CHECK (kind IN ('INTEREST','QUESTION','CALLBACK')),
    message text NOT NULL,
    phone text,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS audit_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    ticket_id text REFERENCES tickets(id),
    actor text NOT NULL,
    action text NOT NULL,
    detail jsonb NOT NULL DEFAULT '{}',
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS inventory_state (
    singleton integer PRIMARY KEY CHECK (singleton = 1),
    version integer NOT NULL DEFAULT 1
);
INSERT INTO inventory_state(singleton) VALUES (1) ON CONFLICT DO NOTHING;
CREATE TABLE IF NOT EXISTS ai_usage (
    day date PRIMARY KEY,
    calls integer NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS units_matching ON units(availability, price, bedrooms, project_id);
CREATE INDEX IF NOT EXISTS tickets_queue ON tickets(assigned_sale, state, created_at);
CREATE INDEX IF NOT EXISTS feedback_ticket ON feedback(ticket_id, created_at);
