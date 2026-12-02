#!/usr/bin/env python3
"""Offline repo checks, no database.
python3 -m unittest discover -s tests -p 'test_*.py'
"""
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USERS = ['alice', 'bob', 'sales_central', 'sales_north',
         'inventory', 'manager', 'higher_manager']


def read(path):
    return (ROOT / path).read_text()


class LoginListsAgree(unittest.TestCase):
    # demo logins appear in several files

    def test_compose_mounts_only_the_admin_password_and_the_master_key(self):
        # The payroll key must never be mounted: it belongs to the HR client,
        # and the database is supposed to hold salary ciphertext only.
        compose = read('compose.yaml')
        service = re.search(r'    secrets:\n((?:      - .+\n)+)', compose).group(1)
        self.assertEqual(re.findall(r'- (\S+)', service), ['db_password', 'master_key'])
        top = compose.split('\nsecrets:\n', 1)[1].split('\nvolumes:', 1)[0]
        self.assertEqual(re.findall(r'^  (\w+):$', top, re.M), ['db_password', 'master_key'])
        self.assertIn('file: ${SECRETS_DIR:-.secrets}/db_password', top)
        self.assertIn('file: ${SECRETS_DIR:-.secrets}/master_key', top)
        self.assertNotIn('payroll_key', re.sub(r'(?m)^\s*#.*$', '', compose))

    def test_security_sql_creates_each_login_with_distinct_password(self):
        sql = read('database/init/003_roles.sql')
        roles = re.findall(r"CREATE ROLE (\w+) LOGIN PASSWORD '([^']+)';", sql)
        self.assertEqual(roles, [(user, user + '123') for user in USERS])
        self.assertEqual(len({password for _, password in roles}), len(USERS))

    def test_tests_and_readme(self):
        from harness import USERS as harness_users
        self.assertEqual(harness_users, USERS)
        self.assertIn(repr(USERS).replace(' ', ''), read('tests/access_matrix.py').replace(' ', ''))
        readme = read('README.md')
        for user in USERS:
            self.assertIn(f'`{user}`', readme)


