# NeumatiShop Database Security Part 1

Part 1 database-design report for the University of Luxembourg, academic year
2026–2027. The scenario is a tyre retailer operating several shops.

The Part 1 report describes the proposed access scopes. Customer and shop
scopes are implemented with row-level security, as documented below.
The project contains the scenario and PostgreSQL selection, conceptual Chen
model, logical relational design, and actors with their proposed actions.
A local PostgreSQL container provides the corresponding schema and fictional
sample records for exploring the design.

## Local database

Requirements: Docker Desktop with Docker Compose, and OpenSSL.

```sh
make up
make psql
```

`make up` creates `.env` and a random local password in `.secrets/db_password`
when needed, then builds and starts PostgreSQL 18. Both local configuration
files are ignored by Git. The connection defaults are:

- Host: `127.0.0.1`
- Port: `55432` (change `POSTGRES_PORT` in `.env` if needed)
- Database: `neumatishop`
- User: `neumatishop_admin`
- Password: the value in `.secrets/db_password`

Inside `psql`, explore the eleven tables:

```sql
SET search_path = neumatishop, pg_catalog;
\dt
SELECT * FROM sales_order;
SELECT * FROM order_line;
```

`database/init/001_schema.sql` defines the tables, types, primary and foreign
keys, uniqueness and basic value checks. `002_seed.sql` inserts fictional data.
The bootstrap account is an administrative account. Business-role permissions
and row security are described below. Customers place orders through a controlled
checkout function, which requires at least one line and reserves stock atomically.
This rule is enforced through that function; privileged direct writes can bypass it.

Initialization runs only when the data volume is empty. Rebuilding the image
does not apply SQL changes to an existing volume. This setup uses `schema_data`,
a separate volume from the earlier prototype, so its old operation-protection
triggers are not carried over. PostgreSQL 18 stores its version-specific data
under the mounted `/var/lib/postgresql` directory.

```sh
make down   # Stop containers and keep database data.
make logs   # Follow database logs while the container is running.
```

## Report

Upload `report/` to Overleaf and select `main.tex` (Part 1) or `part2.tex`
(Part 2: installation review, threats and access control), or compile both locally:

```sh
make report
```

Requirements: a TeX distribution with `latexmk`, or Tectonic. Generated PDFs are
written to `build/report/`. Add team names and student IDs in `report/team.tex`.
Part 1 contains Sections 1 and 2 followed by its references. Part 2 is numbered
like the project brief (Sections 2–4). All pages remain portrait.

## Diagrams

There is one drawing source for each diagram in `report/diagrams/`:

- `conceptual.tex`: Chen entities, relationship diamonds and identifying attributes.
- `relational.tex`: eleven tables, keys and relationship cardinalities.
- `actors.tex`: four actors with representative actions on database objects.

The report and standalone diagrams use these exact same TikZ files.
The files in `diagrams/` are thin compilation wrappers, not separate drawings.

```sh
make diagrams
```

Cropped PDF exports are written to `build/diagrams/`. Matching SVG exports are
also generated if Poppler's `pdftocairo` is available. See
[the diagram guide](diagrams/README.md). To change a diagram, edit its source
in `report/diagrams/` and rebuild the report and diagrams.

See [the code-reading guide](docs/CODE_GUIDE.md) for a mind map and a walkthrough.

## Files

- `database/`: Dockerfile and ordered SQL initialization files.
- `compose.yaml`: local PostgreSQL service and persistent data volume.
- `report/`: LaTeX report, cover, blank team rows, logos and shared TikZ drawings.
- `diagrams/`: standalone wrappers that import the shared drawings.
- `scripts/`: local compilation and personal-account publication helpers.
- `tests/`: offline and database security test suites.
- `.github/workflows/validate.yml`: document compilation and database test checks.

`make clean` removes generated files under `build/`. The university and Cyberus
logos are retained for this coursework report; no rights to those marks are
implied. Original lecture materials are not redistributed.

## Initial access-control demonstration

A fresh initialization creates individual fictional PostgreSQL logins and
non-login group roles. `higher_manager_role` inherits `shop_manager`; it also has
company-wide permission to change prices and promotions.

Customer access is per login. `customer.login_role` links a PostgreSQL login to
one customer record, and `neumatishop.current_customer_id()` resolves it from
`session_user`. Row-level security policies let a customer read and update only
their own `customer` row and read only their own `sales_order` and `order_line`
rows. An update aimed at another customer matches no rows. The mapping column is
not in the customer `UPDATE` grant, so a customer cannot re-link their login. A
customer login without a linked record sees no customer or order rows.

Staff access is per shop. `employee.login_role` links each staff login to one
employee, whose shop `neumatishop.current_shop_id()` returns. Sales staff read
only their shop's orders, set tracking on them through `set_tracking_number()`, read those orders' lines, and
read contacts of customers who ordered from their shop. Inventory staff read and
adjust only their shop's stock; suppliers and supplier offers stay shared by all
shops. Shop managers read their shop's orders and employees. The higher manager
is company-wide: it reads every shop's orders and employees and changes prices
and promotions. Business roles cannot write to `employee`, so staff cannot move
themselves to another shop. A staff login without a linked employee sees no
shop rows. RLS also hides inactive catalogue products from customers. The administrator
remains the object owner and is not subject to RLS. Because `email` is unique,
a customer who tries to set another customer's address gets a uniqueness error,
which reveals that the address exists.

