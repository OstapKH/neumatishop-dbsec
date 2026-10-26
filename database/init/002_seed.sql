\set ON_ERROR_STOP on
BEGIN;
SET search_path = neumatishop, pg_catalog;
-- Fictional records for exploring the schema.
INSERT INTO customer (first_name, last_name, email) VALUES
('Alice', 'Example', 'alice@example.test'),
('Bob', 'Example', 'bob@example.test');
INSERT INTO shop (name, address, city, postal_code, country_code) VALUES
('Central', '1 Example Street', 'Luxembourg', '0123', 'LU'),
('North', '2 Example Street', 'Diekirch', '9000', 'LU');
INSERT INTO employee (shop_id, first_name, last_name, work_email) VALUES
(1, 'Clara', 'Example', 'clara@example.test'),
(2, 'David', 'Example', 'david@example.test');
INSERT INTO employee_private (employee_id, salary) VALUES (1, 3500.00), (2, 3600.00);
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
(1, 2, 2, '10 Example Road', 'Luxembourg', '0123', 'LU');
INSERT INTO order_line (order_id, product_id, quantity, unit_price) VALUES
(1, 1, 4, 89.91), (1, 2, 2, 129.50), (2, 1, 2, 89.91);
-- Stock quantities represent current availability after these example orders.
COMMIT;
