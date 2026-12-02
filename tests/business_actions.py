#!/usr/bin/env python3
"""Business functions. Fresh instance only."""
import subprocess
import sys

PROJECT = 'neumatishop'
failures=[]
checks=0

def command(user, sql):
    if user == 'admin':
        shell = 'exec psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1 -c "$1"'
        args = ['sh', sql]
    else:
        shell = 'export PGPASSWORD="${1}123"; exec psql -X -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1 -c "$2"'
        args = ['sh', user, sql]
    return ['docker','compose','exec','-T','db','sh','-c',shell,*args]

def run(user, sql):
    return subprocess.run(command(user,sql),capture_output=True,text=True)

def check(label, condition, detail=''):
    global checks
    checks += 1
    if not condition: failures.append(label + ': ' + detail)

def good(user, sql, expected, label):
    p=run(user,sql)
    check(label,p.returncode==0 and p.stdout.strip()==str(expected),p.stderr.strip() or p.stdout.strip())

def bad(user, sql, reason, label):
    p=run(user,sql)
    check(label,p.returncode!=0 and reason in p.stderr,p.stderr.strip() or p.stdout.strip())

def call(products, qty, shop=1, address='test'):
    return f"neumatishop.checkout({shop},{products}::bigint[],{qty}::integer[],'{address}','City','123','LU')"

checkout=call('ARRAY[1,2]','ARRAY[2,1]')
good('alice',f"BEGIN; SELECT {checkout} > 0; SELECT count(*) FROM neumatishop.sales_order WHERE customer_id=1; ROLLBACK;",'t\n3','valid checkout creates own order')
good('alice',f"BEGIN; SELECT {checkout} > 0; SELECT sum(quantity) FROM neumatishop.order_line WHERE order_id=(SELECT max(order_id) FROM neumatishop.sales_order); ROLLBACK;",'t\n3','order contains requested lines')
for products,qty,reason,label in [
 ('ARRAY[]','ARRAY[]','unique products','empty cart'),
 ('ARRAY[1]','ARRAY[0]','positive quantities','zero quantity'),
 ('ARRAY[1]','ARRAY[-1]','positive quantities','negative quantity'),
 ('ARRAY[1,1]','ARRAY[1,1]','unique products','duplicate product'),
 ('ARRAY[1,2]','ARRAY[1]','unique products','mismatched arrays'),
 ('ARRAY[1]','ARRAY[NULL]','positive quantities','null quantity'),
 ('ARRAY[999]','ARRAY[1]','unavailable','unknown product'),
 ('ARRAY[1,2]','ARRAY[1,99999]','insufficient stock','atomic failure on second item')]:
    bad('alice',f'SELECT {call(products,qty)}',reason,label)
good('admin',"SELECT count(*) || ',' || (SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1) FROM neumatishop.sales_order",'75,40','failed checkout leaves orders and stock unchanged')
good('bob',f"BEGIN; SELECT {checkout} > 0; SELECT customer_id FROM neumatishop.sales_order WHERE order_id=(SELECT max(order_id) FROM neumatishop.sales_order); ROLLBACK;",'t\n2','checkout records the caller as customer')
bad('alice',f'SELECT {call("ARRAY[1]","ARRAY[1]",99)}','Invalid shop','unknown shop')
unlinked=run('admin',f"BEGIN; CREATE ROLE ba_unlinked; GRANT customer_role TO ba_unlinked WITH INHERIT TRUE, SET FALSE; SET SESSION AUTHORIZATION ba_unlinked; SELECT {checkout}; ROLLBACK;")
check('checkout requires a linked customer', unlinked.returncode!=0 and 'No customer account is linked' in unlinked.stderr, unlinked.stderr.strip())
bad('alice',"SELECT neumatishop.checkout(1,ARRAY[1]::bigint[],ARRAY[1], '', 'C','1','LU')",'address is required','empty address')
for user in ('sales_central','inventory','manager','higher_manager'):
    bad(user,f'SELECT {checkout}','permission denied','checkout restricted to customers: '+user)