The individual login passwords are defined in `database/init/003_roles.sql`:

| Login | Password |
| --- | --- |
| `alice` | `alice123` |
| `bob` | `bob123` |
| `sales_central` | `sales_central123` |
| `sales_north` | `sales_north123` |
| `inventory` | `inventory123` |
| `manager` | `manager123` |
| `higher_manager` | `higher_manager123` |

The administrator has a separate local password in `.secrets/db_password`. The
user passwords are deliberately simple and stored in the repository, so they
must be replaced before any real deployment. For example, connect as Alice:

```sh
psql -h 127.0.0.1 -p 55432 -U alice -d neumatishop
```

Enter `alice123` when prompted. Change the port if needed.

Run `./tests/access.sh` from the repository root after starting a **fresh**
instance. It connects as the fictional users and checks representative access
boundaries. Run `python3 tests/access_matrix.py` for the broader table and
column privilege matrix, row-visibility checks, and rolled-back write attempts.
The tests use the current Compose project and expect fresh sample data. They
check the implemented access design; they cannot prove every possible attack.

Further suites in `tests/`:

- `test_repository.py`: offline checks (no Docker) that login lists agree
  across files, secrets are ignored, the port binds to loopback, and
  `setup.sh` creates the private administrator secret idempotently.
- `security_catalog.py`: role attributes and memberships, SCRAM-only TCP
  authentication, ownership, RLS switches, the exact policy set, the
  business functions and PUBLIC/default privileges.
- `schema_integrity.py`: every key, check and not-null constraint, plus
  seed-data rules such as each order having a line.
- `rls_scenarios.py`: policies on data beyond the seed (inactive products,
  customer self-access, staff shop isolation, unlinked and re-linked logins), using
  `SET SESSION AUTHORIZATION` inside rolled-back transactions.
- `concurrency.py`: coordinated dirty-read, non-repeatable-read, phantom,
  lost-update and write-skew scenarios, plus concurrent checkout, stock,
  price and order-status locking and rollback checks.
- `attack_surface.py`: authentication failures, privilege-escalation attempts,
  leaky-function and temp-table RLS bypasses, server-file access, and
  permitted versus forbidden writes.

`make test-offline` runs only the offline checks. `make test` runs every suite
against the current project. `make test-fresh` builds a separate disposable
project (`neumatishop-dbsec-test`, port 55433), runs everything, then removes
that project and its volume; your normal instance is not touched.
Customers can place an order using `neumatishop.checkout(shop_id, product_ids,
quantities, address, city, postal_code, country_code)`. The order belongs to the
customer linked to the connected login; the caller cannot name another customer.
Checkout uses current product prices and immediate stock reservation.
Promotions are not applied automatically. Sales staff can call
`neumatishop.advance_order(order_id, new_status)` for their shop's orders; an
order of another shop is reported as not found. Supported
transitions are NEW → PROCESSING → SHIPPED → COMPLETED. Sales employees
can call `neumatishop.cancel_order(order_id)` to cancel their shop's unpaid NEW or
PROCESSING order and restore its stock. Paid, refunded, shipped, completed
and already-cancelled orders are rejected; payment/refund handling is not
implemented. Managers can call
`neumatishop.shop_sales_summary(shop_id)`: a shop manager only for their own
shop, the higher manager for any shop. It reports non-cancelled
order count and gross line totals, including unpaid orders; it is not a payment
or revenue report. Monitoring, encryption, and backup/recovery are later stages.

For example, after connecting as `alice`, submit a two-product order:

```sql
SELECT neumatishop.checkout(1, ARRAY[1,2]::bigint[], ARRAY[2,1],
    '1 Example Street', 'Luxembourg', '1234', 'LU');
```

A sales user can then call
`SELECT neumatishop.advance_order(<order_id>, 'PROCESSING');`. A manager can
run `SELECT * FROM neumatishop.shop_sales_summary(1);`.

Run `python3 tests/business_actions.py` and `python3 tests/concurrency.py` only
against an isolated fresh test instance. It runs concurrent checkout attempts and temporarily commits an order
before cleanup. Like all fresh-seed tests it expects the original sample data.

PostgreSQL initialization scripts run only on an empty data volume. An existing
volume will not receive these changes automatically. Preserve any existing data
and use a separate fresh Compose project/volume for testing; do not remove an
existing volume without deciding its data can be discarded.

Existing volumes keep their previously configured roles and passwords. Use a
fresh volume or explicitly migrate the existing roles to use these credentials.

On fresh initialization, TCP connections use SCRAM password authentication.
The image's local Unix-socket authentication remains trusted for container
administration; Docker/container access must therefore be limited to trusted
local users. `POSTGRES_INITDB_ARGS` does not change authentication on existing
volumes, which must be migrated or recreated separately.
