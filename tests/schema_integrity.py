#!/usr/bin/env python3
"""Constraints and seed data, as admin. Everything is rolled back."""
from harness import USERS, Suite, as_admin

s = Suite('schema integrity')

# (label, statement, expected SQLSTATE or 'ok')
CASES = [
    # customer
    # Contact details are encrypted, so e-mail uniqueness is enforced on the
    # blind index that the trigger derives from the stored ciphertext.
    ('customer email unique', "INSERT INTO customer(first_name,last_name,email) VALUES ('x','x',vault.seal_contact('alice@example.test'))", '23505'),
    ('customer email unique ignoring case', "INSERT INTO customer(first_name,last_name,email) VALUES ('x','x',vault.seal_contact('Alice@Example.test'))", '23505'),
    ('customer first_name required', "INSERT INTO customer(first_name,last_name,email) VALUES (NULL,'x',vault.seal_contact('n@example.test'))", '23502'),
    ('customer email required', "INSERT INTO customer(first_name,last_name,email) VALUES ('x','x',NULL)", '23502'),
    ('customer id is GENERATED ALWAYS', "INSERT INTO customer(customer_id,first_name,last_name,email) VALUES (99,'x','x',vault.seal_contact('id@example.test'))", '428C9'),
    ('customer id cannot be updated', "UPDATE customer SET customer_id = 99 WHERE customer_id = 1", '428C9'),
    ('customer with orders cannot be deleted', "DELETE FROM customer WHERE customer_id = 1", '23503'),
    ('valid customer insert', "INSERT INTO customer(first_name,last_name,email) VALUES ('Carol','Example',vault.seal_contact('carol@example.test'))", 'ok'),
    # shop / employee
    ('shop country required', "INSERT INTO shop(name,address,city,postal_code,country_code) VALUES ('x','x','x','x',NULL)", '23502'),
    ('employee shop must exist', "INSERT INTO employee(shop_id,first_name,last_name,work_email) VALUES (99,'x','x','e@example.test')", '23503'),
    ('employee work_email unique', "INSERT INTO employee(shop_id,first_name,last_name,work_email) VALUES (1,'x','x','clara@example.test')", '23505'),
    ('shop with employees cannot be deleted', "DELETE FROM shop WHERE shop_id = 2", '23503'),
    # A CHECK constraint cannot read ciphertext: the value rule moved into the
    # function that encrypts the salary, so a bad amount is refused there.
    ('salary non-negative', "INSERT INTO employee_private VALUES (3, vault.seal_salary(-1, 'k'))", 'P0001'),
    ('salary needs the payroll key', "INSERT INTO employee_private VALUES (3, vault.seal_salary(1000, ''))", 'P0001'),
    ('salary requires an employee', "INSERT INTO employee_private VALUES (99, vault.seal_salary(1000, 'k'))", '23503'),
    ('one salary row per employee', "INSERT INTO employee_private VALUES (1, vault.seal_salary(1000, 'k'))", '23505'),
    ('employee with salary cannot be deleted', "DELETE FROM employee WHERE employee_id = 1", '23503'),
    # product / stock
    ('product sku unique', "INSERT INTO product(sku,name,brand,price) VALUES ('TYRE-001','x','x',1)", '23505'),
    ('product price non-negative', "UPDATE product SET price = -0.01 WHERE product_id = 1", '23514'),
    ('product price zero allowed', "UPDATE product SET price = 0 WHERE product_id = 1", 'ok'),
    ('product active required', "UPDATE product SET active = NULL WHERE product_id = 1", '23502'),
    ('ordered product cannot be deleted', "DELETE FROM product WHERE product_id = 1", '23503'),
    ('stock quantity non-negative', "UPDATE stock SET quantity = -1 WHERE shop_id = 1 AND product_id = 1", '23514'),
    ('stock one row per shop/product', "INSERT INTO stock VALUES (1, 1, 5)", '23505'),
    ('stock product must exist', "INSERT INTO stock VALUES (1, 99, 5)", '23503'),
    ('stock shop must exist', "INSERT INTO stock VALUES (99, 1, 5)", '23503'),
    # sales_order
    ('order status domain', "UPDATE sales_order SET status = 'LOST' WHERE order_id = 1", '23514'),
    ('order payment_status domain', "UPDATE sales_order SET payment_status = 'FREE' WHERE order_id = 1", '23514'),
    ('order status lower-case rejected', "UPDATE sales_order SET status = 'new' WHERE order_id = 1", '23514'),
    ('order customer must exist', "INSERT INTO sales_order(customer_id,shop_id,ship_address,ship_city,ship_postal_code,ship_country_code) VALUES (99,1,'x','x','x','LU')", '23503'),
    ('order handler must work at the order shop', "UPDATE sales_order SET handled_by = 2 WHERE order_id = 1", '23503'),
    ('order moved shop must keep a matching handler', "UPDATE sales_order SET shop_id = 2 WHERE order_id = 1", '23503'),
    ('order without handler allowed', "UPDATE sales_order SET handled_by = NULL WHERE order_id = 1", 'ok'),
    ('order shipping address required', "UPDATE sales_order SET ship_address = NULL WHERE order_id = 1", '23502'),
    ('order with lines cannot be deleted', "DELETE FROM sales_order WHERE order_id = 1", '23503'),
    # order_line
    ('line quantity positive', "UPDATE order_line SET quantity = 0 WHERE line_id = 1", '23514'),
    ('line unit price non-negative', "UPDATE order_line SET unit_price = -1 WHERE line_id = 1", '23514'),
    ('line product unique per order', "INSERT INTO order_line(order_id,product_id,quantity,unit_price) VALUES (1,1,1,1)", '23505'),
    ('line order must exist', "INSERT INTO order_line(order_id,product_id,quantity,unit_price) VALUES (99,1,1,1)", '23503'),
    # supplier
    ('supplier email required', "INSERT INTO supplier(name,email) VALUES ('x',NULL)", '23502'),
    ('supplier cost non-negative', "UPDATE supplier_product SET cost_price = vault.seal_cost(-1) WHERE supplier_id = 1 AND product_id = 1", 'P0001'),
    ('supplier cost required', "UPDATE supplier_product SET cost_price = vault.seal_cost(NULL) WHERE supplier_id = 1 AND product_id = 1", 'P0001'),
    ('supplier product unique', "INSERT INTO supplier_product VALUES (1, 1, vault.seal_cost(1))", '23505'),
    ('supplier product needs supplier', "INSERT INTO supplier_product VALUES (99, 1, vault.seal_cost(1))", '23503'),
    # promotion
    ('discount must be > 0', "UPDATE promotion SET discount_percent = 0 WHERE promotion_id = 1", '23514'),
    ('discount must be <= 100', "UPDATE promotion SET discount_percent = 100.01 WHERE promotion_id = 1", '23514'),
    ('discount 100 allowed', "UPDATE promotion SET discount_percent = 100 WHERE promotion_id = 1", 'ok'),
    ('promotion cannot end before it starts', "UPDATE promotion SET ends_on = starts_on - 1 WHERE promotion_id = 1", '23514'),
    ('one-day promotion allowed', "UPDATE promotion SET ends_on = starts_on WHERE promotion_id = 1", 'ok'),
    ('promotion product must exist', "INSERT INTO promotion(product_id,description,starts_on,ends_on,discount_percent) VALUES (99,'x','2026-01-01','2026-01-02',5)", '23503'),

]

