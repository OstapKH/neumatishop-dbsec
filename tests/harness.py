"""Test helpers. Runs psql in the compose `db` container;
set COMPOSE_PROJECT_NAME to use another instance.
"""
import subprocess
import sys

USERS = ['alice', 'bob', 'sales_central', 'sales_north',
         'inventory', 'manager', 'higher_manager']
GROUPS = ['customer_role', 'sales_role', 'inventory_role', 'shop_manager', 'higher_manager_role']
GROUP_OF = {
    'alice': 'customer_role', 'bob': 'customer_role',
    'sales_central': 'sales_role', 'sales_north': 'sales_role',
    'inventory': 'inventory_role', 'manager': 'shop_manager',
    'higher_manager': 'higher_manager_role',
}


class Suite:
    def __init__(self, name):
        self.name = name
        self.errors = []
        self.count = 0

    def check(self, label, actual, expected):
        self.count += 1
        if actual != expected:
            self.errors.append(f'{label}: expected {expected!r}, got {actual!r}')

    def finish(self):
        if self.errors:
            print(f'{self.name}: {len(self.errors)} failure(s) across {self.count} assertions:', file=sys.stderr)
            for error in self.errors:
                print('FAIL:', error, file=sys.stderr)
            sys.exit(1)
        print(f'PASS: {self.name}: {self.count} assertions.')


def as_login(user, sql, password_user=None):
    # TCP + password, like a real user
    return subprocess.run(
        ['docker', 'compose', 'exec', '-T', 'db', 'sh', '-c',
         'export PGPASSWORD="${3}123"; '
         'exec psql -X -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1 -c "$2"',
         'sh', user, sql, password_user or user],
        text=True, capture_output=True)


def as_admin(sql):
    # admin over local socket
    return subprocess.run(
        ['docker', 'compose', 'exec', '-T', 'db', 'sh', '-c',
         'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1'],
        input=sql, text=True, capture_output=True)


def in_container(script, *args):
    return subprocess.run(['docker', 'compose', 'exec', '-T', 'db', 'sh', '-c', script, 'sh', *args],
                          text=True, capture_output=True)
