#!/usr/bin/env python3
"""cancel_order tests. Fresh instance only."""
import subprocess
import time
import uuid

from harness import USERS, Suite, as_admin, as_login

suite = Suite('order cancellation')


def admin(sql):
    result = as_admin(sql)
    if result.returncode:
        raise RuntimeError(result.stderr.strip())
    return result.stdout.strip()


def rejected(user, sql, message, label):
    result = as_login(user, sql)
    suite.check(label, result.returncode != 0 and message in result.stderr, True)
    if result.returncode == 0 or message not in result.stderr:
        suite.errors.append(f'{label}: {result.stderr.strip()}')


def stock():
    return admin("SELECT string_agg(product_id || ':' || quantity, ',' ORDER BY product_id) "
                 "FROM neumatishop.stock WHERE shop_id=1 AND product_id IN (1,2)")


def wait_for_activity(application, condition):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        found = admin("SELECT count(*) FROM pg_catalog.pg_stat_activity WHERE application_name='" +
                      application + "' AND " + condition)
        if found == '1':
            return
        time.sleep(0.05)
    raise RuntimeError(f'{application} did not reach expected state: {condition}')


def cancel_process(user, order_id, application, pause):
    sql = f'BEGIN; SELECT neumatishop.cancel_order({order_id});'
    if pause:
        sql += ' SELECT pg_sleep(5);'
    sql += ' COMMIT;'
    return subprocess.Popen([
        'docker', 'compose', 'exec', '-T', 'db', 'sh', '-c',
        'export PGPASSWORD="${1}123" PGAPPNAME="$2"; '
        'exec psql -X -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1 -c "$3"',
        'sh', user, application, sql
    ], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


initial_stock = stock()
# order 1: 4x product 1, 2x product 2
result = as_admin("""BEGIN; SET SESSION AUTHORIZATION sales_central;
    SELECT neumatishop.cancel_order(1);
    SELECT status FROM neumatishop.sales_order WHERE order_id=1;
    RESET SESSION AUTHORIZATION;
    SELECT string_agg(product_id || ':' || quantity, ',' ORDER BY product_id)
    FROM neumatishop.stock WHERE shop_id=1 AND product_id IN (1,2); ROLLBACK""")
suite.check('cancel restores each line and changes status',
            (result.returncode, result.stdout.strip()), (0, 'CANCELLED\n1:44,2:22'))
if result.returncode:
    suite.errors.append(f'cancel test: {result.stderr.strip()}')
suite.check('rollback restores original stock', stock(), initial_stock)
suite.check('rollback restores order status', admin("SELECT status FROM neumatishop.sales_order WHERE order_id=1"), 'NEW')

# status / payment rules
for state in ('SHIPPED', 'COMPLETED', 'CANCELLED'):
    result = as_admin(f"BEGIN; UPDATE neumatishop.sales_order SET status='{state}' WHERE order_id=1; "
                      "SET SESSION AUTHORIZATION sales_central; SELECT neumatishop.cancel_order(1); ROLLBACK;")
    suite.check(f'{state} cannot be cancelled', result.returncode != 0 and 'Only new or processing' in result.stderr, True)
for payment in ('PAID', 'REFUNDED'):
    result = as_admin(f"BEGIN; UPDATE neumatishop.sales_order SET payment_status='{payment}' WHERE order_id=1; "
                      "SET SESSION AUTHORIZATION sales_central; SELECT neumatishop.cancel_order(1); ROLLBACK;")
    suite.check(f'{payment} cannot be cancelled without payment handling',
                result.returncode != 0 and 'Only unpaid orders' in result.stderr, True)
result = as_admin("BEGIN; UPDATE neumatishop.sales_order SET status='PROCESSING' WHERE order_id=1; "
                  "SET SESSION AUTHORIZATION sales_central; SELECT neumatishop.cancel_order(1); "
                  "SELECT status FROM neumatishop.sales_order WHERE order_id=1; ROLLBACK;")
suite.check('PROCESSING order may be cancelled', (result.returncode, result.stdout.strip()), (0, 'CANCELLED'))
rejected('sales_central', 'SELECT neumatishop.cancel_order(999999999)', 'Order not found', 'missing order denied')
rejected('sales_central', 'SELECT neumatishop.cancel_order(NULL)', 'Order not found', 'null order denied')
empty = as_admin("BEGIN; INSERT INTO neumatishop.sales_order "
                 "(customer_id,shop_id,ship_address,ship_city,ship_postal_code,ship_country_code) "
                 "VALUES (1,1,'empty','City','123','LU'); SET SESSION AUTHORIZATION sales_central; "
                 "SELECT neumatishop.cancel_order((SELECT max(order_id) FROM neumatishop.sales_order)); ROLLBACK;")
suite.check('order without lines is rejected', empty.returncode != 0 and 'without lines' in empty.stderr, True)
overflow = as_admin("BEGIN; UPDATE neumatishop.stock SET quantity=2147483647 WHERE shop_id=1 AND product_id=1; "
                    "SET SESSION AUTHORIZATION sales_central; SELECT neumatishop.cancel_order(1); ROLLBACK;")
suite.check('stock integer overflow is rejected', overflow.returncode != 0 and 'out of range' in overflow.stderr, True)
suite.check('overflow leaves order and stock unchanged', stock(), initial_stock)
for user in USERS:
    if user not in ('sales_central', 'sales_north'):
        rejected(user, 'SELECT neumatishop.cancel_order(1)', 'permission denied', f'{user} cannot cancel')

# missing stock row -> whole cancel rolls back
result = as_admin("BEGIN; DELETE FROM neumatishop.stock WHERE shop_id=1 AND product_id=2; "
                  "SET SESSION AUTHORIZATION sales_central; SELECT neumatishop.cancel_order(1); ROLLBACK;")
suite.check('missing stock row rejects cancellation', result.returncode != 0 and 'Cannot restore stock' in result.stderr, True)
suite.check('failure rolls back previous stock changes', stock(), initial_stock)
suite.check('failure leaves order unchanged', admin("SELECT status FROM neumatishop.sales_order WHERE order_id=1"), 'NEW')

rejected('sales_north', 'SELECT neumatishop.cancel_order(1)', 'Order not found', 'another shop order cannot be cancelled')
suite.check('other-shop attempt leaves order unchanged', admin("SELECT status FROM neumatishop.sales_order WHERE order_id=1"), 'NEW')

# two sessions cancel the same order at once
tag = 'cancel-test-' + uuid.uuid4().hex
created = as_login('alice', "SELECT neumatishop.checkout(1,ARRAY[1,2]::bigint[],ARRAY[2,1]," +
                   f"'{tag}','City','123','LU')")
if created.returncode:
    raise RuntimeError(created.stderr.strip())
order_id = int(created.stdout.strip())
first = second = None
try:
    suite.check('checkout reserved both stock rows', stock(), '1:38,2:19')
    app1 = 'cancel_first_' + uuid.uuid4().hex[:8]
    app2 = 'cancel_second_' + uuid.uuid4().hex[:8]
    first = cancel_process('sales_central', order_id, app1, True)
    wait_for_activity(app1, "wait_event='PgSleep'")
    second = cancel_process('sales_central', order_id, app2, False)
    wait_for_activity(app2, "wait_event_type='Lock'")
    _, first_error = first.communicate(timeout=15)
    _, second_error = second.communicate(timeout=15)
    suite.check('first cancellation committed', (first.returncode, first_error.strip()), (0, ''))
    suite.check('waiting cancellation rejected after first commits',
                second.returncode != 0 and 'Only new or processing' in second_error, True)
    suite.check('concurrent cancellation returned stock exactly once', stock(), initial_stock)
    suite.check('concurrent order marked cancelled once',
                admin(f'SELECT status FROM neumatishop.sales_order WHERE order_id={order_id}'), 'CANCELLED')
finally:
    for process in (first, second):
        if process is not None and process.poll() is None:
            process.kill()
            process.communicate()
    # cleanup
    admin(f"BEGIN; UPDATE neumatishop.stock s SET quantity=s.quantity+l.quantity "
          f"FROM neumatishop.order_line l JOIN neumatishop.sales_order o ON o.order_id=l.order_id "
          f"WHERE o.order_id={order_id} AND o.status <> 'CANCELLED' AND s.shop_id=o.shop_id "
          f"AND s.product_id=l.product_id; "
          f"DELETE FROM neumatishop.order_line WHERE order_id={order_id}; "
          f"DELETE FROM neumatishop.sales_order WHERE order_id={order_id}; COMMIT;")

suite.finish()
