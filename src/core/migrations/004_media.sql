CREATE TABLE IF NOT EXISTS media_uploads (
    id text PRIMARY KEY,
    public_id text UNIQUE NOT NULL,
    cloud_name text NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    expires_at timestamptz NOT NULL DEFAULT now() + interval '1 hour',
    status text NOT NULL DEFAULT 'PENDING' CHECK (status IN ('PENDING','COMPLETE','DELETING','DELETED'))
);
ALTER TABLE media_uploads ADD COLUMN IF NOT EXISTS cloud_name text NOT NULL DEFAULT '';
CREATE TABLE IF NOT EXISTS media_assets (
    id text PRIMARY KEY REFERENCES media_uploads(id),
    cloud_name text NOT NULL,
    provider_asset_id text NOT NULL,
    public_id text NOT NULL,
    version bigint NOT NULL,
    format text NOT NULL CHECK (format IN ('jpg','png','webp')),
    width integer NOT NULL CHECK (width > 0),
    height integer NOT NULL CHECK (height > 0),
    bytes bigint NOT NULL CHECK (bytes > 0),
    secure_url text NOT NULL,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    last_used_at timestamptz NOT NULL DEFAULT now(),
    status text NOT NULL DEFAULT 'READY' CHECK (status IN ('READY','DELETING','DELETED')),
    source_checksum text,
    legacy_asset integer UNIQUE CHECK (legacy_asset BETWEEN 0 AND 100),
    UNIQUE (cloud_name, provider_asset_id),
    UNIQUE (cloud_name, public_id)
);
CREATE INDEX IF NOT EXISTS media_assets_cleanup ON media_assets(status,last_used_at);
CREATE TABLE IF NOT EXISTS media_imports (
    name text PRIMARY KEY,
    completed_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE projects ADD COLUMN IF NOT EXISTS cover jsonb;
-- Preserve old null galleries for the explicit data importer, but never create new ones.
ALTER TABLE units ALTER COLUMN media SET DEFAULT '[]'::jsonb;
INSERT INTO schema_version VALUES (4) ON CONFLICT DO NOTHING;
