-- ADR-010. A log of every change to access, kept in the warehouse so the auditor can query it.
-- Runs as the owner. The event triggers that feed it are created by apply-policy as admin.
-- Query logs (who read what) are pgaudit's job and go to the server log instead.

-- One row per `just apply-policy`, written in the same transaction as the changes it makes.
CREATE TABLE IF NOT EXISTS audit.policy_runs (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at          timestamptz NOT NULL DEFAULT now(),
    run_by      text NOT NULL,  -- the OS user who ran it
    db_user     text NOT NULL DEFAULT session_user,
    git_commit  text,           -- git commit of the policy, '+dirty' if it had local edits
    policy_hash text NOT NULL,  -- sha256 of access.yaml and people.yaml
    xact        xid8 NOT NULL DEFAULT pg_current_xact_id()
);
CREATE INDEX IF NOT EXISTS policy_runs_xact ON audit.policy_runs (xact);

-- origin: 'policy run' (apply-policy), 'apply_access' (dbt re-applying access after a build),
-- or 'direct': someone ran it by hand. Direct changes are the ones to explain.
CREATE TABLE IF NOT EXISTS audit.access_changes (
    id        bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at        timestamptz NOT NULL DEFAULT clock_timestamp(),
    db_user   text NOT NULL,  -- session_user: the login that connected, whatever role it switched to
    origin    text NOT NULL CHECK (origin IN ('policy run', 'apply_access', 'direct')),
    run_id    bigint REFERENCES audit.policy_runs (id),
    command   text NOT NULL,  -- GRANT, REVOKE, CREATE POLICY, ...
    object    text,           -- empty for GRANT and REVOKE, Postgres doesn't say which object
    statement text            -- what ran, when it isn't one of apply-policy's own scripts
);
CREATE INDEX IF NOT EXISTS access_changes_direct ON audit.access_changes (at) WHERE origin = 'direct';

-- Append-only. The owner could drop these triggers, but that is itself logged (below) and
-- the drift check fails until they're back.
CREATE OR REPLACE FUNCTION audit.refuse_change()
RETURNS trigger
LANGUAGE plpgsql
SET search_path = pg_catalog
AS $$
BEGIN
    RAISE EXCEPTION 'The audit log is append-only, % on % isn''t allowed', tg_op, tg_table_name
        USING ERRCODE = 'insufficient_privilege';
END
$$;
CREATE OR REPLACE TRIGGER append_only BEFORE UPDATE OR DELETE ON audit.policy_runs
    FOR EACH ROW EXECUTE FUNCTION audit.refuse_change();
CREATE OR REPLACE TRIGGER append_only_truncate BEFORE TRUNCATE ON audit.policy_runs
    FOR EACH STATEMENT EXECUTE FUNCTION audit.refuse_change();
CREATE OR REPLACE TRIGGER append_only BEFORE UPDATE OR DELETE ON audit.access_changes
    FOR EACH ROW EXECUTE FUNCTION audit.refuse_change();
CREATE OR REPLACE TRIGGER append_only_truncate BEFORE TRUNCATE ON audit.access_changes
    FOR EACH STATEMENT EXECUTE FUNCTION audit.refuse_change();

-- Which commands count as an access change. GRANT and REVOKE of a group to a person aren't
-- seen by event triggers at all: those are in governance.access_requests and pgaudit's role class.
CREATE OR REPLACE FUNCTION audit._is_access_change(command text, object text)
RETURNS boolean
LANGUAGE sql IMMUTABLE
SET search_path = pg_catalog
AS $$
    SELECT command IN ('GRANT', 'REVOKE', 'ALTER DEFAULT PRIVILEGES',
                       'CREATE POLICY', 'ALTER POLICY', 'DROP POLICY')
        OR object LIKE 'audit.%' OR object LIKE '% on audit.%'  -- anything done to the log itself
$$;

-- Called by the event triggers for every DDL command, by anyone who isn't a superuser.
-- SECURITY DEFINER so it can write the log, which nobody else can.
CREATE OR REPLACE FUNCTION audit.log_access_change()
RETURNS event_trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog
AS $$
DECLARE
    r record; ctx text; run bigint; how text; stmt text;
BEGIN
    GET DIAGNOSTICS ctx = PG_CONTEXT;
    -- Only apply-policy's own transaction has a run row with this transaction id.
    SELECT id INTO run FROM audit.policy_runs WHERE xact = pg_current_xact_id();
    how := CASE WHEN run IS NOT NULL THEN 'policy run'
                WHEN ctx LIKE '%function governance.apply_access(regclass)%' THEN 'apply_access'
                ELSE 'direct' END;
    -- From inside a function, the statement is in the call stack. At the top level it's the query,
    -- unless it's one of apply-policy's scripts, which are in git.
    stmt := substring(ctx FROM E'SQL statement "([^\\n]*)"');
    IF stmt IS NULL AND how <> 'policy run' THEN
        stmt := current_query();
    END IF;

    IF tg_event = 'sql_drop' THEN
        -- An explicit DROP POLICY, or anything dropped from the log. Policies that go with a
        -- dropped table (dbt drops its backups every build) don't change anyone's access.
        FOR r IN SELECT * FROM pg_event_trigger_dropped_objects() WHERE original LOOP
            IF audit._is_access_change(tg_tag, r.object_identity) THEN
                INSERT INTO audit.access_changes (db_user, origin, run_id, command, object, statement)
                VALUES (session_user, how, run, tg_tag, r.object_identity, left(stmt, 2000));
            END IF;
        END LOOP;
    ELSE
        FOR r IN SELECT * FROM pg_event_trigger_ddl_commands() LOOP
            IF audit._is_access_change(r.command_tag, r.object_identity) THEN
                INSERT INTO audit.access_changes (db_user, origin, run_id, command, object, statement)
                VALUES (session_user, how, run, r.command_tag, r.object_identity, left(stmt, 2000));
            END IF;
        END LOOP;
    END IF;
END
$$;

REVOKE ALL ON FUNCTION audit.refuse_change(), audit._is_access_change(text, text),
    audit.log_access_change() FROM PUBLIC;
