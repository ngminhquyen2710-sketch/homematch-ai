CREATE TABLE IF NOT EXISTS api_rate_limits (
    key_hash text NOT NULL,
    minute bigint NOT NULL,
    calls integer NOT NULL,
    PRIMARY KEY (key_hash, minute)
);
