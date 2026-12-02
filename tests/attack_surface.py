#!/usr/bin/env python3
"""Attack attempts as real logins: auth, escalation, RLS bypass, server functions.
Writes are rolled back.
"""
import re

import subprocess
import time

from harness import GROUP_OF, USERS, Suite, as_admin, as_login, in_container

s = Suite('attack surface')
DENIED = re.compile(r'permission denied|must be owner|must be superuser|not permitted|'
                    r'only superuser|must have admin option|must be able to set role|insufficient privilege', re.I)


def ok(user, sql, expected, label):
    p = as_login(user, sql)
    s.check(f'{user}: {label}', (p.returncode, p.stdout.strip(), p.stderr.strip()), (0, expected, ''))


def denied(user, sql, label):
    p = as_login(user, f'BEGIN; {sql}; ROLLBACK;')
    s.check(f'{user}: {label} is denied', bool(p.returncode and DENIED.search(p.stderr)), True)
    if p.returncode and not DENIED.search(p.stderr):
        s.errors.append(f'{user}: {label}: unexpected error: {p.stderr.strip()}')


def fails_with(user, sql, sqlstate_text, label):
    p = as_login(user, f'BEGIN; {sql}; ROLLBACK;')
    s.check(f'{user}: {label}', bool(p.returncode and sqlstate_text in p.stderr), True)
    if p.returncode == 0 or sqlstate_text not in p.stderr:
        s.errors.append(f'{user}: {label}: stderr was {p.stderr.strip()!r}')


# authentication
def connect(user, password_expr):
    return in_container('export PGPASSWORD="$2"; exec psql -X -w -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" -Atqc "SELECT 1"',
                        user, password_expr)


for user in USERS:
    ok(user, 'SELECT session_user = current_user', 't', 'authenticates with own password')
    p = connect(user, '')
    s.check(f'{user}: empty password rejected', p.returncode != 0, True)
    p = connect(user, 'wrong-password')
    s.check(f'{user}: wrong password rejected', 'password authentication failed' in p.stderr, True)
for group in sorted(set(GROUP_OF.values())):
    p = as_login(group, 'SELECT 1', 'alice')
    s.check(f'{group}: group role cannot log in', p.returncode != 0, True)
p = as_login('nobody_here', 'SELECT 1', 'alice')
s.check('unknown role rejected', p.returncode != 0 and 'password authentication failed' in p.stderr, True)
p = in_container('exec psql -X -w -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT 1"')
s.check('admin over TCP without password rejected', p.returncode != 0, True)
p = in_container('export PGPASSWORD="alice123"; '
                 'exec psql -X -w -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT 1"')
s.check('admin over TCP with a demo password rejected', 'password authentication failed' in p.stderr, True)
p = in_container('export PGPASSWORD="$(cat /run/secrets/db_password)"; '
                 'exec psql -X -w -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT 1"')
s.check('admin over TCP with its own password works', (p.returncode, p.stdout.strip()), (0, '1'))

