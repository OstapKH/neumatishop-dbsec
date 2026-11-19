\set ON_ERROR_STOP on
BEGIN;
CREATE SCHEMA neumatishop;
SET search_path = neumatishop, pg_catalog;

CREATE TABLE customer (
    customer_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    first_name text NOT NULL,
    last_name text NOT NULL,
    email text NOT NULL UNIQUE,
    phone text,
    -- PostgreSQL login that acts as this customer (NULL: no database login).
    -- Row-level security in 003_roles.sql compares it with session_user.
    login_role name UNIQUE
);
CREATE TABLE shop (
    shop_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL,
    address text NOT NULL,
    city text NOT NULL,
    postal_code text NOT NULL,
    country_code text NOT NULL
);
CREATE TABLE employee (
    employee_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    shop_id bigint NOT NULL REFERENCES shop,
    first_name text NOT NULL,
    last_name text NOT NULL,
    work_email text NOT NULL UNIQUE,
    -- PostgreSQL login of this employee (NULL: no database login). It
    -- assigns the login to the employee's shop for row-level security.
    login_role name UNIQUE,
    UNIQUE (employee_id, shop_id)
);
CREATE TABLE employee_private (
    employee_id bigint PRIMARY KEY REFERENCES employee,
    salary numeric(12,2) NOT NULL CHECK (salary >= 0)
);
CREATE TABLE product (
    product_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    sku text NOT NULL UNIQUE,
    name text NOT NULL,
    brand text NOT NULL,
    description text,
    price numeric(12,2) NOT NULL CHECK (price >= 0),
    active boolean NOT NULL DEFAULT true
);
CREATE TABLE stock (
    shop_id bigint NOT NULL REFERENCES shop,
    product_id bigint NOT NULL REFERENCES product,
    quantity integer NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    PRIMARY KEY (shop_id, product_id)
);
CREATE TABLE sales_order (
    order_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    customer_id bigint NOT NULL REFERENCES customer,
    shop_id bigint NOT NULL REFERENCES shop,
    handled_by bigint,
    placed_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    status text NOT NULL DEFAULT 'NEW'
        CHECK (status IN ('NEW', 'PROCESSING', 'SHIPPED', 'COMPLETED', 'CANCELLED')),
    payment_status text NOT NULL DEFAULT 'UNPAID'
        CHECK (payment_status IN ('UNPAID', 'PAID', 'REFUNDED')),
    ship_address text NOT NULL,
    ship_city text NOT NULL,
    ship_postal_code text NOT NULL,
    ship_country_code text NOT NULL,
    tracking_number text,
    FOREIGN KEY (handled_by, shop_id) REFERENCES employee (employee_id, shop_id)
);
CREATE TABLE order_line (
    line_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    order_id bigint NOT NULL REFERENCES sales_order,
    product_id bigint NOT NULL REFERENCES product,
    quantity integer NOT NULL CHECK (quantity > 0),
    unit_price numeric(12,2) NOT NULL CHECK (unit_price >= 0),
    UNIQUE (order_id, product_id)
);
CREATE TABLE supplier (
    supplier_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name text NOT NULL,
    email text NOT NULL,
    phone text
);
CREATE TABLE supplier_product (
    supplier_id bigint NOT NULL REFERENCES supplier,
    product_id bigint NOT NULL REFERENCES product,
    cost_price numeric(12,2) NOT NULL CHECK (cost_price >= 0),
    PRIMARY KEY (supplier_id, product_id)
);
CREATE TABLE promotion (
    promotion_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    product_id bigint NOT NULL REFERENCES product,
    description text NOT NULL,
    starts_on date NOT NULL,
    ends_on date NOT NULL,
    discount_percent numeric(5,2) NOT NULL
        CHECK (discount_percent > 0 AND discount_percent <= 100),
    CHECK (starts_on <= ends_on)
);
COMMIT;