good('sales_central',"BEGIN; SELECT neumatishop.advance_order(1,'PROCESSING'); SELECT status FROM neumatishop.sales_order WHERE order_id=1; SELECT neumatishop.advance_order(1,'SHIPPED'); SELECT neumatishop.advance_order(1,'COMPLETED'); SELECT status FROM neumatishop.sales_order WHERE order_id=1; ROLLBACK;",'PROCESSING\n\n\nCOMPLETED','valid transitions')
bad('sales_central',"SELECT neumatishop.advance_order(1,NULL)",'Invalid order transition','missing status rejected')
bad('sales_central',"SELECT neumatishop.advance_order(1,'SHIPPED')",'Invalid order transition','skipped transition rejected')
bad('sales_central',"SELECT neumatishop.advance_order(1,'CANCELLED')",'Invalid order transition','cancellation not yet supported')
bad('sales_central',"SELECT neumatishop.advance_order(2,'PROCESSING')",'Order not found','another shop order transition hidden')
good('sales_north',"BEGIN; SELECT neumatishop.advance_order(2,'PROCESSING'); SELECT status FROM neumatishop.sales_order WHERE order_id=2; ROLLBACK;",'PROCESSING','own shop order transition')
good('admin',"SELECT status FROM neumatishop.sales_order WHERE order_id=2",'NEW','rejected transition leaves order unchanged')
staff_unlinked=run('admin',"BEGIN; CREATE ROLE ba_staff; GRANT sales_role TO ba_staff WITH INHERIT TRUE, SET FALSE; SET SESSION AUTHORIZATION ba_staff; SELECT neumatishop.advance_order(1,'PROCESSING'); ROLLBACK;")
check('order transition requires a linked employee', staff_unlinked.returncode!=0 and 'No employee account is linked' in staff_unlinked.stderr, staff_unlinked.stderr.strip())
bad('alice',"SELECT neumatishop.advance_order(1,'PROCESSING')",'permission denied','customer transition denied')
# seed: order 8 shipped (shop 1), 9 processing (shop 1), 2 is shop 2
good('sales_central',"BEGIN; SELECT neumatishop.set_tracking_number(8,'  TRK-1  '); SELECT tracking_number FROM neumatishop.sales_order WHERE order_id=8; ROLLBACK;",'TRK-1','tracking set on own shipped order')
bad('sales_central',"SELECT neumatishop.set_tracking_number(9,'TRK-1')",'only on shipped orders','tracking rejected before shipping')
bad('sales_central',"SELECT neumatishop.set_tracking_number(8,'  ')",'Tracking number is required','empty tracking rejected')
bad('sales_central',"SELECT neumatishop.set_tracking_number(8,NULL)",'Tracking number is required','null tracking rejected')
bad('sales_central',"SELECT neumatishop.set_tracking_number(2,'TRK-1')",'Order not found','another shop tracking hidden')
for user in ('alice','inventory','manager'):
    bad(user,"SELECT neumatishop.set_tracking_number(8,'TRK-1')",'permission denied','tracking restricted to sales: '+user)
def summary(shop_id):
    return run('admin',f"SELECT count(DISTINCT o.order_id) || ',' || coalesce(sum(l.quantity*l.unit_price),0) FROM neumatishop.sales_order o LEFT JOIN neumatishop.order_line l USING (order_id) WHERE o.shop_id={shop_id} AND o.status <> 'CANCELLED'").stdout.strip()
for user in ('manager','higher_manager'):
    good(user,'SELECT order_count || \',\' || gross_sales FROM neumatishop.shop_sales_summary(1)',summary(1),'own shop summary: '+user)
bad('manager','SELECT * FROM neumatishop.shop_sales_summary(2)','only summarise their own shop','shop manager cannot summarise another shop')
good('higher_manager','SELECT order_count || \',\' || gross_sales FROM neumatishop.shop_sales_summary(2)',summary(2),'higher manager summarises any shop')
bad('alice','SELECT * FROM neumatishop.shop_sales_summary(1)','permission denied','summary restricted')

# two checkouts for 30 of 40 units, only one wins
concurrent_sql=f"SELECT {call('ARRAY[1]','ARRAY[30]',address='concurrency_test')}"
processes=[subprocess.Popen(command(user, concurrent_sql),stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for user in ('alice','bob')]
results=[(p.returncode, out, err) for p in processes for out,err in [p.communicate()]]
check('concurrent checkout: one success and one failure', sorted(r[0]==0 for r in results)==[False,True],str(results))
good('admin',"SELECT quantity FROM neumatishop.stock WHERE shop_id=1 AND product_id=1",10,'stock cannot oversell')
# cleanup
cleanup=run('admin',"BEGIN; DELETE FROM neumatishop.order_line WHERE order_id IN (SELECT order_id FROM neumatishop.sales_order WHERE ship_address='concurrency_test'); DELETE FROM neumatishop.sales_order WHERE ship_address='concurrency_test'; UPDATE neumatishop.stock SET quantity=40 WHERE shop_id=1 AND product_id=1; COMMIT;")
check('cleanup',cleanup.returncode==0,cleanup.stderr)
if failures:
    print(f'{len(failures)} failures in {checks} checks:',file=sys.stderr)
    for failure in failures: print('FAIL:',failure,file=sys.stderr)
    sys.exit(1)
print(f'PASS: {checks} business-action and concurrency checks')
