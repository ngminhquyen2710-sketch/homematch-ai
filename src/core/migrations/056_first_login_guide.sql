-- Older sessions are deleted on logout/expiry, so absence is not login history.
-- Grandfather existing accounts; only subsequently created accounts are first-time.
ALTER TABLE sales ADD COLUMN first_login_at timestamptz;
UPDATE sales SET first_login_at = now();
ALTER TABLE auth_sessions ADD COLUMN show_first_login_guide boolean NOT NULL DEFAULT false;
