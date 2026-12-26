-- Mo rong huong ban cong tu 4 huong (N/S/E/W) len 8 huong (them NE/NW/SE/SW),
-- giu nguyen 4 gia tri cu de khong hong data da co tren cac may khac.
ALTER TABLE units DROP CONSTRAINT IF EXISTS units_balcony_check;
ALTER TABLE units ADD CONSTRAINT units_balcony_check
    CHECK (balcony IN ('N','S','E','W','NE','NW','SE','SW'));

-- Mo ta rieng cho tung can (truoc gio chi co mo ta o cap du an), de chua duoc
-- mo ta gia lap tu Sale AI khi dong bo du lieu apartments -> units.
ALTER TABLE units ADD COLUMN IF NOT EXISTS description text;

INSERT INTO schema_version VALUES (5) ON CONFLICT DO NOTHING;