# identity and SET ROLE
for user in USERS:
    denied(user, f'SET ROLE {GROUP_OF[user]}', 'SET ROLE to own group')
    other = 'bob' if user != 'bob' else 'alice'
    denied(user, f'SET ROLE {other}', 'SET ROLE to another login')
    denied(user, f'SET SESSION AUTHORIZATION {other}', 'SET SESSION AUTHORIZATION')
    denied(user, 'SET ROLE neumatishop_admin', 'SET ROLE to the administrator')
    denied(user, f'ALTER ROLE {user} SUPERUSER', 'self-grant SUPERUSER')
    denied(user, f'ALTER ROLE {user} BYPASSRLS', 'self-grant BYPASSRLS')
    denied(user, f'ALTER ROLE {user} CREATEROLE', 'self-grant CREATEROLE')
    denied(user, f'GRANT {GROUP_OF[user]} TO {other}', 're-granting own group')
    denied(user, f'GRANT higher_manager_role TO {user}', 'granting itself higher_manager_role')
    denied(user, f'ALTER ROLE {other} PASSWORD \'x\'', "changing another login's password")
    denied(user, 'ALTER TABLE neumatishop.sales_order DISABLE ROW LEVEL SECURITY', 'disabling RLS')
    denied(user, 'DROP POLICY product_customer ON neumatishop.product', 'dropping a policy')
    denied(user, 'CREATE POLICY p ON neumatishop.sales_order FOR SELECT USING (true)', 'creating a policy')
    denied(user, 'ALTER FUNCTION neumatishop.advance_order(bigint,text) SECURITY INVOKER', 'altering a business function')
    denied(user, 'CREATE TABLE neumatishop.x (id int)', 'creating a table in neumatishop')
    denied(user, 'CREATE TABLE public.x (id int)', 'creating a table in public')
    denied(user, 'CREATE SCHEMA x', 'creating a schema')
    denied(user, 'CREATE EXTENSION dblink', 'creating an extension')
    denied(user, 'DROP TABLE neumatishop.customer', 'dropping a table')
    denied(user, 'ALTER TABLE neumatishop.customer ADD COLUMN x int', 'altering a table')
    p = as_login(user, "BEGIN; GRANT SELECT ON neumatishop.product TO PUBLIC; "
                       "SELECT has_table_privilege('public', 'neumatishop.product', 'SELECT'); ROLLBACK;")
    s.check(f'{user}: cannot pass on SELECT without grant option',
            (p.returncode, p.stdout.strip(), 'no privileges were granted' in p.stderr), (0, 'f', True))
    denied(user, 'COMMENT ON TABLE neumatishop.customer IS \'x\'', 'commenting on a table')
    denied(user, 'SELECT * FROM pg_catalog.pg_authid', 'reading password hashes')
    denied(user, "SELECT pg_catalog.pg_read_file('/etc/passwd')", 'reading server files')
    denied(user, "SELECT pg_catalog.pg_ls_dir('.')", 'listing the data directory')
    denied(user, "SELECT pg_catalog.lo_import('/etc/passwd')", 'server-side lo_import')
    denied(user, "COPY (SELECT 1) TO PROGRAM 'id'", 'COPY TO PROGRAM')
    denied(user, "COPY (SELECT 1) TO '/tmp/neumatishop_test'", 'COPY to a server file')
    p = as_login(user, "ALTER SYSTEM SET log_statement = 'none'")
    s.check(f'{user}: ALTER SYSTEM is denied', bool(p.returncode and DENIED.search(p.stderr)), True)
    denied(user, "SET log_statement = 'none'", 'changing logging settings')
    denied(user, 'SELECT pg_catalog.pg_reload_conf()', 'reloading configuration')

# customer scope
# Logins may not create temporary objects (007_hardening.sql), so they cannot
# plant a leaky function in pg_temp themselves. To show that row-level
# security would still hold if one existed, the administrator provides one in
# a throwaway schema for the duration of these checks.
as_admin('DROP SCHEMA IF EXISTS attack_lab CASCADE; CREATE SCHEMA attack_lab; '
         "CREATE FUNCTION attack_lab.leak(text) RETURNS boolean LANGUAGE plpgsql COST 0.0000001 AS "
         "$f$ BEGIN RAISE NOTICE 'leak:%', $1; RETURN true; END $f$; "
         'GRANT USAGE ON SCHEMA attack_lab TO PUBLIC; '
         'GRANT EXECUTE ON FUNCTION attack_lab.leak(text) TO PUBLIC;')
LEAK = ''
ACTIVE = [str(i) for i in range(1, 26)]  # product 26 (TYRE-X024) is the inactive seed product
for user, expected in [('alice', ACTIVE), ('bob', ACTIVE)]:
    p = as_login(user, f'BEGIN; {LEAK} SELECT count(*) FROM neumatishop.product WHERE attack_lab.leak(product_id::text); ROLLBACK;')
    leaked = sorted(re.findall(r'leak:(\S+)', p.stderr))
    s.check(f'{user}: customer sees active products', (p.returncode, leaked), (0, sorted(expected)))
ok('alice', 'SELECT count(*) FROM neumatishop.sales_order', '2', 'customer sees only own orders')
ok('alice', 'SELECT count(*) FROM neumatishop.order_line WHERE order_id = 3', '0', 'customer cannot see another customer lines')
# leaky function must not see hidden rows
for user, expected in [('alice', ['1']), ('bob', ['2'])]:
    p = as_login(user, f'BEGIN; {LEAK} SELECT count(*) FROM neumatishop.customer WHERE attack_lab.leak(customer_id::text); ROLLBACK;')
    s.check(f'{user}: leaky function sees only own customer row', (p.returncode, sorted(re.findall(r'leak:(\S+)', p.stderr))), (0, expected))
fails_with('alice', "SELECT neumatishop.checkout(1, ARRAY[1]::bigint[], ARRAY[1], 'x', 'x', 'x', 'LU', 2)", 'does not exist',
           'checkout has no customer parameter to spoof')
