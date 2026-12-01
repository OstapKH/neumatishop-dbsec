\set ON_ERROR_STOP on
BEGIN;
SET search_path = neumatishop, pg_catalog;

CREATE ROLE customer_role NOLOGIN;
CREATE ROLE sales_role NOLOGIN;
CREATE ROLE inventory_role NOLOGIN;
CREATE ROLE shop_manager NOLOGIN;
CREATE ROLE higher_manager_role NOLOGIN;

GRANT shop_manager TO higher_manager_role WITH INHERIT TRUE, SET FALSE;

CREATE ROLE alice LOGIN PASSWORD 'alice123';
CREATE ROLE bob LOGIN PASSWORD 'bob123';
CREATE ROLE sales_central LOGIN PASSWORD 'sales_central123';
CREATE ROLE sales_north LOGIN PASSWORD 'sales_north123';
CREATE ROLE inventory LOGIN PASSWORD 'inventory123';
CREATE ROLE manager LOGIN PASSWORD 'manager123';
CREATE ROLE higher_manager LOGIN PASSWORD 'higher_manager123';

GRANT customer_role TO alice, bob WITH INHERIT TRUE, SET FALSE;
GRANT sales_role TO sales_central, sales_north WITH INHERIT TRUE, SET FALSE;
GRANT inventory_role TO inventory WITH INHERIT TRUE, SET FALSE;
GRANT shop_manager TO manager WITH INHERIT TRUE, SET FALSE;
GRANT higher_manager_role TO higher_manager WITH INHERIT TRUE, SET FALSE;

-- Each customer login acts as exactly one customer record. The mapping column
-- is not in the customer UPDATE grant, so a customer cannot re-link themselves.
UPDATE customer SET login_role = 'alice' WHERE email = 'alice@example.test';
UPDATE customer SET login_role = 'bob' WHERE email = 'bob@example.test';

-- Customer ID of the logged-in login, or NULL.
-- SECURITY DEFINER: the customer RLS policy calls this; it avoids recursion.
-- session_user: current_user would be the owner here; SET FALSE stops SET ROLE.
CREATE FUNCTION current_customer_id()
RETURNS bigint
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
    SELECT customer_id FROM neumatishop.customer WHERE login_role = session_user
$$;
REVOKE ALL ON FUNCTION current_customer_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION current_customer_id() TO customer_role;

-- Each staff login is one employee; the employee's shop is the login's shop.
-- Business roles have no write privilege on employee, so staff cannot move
-- themselves to another shop.
UPDATE employee SET login_role = 'sales_central' WHERE work_email = 'clara@example.test';
UPDATE employee SET login_role = 'sales_north' WHERE work_email = 'david@example.test';
UPDATE employee SET login_role = 'inventory' WHERE work_email = 'iris@example.test';
UPDATE employee SET login_role = 'manager' WHERE work_email = 'maya@example.test';
UPDATE employee SET login_role = 'higher_manager' WHERE work_email = 'helen@example.test';

-- Returns the shop of the employee linked to the connected login, or NULL.
-- It follows the same session_user rule as current_customer_id().
CREATE FUNCTION current_shop_id()
RETURNS bigint
LANGUAGE sql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
    SELECT shop_id FROM neumatishop.employee WHERE login_role = session_user
$$;
REVOKE ALL ON FUNCTION current_shop_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION current_shop_id() TO sales_role, inventory_role, shop_manager;

GRANT USAGE ON SCHEMA neumatishop
    TO customer_role, sales_role, inventory_role, shop_manager;
GRANT SELECT ON product, shop
    TO customer_role, sales_role, inventory_role, shop_manager;

GRANT SELECT ON customer, sales_order, order_line TO customer_role, sales_role;
GRANT UPDATE (first_name, last_name, email, phone) ON customer TO customer_role;

GRANT SELECT ON stock, supplier, supplier_product TO inventory_role;
GRANT UPDATE (quantity) ON stock TO inventory_role;
-- Column grants leave out the keys: an existing offer cannot be moved to another
-- supplier or product, and without INSERT on the identity column nobody can
-- choose an ID with OVERRIDING SYSTEM VALUE.
GRANT INSERT (name, email, phone), UPDATE (name, email, phone) ON supplier TO inventory_role;
GRANT INSERT (supplier_id, product_id, cost_price), UPDATE (cost_price)
    ON supplier_product TO inventory_role;
