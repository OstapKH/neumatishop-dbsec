#!/usr/bin/env python3
"""Catalog checks: roles, auth, ownership, RLS, policies, functions, PUBLIC rights."""
from harness import GROUPS, GROUP_OF, USERS, Suite, as_admin

s = Suite('security catalog')


def rows(sql, label):
    p = as_admin(sql)
    if p.returncode:
        s.errors.append(f'{label}: query failed: {p.stderr.strip()}')
        return []
    return [line.split('|') for line in p.stdout.splitlines() if line]


# role attributes
attrs = {r[0]: r[1:] for r in rows("""
    SELECT rolname, rolcanlogin, rolsuper, rolcreaterole, rolcreatedb,
           rolbypassrls, rolreplication, rolinherit,
           coalesce(left(rolpassword, 14), '')
    FROM pg_catalog.pg_authid
    WHERE rolname IN ('alice','bob','sales_central','sales_north','inventory','manager','higher_manager', 'customer_role','sales_role',
          'inventory_role','shop_manager','higher_manager_role')""", 'role attributes')}
for user in USERS:
    s.check(f'{user}: exists', user in attrs, True)
    if user in attrs:
        s.check(f'{user}: attributes (login, no super/createrole/createdb/bypassrls/replication, inherit)',
                attrs[user][:7], ['t', 'f', 'f', 'f', 'f', 'f', 't'])
        s.check(f'{user}: password stored as SCRAM', attrs[user][7], 'SCRAM-SHA-256$')
for group in GROUPS:
    s.check(f'{group}: exists', group in attrs, True)
    if group in attrs:
        s.check(f'{group}: NOLOGIN group without attributes',
                attrs[group][:7], ['f', 'f', 'f', 'f', 'f', 'f', 't'])
        s.check(f'{group}: has no password', attrs[group][7], '')
s.check('all expected business login roles exist', sorted(k for k in attrs if k in USERS), sorted(USERS))

# memberships
expected_members = {(GROUP_OF[u], u, 't', 'f', 'f') for u in USERS}
expected_members.add(('shop_manager', 'higher_manager_role', 't', 'f', 'f'))
actual_members = {tuple(r) for r in rows("""
    SELECT g.rolname, m.rolname, a.inherit_option, a.set_option, a.admin_option
    FROM pg_catalog.pg_auth_members a
    JOIN pg_catalog.pg_roles g ON g.oid = a.roleid
    JOIN pg_catalog.pg_roles m ON m.oid = a.member
    WHERE m.rolname IN ('alice','bob','sales_central','sales_north','inventory','manager','higher_manager', 'customer_role','sales_role',
          'inventory_role','shop_manager','higher_manager_role')""", 'memberships')}
s.check('role memberships (group, member, inherit, set, admin)', actual_members, expected_members)

PREDEFINED = ['pg_read_all_data', 'pg_write_all_data', 'pg_read_all_settings', 'pg_read_all_stats',
              'pg_stat_scan_tables', 'pg_monitor', 'pg_database_owner', 'pg_signal_backend',
              'pg_read_server_files', 'pg_write_server_files', 'pg_execute_server_program',
              'pg_checkpoint', 'pg_maintain', 'pg_use_reserved_connections', 'pg_create_subscription']
for user in USERS:
    got = rows(f"""SELECT r.rolname FROM pg_catalog.pg_roles r
        WHERE r.rolname = ANY (ARRAY{PREDEFINED!r}) AND pg_catalog.pg_has_role('{user}', r.oid, 'MEMBER')""",
               f'{user} predefined roles')
    s.check(f'{user}: member of no predefined pg_* role', got, [])

# pg_hba
hba = rows("SELECT type, coalesce(address, ''), auth_method, coalesce(error, '') FROM pg_catalog.pg_hba_file_rules",
           'pg_hba rules')
s.check('pg_hba.conf parses without errors', [r for r in hba if r[3]], [])
s.check('pg_hba.conf has TCP rules', any(r[0].startswith('host') for r in hba), True)
s.check('every TCP rule requires TLS (hostssl only, no plain host line)',
        sorted({r[0] for r in hba if r[0].startswith('host')}), ['hostssl'])
