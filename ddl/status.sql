-- The state of the warehouse in one table, for the auditor and for Supabase's SQL editor:
--   select * from audit.db_status;
-- Runs as the owner, and shows counts and dates only, never business data.
-- status: OK, LOOK (someone should check it) or INFO.
CREATE OR REPLACE VIEW audit.db_status AS
WITH
last_run AS (
    SELECT * FROM audit.policy_runs ORDER BY id DESC LIMIT 1
),
requests AS (
    SELECT count(*) FILTER (WHERE status = 'pending') AS waiting,
           count(*) FILTER (WHERE status = 'approved' AND expires_at > now()) AS running,
           count(*) FILTER (WHERE status = 'approved' AND expires_at <= now()) AS overdue,
           count(*) FILTER (WHERE status = 'approved' AND expires_at > now() AND group_name = 'break_glass') AS emergency
    FROM governance.access_requests
),
by_hand AS (
    SELECT count(*) AS n, max(at) AS latest FROM audit.access_changes
    WHERE origin = 'direct' AND at > now() - interval '30 days'
),
logins AS (
    SELECT count(*) FILTER (WHERE rolname IN (SELECT login FROM governance.people)) AS people,
           count(*) FILTER (WHERE rolname LIKE 'svc\_%') AS services,
           count(*) FILTER (WHERE rolsuper OR rolcreaterole OR rolcreatedb OR rolbypassrls OR rolreplication) AS powerful
    FROM pg_catalog.pg_roles
    WHERE rolcanlogin AND (rolname LIKE 'svc\_%' OR rolname IN (SELECT login FROM governance.people))
),
regions AS (  -- only tables dbt has built
    SELECT count(*) AS wanted, count(*) FILTER (WHERE c.relrowsecurity) AS protected
    FROM governance.row_filters f
    JOIN pg_catalog.pg_namespace n ON n.nspname = f.schema_name
    JOIN pg_catalog.pg_class c ON c.relnamespace = n.oid AND c.relname = f.table_name
),
access_log AS (
    SELECT count(*) AS triggers FROM pg_catalog.pg_event_trigger
    WHERE evtname IN ('audit_access_changes', 'audit_access_drops') AND evtenabled <> 'D'
),
web_api AS (  -- Supabase's own API roles. They don't exist on a plain Postgres.
    SELECT count(*) AS n FROM pg_catalog.pg_roles r, pg_catalog.pg_namespace n
    WHERE r.rolname IN ('anon', 'authenticated', 'service_role')
      AND n.nspname IN ('raw', 'staging', 'marts', 'marts_restricted', 'governance', 'audit')
      AND has_schema_privilege(r.oid, n.oid, 'USAGE')
),
connections AS (
    SELECT count(*) AS n, current_setting('max_connections')::int AS most
    FROM pg_catalog.pg_stat_activity WHERE datname = current_database()
),
loads (source, at) AS (
    SELECT 'HR', max(_loaded_at) FROM raw.hr_employees
    UNION ALL SELECT 'CRM', max(_loaded_at) FROM raw.crm_customers
    UNION ALL SELECT 'support', max(_loaded_at) FROM raw.support_tickets
    UNION ALL SELECT 'finance', max(_loaded_at) FROM raw.finance_invoices
),
lines (sort, area, item, result, status) AS (
    SELECT 1, 'Access', 'Last policy applied',
           to_char(at, 'DD Mon YYYY HH24:MI') || ' by ' || run_by || ', commit ' || coalesce(git_commit, 'unknown'),
           CASE WHEN git_commit LIKE '%+dirty' THEN 'LOOK' ELSE 'OK' END
    FROM last_run
    UNION ALL
    SELECT 2, 'Access', 'Changed by hand in the last 30 days',
           n || coalesce(', latest ' || to_char(latest, 'DD Mon YYYY HH24:MI'), ''), CASE WHEN n > 0 THEN 'LOOK' ELSE 'OK' END
    FROM by_hand
    UNION ALL SELECT 3, 'Access', 'Requests waiting for an answer', waiting::text, 'INFO' FROM requests
    UNION ALL SELECT 4, 'Access', 'Temporary access running', running::text, 'INFO' FROM requests
    UNION ALL
    SELECT 5, 'Access', 'Temporary access past its end date', overdue::text, CASE WHEN overdue > 0 THEN 'LOOK' ELSE 'OK' END
    FROM requests
    UNION ALL
    SELECT 6, 'Access', 'Emergency access open now', emergency::text, CASE WHEN emergency > 0 THEN 'LOOK' ELSE 'OK' END
    FROM requests
    UNION ALL SELECT 7, 'Protection', 'Logins', people || ' people, ' || services || ' service accounts', 'INFO' FROM logins
    UNION ALL
    SELECT 8, 'Protection', 'Logins with admin powers', powerful::text, CASE WHEN powerful > 0 THEN 'LOOK' ELSE 'OK' END
    FROM logins
    UNION ALL
    SELECT 9, 'Protection', 'Tables limited by region', protected || ' of ' || wanted,
           CASE WHEN protected < wanted THEN 'LOOK' ELSE 'OK' END
    FROM regions
    UNION ALL
    SELECT 10, 'Protection', 'Access log', CASE WHEN triggers = 2 THEN 'on' ELSE 'not fully on' END,
           CASE WHEN triggers = 2 THEN 'OK' ELSE 'LOOK' END
    FROM access_log
    UNION ALL
    SELECT 11, 'Protection', 'Schemas Supabase''s web API can reach', n::text, CASE WHEN n > 0 THEN 'LOOK' ELSE 'OK' END
    FROM web_api
    UNION ALL
    SELECT 12, 'Data', 'Last load from ' || source, coalesce(to_char(at, 'DD Mon YYYY HH24:MI'), 'never'),
           CASE WHEN at IS NULL THEN 'LOOK' ELSE 'INFO' END
    FROM loads
    UNION ALL SELECT 13, 'Database', 'Size', pg_size_pretty(pg_database_size(current_database())), 'INFO'
    UNION ALL
    SELECT 14, 'Database', 'Connections', n || ' of ' || most, CASE WHEN n > most * 0.8 THEN 'LOOK' ELSE 'OK' END
    FROM connections
    UNION ALL SELECT 15, 'Database', 'Postgres version', split_part(current_setting('server_version'), ' ', 1), 'INFO'
)
SELECT area, item, result, status FROM lines ORDER BY sort, item;

COMMENT ON VIEW audit.db_status IS 'The state of the warehouse in one table. LOOK means someone should check it.';
