#!/usr/bin/env python3
"""Privilege matrix and visible rows per login. Needs a fresh instance."""
import subprocess
import sys

USERS = ['alice','bob','sales_central','sales_north','inventory','manager','higher_manager']
USERS += ['hr']  # payroll: not a business role, but part of the matrix
TABLES = ['customer','shop','employee','employee_private','product','stock','sales_order','order_line','supplier','supplier_product','promotion']
SELECT = {
 'alice': {'customer','shop','product','sales_order','order_line'},
 'bob': {'customer','shop','product','sales_order','order_line'},
 'sales_central': {'customer','shop','product','sales_order','order_line'},
 'sales_north': {'customer','shop','product','sales_order','order_line'},
 'inventory': {'shop','product','stock','supplier','supplier_product'},
 'manager': {'shop','employee','product','sales_order','order_line'},
 'higher_manager': {'shop','employee','product','sales_order','order_line','promotion'},
 'hr': {'employee_private'},
}
errors = []
count = 0

def run(user, sql, password_user=None):
    return subprocess.run(['docker','compose','exec','-T','db','sh','-c',
        'export PGPASSWORD="${3}123"; exec psql -X -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1 -c "$2"',
        'sh',user,sql,password_user or user], text=True, capture_output=True)

def run_admin(sql):
    return subprocess.run(['docker','compose','exec','-T','db','sh','-c',
        'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1 -c "$1"',
        'sh',sql], text=True, capture_output=True)

def check(label, actual, expected):
    global count
    count += 1
    if actual != expected:
        errors.append(f'{label}: expected {expected!r}, got {actual!r}')

def query(user, sql, expected, label):
    p = run(user, sql)
    check(f'{user}: {label}', (p.returncode, p.stdout.strip()), (0, str(expected)))
    if p.returncode:
        errors.append(f'{user}: {label}: {p.stderr.strip()}')

def denied(user, sql, label):
    p = run(user, 'BEGIN; ' + sql + '; ROLLBACK;')
    check(f'{user}: {label}', 'permission denied' in p.stderr.lower(), True)

def update(user, table, assignment, condition, expected, label):
    sql = f'BEGIN; WITH changed AS (UPDATE neumatishop.{table} SET {assignment} WHERE {condition} RETURNING 1) SELECT count(*) FROM changed; ROLLBACK;'
    query(user, sql, expected, label)

# wrong passwords
for user in USERS:
    for other in USERS:
        if user != other:
            result = run(user, 'SELECT 1', other)
            check(f'{user}: rejects {other} password',
                  result.returncode != 0 and 'password authentication failed' in result.stderr.lower(), True)

# table privileges
for user in USERS:
    exprs = []
    labels = []
    for table in TABLES:
        for operation in ('SELECT','INSERT','DELETE','TRUNCATE'):
            exprs.append(f"has_table_privilege(current_user, 'neumatishop.{table}', '{operation}')")
            # INSERT is never granted on a whole table, only on columns (below)
            allowed = operation == 'SELECT' and table in SELECT[user]
            labels.append((table,operation,'t' if allowed else 'f'))
    p = run(user, 'SELECT ' + ','.join(exprs))
    if p.returncode:
        errors.append(f'{user}: privilege matrix query failed: {p.stderr.strip()}')
        continue
    values = p.stdout.strip().split('|')
    check(f'{user}: matrix field count', len(values), len(labels))
    for (table,operation,expected), actual in zip(labels,values):
        check(f'{user}: {operation} {table}', actual, expected)

# UPDATE per column
# Encrypted contact columns are not writable by anyone: customers change them
# through neumatishop.update_my_contact, which produces the ciphertext itself.
UPDATE_COLUMNS = {
 'alice': {('customer', c) for c in ('first_name','last_name')},
 'bob': {('customer', c) for c in ('first_name','last_name')},
 'inventory': {('stock','quantity')} | {('supplier',c) for c in ('name','email','phone')} | {('supplier_product','cost_price')},
 'higher_manager': {('product','price')} | {('promotion',c) for c in ('description','starts_on','ends_on','discount_percent')},
}
INSERT_COLUMNS = {
 'inventory': {('supplier',c) for c in ('name','email','phone')} | {('supplier_product',c) for c in ('supplier_id','product_id','cost_price')},
 'higher_manager': {('promotion',c) for c in ('product_id','description','starts_on','ends_on','discount_percent')},
}
for user in USERS:
    p = run(user, """SELECT c.relname, a.attname,
        has_column_privilege(current_user, c.oid, a.attnum, 'UPDATE'),
        has_column_privilege(current_user, c.oid, a.attnum, 'INSERT')
        FROM pg_catalog.pg_attribute a
        JOIN pg_catalog.pg_class c ON c.oid=a.attrelid
        JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='neumatishop' AND c.relkind='r'
          AND a.attnum > 0 AND NOT a.attisdropped ORDER BY 1,2""")
    if p.returncode:
        errors.append(f'{user}: column matrix failed: {p.stderr.strip()}')
        continue
    for line in p.stdout.splitlines():
        table, column, *actual = line.split('|')
        for operation, columns, got in zip(('UPDATE','INSERT'), (UPDATE_COLUMNS,INSERT_COLUMNS), actual):
            expected = 't' if (table,column) in columns.get(user,set()) else 'f'
            check(f'{user}: {operation} {table}.{column}', got, expected)

