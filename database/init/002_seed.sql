\set ON_ERROR_STOP on
BEGIN;
SET search_path = neumatishop, pg_catalog;
-- Records for exploring the schema.
INSERT INTO customer (first_name, last_name, email) VALUES
('Alice', 'Example', 'alice@example.test'),
('Bob', 'Example', 'bob@example.test');
INSERT INTO shop (name, address, city, postal_code, country_code) VALUES
('Central', '1 Example Street', 'Luxembourg', '0123', 'LU'),
('North', '2 Example Street', 'Diekirch', '9000', 'LU');
INSERT INTO employee (shop_id, first_name, last_name, work_email) VALUES
(1, 'Clara', 'Example', 'clara@example.test'),
(2, 'David', 'Example', 'david@example.test'),
(1, 'Iris', 'Example', 'iris@example.test'),
(1, 'Maya', 'Example', 'maya@example.test'),
(1, 'Helen', 'Example', 'helen@example.test');
INSERT INTO employee_private (employee_id, salary) VALUES
(1, 3500.00), (2, 3600.00), (3, 3300.00), (4, 4200.00), (5, 5000.00);
INSERT INTO product (sku, name, brand, price) VALUES
('TYRE-001', 'Touring 205/55 R16', 'Example Tyres', 99.90),
('TYRE-002', 'Winter 225/45 R17', 'Example Tyres', 129.50);
INSERT INTO stock (shop_id, product_id, quantity) VALUES
(1, 1, 40), (1, 2, 20), (2, 1, 24), (2, 2, 16);
INSERT INTO supplier (name, email) VALUES
('Example Wholesale', 'sales@wholesale.example.test');
INSERT INTO supplier_product (supplier_id, product_id, cost_price) VALUES
(1, 1, 65.00), (1, 2, 90.00);
INSERT INTO promotion (product_id, description, starts_on, ends_on, discount_percent) VALUES
(1, 'Demonstration autumn promotion', '2026-10-01', '2026-10-31', 10.00);
INSERT INTO sales_order (customer_id, shop_id, handled_by, ship_address,
    ship_city, ship_postal_code, ship_country_code) VALUES
(1, 1, 1, '10 Example Road', 'Luxembourg', '0123', 'LU'),
(1, 2, 2, '10 Example Road', 'Luxembourg', '0123', 'LU'),
(2, 2, 2, '20 Sample Road', 'Diekirch', '9000', 'LU');

-- Stock quantities represent current availability after these example orders.
INSERT INTO order_line (order_id, product_id, quantity, unit_price) VALUES
(1, 1, 4, 89.91), (1, 2, 2, 129.50), (2, 1, 2, 89.91), (3, 2, 1, 129.50);

INSERT INTO shop (name, address, city, postal_code, country_code) VALUES
    ('West', '3 Example Avenue', 'Esch-sur-Alzette', '4000', 'LU'),
    ('East', '4 Example Avenue', 'Grevenmacher', '6700', 'LU'),
    ('South', '5 Example Avenue', 'Dudelange', '3400', 'LU'),
    ('Airport', '6 Example Avenue', 'Sandweiler', '5200', 'LU');

INSERT INTO customer (first_name, last_name, email, phone)
SELECT 'Customer', 'Sample ' || lpad(n::text, 3, '0'),
       'customer' || lpad(n::text, 3, '0') || '@example.test',
       '+352 000 ' || lpad(n::text, 3, '0')
FROM generate_series(1, 60) AS n;

-- Two additional employees per shop
INSERT INTO employee (shop_id, first_name, last_name, work_email)
SELECT s.shop_id, 'Employee', 'Sample ' || s.shop_id || '-' || n,
       'staff' || s.shop_id || '-' || n || '@example.test'
FROM shop AS s CROSS JOIN generate_series(1, 2) AS n;

INSERT INTO employee_private (employee_id, salary)
SELECT employee_id, 3000.00 + (employee_id % 7) * 175.00
FROM employee
WHERE work_email LIKE 'staff%@example.test';