class SecretsHandling(unittest.TestCase):
    def test_secrets_and_env_are_ignored(self):
        ignore = read('.gitignore').splitlines()
        self.assertIn('.secrets/', ignore)
        self.assertIn('.env', ignore)
        docker_ignore = read('.dockerignore').splitlines()
        self.assertIn('.secrets', docker_ignore)
        self.assertIn('.env', docker_ignore)

    def test_no_secret_files_tracked(self):
        if not (ROOT / '.git').exists() or shutil.which('git') is None:
            self.skipTest('not a git checkout')
        tracked = subprocess.run(['git', 'ls-files'], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
        self.assertEqual([f for f in tracked if f.startswith('.secrets/') or f == '.env'], [])

    def test_admin_password_uses_a_secret(self):
        compose = read('compose.yaml')
        self.assertNotRegex(compose, r'POSTGRES_PASSWORD\s*:')
        self.assertIn('POSTGRES_PASSWORD_FILE: /run/secrets/db_password', compose)
        for path in ('database/init/002_seed.sql', 'database/init/001_schema.sql'):
            self.assertNotRegex(read(path), r"PASSWORD\s+'", path)

    def test_env_example_has_no_secrets(self):
        keys = [
            line.split('=', 1)[0]
            for line in read('.env.example').splitlines()
            if line.strip() and not line.lstrip().startswith('#') and '=' in line
        ]
        self.assertEqual(keys, [
            'POSTGRES_DB',
            'POSTGRES_USER',
            'POSTGRES_PORT',
            'TEST_POSTGRES_PORT',
            'RECOVERY_POSTGRES_PORT',
            'SECRETS_DIR',
            'BACKUP_DIR',
        ])


class ComposeHardening(unittest.TestCase):
    def test_port_bound_to_loopback_only(self):
        ports = re.findall(r'^\s+- "([^"]+)"$', read('compose.yaml').split('ports:', 1)[1].split('volumes:', 1)[0], re.M)
        self.assertEqual(len(ports), 1)
        self.assertTrue(ports[0].startswith('127.0.0.1:'), ports)

    def test_scram_for_tcp(self):
        self.assertIn('POSTGRES_INITDB_ARGS: --auth-host=scram-sha-256', read('compose.yaml'))

    def test_image_pins_major_version(self):
        # every stage uses the same exact version, pinned by digest
        bases = re.findall(r'(?m)^FROM (.+)$', read('database/Dockerfile'))
        self.assertEqual(len(set(bases)), 1, bases)
        self.assertRegex(bases[0], r'^postgres:18\.\d+-alpine\d+\.\d+@sha256:[0-9a-f]{64}$')

    def test_role_sql_in_init_dir(self):
        self.assertTrue((ROOT / 'database/init/003_roles.sql').exists())
        self.assertFalse((ROOT / 'database/init/003_roles.sh').exists())
        self.assertIn('COPY init/ /docker-entrypoint-initdb.d/', read('database/Dockerfile'))

    def test_init_scripts_stop_on_error_and_are_transactional(self):
        for path in ('database/init/001_schema.sql', 'database/init/002_seed.sql',
                     'database/init/003_roles.sql', 'database/init/004_business_actions.sql',
                     'database/init/005_encryption.sql', 'database/init/007_hardening.sql'):
            sql = read(path)
            self.assertIn('\\set ON_ERROR_STOP on', sql, path)
            self.assertIn('BEGIN;', sql, path)
            self.assertTrue(sql.rstrip().endswith('COMMIT;'), path)

    def test_init_scripts_run_in_order(self):
        names = sorted(p.name for p in (ROOT / 'database/init').iterdir())
        self.assertEqual(names, ['001_schema.sql', '002_seed.sql', '003_roles.sql',
                                 '004_business_actions.sql', '005_encryption.sql',
                                 '006_rewrite.sh', '007_hardening.sql'])


class EncryptionConfiguration(unittest.TestCase):
    # static checks on the encryption layer (005_encryption.sql and the
    # transport settings), no database needed
    sql = read('database/init/005_encryption.sql')

    def test_tcp_connections_must_use_tls(self):
        rules = [line.split() for line in read('database/pg_hba.conf').splitlines()
                 if line.strip() and not line.startswith('#')]
        self.assertTrue(rules)
        for rule in rules:
            self.assertIn(rule[0], ('local', 'hostssl'), rule)
        # trust only on the Unix socket, TLS plus a password on every TCP rule
        self.assertEqual([r[0] for r in rules if r[-1] == 'trust'], ['local'])
        self.assertEqual({r[-1] for r in rules if r[0] == 'hostssl'}, {'scram-sha-256'})

    def test_compose_turns_tls_on_and_uses_that_file(self):
        compose = read('compose.yaml')
        for setting in ('ssl=on', 'ssl_cert_file=', 'ssl_key_file=',
                        'ssl_min_protocol_version=TLSv1.2',
                        'hba_file=/etc/postgresql/pg_hba.conf',
                        'password_encryption=scram-sha-256', 'log_statement=none'):
            self.assertIn(setting, compose, setting)
        self.assertIn('COPY pg_hba.conf /etc/postgresql/pg_hba.conf', read('database/Dockerfile'))

    def test_the_private_key_of_the_certificate_is_not_readable_by_others(self):
        dockerfile = read('database/Dockerfile')
        self.assertIn('chmod 600 /etc/postgresql/tls/server.key', dockerfile)
        self.assertIn('chown postgres:postgres /etc/postgresql/tls/server.key', dockerfile)

    def test_master_key_is_read_from_the_mounted_secret_not_from_a_session_setting(self):
        self.assertIn("pg_read_binary_file('/run/secrets/master_key')", self.sql)
        self.assertNotIn('current_setting', self.sql)

    def test_no_key_material_is_stored_in_the_repository_sql(self):
        # the data keys are generated at initialisation and kept wrapped
        self.assertIn('gen_random_bytes(32)', self.sql)
        self.assertIn('vault.master_key(), vault.cipher_options()', self.sql)
        # the payroll key only ever exists on the client side
        payroll_key = (ROOT / '.secrets/payroll_key')
        demo_key = payroll_key.read_text().strip() if payroll_key.exists() else 'payroll-demo-key-2026'
        self.assertNotIn(demo_key, self.sql)
        self.assertNotIn(demo_key, read('compose.yaml'))

    def test_encrypted_columns_replace_the_plaintext_ones(self):
        # the columns of the design keep their names and change type
        for column in ('email', 'phone', 'cost_price', 'salary'):
            self.assertRegex(self.sql, rf'ALTER COLUMN {column} TYPE bytea')
        self.assertNotIn('DROP COLUMN', self.sql)
        # the constraints that cannot survive on ciphertext are removed
        for constraint in ('customer_email_key', 'supplier_product_cost_price_check',
                           'employee_private_salary_check'):
            self.assertIn(f'DROP CONSTRAINT {constraint}', self.sql)
        # and the write privileges that would let old statements store plaintext
        self.assertIn('REVOKE UPDATE (email, phone) ON customer FROM customer_role', self.sql)
        # and the heap files are rewritten afterwards, outside the transaction
        rewrite = read('database/init/006_rewrite.sh')
        for table in ('customer', 'supplier_product', 'employee_private'):
            self.assertIn(f'VACUUM (FULL, ANALYZE) neumatishop.{table}', rewrite)

    def test_the_payroll_key_never_reaches_a_log_or_the_process_list(self):
        script = read('scripts/payroll.sh')
        # bound as a parameter, so a failing statement is logged as $1 and not
        # with the key in it (log_min_error_statement logs failures by default)
        self.assertIn('\\bind', script)
        self.assertNotIn("-v key=", script)
        # read on standard input, so it is not an argument anybody can see in ps
        self.assertIn('-f -', script)
        self.assertNotRegex(script, r'psql[^\n]*\$key')
        # and the server is told not to log parameters either
        compose = read('compose.yaml')
        self.assertIn('log_parameter_max_length=0', compose)
        self.assertIn('log_parameter_max_length_on_error=0', compose)

    def test_payroll_arguments_are_checked_before_they_reach_sql(self):
        script = read('scripts/payroll.sh')
        self.assertIn('is_id()', script)
        self.assertIn('is_amount()', script)
        for guard in ('is_id "$2"', 'is_amount "$3"'):
            self.assertIn(guard, script)

    def test_decryption_wrappers_do_not_accept_arbitrary_ciphertext(self):
        # a wrapper taking only bytea would decrypt anything handed to it,
        # including ciphertext lifted from a stolen dump
        self.assertIn('decrypt_contact(p_customer bigint, p_value bytea)', self.sql)
        self.assertIn('decrypt_cost(p_supplier bigint, p_product bigint, p_value bytea)', self.sql)
        self.assertIn('Not allowed to read that contact detail', self.sql)
        self.assertIn('Not allowed to read that cost price', self.sql)

    def test_a_taken_address_is_refused_without_naming_it(self):
        self.assertIn('EXCEPTION WHEN unique_violation THEN', self.sql)
        self.assertIn("RAISE EXCEPTION 'That e-mail address cannot be used'", self.sql)

    def test_views_over_encrypted_columns_keep_row_level_security(self):
        self.assertEqual(self.sql.count('WITH (security_invoker = true)'), 2)

    def test_key_store_is_not_reachable_by_business_roles(self):
        self.assertIn('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA vault FROM PUBLIC', self.sql)
        self.assertIn('REVOKE ALL ON ALL TABLES IN SCHEMA vault FROM PUBLIC', self.sql)
        self.assertNotRegex(self.sql, r'(?i)GRANT[^;]*ON SCHEMA vault')
        self.assertNotRegex(self.sql, r'(?i)TO\s+PUBLIC')


class SecuritySqlStatic(unittest.TestCase):
    sql = read('database/init/003_roles.sql')

    def test_customer_rows_are_tied_to_the_session_login(self):
        self.assertIn('WHERE login_role = session_user', self.sql)
        self.assertNotIn('current_setting', self.sql)  # client-settable, not an identity
        for table in ('customer', 'sales_order', 'order_line'):
            self.assertIn(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY', self.sql)
        grant = re.search(r'GRANT UPDATE \(([^)]*)\) ON customer', self.sql)
        self.assertNotIn('login_role', grant.group(1))

    def test_staff_rows_are_tied_to_the_employee_shop(self):
        self.assertEqual(self.sql.count('WHERE login_role = session_user'), 2)
        for table in ('stock', 'employee'):
            self.assertIn(f'ALTER TABLE {table} ENABLE ROW LEVEL SECURITY', self.sql)
        # staff can't change their shop
        self.assertNotRegex(self.sql, r'GRANT [^;]*(INSERT|UPDATE)[^;]* ON employee\b')

    def test_business_functions_check_the_caller_shop(self):
        actions = read('database/init/004_business_actions.sql')
        self.assertEqual(actions.count('current_shop_id()'), 4)

    def test_checkout_derives_customer_from_login(self):
        actions = read('database/init/004_business_actions.sql')
        self.assertNotIn('p_customer', actions)
        self.assertIn('current_customer_id()', actions)

    def test_memberships_cannot_be_assumed(self):
        grants = re.findall(r'^GRANT \w+ TO [\w, ]+?( WITH .*)?;$', self.sql, re.M)
        self.assertTrue(grants)
        self.assertEqual(set(grants), {' WITH INHERIT TRUE, SET FALSE'})

    def test_no_grant_to_public_and_no_admin_option(self):
        self.assertNotRegex(self.sql, r'(?i)TO\s+PUBLIC')
        self.assertNotRegex(self.sql, r'(?i)WITH\s+(GRANT|ADMIN)\s+OPTION')
        self.assertNotRegex(self.sql, r'(?i)\b(SUPERUSER|BYPASSRLS|CREATEROLE|CREATEDB)\b')

    def test_every_rls_table_has_policies(self):
        enabled = set(re.findall(r'ALTER TABLE (\w+) ENABLE ROW LEVEL SECURITY', self.sql))
        with_policy = set(re.findall(r'CREATE POLICY \w+ ON (\w+)', self.sql))
        self.assertEqual(enabled, with_policy)


class SetupScript(unittest.TestCase):
    # runs setup.sh in a temp copy

    def setUp(self):
        if shutil.which('openssl') is None:
            self.skipTest('openssl not installed')
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / 'scripts').mkdir()
        shutil.copy(ROOT / 'scripts/setup.sh', self.tmp / 'scripts/setup.sh')
        shutil.copy(ROOT / 'scripts/common.sh', self.tmp / 'scripts/common.sh')
        shutil.copy(ROOT / '.env.example', self.tmp / '.env.example')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_setup(self):
        return subprocess.run(['sh', str(self.tmp / 'scripts/setup.sh')], capture_output=True, text=True, check=True)

    def test_creates_private_random_secrets(self):
        self.run_setup()
        secrets = self.tmp / '.secrets'
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o700)
        for name in ('db_password', 'master_key'):
            f = secrets / name
            self.assertRegex(f.read_text().strip(), r'^[0-9a-f]{64}$', name)
        # The entrypoint reads the password while still root, so it stays 0600.
        # The master key is read by the server process itself, as the postgres
        # account inside the container, and a bind-mounted file keeps its host
        # ownership: it has to be readable by others or nothing can be decrypted.
        self.assertEqual(stat.S_IMODE((secrets / 'db_password').stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((secrets / 'master_key').stat().st_mode), 0o644)
        self.assertNotEqual((secrets / 'db_password').read_text(),
                            (secrets / 'master_key').read_text())
        # the payroll key is a fixed demo value: the sample salaries in
        # 005_encryption.sql were encrypted with it
        payroll = secrets / 'payroll_key'
        self.assertEqual(stat.S_IMODE(payroll.stat().st_mode), 0o600)
        self.assertTrue(payroll.read_text().strip())
        self.assertEqual((self.tmp / '.env').read_text(), read('.env.example'))

    def test_is_idempotent_and_preserves_existing_values(self):
        (self.tmp / '.env').write_text('POSTGRES_PORT=1\n')
        self.run_setup()
        before = {p.name: p.read_text() for p in (self.tmp / '.secrets').iterdir()}
        self.run_setup()
        after = {p.name: p.read_text() for p in (self.tmp / '.secrets').iterdir()}
        self.assertEqual(before, after)
        self.assertEqual((self.tmp / '.env').read_text(), 'POSTGRES_PORT=1\n')

    def test_tightens_loose_permissions(self):
        secrets = self.tmp / '.secrets'
        secrets.mkdir(mode=0o755)
        (secrets / 'db_password').write_text('keep\n')
        os.chmod(secrets / 'db_password', 0o644)
        self.run_setup()
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((secrets / 'db_password').stat().st_mode), 0o600)
        self.assertEqual((secrets / 'db_password').read_text(), 'keep\n')


if __name__ == '__main__':
    unittest.main()
