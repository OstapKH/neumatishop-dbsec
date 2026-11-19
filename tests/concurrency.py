#!/usr/bin/env python3
"""Isolation levels and locks with two psql sessions.
Commits to seed rows and restores them - test instance only!
"""
import queue
import subprocess
import sys
import threading
import time
import uuid

SCHEMA = 'isolation_test_' + uuid.uuid4().hex[:12]
errors = []
checks = 0
sessions = []

class Session:
    def __init__(self, user='admin'):
        if user == 'admin':
            shell = 'exec psql -X -qAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" 2>&1'
            args = ['sh']
        else:
            shell = 'export PGPASSWORD="${1}123"; exec psql -X -qAt -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" 2>&1'
            args = ['sh', user]
        self.p = subprocess.Popen(['docker','compose','exec','-T','db','sh','-c',shell,*args], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        self.q = queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()
        sessions.append(self)
    def _read(self):
        for line in self.p.stdout:
            self.q.put(line.rstrip('\n'))
        self.q.put(None)
    def send(self, sql):
        marker='END_' + uuid.uuid4().hex
        self.p.stdin.write(sql.rstrip().rstrip(';') + ';\n\\echo ' + marker + '\n')
        self.p.stdin.flush()
        return marker
    def receive(self, marker):
        lines=[]
        while True:
            try: line=self.q.get(timeout=15)
            except queue.Empty: raise RuntimeError('PostgreSQL session timed out waiting for ' + marker)
            if line is None: raise RuntimeError('PostgreSQL session exited: ' + '\n'.join(lines))
            if line == marker: return '\n'.join(lines).strip()
            lines.append(line)
    def execute(self, sql):
        return self.receive(self.send(sql))
    def close(self):
        if self.p.poll() is None:
            self.p.stdin.close()
            try: self.p.wait(timeout=3)
            except subprocess.TimeoutExpired: self.p.kill(); self.p.wait()

def check(label, got, expected):
    global checks
    checks += 1
    if got != expected: errors.append(f'{label}: expected {expected!r}, got {got!r}')

def contains(label, got, expected):
    global checks
    checks += 1
    if expected not in got: errors.append(f'{label}: expected {expected!r} in {got!r}')

def ok(session, sql):
    result=session.execute(sql)
    if 'ERROR:' in result or 'FATAL:' in result: raise RuntimeError(sql + ': ' + result)
    return result

def wait_for_lock(admin, pid):
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        if ok(admin, f"SELECT coalesce(wait_event_type='Lock', false) FROM pg_catalog.pg_stat_activity WHERE pid={pid}") == 't':
            return
        time.sleep(0.05)
    raise RuntimeError(f'session {pid} did not reach a lock wait')

def reset(admin):
    ok(admin,f'TRUNCATE {SCHEMA}.items; INSERT INTO {SCHEMA}.items VALUES (1, 10), (2, 10)')

admin=Session()
restore_order=False
restore_price=False
restore_stock=False
a=Session()
b=Session()
try:
    ok(admin, f'CREATE SCHEMA {SCHEMA}; CREATE TABLE {SCHEMA}.items(id integer PRIMARY KEY, value integer NOT NULL)')
    table=f'{SCHEMA}.items'
    for level in ('READ COMMITTED','REPEATABLE READ','SERIALIZABLE'):
        # dirty read
        reset(admin)
        ok(a,f'BEGIN ISOLATION LEVEL {level}; UPDATE {table} SET value=99 WHERE id=1')
        ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(level+' dirty read',ok(b,f'SELECT value FROM {table} WHERE id=1'),'10')
        ok(a,'ROLLBACK'); ok(b,'ROLLBACK')
        # snapshot / phantom
        reset(admin)
        ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(level+' initial read',ok(b,f'SELECT value FROM {table} WHERE id=1'),'10')
        check(level+' initial count',ok(b,f'SELECT count(*) FROM {table}'),'2')
        ok(a,f'BEGIN; UPDATE {table} SET value=20 WHERE id=1; INSERT INTO {table} VALUES (3,10); COMMIT')
        check(level+' nonrepeatable read',ok(b,f'SELECT value FROM {table} WHERE id=1'),'20' if level=='READ COMMITTED' else '10')
        check(level+' phantom read',ok(b,f'SELECT count(*) FROM {table}'),'3' if level=='READ COMMITTED' else '2')
        ok(b,'ROLLBACK')
        # write skew
        reset(admin)
        ok(a,f'BEGIN ISOLATION LEVEL {level}'); ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(level+' write skew A reads both',ok(a,f'SELECT sum(value) FROM {table}'),'20')
        check(level+' write skew B reads both',ok(b,f'SELECT sum(value) FROM {table}'),'20')
        ok(a,f'UPDATE {table} SET value=0 WHERE id=1')
        ok(b,f'UPDATE {table} SET value=0 WHERE id=2')
        ok(a,'COMMIT')
        committed=b.execute('COMMIT')
        if level=='SERIALIZABLE': contains(level+' rejects write skew',committed,'could not serialize')
        else: check(level+' allows write skew',committed,'')
        check(level+' final write skew total',ok(admin,f'SELECT sum(value) FROM {table}'),'10' if level=='SERIALIZABLE' else '0')
    # same schedules for every level
    for level in ('READ UNCOMMITTED', 'READ COMMITTED', 'REPEATABLE READ', 'SERIALIZABLE'):
        is_snapshot = level in ('REPEATABLE READ', 'SERIALIZABLE')
        prefix = level + ' extended: '
        # own writes visible, others' uncommitted not
        reset(admin)
        ok(a,f'BEGIN ISOLATION LEVEL {level}; UPDATE {table} SET value=17 WHERE id=1')
        ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(prefix+'own uncommitted update',ok(a,f'SELECT value FROM {table} WHERE id=1'),'17')
        check(prefix+'other session sees old update',ok(b,f'SELECT value FROM {table} WHERE id=1'),'10')
        ok(a,'ROLLBACK'); ok(b,'ROLLBACK')
        check(prefix+'rolled back update stays absent',ok(admin,f'SELECT value FROM {table} WHERE id=1'),'10')

        reset(admin)
        ok(a,f'BEGIN ISOLATION LEVEL {level}; INSERT INTO {table} VALUES (3,30)')
        ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(prefix+'own uncommitted insert',ok(a,f'SELECT count(*) FROM {table} WHERE id=3'),'1')
        check(prefix+'other session cannot dirty-read insert',ok(b,f'SELECT count(*) FROM {table} WHERE id=3'),'0')
        ok(a,'ROLLBACK'); ok(b,'ROLLBACK')
        check(prefix+'rolled back insert absent',ok(admin,f'SELECT count(*) FROM {table} WHERE id=3'),'0')

        reset(admin)
        ok(a,f'BEGIN ISOLATION LEVEL {level}; DELETE FROM {table} WHERE id=1')
        ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(prefix+'own uncommitted delete',ok(a,f'SELECT count(*) FROM {table} WHERE id=1'),'0')
        check(prefix+'other session cannot dirty-read delete',ok(b,f'SELECT count(*) FROM {table} WHERE id=1'),'1')
        ok(a,'COMMIT')
        check(prefix+'committed delete visibility in existing snapshot',ok(b,f'SELECT count(*) FROM {table} WHERE id=1'),'1' if is_snapshot else '0')
        ok(b,'ROLLBACK')
        check(prefix+'committed delete visible in new transaction',ok(admin,f'SELECT count(*) FROM {table} WHERE id=1'),'0')

        # update moves row in/out of WHERE
        reset(admin); ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(prefix+'predicate initially matches none',ok(b,f'SELECT count(*) FROM {table} WHERE value>=20'),'0')
        ok(a,f'BEGIN; UPDATE {table} SET value=20 WHERE id=1; COMMIT')
        check(prefix+'committed row enters predicate',ok(b,f'SELECT count(*) FROM {table} WHERE value>=20'),'0' if is_snapshot else '1')
        check(prefix+'independent session sees entered row',ok(admin,f'SELECT count(*) FROM {table} WHERE value>=20'),'1')
        ok(b,'ROLLBACK')
        ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(prefix+'new snapshot sees entered row',ok(b,f'SELECT count(*) FROM {table} WHERE value>=20'),'1')
        ok(a,f'BEGIN; UPDATE {table} SET value=10 WHERE id=1; COMMIT')
        check(prefix+'committed row exits predicate',ok(b,f'SELECT count(*) FROM {table} WHERE value>=20'),'1' if is_snapshot else '0')
        ok(b,'ROLLBACK')
        check(prefix+'new transaction sees exited row',ok(admin,f'SELECT count(*) FROM {table} WHERE value>=20'),'0')

        # savepoint
        reset(admin); ok(a,f'BEGIN ISOLATION LEVEL {level}')
        ok(a,f'UPDATE {table} SET value=11 WHERE id=1; SAVEPOINT nested; UPDATE {table} SET value=22 WHERE id=2')
        check(prefix+'savepoint sees both own changes',ok(a,f'SELECT sum(value) FROM {table}'),'33')
        ok(a,'ROLLBACK TO SAVEPOINT nested')
        check(prefix+'savepoint preserves earlier write',ok(a,f'SELECT value FROM {table} WHERE id=1'),'11')
        check(prefix+'savepoint discards later write',ok(a,f'SELECT value FROM {table} WHERE id=2'),'10')
        check(prefix+'other transaction sees no uncommitted savepoint changes',ok(admin,f'SELECT sum(value) FROM {table}'),'20')
        ok(a,'COMMIT')
        check(prefix+'savepoint commit persists only first write',ok(admin,f'SELECT sum(value) FROM {table}'),'21')

        # stale overwrite only ok at READ COMMITTED
        reset(admin); ok(a,f'BEGIN ISOLATION LEVEL {level}'); ok(b,f'BEGIN ISOLATION LEVEL {level}')
        check(prefix+'stale writer A initial value',ok(a,f'SELECT value FROM {table} WHERE id=1'),'10')
        check(prefix+'stale writer B initial value',ok(b,f'SELECT value FROM {table} WHERE id=1'),'10')
        ok(a,f'UPDATE {table} SET value=9 WHERE id=1; COMMIT')
        update_result=b.execute(f'UPDATE {table} SET value=9 WHERE id=1')
        if is_snapshot:
            contains(prefix+'stale update rejected',update_result,'could not serialize')
            ok(b,'ROLLBACK')
        else:
            check(prefix+'stale update accepted',update_result,'')
            ok(b,'COMMIT')
        check(prefix+'final value after stale write',ok(admin,f'SELECT value FROM {table} WHERE id=1'),'9')

    # READ UNCOMMITTED == READ COMMITTED in PG
    reset(admin); ok(a,'BEGIN ISOLATION LEVEL READ UNCOMMITTED')
    ok(b,f'BEGIN; UPDATE {table} SET value=99 WHERE id=1')
    check('READ UNCOMMITTED does not dirty read',ok(a,f'SELECT value FROM {table} WHERE id=1'),'10')
    ok(a,'ROLLBACK'); ok(b,'ROLLBACK')
    # lost update
    reset(admin); ok(a,'BEGIN'); ok(b,'BEGIN')
    check('lost update A reads',ok(a,f'SELECT value FROM {table} WHERE id=1'),'10')
    check('lost update B reads',ok(b,f'SELECT value FROM {table} WHERE id=1'),'10')
    ok(a,f'UPDATE {table} SET value=9 WHERE id=1; COMMIT')
    ok(b,f'UPDATE {table} SET value=9 WHERE id=1; COMMIT')
    check('read committed allows stale overwrite',ok(admin,f'SELECT value FROM {table} WHERE id=1'),'9')

    # x = x + 1 doesn't lose updates
    reset(admin); ok(a,'BEGIN'); ok(b,'BEGIN')
    b_pid = int(ok(b,'SELECT pg_backend_pid()'))
    ok(a,f'UPDATE {table} SET value=value-1 WHERE id=1')
    marker=b.send(f'UPDATE {table} SET value=value-1 WHERE id=1')
    wait_for_lock(admin, b_pid)
    ok(a,'COMMIT')
    check('second atomic update succeeds after lock',b.receive(marker),'')
    ok(b,'COMMIT')
    check('atomic updates avoid lost update',ok(admin,f'SELECT value FROM {table} WHERE id=1'),'8')
    # serialization failure in REPEATABLE READ
    reset(admin); ok(b,'BEGIN ISOLATION LEVEL REPEATABLE READ')
    ok(b,f'SELECT value FROM {table} WHERE id=1')
    ok(a,f'BEGIN; UPDATE {table} SET value=9 WHERE id=1; COMMIT')
    contains('repeatable read detects concurrent row update',b.execute(f'UPDATE {table} SET value=8 WHERE id=1'),'could not serialize')
    ok(b,'ROLLBACK')

    # NOWAIT / SKIP LOCKED / lock_timeout
    reset(admin); ok(a,'BEGIN'); ok(b,'BEGIN')
    check('row lock returns locked row',ok(a,f'SELECT id FROM {table} WHERE id=1 FOR UPDATE'),'1')
    check('skip locked excludes row under contention',ok(b,f'SELECT id FROM {table} ORDER BY id FOR UPDATE SKIP LOCKED'),'2')
    ok(b,'ROLLBACK'); ok(b,'BEGIN')
    contains('NOWAIT rejects held lock',b.execute(f'SELECT id FROM {table} WHERE id=1 FOR UPDATE NOWAIT'),'could not obtain lock')
    ok(b,'ROLLBACK'); ok(b,"BEGIN; SET LOCAL lock_timeout='200ms'")
    contains('lock timeout cancels blocked statement',b.execute(f'UPDATE {table} SET value=20 WHERE id=1'),'lock timeout')
    ok(b,'ROLLBACK'); ok(a,'ROLLBACK')
    check('timeout and rollbacks preserve value',ok(admin,f'SELECT value FROM {table} WHERE id=1'),'10')

    # duplicate key waits for the other tx
    reset(admin); ok(a,'BEGIN'); ok(b,'BEGIN')
    ok(a,f'INSERT INTO {table} VALUES (3,30)')
    marker=b.send(f'INSERT INTO {table} VALUES (3,31)')
    wait_for_lock(admin,b_pid)
    ok(a,'COMMIT')
    contains('unique conflict rejects second committer',b.receive(marker),'duplicate key')
    ok(b,'ROLLBACK')
    check('unique conflict preserves first value',ok(admin,f'SELECT value FROM {table} WHERE id=3'),'30')
    reset(admin); ok(a,'BEGIN'); ok(b,'BEGIN')
    ok(a,f'INSERT INTO {table} VALUES (3,30)')
    marker=b.send(f'INSERT INTO {table} VALUES (3,31)')
    wait_for_lock(admin,b_pid)
    ok(a,'ROLLBACK')
    check('unique conflict proceeds after rollback',b.receive(marker),'')
    ok(b,'COMMIT')
    check('unique conflict keeps second value',ok(admin,f'SELECT value FROM {table} WHERE id=3'),'31')

    # deadlock: PG kills one tx
    reset(admin); ok(a,'BEGIN'); ok(b,'BEGIN')
    a_pid=int(ok(a,'SELECT pg_backend_pid()'))
    ok(a,f'UPDATE {table} SET value=11 WHERE id=1')
    ok(b,f'UPDATE {table} SET value=12 WHERE id=2')
    marker_a=a.send(f'UPDATE {table} SET value=11 WHERE id=2')
    wait_for_lock(admin,a_pid)
    marker_b=b.send(f'UPDATE {table} SET value=12 WHERE id=1')
    result_a=a.receive(marker_a)
    result_b=b.receive(marker_b)
    check('deadlock aborts exactly one statement',sum('deadlock detected' in x for x in (result_a,result_b)),1)
    check('deadlock leaves other statement successful',sum(x == '' for x in (result_a,result_b)),1)
    ok(a,'ROLLBACK'); ok(b,'ROLLBACK')
    check('deadlock rollback restores both rows',ok(admin,f'SELECT sum(value) FROM {table}'),'20')

    # blocked checkout continues after rollback
    if ok(admin, "SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1") != '40' or ok(admin, "SELECT status || ',' || coalesce(handled_by::text, '') FROM neumatishop.sales_order WHERE order_id=1") != 'NEW,1':
        raise RuntimeError('Business concurrency tests require the original fresh seed data')
    customer1=Session('alice'); customer2=Session('bob')
    customer2_pid = int(ok(customer2,'SELECT pg_backend_pid()'))
    checkout="SELECT neumatishop.checkout(1, ARRAY[1]::bigint[], ARRAY[30], 'test', 'City', '123', 'LU') > 0"
    ok(customer1,'BEGIN'); ok(customer2,'BEGIN')
    check('checkout first reserves stock',ok(customer1,checkout),'t')
    marker=customer2.send(checkout)
    wait_for_lock(admin, customer2_pid)
    ok(customer1,'ROLLBACK')
    check('checkout waiter succeeds after rollback',customer2.receive(marker),'t')
    ok(customer2,'ROLLBACK')
    check('checkout rollbacks restore stock',ok(admin,'SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1'),'40')
    # opposite product order, no deadlock
    multi_forward = "SELECT neumatishop.checkout(1, ARRAY[1,2]::bigint[], ARRAY[1,1], 'test', 'City', '123', 'LU') > 0"
    multi_reverse = "SELECT neumatishop.checkout(1, ARRAY[2,1]::bigint[], ARRAY[1,1], 'test', 'City', '123', 'LU') > 0"
    ok(customer1,'BEGIN'); ok(customer2,'BEGIN')
    check('two-product checkout accepts original order',ok(customer1,multi_forward),'t')
    marker=customer2.send(multi_reverse)
    wait_for_lock(admin,customer2_pid)
    ok(customer1,'ROLLBACK')
    check('opposite product order proceeds after lock release',customer2.receive(marker),'t')
    ok(customer2,'ROLLBACK')
    check('multi-product rollbacks restore both stock rows',ok(admin,"SELECT string_agg(quantity::text, ',' ORDER BY product_id) FROM neumatishop.stock WHERE shop_id=1 AND product_id IN (1,2)"),'40,20')

    # inventory waits for checkout
    inventory=Session('inventory')
    inventory_pid=int(ok(inventory,'SELECT pg_backend_pid()'))
    ok(customer1,'BEGIN'); ok(inventory,'BEGIN')
    check('checkout locks stock before inventory update',ok(customer1,checkout),'t')
    marker=inventory.send('UPDATE neumatishop.stock SET quantity=quantity+1 WHERE shop_id=1 AND product_id=1')
    wait_for_lock(admin,inventory_pid)
    ok(customer1,'ROLLBACK')
    check('inventory update resumes after checkout rollback',inventory.receive(marker),'')
    check('inventory sees restored quantity',ok(inventory,'SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1'),'41')
    ok(inventory,'ROLLBACK')
    check('inventory rollback restores seed quantity',ok(admin,'SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1'),'40')

    # price change vs checkout
    manager=Session('higher_manager')
    ok(manager,'BEGIN'); ok(customer2,'BEGIN')
    ok(manager,'UPDATE neumatishop.product SET price=150.00 WHERE product_id=1')
    marker=customer2.send(checkout)
    wait_for_lock(admin,customer2_pid)
    ok(manager,'ROLLBACK')
    check('checkout resumes after price update rollback',customer2.receive(marker),'t')
    check('checkout captures committed price after rollback',ok(customer2,"SELECT unit_price FROM neumatishop.order_line WHERE order_id=(SELECT max(order_id) FROM neumatishop.sales_order) AND product_id=1"),'99.90')
    ok(customer2,'ROLLBACK')
    check('price remains unchanged after both rollbacks',ok(admin,'SELECT price FROM neumatishop.product WHERE product_id=1'),'99.90')

    # waiting checkout gets the new price
    ok(manager,'BEGIN'); ok(customer2,'BEGIN')
    ok(manager,'UPDATE neumatishop.product SET price=150.00 WHERE product_id=1')
    marker=customer2.send(checkout)
    wait_for_lock(admin,customer2_pid)
    restore_price=True
    ok(manager,'COMMIT')
    check('checkout resumes after committed price change',customer2.receive(marker),'t')
    check('checkout captures committed new price',ok(customer2,"SELECT unit_price FROM neumatishop.order_line WHERE order_id=(SELECT max(order_id) FROM neumatishop.sales_order) AND product_id=1"),'150.00')
    ok(customer2,'ROLLBACK')
    ok(admin,'UPDATE neumatishop.product SET price=99.90 WHERE product_id=1')
    restore_price=False

    # waiting checkout rechecks stock
    ok(inventory,'BEGIN'); ok(customer2,'BEGIN')
    ok(inventory,'UPDATE neumatishop.stock SET quantity=5 WHERE shop_id=1 AND product_id=1')
    marker=customer2.send(checkout)
    wait_for_lock(admin,customer2_pid)
    restore_stock=True
    ok(inventory,'COMMIT')
    contains('checkout rejects insufficient committed stock',customer2.receive(marker),'insufficient stock')
    ok(customer2,'ROLLBACK')
    check('rejected checkout preserves inventory change',ok(admin,'SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1'),'5')
    ok(admin,'UPDATE neumatishop.stock SET quantity=40 WHERE shop_id=1 AND product_id=1')
    restore_stock=False

    # different shops don't block
    north_checkout="SELECT neumatishop.checkout(2, ARRAY[1]::bigint[], ARRAY[1], 'test', 'City', '123', 'LU') > 0"
    ok(customer1,'BEGIN'); ok(customer2,'BEGIN')
    check('central checkout reserves its shop stock',ok(customer1,checkout),'t')
    check('north checkout can proceed concurrently',ok(customer2,north_checkout),'t')
    ok(customer1,'ROLLBACK'); ok(customer2,'ROLLBACK')
    check('different-shop rollbacks preserve stock',ok(admin,"SELECT string_agg(quantity::text, ',' ORDER BY shop_id) FROM neumatishop.stock WHERE product_id=1 AND shop_id IN (1,2)"),'40,24')

    # failing 2nd line undoes everything
    before=ok(admin,'SELECT count(*) FROM neumatishop.sales_order')
    ok(customer1,'BEGIN')
    contains('second unavailable line rejects order', customer1.execute("SELECT neumatishop.checkout(1, ARRAY[1,2]::bigint[], ARRAY[1,99999], 'test', 'City', '123', 'LU')"), 'insufficient stock')
    ok(customer1,'ROLLBACK')
    check('failed checkout does not retain order',ok(admin,'SELECT count(*) FROM neumatishop.sales_order'),before)
    check('failed multi-line checkout restores stock',ok(admin,'SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1'),'40')

    # status change after other tx rolls back
    sales1=Session('sales_central'); sales2=Session('sales_central')
    sales2_pid = int(ok(sales2,'SELECT pg_backend_pid()'))
    ok(sales1,'BEGIN'); ok(sales2,'BEGIN')
    check('first status attempt takes order lock',ok(sales1,"SELECT neumatishop.advance_order(1,'PROCESSING')"),'')
    marker=sales2.send("SELECT neumatishop.advance_order(1,'PROCESSING')")
    wait_for_lock(admin,sales2_pid)
    ok(sales1,'ROLLBACK')
    check('status waiter can proceed after rollback',sales2.receive(marker),'')
    ok(sales2,'ROLLBACK')
    check('rolled-back transitions leave order unchanged',ok(admin,'SELECT status FROM neumatishop.sales_order WHERE order_id=1'),'NEW')

    # only one session advances NEW
    ok(sales1,'BEGIN'); ok(sales2,'BEGIN')
    check('first status transition succeeds',ok(sales1,"SELECT neumatishop.advance_order(1,'PROCESSING')"),'')
    marker=sales2.send("SELECT neumatishop.advance_order(1,'PROCESSING')")
    wait_for_lock(admin, sales2_pid)
    restore_order=True
    ok(sales1,'COMMIT')
    contains('concurrent duplicate status rejected',sales2.receive(marker),'Invalid order transition')
    ok(sales2,'ROLLBACK')
    check('status transitioned once',ok(admin,'SELECT status FROM neumatishop.sales_order WHERE order_id=1'),'PROCESSING')
finally:
    # close sessions even on failure
    for s in sessions[1:]: s.close()
    try:
        if restore_price:
            ok(admin,'UPDATE neumatishop.product SET price=99.90 WHERE product_id=1')
        if restore_stock:
            ok(admin,'UPDATE neumatishop.stock SET quantity=40 WHERE shop_id=1 AND product_id=1')
        if restore_order:
            ok(admin,"UPDATE neumatishop.sales_order SET status='NEW', handled_by=1 WHERE order_id=1")
        ok(admin,f'DROP SCHEMA IF EXISTS {SCHEMA} CASCADE')
    finally: admin.close()

if errors:
    print(f'{len(errors)} failure(s) across {checks} concurrency assertions:',file=sys.stderr)
    for error in errors: print('FAIL:',error,file=sys.stderr)
    sys.exit(1)
print(f'PASS: {checks} coordinated concurrency assertions across isolation levels and business actions.')