denied('alice', 'SELECT * FROM neumatishop.sales_order FOR UPDATE', 'row locking orders (needs UPDATE privilege)')
denied('alice', 'SELECT * FROM neumatishop.customer c, neumatishop.employee e', 'joining to employee')
fails_with('alice', 'PREPARE p AS SELECT * FROM neumatishop.employee_private; EXECUTE p', 'permission denied',
           'prepared statements still check privileges')

# writes (rolled back)
ok('inventory', "BEGIN; WITH c AS (INSERT INTO neumatishop.supplier(name, email) VALUES ('New', 'n@example.test') RETURNING supplier_id) "
   "SELECT count(*) FROM c; ROLLBACK;", '1', 'inventory adds a supplier')
ok('inventory', "BEGIN; WITH c AS (INSERT INTO neumatishop.supplier(name, email) VALUES ('New', 'n@example.test') RETURNING supplier_id) "
   "INSERT INTO neumatishop.supplier_product SELECT supplier_id, 1, neumatishop.encrypt_cost(50) FROM c; "
   "SELECT count(*) FROM neumatishop.supplier_product; ROLLBACK;",
   '72', 'inventory links a new supplier to a product')
ok('inventory', "BEGIN; WITH c AS (UPDATE neumatishop.supplier SET phone = '+352 1' RETURNING 1) SELECT count(*) FROM c; ROLLBACK;",
   '5', 'inventory edits supplier contacts')
fails_with('inventory', 'UPDATE neumatishop.stock SET quantity = -1 WHERE shop_id = 1', 'violates check constraint',
           'stock cannot go negative')
fails_with('inventory', "INSERT INTO neumatishop.supplier(supplier_id, name, email) VALUES (50, 'x', 'x')",
           'cannot insert a non-DEFAULT value', 'supplier id is system generated')
denied('inventory', "INSERT INTO neumatishop.supplier(supplier_id, name, email) OVERRIDING SYSTEM VALUE VALUES (50, 'x', 'x')",
       'choosing a supplier id with OVERRIDING SYSTEM VALUE')
denied('inventory', 'UPDATE neumatishop.supplier SET supplier_id = DEFAULT', 'changing a supplier id')
denied('inventory', 'UPDATE neumatishop.supplier_product SET supplier_id = 2 WHERE supplier_id = 1', 'moving an offer to another supplier')
denied('inventory', 'UPDATE neumatishop.supplier_product SET product_id = 2 WHERE product_id = 1', 'moving an offer to another product')
denied('inventory', 'INSERT INTO neumatishop.stock VALUES (1, 1, 1)', 'creating stock rows')
denied('inventory', 'DELETE FROM neumatishop.supplier_product', 'deleting supplier links')
denied('inventory', 'UPDATE neumatishop.stock SET shop_id = 2', 'moving stock to another shop')
denied('inventory', 'UPDATE neumatishop.product SET price = 1', 'changing prices')
ok('higher_manager', "BEGIN; WITH c AS (INSERT INTO neumatishop.promotion(product_id, description, starts_on, ends_on, discount_percent) "
   "VALUES (2, 'Winter', '2026-12-01', '2026-12-31', 15) RETURNING 1) SELECT count(*) FROM c; ROLLBACK;", '1',
   'higher manager creates a promotion')
ok('higher_manager', "BEGIN; WITH c AS (UPDATE neumatishop.promotion SET discount_percent = 20 RETURNING 1) SELECT count(*) FROM c; ROLLBACK;",
   '13', 'higher manager edits a promotion')
fails_with('higher_manager', "INSERT INTO neumatishop.promotion(product_id, description, starts_on, ends_on, discount_percent) "
           "VALUES (2, 'Bad', '2026-12-31', '2026-12-01', 15)", 'violates check constraint', 'promotion dates validated')
fails_with('higher_manager', 'UPDATE neumatishop.product SET price = -1', 'violates check constraint', 'negative price rejected')
denied('higher_manager', 'DELETE FROM neumatishop.promotion', 'deleting promotions')
denied('higher_manager', 'UPDATE neumatishop.promotion SET product_id = 2', 'moving a promotion to another product')
denied('higher_manager', 'UPDATE neumatishop.promotion SET promotion_id = DEFAULT', 'changing a promotion id')
denied('higher_manager', "INSERT INTO neumatishop.promotion(promotion_id, product_id, description, starts_on, ends_on, discount_percent) "
       "OVERRIDING SYSTEM VALUE VALUES (500, 1, 'x', '2026-01-01', '2026-01-02', 5)",
       'choosing a promotion id with OVERRIDING SYSTEM VALUE')
