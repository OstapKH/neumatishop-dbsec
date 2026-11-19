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

    def test_compose_has_only_admin_secret(self):
        compose = read('compose.yaml')
        service = re.search(r'    secrets:\n((?:      - .+\n)+)', compose).group(1)
        self.assertEqual(re.findall(r'- (\S+)', service), ['db_password'])
        top = compose.split('\nsecrets:\n', 1)[1].split('\nvolumes:', 1)[0]
        self.assertEqual(re.findall(r'^  (\w+):$', top, re.M), ['db_password'])
        self.assertIn('file: ./.secrets/db_password', top)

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
        keys = [line.split('=', 1)[0] for line in read('.env.example').splitlines() if line.strip()]
        self.assertEqual(keys, ['POSTGRES_DB', 'POSTGRES_USER', 'POSTGRES_PORT'])


class ComposeHardening(unittest.TestCase):
    def test_port_bound_to_loopback_only(self):
        ports = re.findall(r'^\s+- "([^"]+)"$', read('compose.yaml').split('ports:', 1)[1].split('volumes:', 1)[0], re.M)
        self.assertEqual(len(ports), 1)
        self.assertTrue(ports[0].startswith('127.0.0.1:'), ports)

    def test_scram_for_tcp(self):
        self.assertIn('POSTGRES_INITDB_ARGS: --auth-host=scram-sha-256', read('compose.yaml'))

    def test_image_pins_major_version(self):
        self.assertRegex(read('database/Dockerfile'), r'(?m)^FROM postgres:18[-\w.]*$')

    def test_role_sql_in_init_dir(self):
        self.assertTrue((ROOT / 'database/init/003_roles.sql').exists())
        self.assertFalse((ROOT / 'database/init/003_roles.sh').exists())
        self.assertIn('COPY init/ /docker-entrypoint-initdb.d/', read('database/Dockerfile'))

    def test_init_scripts_stop_on_error_and_are_transactional(self):
        for path in ('database/init/001_schema.sql', 'database/init/002_seed.sql',
                     'database/init/003_roles.sql', 'database/init/004_business_actions.sql'):
            sql = read(path)
            self.assertIn('\\set ON_ERROR_STOP on', sql, path)
            self.assertIn('BEGIN;', sql, path)
            self.assertTrue(sql.rstrip().endswith('COMMIT;'), path)

    def test_init_scripts_run_in_order(self):
        names = sorted(p.name for p in (ROOT / 'database/init').iterdir())
        self.assertEqual(names, ['001_schema.sql', '002_seed.sql', '003_roles.sql', '004_business_actions.sql'])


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
        shutil.copy(ROOT / '.env.example', self.tmp / '.env.example')

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_setup(self):
        return subprocess.run(['sh', str(self.tmp / 'scripts/setup.sh')], capture_output=True, text=True, check=True)

    def test_creates_private_random_secrets(self):
        self.run_setup()
        secrets = self.tmp / '.secrets'
        self.assertEqual(stat.S_IMODE(secrets.stat().st_mode), 0o700)
        f = secrets / 'db_password'
        self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o600)
        self.assertRegex(f.read_text().strip(), r'^[0-9a-f]{64}$')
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