GRANT USAGE, SELECT ON SEQUENCE supplier_supplier_id_seq TO inventory_role;

GRANT SELECT ON employee, sales_order, order_line TO shop_manager;
GRANT UPDATE (price) ON product TO higher_manager_role;
-- Same rule: a promotion keeps its ID and its product once created.
GRANT SELECT,
    INSERT (product_id, description, starts_on, ends_on, discount_percent),
    UPDATE (description, starts_on, ends_on, discount_percent)
    ON promotion TO higher_manager_role;
GRANT USAGE, SELECT ON SEQUENCE promotion_promotion_id_seq TO higher_manager_role;

ALTER TABLE product ENABLE ROW LEVEL SECURITY;
CREATE POLICY product_customer ON product
    FOR SELECT TO customer_role USING (active);
CREATE POLICY product_staff ON product
    FOR SELECT TO sales_role, inventory_role, shop_manager USING (true);
CREATE POLICY product_price ON product
    FOR UPDATE TO higher_manager_role USING (true) WITH CHECK (true);

-- Customers read and edit only their own record. An UPDATE of another
-- customer's row matches no rows; it does not raise an error.
-- Sales staff see the contacts of customers who ordered from their shop.
ALTER TABLE customer ENABLE ROW LEVEL SECURITY;
CREATE POLICY customer_self_select ON customer
    FOR SELECT TO customer_role USING (customer_id = current_customer_id());
CREATE POLICY customer_self_update ON customer
    FOR UPDATE TO customer_role
    USING (customer_id = current_customer_id())
    WITH CHECK (customer_id = current_customer_id());
CREATE POLICY customer_shop ON customer
    FOR SELECT TO sales_role
    USING (customer_id IN (SELECT o.customer_id FROM sales_order o
                           WHERE o.shop_id = current_shop_id()));

ALTER TABLE sales_order ENABLE ROW LEVEL SECURITY;
CREATE POLICY sales_order_customer ON sales_order
    FOR SELECT TO customer_role USING (customer_id = current_customer_id());
CREATE POLICY sales_order_shop ON sales_order
    FOR SELECT TO sales_role, shop_manager USING (shop_id = current_shop_id());
CREATE POLICY sales_order_company ON sales_order
    FOR SELECT TO higher_manager_role USING (true);

ALTER TABLE order_line ENABLE ROW LEVEL SECURITY;
CREATE POLICY order_line_customer ON order_line
    FOR SELECT TO customer_role
    USING (order_id IN (SELECT o.order_id FROM sales_order o
                        WHERE o.customer_id = current_customer_id()));
CREATE POLICY order_line_shop ON order_line
    FOR SELECT TO sales_role, shop_manager
    USING (order_id IN (SELECT o.order_id FROM sales_order o
                        WHERE o.shop_id = current_shop_id()));
CREATE POLICY order_line_company ON order_line
    FOR SELECT TO higher_manager_role USING (true);

-- Inventory staff read and adjust only their own shop's stock.
-- Suppliers and supplier offers stay shared by all shops.
ALTER TABLE stock ENABLE ROW LEVEL SECURITY;
CREATE POLICY stock_shop_select ON stock
    FOR SELECT TO inventory_role USING (shop_id = current_shop_id());
CREATE POLICY stock_shop_update ON stock
    FOR UPDATE TO inventory_role
    USING (shop_id = current_shop_id())
    WITH CHECK (shop_id = current_shop_id());

-- Shop managers see their own shop's staff. The higher manager role is
-- company-wide: it inherits shop_manager and adds unrestricted read policies.
ALTER TABLE employee ENABLE ROW LEVEL SECURITY;
CREATE POLICY employee_shop ON employee
    FOR SELECT TO shop_manager USING (shop_id = current_shop_id());
CREATE POLICY employee_company ON employee
    FOR SELECT TO higher_manager_role USING (true);

COMMIT;
