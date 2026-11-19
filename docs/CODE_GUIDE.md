# NeumatiShop: how to read the code

Start with the map, then follow the numbered reading path. The report in
`report/` is the earlier Part 1 design. The implementation enforces its
customer and shop scopes with row-level security.

```mermaid
mindmap
  root((NeumatiShop))
    Start the project
      README.md
      Makefile
      scripts/setup.sh
      compose.yaml
      database/Dockerfile
    Business data
      database/init/001_schema.sql
      database/init/002_seed.sql
    PostgreSQL roles
      database/init/003_roles.sql
      Login roles and passwords
      Group grants and manager inheritance
      Login-to-customer mapping
      Customer self-access policies
      Login-to-employee mapping
      Shop isolation policies for staff
      Active-product policy
    Business actions
      database/init/004_business_actions.sql
      checkout: validate and reserve stock
      advance_order: check status transitions
      cancel_order: restore stock for unpaid orders
      shop_sales_summary: aggregate the manager's shop
    Verify behavior
      tests/access_matrix.py
      tests/security_catalog.py
      tests/rls_scenarios.py
      tests/business_actions.py
      tests/concurrency.py
      tests/run_all.sh
    Future work
      Encryption
      Monitoring and logging
      Backup and recovery
```

## Suggested reading order

1. **Start and configuration:** Read `README.md`, then `Makefile` and
   `compose.yaml`. `make up` runs `scripts/setup.sh`, generates local secrets,
   builds `database/Dockerfile`, and starts PostgreSQL on localhost.
2. **Data model:** Read `database/init/001_schema.sql` to see the tables and
   constraints, followed by `002_seed.sql` for the fictional rows. IDs in the
   data are ordinary primary keys, not PostgreSQL account mappings.
3. **Accounts and permissions:** Read `database/init/003_roles.sql`. It defines
   the user passwords in SQL and creates
   login roles, non-login group roles and grants. `higher_manager_role` inherits
   `shop_manager`. `customer.login_role` links a login to a customer, and
   `current_customer_id()` resolves it from `session_user`. RLS policies
   restrict customers to their own customer, order and order-line rows and
   hide inactive products. `employee.login_role` links a staff login to an
   employee, and `current_shop_id()` returns that employee's shop. Sales,
   inventory and shop-manager rows are limited to that shop; the higher
   manager reads all shops.
4. **Business operations:** Read `database/init/004_business_actions.sql`.
   `checkout` takes the customer from the login and accepts a shop ID, validates the order, locks
   product and stock rows, reserves stock and creates lines in the same
   transaction. `advance_order` and `cancel_order` accept only an order of the
   caller's shop. `shop_sales_summary` aggregates the manager's own shop; the
   higher manager may choose any shop. These functions
   use `SECURITY DEFINER` and have explicit execution grants.
5. **Tests:** Start with `tests/access.sh`, then `tests/access_matrix.py` and
   `tests/business_actions.py`. Read `tests/concurrency.py` for coordinated
   concurrent sessions, lock waits and isolation-level examples. Run
   `make test-fresh` for a disposable instance and the complete test runner.

## A checkout request, step by step

1. A user connects with an individual PostgreSQL login that belongs to
   `customer_role`.
2. PostgreSQL checks the role's `EXECUTE` permission on `checkout`.
3. The caller supplies the shop, products, quantities and address. The
   function resolves the customer with `current_customer_id()` and rejects a
   login that has no linked customer record.
4. The function checks the input, creates an order and locks each stock row in
   product order. It saves the current product price and reduces stock.
5. If any line fails, the transaction rolls back. If it succeeds, the order and
   its lines commit together when the caller's transaction commits.

## Current access limitations

Customers are isolated per login: they read and update only their own
customer record and read only their own orders and order lines. Staff are
isolated per shop through their employee record; each login belongs to one
shop, so a person working in two shops needs two logins. `SECURITY DEFINER`
functions run as the owner and bypass RLS, so each one enforces its own
customer or shop rule. Customers may still order from any shop. Do not use real personal data in this demonstration.