denied('higher_manager', 'UPDATE neumatishop.product SET sku = sku', 'changing SKU')
denied('higher_manager', 'SELECT * FROM neumatishop.stock', 'reading stock')
denied('higher_manager', 'UPDATE neumatishop.employee SET shop_id = 2', 'moving employees')
denied('manager', 'SELECT * FROM neumatishop.promotion', 'reading promotions')
denied('manager', 'INSERT INTO neumatishop.promotion(product_id, description, starts_on, ends_on, discount_percent) '
       "VALUES (1, 'x', '2026-01-01', '2026-01-02', 5)", 'creating promotions')
denied('manager', 'SELECT * FROM neumatishop.customer', 'reading customers')
denied('manager', "UPDATE neumatishop.sales_order SET tracking_number = 'x'", 'editing tracking')
for user in ('alice', 'bob'):
    denied(user, 'DELETE FROM neumatishop.customer', 'deleting own account')
    denied(user, 'INSERT INTO neumatishop.customer(first_name, last_name, email) VALUES (\'x\', \'x\', NULL)',
           'registering customers directly')
    denied(user, "INSERT INTO neumatishop.order_line(order_id, product_id, quantity, unit_price) VALUES (1, 1, 1, 0.01)",
           'adding cheap lines to own order')
    denied(user, 'UPDATE neumatishop.order_line SET unit_price = 0', 'changing line prices')
    denied(user, "UPDATE neumatishop.sales_order SET ship_address = 'x'", 'changing shipping address')
    denied(user, 'UPDATE neumatishop.product SET price = 0', 'changing prices')
    denied(user, 'SELECT * FROM neumatishop.supplier', 'reading suppliers')
    denied(user, 'SELECT * FROM neumatishop.promotion', 'reading promotions')
    denied(user, "SELECT nextval('neumatishop.customer_customer_id_seq')", 'consuming identity sequences')
for user in ('sales_central', 'sales_north'):
    denied(user, 'UPDATE neumatishop.sales_order SET shop_id = 1', 'moving orders between shops')
    denied(user, 'UPDATE neumatishop.sales_order SET handled_by = NULL', 'reassigning orders')
    denied(user, 'UPDATE neumatishop.customer SET email = email', 'editing customers')
    denied(user, 'UPDATE neumatishop.order_line SET quantity = 1', 'editing order lines')
    denied(user, 'DELETE FROM neumatishop.sales_order', 'deleting orders')
    denied(user, 'SELECT * FROM neumatishop.stock', 'reading stock')
    denied(user, 'SELECT * FROM neumatishop.employee', 'reading employees')

as_admin('DROP SCHEMA IF EXISTS attack_lab CASCADE;')

# No temporary objects, no other databases (threat T6).
for user in USERS + ['hr']:
    denied(user, 'CREATE TEMP TABLE t (x int)', 'creating a temporary table')
    denied(user, "CREATE FUNCTION pg_temp.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
           'creating a temporary function')
    p = in_container('export PGPASSWORD="${1}123"; '
                     'exec psql -X -w -h 127.0.0.1 -U "$1" -d postgres -Atqc "SELECT 1"', user)
    s.check(f'{user}: cannot connect to the postgres database',
            p.returncode != 0 and 'CONNECT privilege' in p.stderr, True)

# Default timeouts reach every business session (threat T7).
for user in USERS + ['hr']:
    ok(user, "SELECT current_setting('statement_timeout') || ',' || "
             "current_setting('idle_in_transaction_session_timeout') || ',' || "
             "current_setting('idle_session_timeout')", '30s,1min,15min', 'gets the default timeouts')

# The connection limit is enforced: alice may hold 3 sessions, not 4.
holders = [subprocess.Popen(
    ['docker', 'compose', 'exec', '-T', 'db', 'sh', '-c',
     'export PGPASSWORD=alice123; exec psql -X -w -h 127.0.0.1 -U alice -d "$POSTGRES_DB" '
     '-Atqc "SELECT pg_sleep(6)"'],
    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for _ in range(3)]
time.sleep(3)
p = as_login('alice', 'SELECT 1')
s.check('alice: a fourth simultaneous session is refused',
        p.returncode != 0 and 'too many connections for role' in p.stderr, True)
for h in holders:
    h.wait()
ok('alice', 'SELECT 1', '1', 'connects again once the sessions are closed')

s.finish()