script = ["SET search_path = neumatishop, pg_catalog;", "BEGIN;", """
CREATE FUNCTION pg_temp.outcome(stmt text) RETURNS text LANGUAGE plpgsql AS $$
BEGIN
  EXECUTE stmt;
  RETURN 'ok';
EXCEPTION WHEN others THEN
  RETURN SQLSTATE;
END $$;"""]
for _, stmt, _ in CASES:
    script.append("SELECT pg_temp.outcome($stmt$" + stmt + "$stmt$);")
script.append("ROLLBACK;")
p = as_admin('\n'.join(script))
if p.returncode:
    s.errors.append(f'constraint script failed: {p.stderr.strip()}')
else:
    outcomes = p.stdout.split()
    s.check('constraint outcome count', len(outcomes), len(CASES))
    for (label, _, expected), actual in zip(CASES, outcomes):
        s.check(label, actual, expected)

# seed data
CHECKS = [
    ('row counts', """SELECT (SELECT count(*) FROM customer) || ',' || (SELECT count(*) FROM shop) || ',' ||
        (SELECT count(*) FROM employee) || ',' || (SELECT count(*) FROM employee_private) || ',' ||
        (SELECT count(*) FROM product) || ',' || (SELECT count(*) FROM stock) || ',' ||
        (SELECT count(*) FROM supplier) || ',' || (SELECT count(*) FROM supplier_product) || ',' ||
        (SELECT count(*) FROM promotion) || ',' || (SELECT count(*) FROM sales_order) || ',' ||
        (SELECT count(*) FROM order_line)""",
     '62,6,17,17,26,156,5,71,13,75,148'),
    ('every order has at least one line',
     'SELECT count(*) FROM sales_order o WHERE NOT EXISTS (SELECT 1 FROM order_line l WHERE l.order_id = o.order_id)', '0'),
    ('every order handler works at the order shop',
     'SELECT count(*) FROM sales_order o JOIN employee e ON e.employee_id = o.handled_by WHERE e.shop_id <> o.shop_id', '0'),
    ('line unit price never exceeds catalogue price',
     'SELECT count(*) FROM order_line l JOIN product p USING (product_id) WHERE l.unit_price > p.price', '0'),
    ('every shop stocks every product',
     'SELECT count(*) FROM shop s CROSS JOIN product p WHERE NOT EXISTS (SELECT 1 FROM stock t WHERE t.shop_id = s.shop_id AND t.product_id = p.product_id)', '0'),
    ('exactly one seed product is inactive (catalogue RLS demo)',
     "SELECT string_agg(sku, ',') FROM product WHERE NOT active", 'TYRE-X024'),
    ('baseline orders 1-3 start NEW/UNPAID without tracking',
     "SELECT count(*) FROM sales_order WHERE order_id <= 3 AND (status <> 'NEW' OR payment_status <> 'UNPAID' OR tracking_number IS NOT NULL)", '0'),
    ('seed orders cover every status',
     "SELECT string_agg(DISTINCT status, ',' ORDER BY status) FROM sales_order", 'CANCELLED,COMPLETED,NEW,PROCESSING,SHIPPED'),
    ('tracking numbers only on shipped or completed orders',
     "SELECT count(*) FROM sales_order WHERE tracking_number IS NOT NULL AND status NOT IN ('SHIPPED','COMPLETED')", '0'),
    ('refunded orders are cancelled',
     "SELECT count(*) FROM sales_order WHERE payment_status = 'REFUNDED' AND status <> 'CANCELLED'", '0'),
    ('identity sequences continue after seed (next customer id)',
     "WITH c AS (INSERT INTO customer(first_name,last_name,email) VALUES ('n','n',vault.seal_contact('seq@example.test')) RETURNING customer_id) SELECT customer_id > 2 FROM c", 't'),
    ('identity sequences continue after seed (next order line id)',
     'WITH c AS (INSERT INTO order_line(order_id,product_id,quantity,unit_price) VALUES (3,1,1,1) RETURNING line_id) SELECT line_id > 4 FROM c', 't'),
    ('order defaults', """WITH c AS (INSERT INTO sales_order(customer_id,shop_id,ship_address,ship_city,ship_postal_code,ship_country_code)
        VALUES (2,1,'x','x','x','LU') RETURNING status, payment_status, placed_at IS NOT NULL AS stamped) SELECT status||','||payment_status||','||stamped FROM c""",
     'NEW,UNPAID,true'),
    ('product active by default', """WITH c AS (INSERT INTO product(sku,name,brand,price) VALUES ('T-X','x','x',1) RETURNING active) SELECT active FROM c""", 't'),
]
for label, sql, expected in CHECKS:
    p = as_admin(f'SET search_path = neumatishop, pg_catalog; BEGIN; {sql}; ROLLBACK;')
    s.check(label, (p.returncode, p.stdout.strip(), p.stderr.strip()), (0, expected, ''))

p = as_admin("""SET search_path = neumatishop, pg_catalog; BEGIN;
    INSERT INTO product(sku,name,brand,price) VALUES ('T-Y','y','y',1);
    WITH c AS (INSERT INTO stock(shop_id, product_id) VALUES (2, currval('product_product_id_seq')) RETURNING quantity) SELECT quantity FROM c;
    ROLLBACK;""")
s.check('stock quantity default 0', (p.returncode, p.stdout.strip()), (0, '0'))

s.finish()
