-- Canonical residential sale catalog. Run with both applications stopped.
-- Renaming preserves OIDs and every existing FK from conversations/recommendations.
ALTER TABLE units RENAME TO properties;
ALTER TABLE properties ALTER COLUMN project_id DROP NOT NULL;
ALTER TABLE properties ALTER COLUMN bedrooms DROP NOT NULL;
ALTER TABLE properties ALTER COLUMN floor DROP NOT NULL;
ALTER TABLE properties DROP CONSTRAINT IF EXISTS units_balcony_check;
ALTER TABLE properties ADD CONSTRAINT properties_balcony_check CHECK (balcony IN ('N','S','E','W','NE','NW','SE','SW'));
ALTER TABLE properties DROP CONSTRAINT IF EXISTS units_bedrooms_check;
ALTER TABLE properties ADD CONSTRAINT properties_bedrooms_check CHECK (bedrooms BETWEEN 0 AND 30);
ALTER TABLE properties DROP CONSTRAINT IF EXISTS units_availability_check;
ALTER TABLE properties ADD CONSTRAINT properties_availability_check CHECK (availability IN ('UNKNOWN','AVAILABLE','HELD','SOLD'));
ALTER TABLE properties ALTER COLUMN availability SET DEFAULT 'UNKNOWN';
ALTER TABLE properties ADD COLUMN property_type text NOT NULL DEFAULT 'APARTMENT' CHECK (property_type IN ('APARTMENT','HOUSE'));
ALTER TABLE properties ADD COLUMN title text NOT NULL DEFAULT '';
ALTER TABLE properties ADD COLUMN city text NOT NULL DEFAULT '';
ALTER TABLE properties ADD COLUMN district text NOT NULL DEFAULT '';
ALTER TABLE properties ADD COLUMN address text;
ALTER TABLE properties ADD COLUMN storeys integer CHECK (storeys BETWEEN 1 AND 80);
ALTER TABLE properties ADD COLUMN entrance_direction text CHECK (entrance_direction IN ('N','S','E','W','NE','NW','SE','SW'));
ALTER TABLE properties ADD COLUMN legal_status text;
ALTER TABLE properties ADD COLUMN latitude double precision CHECK (latitude BETWEEN -90 AND 90);
ALTER TABLE properties ADD COLUMN longitude double precision CHECK (longitude BETWEEN -180 AND 180);
ALTER TABLE properties ADD COLUMN source_provider text;
ALTER TABLE properties ADD COLUMN source_listing_id text;
ALTER TABLE properties ADD COLUMN source_payload jsonb;
ALTER TABLE properties ADD COLUMN verified_info jsonb NOT NULL DEFAULT '[]';
ALTER TABLE properties ADD COLUMN unverified_info jsonb NOT NULL DEFAULT '[]';
ALTER TABLE properties ADD CONSTRAINT properties_source_pair CHECK ((source_provider IS NULL) = (source_listing_id IS NULL));
ALTER TABLE properties ADD CONSTRAINT properties_source_unique UNIQUE (source_provider,source_listing_id);
ALTER TABLE properties ADD CONSTRAINT properties_floor_type CHECK (property_type='APARTMENT' OR (floor IS NULL AND balcony IS NULL));
ALTER TABLE properties ADD CONSTRAINT properties_storeys_type CHECK (property_type='HOUSE' OR storeys IS NULL);
ALTER TABLE properties ADD CONSTRAINT properties_visibility CHECK (NOT (published AND archived));

UPDATE properties u SET title=COALESCE(NULLIF(p.name,''),u.id) || ' · ' || u.id,
    district=p.district, legal_status=p.legal_status
FROM projects p WHERE p.id=u.project_id;
UPDATE properties SET title=id WHERE title='';
UPDATE properties SET city='TP. Hồ Chí Minh' WHERE district IN ('Thủ Đức','Quận 9','Quận 2','Quận 7','Bình Thạnh','Nhà Bè');

DO $$
BEGIN
    IF to_regclass('apartments') IS NOT NULL THEN
        -- The administered catalog wins conflicts, including archived visibility,
        -- prices and edits. Keep legacy-only records archived instead of reviving mocks.
        INSERT INTO properties(id,title,city,district,price,bedrooms,area,floor,description,
            balcony,amenities,availability,published,archived,media,verified_info,unverified_info)
        SELECT a.id, COALESCE(NULLIF(a.project,''),a.id), '', COALESCE(a.district,''),
            a.price,a.bedrooms,a.area_m2,a.floor,a.description,
            CASE to_jsonb(a)->>'direction' WHEN 'Đông' THEN 'E' WHEN 'Tây' THEN 'W' WHEN 'Nam' THEN 'S' WHEN 'Bắc' THEN 'N' WHEN 'Đông Nam' THEN 'SE' WHEN 'Đông Bắc' THEN 'NE' WHEN 'Tây Nam' THEN 'SW' WHEN 'Tây Bắc' THEN 'NW' ELSE NULL END,
            COALESCE((SELECT jsonb_agg(DISTINCT mapped.code) FROM jsonb_array_elements_text(COALESCE(NULLIF(to_jsonb(a)->'amenities','null'::jsonb),'[]'::jsonb)) AS item(value)
                JOIN (VALUES ('hồ bơi','pool'),('công viên','park'),('gần trường học','school'),('gym','gym'),('siêu thị','supermarket'),('chỗ đậu xe','parking'),('khu vui chơi trẻ em','playground')) AS mapped(label,code) ON item.value=mapped.label),'[]'::jsonb),
            CASE a.status WHEN 'sold' THEN 'SOLD' WHEN 'reserved' THEN 'HELD'
                WHEN 'available' THEN 'AVAILABLE' ELSE 'UNKNOWN' END,
            false,true,'[]'::jsonb,
            COALESCE(NULLIF(to_jsonb(a)->'verified_info','null'::jsonb),'[]'::jsonb),
            COALESCE(NULLIF(to_jsonb(a)->'unverified_info','null'::jsonb),'[]'::jsonb)
        FROM apartments a ON CONFLICT (id) DO NOTHING;
        UPDATE properties u SET
            description=COALESCE(u.description,a.description),
            verified_info=COALESCE(NULLIF(to_jsonb(a)->'verified_info','null'::jsonb),'[]'::jsonb),
            unverified_info=COALESCE(NULLIF(to_jsonb(a)->'unverified_info','null'::jsonb),'[]'::jsonb)
        FROM apartments a WHERE a.id=u.id;
        -- No CASCADE: unexpected external dependencies must abort the migration.
        DROP TABLE apartments;
    END IF;
    IF to_regclass('apartment_embeddings') IS NOT NULL THEN
        ALTER TABLE apartment_embeddings RENAME TO property_embeddings;
        ALTER TABLE property_embeddings RENAME COLUMN apartment_id TO property_id;
    ELSE
        CREATE TABLE property_embeddings (
            property_id text NOT NULL, model text NOT NULL, text_hash text NOT NULL,
            vector jsonb NOT NULL, PRIMARY KEY(property_id,model)
        );
    END IF;
END $$;
DELETE FROM property_embeddings e WHERE NOT EXISTS (SELECT 1 FROM properties p WHERE p.id=e.property_id);
ALTER TABLE property_embeddings ADD CONSTRAINT property_embeddings_property_fk
    FOREIGN KEY(property_id) REFERENCES properties(id) ON DELETE CASCADE;
CREATE INDEX properties_public_type ON properties(property_type,published,archived);
CREATE INDEX properties_location ON properties(city,district);
CREATE INDEX properties_price ON properties(price);
INSERT INTO schema_version VALUES (6) ON CONFLICT DO NOTHING;