s.check('TLS is on with a key the server accepted',
        rows('SHOW ssl', 'setting') + rows('SHOW ssl_min_protocol_version', 'setting'),
        [['on'], ['TLSv1.2']])
s.check('statement logging stays off so client-supplied keys are not logged',
        rows('SHOW log_statement', 'setting'), [['none']])
s.check('every TCP rule (incl. 127.0.0.1) uses scram-sha-256',
        sorted({r[2] for r in hba if r[0].startswith('host')}), ['scram-sha-256'])
s.check('trust is only used on the local Unix socket',
        sorted({r[0] for r in hba if r[2] == 'trust'}), ['local'])
s.check('password_encryption', rows('SHOW password_encryption', 'setting'), [['scram-sha-256']])
s.check('listen_addresses (container-internal; host port bound to loopback by Compose)',
        rows('SHOW listen_addresses', 'setting'), [['*']])
s.check('bootstrap admin is a superuser (it administers, but no longer owns the objects)',
        rows("SELECT rolsuper FROM pg_catalog.pg_roles WHERE rolname = current_user", 'admin'), [['t']])

# ownership, RLS, ACLs
owners = rows("""SELECT c.relname, c.relkind, pg_catalog.pg_get_userbyid(c.relowner) = 'neumatishop_owner',
        c.relrowsecurity, c.relforcerowsecurity, coalesce(c.relacl::text, '')
    FROM pg_catalog.pg_class c WHERE c.relnamespace = 'neumatishop'::regnamespace
      AND c.relkind IN ('r','S','v','m','f','p') ORDER BY 1""", 'relations')
TABLES = {'customer', 'shop', 'employee', 'employee_private', 'product', 'stock', 'sales_order',
          'order_line', 'supplier', 'supplier_product', 'promotion'}
# Decrypting views over the encrypted columns (005_encryption.sql).
VIEWS = {'customer_contact', 'supplier_offer'}
RLS = {'product', 'customer', 'sales_order', 'order_line', 'stock', 'employee'}
s.check('exactly the expected tables and views exist (no foreign tables)',
        {r[0] for r in owners if r[1] != 'S'}, TABLES | VIEWS)
s.check('every view is a security_invoker view, so row-level security still applies',
        rows("""SELECT c.relname, c.reloptions @> ARRAY['security_invoker=true']
            FROM pg_catalog.pg_class c WHERE c.relnamespace = 'neumatishop'::regnamespace
              AND c.relkind = 'v' ORDER BY 1""", 'views'),
        [[name, 't'] for name in sorted(VIEWS)])
for name, kind, owned, rls, force, acl in owners:
    s.check(f'{name}: owned by neumatishop_owner', owned, 't')
    s.check(f'{name}: no PUBLIC grant', acl.startswith('{=') or ',=' in acl, False)
    if kind == 'r':
        s.check(f'{name}: row level security enabled', rls, 't' if name in RLS else 'f')
        s.check(f'{name}: RLS not forced (owner-only administration)', force, 'f')
s.check('exactly the expected tables use RLS',
        sorted(r[0] for r in owners if r[3] == 't'), sorted(RLS))
seq_grants = {r[0]: r[1] for r in rows("""SELECT c.relname,
        coalesce((SELECT string_agg(DISTINCT pg_catalog.pg_get_userbyid(a.grantee), ',')
                  FROM aclexplode(c.relacl) a WHERE a.grantee <> c.relowner), '')
    FROM pg_catalog.pg_class c WHERE c.relnamespace = 'neumatishop'::regnamespace AND c.relkind = 'S'""", 'seqs')}
for seq, grantees in sorted(seq_grants.items()):
    expected = {'supplier_supplier_id_seq': 'inventory_role',
                'promotion_promotion_id_seq': 'higher_manager_role'}.get(seq, '')
    s.check(f'{seq}: grantees other than owner', grantees, expected)