-- Twenty-four catalogue items across three seasons and four wheel sizes.
INSERT INTO product (sku, name, brand, description, price, active)
SELECT 'TYRE-X' || lpad(n::text, 3, '0'),
       (ARRAY['Summer', 'Winter', 'All-season'])[1 + ((n - 1) % 3)] || ' '
           || (ARRAY['195/65 R15', '205/55 R16', '225/45 R17', '235/45 R18'])[1 + ((n - 1) % 4)],
       (ARRAY['Example Tyres', 'Sample Rubber', 'DemoGrip', 'Test Road'])[1 + ((n - 1) % 4)],
       'Fictional tyre for the coursework demonstration',
       65.00 + n * 3.75,
       n <> 24
FROM generate_series(1, 24) AS n;

-- Fill missing shop/product pairs without changing the four baseline rows.
INSERT INTO stock (shop_id, product_id, quantity)
SELECT s.shop_id, p.product_id, 4 + ((s.shop_id * 7 + p.product_id * 3) % 45)
FROM shop AS s CROSS JOIN product AS p
ON CONFLICT (shop_id, product_id) DO NOTHING;

INSERT INTO supplier (name, email, phone) VALUES
    ('Sample Tyre Distribution', 'sales@sample-distribution.example.test', '+352 000 101'),
    ('Demo Road Supplies', 'sales@demo-road.example.test', '+352 000 102'),
    ('Fictional Rubber Group', 'sales@fictional-rubber.example.test', '+352 000 103'),
    ('Test Wheel Wholesale', 'sales@test-wheel.example.test', '+352 000 104');

-- Each new supplier offers a different subset, giving overlapping offers.
INSERT INTO supplier_product (supplier_id, product_id, cost_price)
SELECT s.supplier_id, p.product_id, round(p.price * 0.72, 2)
FROM supplier AS s CROSS JOIN product AS p
WHERE s.name <> 'Example Wholesale'
  AND (s.supplier_id + p.product_id) % 3 <> 0;

INSERT INTO promotion (product_id, description, starts_on, ends_on, discount_percent)
SELECT p.product_id, 'Fictional seasonal offer ' || n,
       DATE '2026-09-01' + ((n - 1) * 7),
       DATE '2026-11-30' + ((n - 1) * 7),
       5 + (n % 4) * 5
FROM generate_series(1, 12) AS n
JOIN product AS p ON p.sku = 'TYRE-X' || lpad(n::text, 3, '0');

-- Historical sample orders that cover all shops and status values. Assigning an
-- employee from the same shop satisfies the composite foreign key.
INSERT INTO sales_order (
    customer_id, shop_id, handled_by, placed_at, status, payment_status,
    ship_address, ship_city, ship_postal_code, ship_country_code, tracking_number
)
SELECT c.customer_id, s.shop_id,
       (SELECT min(e.employee_id) FROM employee AS e WHERE e.shop_id = s.shop_id),
       timestamptz '2026-08-01 09:00:00+00' + n * interval '1 day',
       (ARRAY['NEW', 'PROCESSING', 'SHIPPED', 'COMPLETED', 'CANCELLED'])[1 + ((n - 1) % 5)],
       CASE WHEN n % 5 = 0 THEN 'REFUNDED'
            WHEN n % 5 IN (3, 4) THEN 'PAID' ELSE 'UNPAID' END,
       'Sample Order Street ' || n, s.city, s.postal_code, 'LU',
       CASE WHEN n % 5 IN (3, 4) THEN 'DEMO-TRACK-' || lpad(n::text, 4, '0') END
FROM generate_series(1, 72) AS n
JOIN customer AS c ON c.email = 'customer' || lpad((1 + ((n - 1) % 60))::text, 3, '0') || '@example.test'
JOIN shop AS s ON s.name = (ARRAY['Central', 'North', 'West', 'East', 'South', 'Airport'])[1 + ((n - 1) % 6)];

-- Two distinct products per generated order, with the order-time retail price.
INSERT INTO order_line (order_id, product_id, quantity, unit_price)
SELECT o.order_id, p.product_id, 1 + ((n + item) % 4), p.price
FROM generate_series(1, 72) AS n
JOIN sales_order AS o ON o.ship_address = 'Sample Order Street ' || n
CROSS JOIN generate_series(0, 1) AS item
JOIN product AS p ON p.sku = 'TYRE-X' || lpad((1 + ((n + item - 1) % 24))::text, 3, '0');

COMMIT;
