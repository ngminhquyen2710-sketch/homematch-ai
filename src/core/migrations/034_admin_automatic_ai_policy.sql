-- Automatic assistance is an explicit platform approval, configurable by admins.
-- Older clients that omit the field continue to approve manual analysis only.
DO $$ DECLARE definition text; needle text; BEGIN
 SELECT pg_get_functiondef('platform_command(text,jsonb)'::regprocedure) INTO definition;
 needle := '(data->>''max_input_characters'')::integer,false,''APPROVED''';
 IF position(needle IN definition)=0 THEN RAISE EXCEPTION 'Unexpected platform policy command definition'; END IF;
 EXECUTE replace(definition,needle,
   '(data->>''max_input_characters'')::integer,coalesce((data->>''automatic_allowed'')::boolean,false),''APPROVED''');
END $$;
INSERT INTO schema_version VALUES(34) ON CONFLICT DO NOTHING;
