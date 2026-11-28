#!/usr/bin/env python3
"""RLS: customer and shop isolation."""
from harness import Suite, as_admin
s = Suite('row-level security scenarios')

def scenario(name, setup, checks):
    statements=['SET search_path=neumatishop,pg_catalog;', 'BEGIN;', setup]
    for i,(login, sql, _) in enumerate(checks):
        statements += [f'SET SESSION AUTHORIZATION {login};', f'\\echo @@{i}', sql+';', 'RESET SESSION AUTHORIZATION;']
    statements.append('ROLLBACK;')
    p=as_admin('\n'.join(statements))
    if p.returncode:
        s.errors.append(f'{name}: {p.stderr.strip()}'); return
    output={}; key=None
    for line in p.stdout.splitlines():
        if line.startswith('@@'): key=line[2:]
        elif key is not None: output[key]=output.get(key,'')+line
    for i,(login,sql,expected) in enumerate(checks):
        s.check(f'{name}: {login}: {sql}',output.get(str(i)),expected)

scenario('inactive products hidden only from customers', 'UPDATE product SET active=false WHERE product_id=2;', [
 ('alice','SELECT count(*) FROM product','24'),
 ('bob','SELECT count(*) FROM product','24'),
 ('sales_central','SELECT count(*) FROM product','26'),
 ('inventory','SELECT count(*) FROM product','26'),
 ('manager','SELECT count(*) FROM product','26'),
 ('higher_manager','SELECT count(*) FROM product','26'),
])
scenario('customers see only their own records', '', [
 ('alice','SELECT string_agg(customer_id::text, \',\') FROM customer','1'),
 ('bob','SELECT string_agg(customer_id::text, \',\') FROM customer','2'),
 ('alice','SELECT string_agg(order_id::text, \',\' ORDER BY order_id) FROM sales_order','1,2'),
 ('bob','SELECT string_agg(order_id::text, \',\' ORDER BY order_id) FROM sales_order','3'),
 ('alice','SELECT count(*) FROM order_line WHERE order_id=3','0'),
 ('bob','SELECT count(*) FROM order_line','1'),
 ('alice','SELECT current_customer_id()','1'),
])
scenario('customers update only their own profile', '', [
 ('alice',"WITH c AS (UPDATE customer SET last_name='demo' RETURNING customer_id) SELECT string_agg(customer_id::text, ',') FROM c",'1'),
 ('alice',"WITH c AS (UPDATE customer SET last_name='demo' WHERE customer_id=2 RETURNING 1) SELECT count(*) FROM c",'0'),
 ('bob',"SELECT last_name FROM customer",'Example'),
 # Encrypted contact details go through the function, which derives the row
 # from the login and encrypts the new value itself.
 ('bob',"WITH c AS (SELECT update_my_contact('bob2@example.test','+352 9')) SELECT count(*) FROM c",'1'),
 ('bob',"SELECT email || ',' || phone FROM customer_contact",'bob2@example.test,+352 9'),
 ('alice',"SELECT count(*) FROM customer_contact WHERE email='bob2@example.test'",'0'),
])
scenario('a customer login without a linked record sees nothing',
         'CREATE ROLE rls_unlinked LOGIN; GRANT customer_role TO rls_unlinked WITH INHERIT TRUE, SET FALSE;', [
 ('rls_unlinked','SELECT count(*) FROM customer','0'),
 ('rls_unlinked','SELECT count(*) FROM sales_order','0'),
 ('rls_unlinked','SELECT count(*) FROM order_line','0'),
 ('rls_unlinked',"WITH c AS (UPDATE customer SET last_name='x' RETURNING 1) SELECT count(*) FROM c",'0'),
 ('rls_unlinked','SELECT count(*) FROM customer_contact','0'),
 ('rls_unlinked','SELECT current_customer_id() IS NULL','t'),
])
scenario('access follows the login mapping, not the role name',
         "UPDATE customer SET login_role=NULL WHERE customer_id=1; UPDATE customer SET login_role='alice' WHERE customer_id=5;", [
 ('alice','SELECT string_agg(customer_id::text, \',\') FROM customer','5'),
 ('alice','SELECT count(*) FROM sales_order WHERE customer_id=1','0'),
 ('alice','SELECT count(*) = (SELECT count(*) FROM sales_order WHERE customer_id=5) FROM sales_order','t'),
])
scenario('staff see only their own shop', '', [
 ('sales_central','SELECT count(*) FROM customer','11'),
 ('sales_central','SELECT string_agg(DISTINCT shop_id::text, \',\') FROM sales_order','1'),
 ('sales_central','SELECT count(*) FROM sales_order','13'),
 ('sales_north','SELECT string_agg(DISTINCT shop_id::text, \',\') FROM sales_order','2'),
 ('sales_north',"SELECT count(*) FROM order_line l WHERE NOT EXISTS (SELECT 1 FROM sales_order o WHERE o.order_id=l.order_id)",'0'),
 ('sales_north','SELECT count(*) FROM order_line','26'),
 ('manager','SELECT count(*) FROM sales_order','13'),
 ('manager','SELECT string_agg(DISTINCT shop_id::text, \',\') FROM employee','1'),
 ('manager','SELECT count(*) FROM employee','6'),
 ('inventory','SELECT string_agg(DISTINCT shop_id::text, \',\') FROM stock','1'),
 ('inventory','SELECT count(*) FROM stock','26'),
 ('inventory','SELECT count(*) FROM supplier','5'),
])
scenario('the higher manager reads company-wide', '', [
 ('higher_manager','SELECT count(*) FROM sales_order','75'),
 ('higher_manager','SELECT count(*) FROM order_line','148'),
 ('higher_manager','SELECT count(*) FROM employee','17'),
])
scenario('a sales customer contact is visible only through a shop order', '', [
 ('sales_north','SELECT count(*) FROM customer WHERE customer_id=1','1'),
 ('sales_north',"SELECT count(*) FROM customer c WHERE NOT EXISTS (SELECT 1 FROM sales_order o WHERE o.customer_id=c.customer_id)",'0'),
])
scenario('staff updates stay inside their shop', '', [
 ('inventory',"WITH c AS (UPDATE stock SET quantity=quantity RETURNING 1) SELECT count(*) FROM c",'26'),
 ('inventory',"WITH c AS (UPDATE stock SET quantity=quantity+1 WHERE shop_id=2 RETURNING 1) SELECT count(*) FROM c",'0'),
])
scenario('a staff login without a linked employee sees no shop rows',
         'CREATE ROLE rls_staff LOGIN; GRANT sales_role, inventory_role, shop_manager TO rls_staff WITH INHERIT TRUE, SET FALSE;', [
 ('rls_staff','SELECT count(*) FROM sales_order','0'),
 ('rls_staff','SELECT count(*) FROM customer','0'),
 ('rls_staff','SELECT count(*) FROM stock','0'),
 ('rls_staff','SELECT count(*) FROM employee','0'),
 ('rls_staff','SELECT current_shop_id() IS NULL','t'),
])
scenario('moving the employee to another shop moves access',
         "UPDATE sales_order SET handled_by=NULL WHERE handled_by=1; UPDATE employee SET shop_id=2 WHERE login_role='sales_central';", [
 ('sales_central','SELECT current_shop_id()','2'),
 ('sales_central','SELECT string_agg(DISTINCT shop_id::text, \',\') FROM sales_order','2'),
])
s.finish()
