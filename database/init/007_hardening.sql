\set ON_ERROR_STOP on
-- Hardening that applies to the finished schema (threats T2, T6 and T7).
-- Runs last, after 006_rewrite.sh, so every object it changes already exists.
BEGIN;
SET search_path = pg_catalog;

-- ---------------------------------------------------------------------------
-- 1. A non-superuser owner for the business objects (T2)
-- ---------------------------------------------------------------------------
-- Until here the bootstrap superuser owned every table, view and function.
-- A SECURITY DEFINER function runs with the rights of its owner, so each of
-- them ran as superuser: one flaw in any of them could read server files,
-- run programs or create roles. They are now owned by neumatishop_owner,
-- which can do nothing outside the objects it owns. It cannot log in and has
-- no members, so nobody can act as it except through those functions.
-- It is the table owner, so the definer functions still see every row and
-- repeat the scope checks themselves, exactly as before.
CREATE ROLE neumatishop_owner NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE
    NOREPLICATION NOBYPASSRLS NOINHERIT;
COMMENT ON ROLE neumatishop_owner IS
    'Owns the NeumatiShop schemas and functions. No login, no members, no superuser rights.';

ALTER SCHEMA neumatishop OWNER TO neumatishop_owner;
ALTER SCHEMA vault OWNER TO neumatishop_owner;

-- Tables and views; identity sequences follow their table.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT c.oid::regclass AS name, c.relkind
        FROM pg_class c
        WHERE c.relnamespace IN ('neumatishop'::regnamespace, 'vault'::regnamespace)
          AND c.relkind IN ('r', 'p', 'v', 'm')
          AND NOT EXISTS (SELECT 1 FROM pg_depend d
                          WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid
                            AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER %s %s OWNER TO neumatishop_owner',
                       CASE r.relkind WHEN 'v' THEN 'VIEW'
                                      WHEN 'm' THEN 'MATERIALIZED VIEW'
                                      ELSE 'TABLE' END,
                       r.name);
    END LOOP;
END $$;

-- Functions, except the pgcrypto functions (they belong to the extension)
-- and vault.master_key(): reading the key file needs pg_read_binary_file,
-- which only a superuser may call on an arbitrary path. That one function
-- stays with the superuser; its body is fixed and reads a single file.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN
        SELECT p.oid::regprocedure AS name
        FROM pg_proc p
        WHERE p.pronamespace IN ('neumatishop'::regnamespace, 'vault'::regnamespace)
          AND p.oid <> 'vault.master_key()'::regprocedure
          AND NOT EXISTS (SELECT 1 FROM pg_depend d
                          WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid
                            AND d.deptype = 'e')
    LOOP
        EXECUTE format('ALTER FUNCTION %s OWNER TO neumatishop_owner', r.name);
    END LOOP;
END $$;

-- The owner's functions encrypt and decrypt, so it needs pgcrypto and the
-- master key. Nothing else in the vault is granted to anyone.
GRANT EXECUTE ON ALL FUNCTIONS IN SCHEMA vault TO neumatishop_owner;

-- ---------------------------------------------------------------------------
-- 2. Who may connect, and no temporary objects (T6)
-- ---------------------------------------------------------------------------
-- By default PUBLIC may connect to every database and create temporary
-- tables and functions. Connecting is now granted to the six group roles,
-- for the NeumatiShop database only; temporary objects to nobody. Without
-- TEMPORARY a login cannot plant a function in pg_temp, the usual vehicle
-- for leaky-function and search_path attacks. The superuser is not affected.
DO $$
DECLARE
    r record;
BEGIN
    FOR r IN SELECT datname FROM pg_database WHERE datallowconn LOOP
        EXECUTE format('REVOKE CONNECT, TEMPORARY ON DATABASE %I FROM PUBLIC', r.datname);
    END LOOP;
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO customer_role, sales_role, '
                   'inventory_role, shop_manager, higher_manager_role, payroll_role',
                   current_database());
END $$;

-- ---------------------------------------------------------------------------
-- 3. Connection limits and timeouts (T7)
-- ---------------------------------------------------------------------------
-- Connection limits are enforced by the server and cannot be changed by the
-- user. They apply per login, so a new login needs one too (see README).
-- The database limit leaves room for the administrator: superusers are not
-- counted against it and keep their own reserved connections.
ALTER ROLE alice          CONNECTION LIMIT 3;
ALTER ROLE bob            CONNECTION LIMIT 3;
ALTER ROLE sales_central  CONNECTION LIMIT 5;
ALTER ROLE sales_north    CONNECTION LIMIT 5;
ALTER ROLE inventory      CONNECTION LIMIT 5;
ALTER ROLE manager        CONNECTION LIMIT 5;
ALTER ROLE higher_manager CONNECTION LIMIT 5;
ALTER ROLE hr             CONNECTION LIMIT 2;

-- Timeouts are defaults for every session in this database. They stop a
-- forgotten transaction or a runaway query from holding locks and
-- connections. PostgreSQL lets a user change these settings for their own
-- session, so they guard against accidents, not against a determined user;
-- the connection limits above are the enforced part.
-- The administrator is exempt, so maintenance and backups are not cut off.
DO $$
BEGIN
    EXECUTE format('ALTER DATABASE %I SET statement_timeout = %L', current_database(), '30s');
    EXECUTE format('ALTER DATABASE %I SET idle_in_transaction_session_timeout = %L',
                   current_database(), '60s');
    EXECUTE format('ALTER DATABASE %I SET idle_session_timeout = %L', current_database(), '15min');
    EXECUTE format('ALTER DATABASE %I CONNECTION LIMIT 50', current_database());
    -- Convenience, not a security control: the tables live in schema
    -- neumatishop, so every session finds them without a schema prefix.
    -- Safe because nobody can create objects in public, and every function
    -- pins its own search_path.
    EXECUTE format('ALTER DATABASE %I SET search_path = neumatishop, pg_catalog', current_database());
    EXECUTE format('ALTER ROLE %I IN DATABASE %I SET statement_timeout = 0',
                   current_user, current_database());
    EXECUTE format('ALTER ROLE %I IN DATABASE %I SET idle_in_transaction_session_timeout = 0',
                   current_user, current_database());
    EXECUTE format('ALTER ROLE %I IN DATABASE %I SET idle_session_timeout = 0',
                   current_user, current_database());
END $$;

COMMIT;