# nobody gets salaries
for table in ('employee_private',):
    for role in GROUPS + USERS:
        got = rows(f"""SELECT pg_catalog.has_any_column_privilege('{role}', 'neumatishop.{table}', 'SELECT,INSERT,UPDATE,REFERENCES')
            OR pg_catalog.has_table_privilege('{role}', 'neumatishop.{table}', 'DELETE,TRUNCATE,TRIGGER')""",
                   f'{role} {table}')
        s.check(f'{role}: no privilege of any kind on {table}', got, [['f']])
for role in GROUPS + USERS:
    got = rows(f"""SELECT coalesce(string_agg(c.relname, ',' ORDER BY c.relname), 'none') FROM pg_catalog.pg_class c
        WHERE c.relnamespace = 'neumatishop'::regnamespace AND c.relkind = 'r'
          AND pg_catalog.has_table_privilege('{role}', c.oid, 'REFERENCES,TRIGGER')""", f'{role} refs')
    s.check(f'{role}: no REFERENCES/TRIGGER privilege on any table', got, [['none']])

# policies
policies = {tuple(r) for r in rows("""SELECT tablename, policyname, cmd, array_to_string(roles, ','), permissive
    FROM pg_catalog.pg_policies WHERE schemaname = 'neumatishop'""", 'policies')}
s.check('exact policy set', policies, {
    ('product', 'product_customer', 'SELECT', 'customer_role', 'PERMISSIVE'),
    ('product', 'product_price', 'UPDATE', 'higher_manager_role', 'PERMISSIVE'),
    ('product', 'product_staff', 'SELECT', 'inventory_role,sales_role,shop_manager', 'PERMISSIVE'),
    ('customer', 'customer_self_select', 'SELECT', 'customer_role', 'PERMISSIVE'),
    ('customer', 'customer_self_update', 'UPDATE', 'customer_role', 'PERMISSIVE'),
    ('customer', 'customer_shop', 'SELECT', 'sales_role', 'PERMISSIVE'),
    ('sales_order', 'sales_order_customer', 'SELECT', 'customer_role', 'PERMISSIVE'),
    ('sales_order', 'sales_order_shop', 'SELECT', 'sales_role,shop_manager', 'PERMISSIVE'),
    ('sales_order', 'sales_order_company', 'SELECT', 'higher_manager_role', 'PERMISSIVE'),
    ('order_line', 'order_line_customer', 'SELECT', 'customer_role', 'PERMISSIVE'),
    ('order_line', 'order_line_shop', 'SELECT', 'sales_role,shop_manager', 'PERMISSIVE'),
    ('order_line', 'order_line_company', 'SELECT', 'higher_manager_role', 'PERMISSIVE'),
    ('stock', 'stock_shop_select', 'SELECT', 'inventory_role', 'PERMISSIVE'),
    ('stock', 'stock_shop_update', 'UPDATE', 'inventory_role', 'PERMISSIVE'),
    ('employee', 'employee_shop', 'SELECT', 'shop_manager', 'PERMISSIVE'),
    ('employee', 'employee_company', 'SELECT', 'higher_manager_role', 'PERMISSIVE'),

})
s.check('no policy applies to PUBLIC',
        rows("SELECT count(*) FROM pg_catalog.pg_policies WHERE schemaname='neumatishop' AND 'public' = ANY(roles)", 'p'),
        [['0']])

# functions
funcs = {r[0]: r[1:] for r in rows("""SELECT p.proname, p.prosecdef, p.provolatile,
        array_to_string(p.proconfig, ';'), pg_catalog.pg_get_userbyid(p.proowner) = 'neumatishop_owner',
        pg_catalog.has_function_privilege('public', p.oid, 'EXECUTE'), p.proleakproof
    FROM pg_catalog.pg_proc p WHERE p.pronamespace = 'neumatishop'::regnamespace""", 'functions')}
s.check('expected security functions exist', sorted(funcs),
        ['advance_order', 'cancel_order', 'checkout', 'current_customer_id', 'current_shop_id',
         'decrypt_contact', 'decrypt_cost', 'email_index', 'encrypt_cost', 'payroll_report',
         'rotate_payroll_key', 'set_salary', 'set_tracking_number', 'shop_sales_summary',
         'update_my_contact'])
