\set ON_ERROR_STOP on
BEGIN;
SET search_path = neumatishop, pg_catalog;

-- Customer is taken from the login, price from the product table.
-- SECURITY DEFINER skips RLS, so ownership is checked here.
CREATE FUNCTION checkout(
    p_shop bigint,
    p_products bigint[],
    p_quantities integer[],
    p_address text,
    p_city text,
    p_postal text,
    p_country text
)
RETURNS bigint
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
DECLARE
    v_customer bigint := neumatishop.current_customer_id();
    v_order bigint;
    item record;
    v_price numeric(12,2);
    v_available integer;
BEGIN
    IF v_customer IS NULL THEN
        RAISE EXCEPTION 'No customer account is linked to this login';
    END IF;

    IF p_shop IS NULL OR NOT EXISTS (
        SELECT 1 FROM neumatishop.shop WHERE shop_id = p_shop
    ) THEN
        RAISE EXCEPTION 'Invalid shop';
    END IF;

    -- non-empty, no duplicates, qty > 0
    IF p_products IS NULL OR p_quantities IS NULL
       OR cardinality(p_products) = 0
       OR array_ndims(p_products) <> 1 OR array_ndims(p_quantities) <> 1
       OR cardinality(p_products) <> cardinality(p_quantities)
       OR EXISTS (
           SELECT 1 FROM unnest(p_products, p_quantities) AS x(id, qty)
           WHERE id IS NULL OR qty IS NULL OR qty <= 0
       )
       OR (SELECT count(DISTINCT x.id) FROM unnest(p_products) AS x(id))
          <> cardinality(p_products) THEN
        RAISE EXCEPTION 'Order must contain unique products with positive quantities';
    END IF;

    IF nullif(btrim(p_address), '') IS NULL
       OR nullif(btrim(p_city), '') IS NULL
       OR nullif(btrim(p_postal), '') IS NULL
       OR nullif(btrim(p_country), '') IS NULL THEN
        RAISE EXCEPTION 'Delivery address is required';
    END IF;

    INSERT INTO neumatishop.sales_order (
        customer_id, shop_id, ship_address, ship_city,
        ship_postal_code, ship_country_code
    ) VALUES (
        v_customer, p_shop, p_address, p_city, p_postal, p_country
    ) RETURNING order_id INTO v_order;

    -- lock by product id to avoid deadlocks; stock lock stops overselling
    FOR item IN
        SELECT * FROM unnest(p_products, p_quantities) AS x(id, qty) ORDER BY id
    LOOP
        SELECT p.price, s.quantity INTO v_price, v_available
        FROM neumatishop.product p
        JOIN neumatishop.stock s ON s.product_id = p.product_id
        WHERE p.product_id = item.id AND p.active AND s.shop_id = p_shop
        FOR SHARE OF p FOR UPDATE OF s;

        IF NOT FOUND OR v_available < item.qty THEN
            RAISE EXCEPTION 'Product unavailable or insufficient stock';
        END IF;

        UPDATE neumatishop.stock
        SET quantity = quantity - item.qty
        WHERE shop_id = p_shop AND product_id = item.id;

        INSERT INTO neumatishop.order_line (order_id, product_id, quantity, unit_price)
        VALUES (v_order, item.id, item.qty, v_price);
    END LOOP;

    RETURN v_order;
END $$;

-- Sales: NEW -> PROCESSING -> SHIPPED -> COMPLETED, own shop only.
-- Other shops' orders look like "not found", same as under RLS.
CREATE FUNCTION advance_order(p_order bigint, p_status text)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
DECLARE
    v_shop bigint := neumatishop.current_shop_id();
    v_old text;
BEGIN
    IF v_shop IS NULL THEN
        RAISE EXCEPTION 'No employee account is linked to this login';
    END IF;

    SELECT status INTO v_old
    FROM neumatishop.sales_order
    WHERE order_id = p_order AND shop_id = v_shop
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Order not found';
    END IF;

    -- a NULL status would make the whole condition NULL and skip the error
    IF p_status IS NULL OR
       NOT ((v_old = 'NEW' AND p_status = 'PROCESSING') OR
            (v_old = 'PROCESSING' AND p_status = 'SHIPPED') OR
            (v_old = 'SHIPPED' AND p_status = 'COMPLETED')) THEN
        RAISE EXCEPTION 'Invalid order transition';
    END IF;

    UPDATE neumatishop.sales_order SET status = p_status WHERE order_id = p_order;