# rows each login actually sees, compared with what admin computes
def ids(table, col, where='true'):
    p = run_admin(f"SELECT coalesce(string_agg({col}::text, ',' ORDER BY {col}), '') FROM neumatishop.{table} WHERE {where}")
    if p.returncode:
        errors.append(f'admin: {table} ids: {p.stderr.strip()}')
    return p.stdout.strip()

ALL = (ids('customer','customer_id'), ids('sales_order','order_id'), ids('order_line','line_id'))
def own(customer):
    orders = f'order_id IN (SELECT order_id FROM neumatishop.sales_order WHERE customer_id={customer})'
    return (str(customer), ids('sales_order','order_id',f'customer_id={customer}'), ids('order_line','line_id',orders))
def shop(shop_id):
    orders = f'order_id IN (SELECT order_id FROM neumatishop.sales_order WHERE shop_id={shop_id})'
    return (ids('customer','customer_id',f'customer_id IN (SELECT customer_id FROM neumatishop.sales_order WHERE shop_id={shop_id})'),
            ids('sales_order','order_id',f'shop_id={shop_id}'), ids('order_line','line_id',orders))
visible = {
 'alice': own(1),
 'bob': own(2),
 'sales_central': shop(1),
 'sales_north': shop(2),
 'manager': (None,) + shop(1)[1:],
 'higher_manager': (None,) + ALL[1:],
}
check('shops 1 and 2 have orders to isolate', all(visible[u][1] for u in ('sales_central','sales_north')), True)
check('alice: own orders and lines are the seeded ones', visible['alice'][1:], ('1,2','1,2,3'))
check('bob: own orders and lines are the seeded ones', visible['bob'][1:], ('3','4'))
for user, (customers,orders,lines) in visible.items():
    for table,col,expected in [('customer','customer_id',customers),('sales_order','order_id',orders),('order_line','line_id',lines)]:
        if expected is not None:
            query(user, f"SELECT coalesce(string_agg({col}::text, ',' ORDER BY {col}), '') FROM neumatishop.{table}", expected, f'visible {table} rows')
for user in USERS:
    if user == 'hr':
        # payroll reads the rows, but the column holds ciphertext (see encryption.py)
        query(user, 'SELECT count(*) = count(salary) FROM neumatishop.employee_private', 't', 'reads salary ciphertext')
        denied(user, 'UPDATE neumatishop.employee_private SET salary = salary', 'direct salary update denied')
    else:
        denied(user, 'SELECT * FROM neumatishop.employee_private', 'salary read denied')
    denied(user, 'TRUNCATE neumatishop.sales_order', 'truncate denied')
    denied(user, 'CREATE ROLE injected_role', 'role creation denied')
    denied(user, 'SET ROLE shop_manager', 'cannot assume group role')

for user, own, other in [('alice',1,2),('bob',2,1)]:
    update(user,'customer',"last_name='test'",f'customer_id={own}',1,'update own profile')
    update(user,'customer',"last_name='test'",f'customer_id={other}',0,'cannot update another customer profile')
    update(user,'customer',"last_name='test'",'true',1,'unfiltered update reaches only own profile')
    query(user,f"SELECT count(*) FROM neumatishop.sales_order WHERE customer_id={other}",0,'cannot see another customer orders')
    denied(user,"UPDATE neumatishop.customer SET customer_id=DEFAULT",'cannot change identity')
    denied(user,f"UPDATE neumatishop.customer SET login_role='{user}' WHERE customer_id={other}",'cannot re-link login to another customer')
    denied(user,"INSERT INTO neumatishop.sales_order(customer_id,shop_id,ship_address,ship_city,ship_postal_code,ship_country_code) VALUES (1,1,'x','x','x','LU')",'direct checkout not yet allowed')
for user,own,other in [('sales_central',1,2),('sales_north',2,1)]:
    denied(user,"UPDATE neumatishop.sales_order SET tracking_number='test'",'direct tracking update denied')
    denied(user,"UPDATE neumatishop.sales_order SET payment_status='PAID'",'payment update denied')
    denied(user,"UPDATE neumatishop.sales_order SET status='SHIPPED'",'status update denied')
update('inventory','stock','quantity=quantity+1','shop_id=1 AND product_id=1',1,'update own shop stock')
update('inventory','stock','quantity=quantity+1','shop_id=2 AND product_id=1',0,'cannot update another shop stock')
update('higher_manager','product','price=price+1','product_id=1',1,'higher manager can change price')
denied('manager','UPDATE neumatishop.product SET price=price+1','shop manager price denied')
denied('higher_manager','UPDATE neumatishop.product SET active=false','higher manager cannot change product status')
query('manager','SELECT count(DISTINCT shop_id) FROM neumatishop.employee',1,'shop manager sees one shop of staff')
query('manager','SELECT count(*) FROM neumatishop.employee WHERE shop_id=2',0,'shop manager cannot see another shop staff')
query('manager','SELECT count(*) FROM neumatishop.sales_order WHERE shop_id=2',0,'shop manager cannot see another shop orders')
query('higher_manager','SELECT count(*) FROM neumatishop.employee WHERE shop_id=2',3,'higher manager sees staff company-wide')
query('higher_manager','SELECT count(*) FROM neumatishop.sales_order WHERE shop_id=2',14,'higher manager sees orders company-wide')

if errors:
    print(f'{len(errors)} failure(s) across {count} assertions:', file=sys.stderr)
    for error in errors: print('FAIL:', error, file=sys.stderr)
    sys.exit(1)
print(f'PASS: {count} assertions across {len(USERS)} real login roles; writes rolled back.')