for fn, values in funcs.items():
    s.check(f'{fn}: SECURITY DEFINER, expected volatility, pinned search_path, owned by neumatishop_owner, no PUBLIC EXECUTE, not leakproof',
            values, ['t', 'v' if fn in ('checkout', 'advance_order', 'cancel_order', 'set_tracking_number',
                                        'update_my_contact', 'encrypt_cost', 'set_salary',
                                        'rotate_payroll_key') else 's',
                     'search_path=pg_catalog, neumatishop', 't', 'f', 'f'])
# schema / db / default privileges
for role in GROUPS + USERS:
    got = rows(f"""SELECT pg_catalog.has_schema_privilege('{role}', 'neumatishop', 'CREATE'),
        pg_catalog.has_schema_privilege('{role}', 'public', 'CREATE'),
        pg_catalog.has_database_privilege('{role}', current_database(), 'CREATE')""", role)
    s.check(f'{role}: cannot CREATE in neumatishop, public or the database', got, [['f', 'f', 'f']])
s.check('schemas neumatishop and vault owned by neumatishop_owner',
        rows("""SELECT nspname, pg_catalog.pg_get_userbyid(nspowner) FROM pg_catalog.pg_namespace
            WHERE nspname IN ('neumatishop', 'vault') ORDER BY 1""", 'n'),
        [['neumatishop', 'neumatishop_owner'], ['vault', 'neumatishop_owner']])
s.check('no ALTER DEFAULT PRIVILEGES entries', rows('SELECT count(*) FROM pg_catalog.pg_default_acl', 'd'), [['0']])
s.check('no event triggers', rows('SELECT count(*) FROM pg_catalog.pg_event_trigger', 't'), [['0']])
# Exactly two user triggers: one keeps the e-mail blind index in step with the
# ciphertext, the other refuses cost prices not produced by encrypt_cost.
# Anything else here could bypass the checks of Section 4.
s.check('exactly the expected user triggers',
        rows("""SELECT c.relname, t.tgname, p.proname, p.prosecdef
            FROM pg_catalog.pg_trigger t
            JOIN pg_catalog.pg_class c ON c.oid = t.tgrelid
            JOIN pg_catalog.pg_proc p ON p.oid = t.tgfoid
            WHERE c.relnamespace = 'neumatishop'::regnamespace AND NOT t.tgisinternal
            ORDER BY 1, 2""", 'triggers'),
        [['customer', 'customer_email_index', 'customer_index_sync', 't'],
         ['supplier_product', 'supplier_cost_ciphertext', 'supplier_cost_check', 't']])
s.check('no extensions beyond plpgsql and pgcrypto',
        rows("SELECT string_agg(extname, ',' ORDER BY extname) FROM pg_catalog.pg_extension", 'e'),
        [['pgcrypto,plpgsql']])
s.check('pgcrypto is installed in the private vault schema, not in a schema users can reach',
        rows("""SELECT n.nspname FROM pg_catalog.pg_extension e
            JOIN pg_catalog.pg_namespace n ON n.oid = e.extnamespace
            WHERE e.extname = 'pgcrypto'""", 'e'), [['vault']])
for role in GROUPS + USERS:
    s.check(f'{role}: no access to the key store',
            rows(f"""SELECT pg_catalog.has_schema_privilege('{role}', 'vault', 'USAGE'),
                pg_catalog.has_table_privilege('{role}', 'vault.data_key', 'SELECT')""", role),
            [['f', 'f']])

# The owner of every business object (007_hardening.sql, threat T2): a plain
# role that cannot log in, has no members and holds no superuser rights, so a
# flaw in a SECURITY DEFINER function stays inside the NeumatiShop objects.
s.check('neumatishop_owner: no login, superuser, createrole, createdb, bypassrls, replication',
        rows("""SELECT rolcanlogin, rolsuper, rolcreaterole, rolcreatedb, rolbypassrls, rolreplication
            FROM pg_catalog.pg_roles WHERE rolname = 'neumatishop_owner'""", 'owner'),
        [['f', 'f', 'f', 'f', 'f', 'f']])