END $$;

-- Sales: tracking number on shipped orders of own shop.
CREATE FUNCTION set_tracking_number(p_order bigint, p_tracking text)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
DECLARE
    v_shop bigint := neumatishop.current_shop_id();
    v_status text;
BEGIN
    IF v_shop IS NULL THEN
        RAISE EXCEPTION 'No employee account is linked to this login';
    END IF;
    IF p_tracking IS NULL OR btrim(p_tracking) = '' THEN
        RAISE EXCEPTION 'Tracking number is required';
    END IF;

    SELECT status INTO v_status
    FROM neumatishop.sales_order
    WHERE order_id = p_order AND shop_id = v_shop
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Order not found';
    END IF;
    IF v_status <> 'SHIPPED' THEN
        RAISE EXCEPTION 'Tracking can be set only on shipped orders';
    END IF;

    UPDATE neumatishop.sales_order SET tracking_number = btrim(p_tracking)
    WHERE order_id = p_order;
END $$;

-- Sales: cancel an unpaid, unshipped order of own shop and return its stock.
-- Row lock on the order prevents restocking twice.
CREATE FUNCTION cancel_order(p_order bigint)
RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
DECLARE
    v_shop bigint := neumatishop.current_shop_id();
    v_status text;
    v_payment_status text;
    item record;
BEGIN
    IF v_shop IS NULL THEN
        RAISE EXCEPTION 'No employee account is linked to this login';
    END IF;

    SELECT status, payment_status
    INTO v_status, v_payment_status
    FROM neumatishop.sales_order
    WHERE order_id = p_order AND shop_id = v_shop
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Order not found';
    END IF;
    IF v_status NOT IN ('NEW', 'PROCESSING') THEN
        RAISE EXCEPTION 'Only new or processing orders can be cancelled';
    END IF;
    IF v_payment_status <> 'UNPAID' THEN
        RAISE EXCEPTION 'Only unpaid orders can be cancelled; payment handling is not implemented';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM neumatishop.order_line WHERE order_id = p_order) THEN
        RAISE EXCEPTION 'Cannot cancel an order without lines';
    END IF;

    FOR item IN
        SELECT product_id, quantity
        FROM neumatishop.order_line
        WHERE order_id = p_order
        ORDER BY product_id
    LOOP
        UPDATE neumatishop.stock
        SET quantity = quantity + item.quantity
        WHERE shop_id = v_shop AND product_id = item.product_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Cannot restore stock: shop product not found';
        END IF;
    END LOOP;

    UPDATE neumatishop.sales_order SET status = 'CANCELLED' WHERE order_id = p_order;
END $$;

-- Manager: own shop only; higher manager: any shop.
-- Gross order value incl. unpaid orders, not actual revenue.
CREATE FUNCTION shop_sales_summary(p_shop bigint)
RETURNS TABLE(order_count bigint, gross_sales numeric)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
BEGIN
    IF NOT pg_has_role(session_user, 'higher_manager_role', 'USAGE')
       AND p_shop IS DISTINCT FROM neumatishop.current_shop_id() THEN
        RAISE EXCEPTION 'Managers can only summarise their own shop';
    END IF;

    RETURN QUERY
    SELECT count(DISTINCT o.order_id), coalesce(sum(l.quantity * l.unit_price), 0)
    FROM neumatishop.sales_order o
    LEFT JOIN neumatishop.order_line l USING (order_id)
    WHERE o.shop_id = p_shop AND o.status <> 'CANCELLED';
END $$;

-- functions are executable by PUBLIC by default
REVOKE ALL ON FUNCTION
    checkout(bigint, bigint[], integer[], text, text, text, text),
    advance_order(bigint, text),
    set_tracking_number(bigint, text),
    cancel_order(bigint),
    shop_sales_summary(bigint)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION
    checkout(bigint, bigint[], integer[], text, text, text, text)
    TO customer_role;
GRANT EXECUTE ON FUNCTION advance_order(bigint, text) TO sales_role;
GRANT EXECUTE ON FUNCTION set_tracking_number(bigint, text) TO sales_role;
GRANT EXECUTE ON FUNCTION cancel_order(bigint) TO sales_role;
GRANT EXECUTE ON FUNCTION shop_sales_summary(bigint) TO shop_manager;
COMMIT;