s.check('neumatishop_owner: has no members and is a member of nothing',
        rows("""SELECT count(*) FROM pg_catalog.pg_auth_members
            WHERE 'neumatishop_owner'::regrole IN (roleid, member)""", 'owner members'), [['0']])
s.check('neumatishop_owner: member of no predefined pg_* role',
        rows(f"""SELECT r.rolname FROM pg_catalog.pg_roles r
            WHERE r.rolname = ANY (ARRAY{PREDEFINED!r})
              AND pg_catalog.pg_has_role('neumatishop_owner', r.oid, 'MEMBER')""", 'owner predefined'), [])
s.check('only vault.master_key() and the pgcrypto functions still run as superuser',
        rows("""SELECT p.oid::regprocedure::text FROM pg_catalog.pg_proc p
            WHERE p.pronamespace IN ('neumatishop'::regnamespace, 'vault'::regnamespace)
              AND p.proowner <> 'neumatishop_owner'::regrole
              AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_depend d
                              WHERE d.classid = 'pg_proc'::regclass AND d.objid = p.oid AND d.deptype = 'e')""",
             'superuser functions'), [['vault.master_key()']])
s.check('every vault table, view and function (outside pgcrypto) is owned by neumatishop_owner',
        rows("""SELECT count(*) FROM pg_catalog.pg_class c
            WHERE c.relnamespace = 'vault'::regnamespace AND c.relkind IN ('r', 'v', 'm', 'p')
              AND c.relowner <> 'neumatishop_owner'::regrole""", 'vault relations'), [['0']])

# Who may connect, temporary objects, limits and timeouts (007_hardening.sql,
# threats T6 and T7).
s.check('PUBLIC may neither connect to nor create temporary objects in any database',
        rows("""SELECT datname FROM pg_catalog.pg_database WHERE datallowconn
              AND (pg_catalog.has_database_privilege('public', oid, 'CONNECT')
                   OR pg_catalog.has_database_privilege('public', oid, 'TEMPORARY'))""", 'db public'), [])
for role in GROUPS + USERS + ['payroll_role', 'hr']:
    s.check(f'{role}: connects to this database only, without TEMPORARY anywhere',
            rows(f"""SELECT count(*) FILTER (WHERE pg_catalog.has_database_privilege('{role}', oid, 'CONNECT')
                                              <> (datname = current_database())),
                       count(*) FILTER (WHERE pg_catalog.has_database_privilege('{role}', oid, 'TEMPORARY'))
                FROM pg_catalog.pg_database WHERE datallowconn""", f'{role} db'),
            [['0', '0']])
LIMITS = {'alice': 3, 'bob': 3, 'sales_central': 5, 'sales_north': 5, 'inventory': 5,
          'manager': 5, 'higher_manager': 5, 'hr': 2}
s.check('every login has its connection limit',
        {r[0]: int(r[1]) for r in rows("""SELECT rolname, rolconnlimit FROM pg_catalog.pg_roles
            WHERE rolcanlogin AND NOT rolsuper""", 'limits')}, LIMITS)
s.check('database connection limit', rows(
    "SELECT datconnlimit FROM pg_catalog.pg_database WHERE datname = current_database()", 'datconnlimit'),
    [['50']])
s.check('session timeouts and default search_path for this database',
        rows("""SELECT array_to_string(setconfig, ';') FROM pg_catalog.pg_db_role_setting
            WHERE setdatabase = (SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database())
              AND setrole = 0""", 'db settings'),
        [['statement_timeout=30s;idle_in_transaction_session_timeout=60s;idle_session_timeout=15min;search_path=neumatishop, pg_catalog']])
s.check('the administrator is exempt from the timeouts (maintenance and backups)',
        rows("""SELECT array_to_string(setconfig, ';') FROM pg_catalog.pg_db_role_setting
            WHERE setdatabase = (SELECT oid FROM pg_catalog.pg_database WHERE datname = current_database())
              AND setrole = (SELECT oid FROM pg_catalog.pg_roles WHERE rolname = current_user)""", 'admin settings'),
        [['statement_timeout=0;idle_in_transaction_session_timeout=0;idle_session_timeout=0']])

s.finish()
