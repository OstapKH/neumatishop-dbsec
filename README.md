# NeumatiShop Database Security

Database Security project for the University of Luxembourg, academic year 2026–2027. The scenario is a tyre retailer operating several shops.

Part 1 covers the scenario and PostgreSQL selection, the conceptual Chen model, the logical relational design, and the actors with their actions.

Part 2 covers the baseline installation review, security design and threats, access control, database setup, encryption, testing, backup and recovery.

A local PostgreSQL container provides the schema, fictional sample records, row-level security and encryption described in the reports.

## How to reproduce our results

All commands are run in a terminal, in the project folder. Nothing has to be configured by hand.

### 1. What you need

- Docker Desktop, or Docker with Docker Compose. It must be running.
- `make`, `openssl` and Python 3.9 or newer.
- `gpg`, for step 6 (backup and recovery).
- On Windows, use WSL2 and unpack the project inside the Linux file system.

Unpack the submitted `.zip` file, or clone the repository, and open the folder that contains `compose.yaml`.

### 2. Run all tests

```sh
make test-fresh
```

This builds a separate database on port 55433, runs every test suite and deletes that database again. It takes about two minutes after the image is downloaded.

**Expected:** the last line is `All suites passed.` The output also shows these numbers:

| Suite | Checks |
| --- | ---: |
| `test_repository.py` (offline) | 35 |
| `access.sh` | 13 |
| `access_matrix.py` | 1474 |
| `security_catalog.py` | 226 |
| `schema_integrity.py` | 66 |
| `rls_scenarios.py` | 54 |
| `encryption.py` | 192 |
| `attack_surface.py` | 351 |
| `business_actions.py` | 44 |
| `cancellation.py` | 29 |
| `concurrency.py` | 175 |

### 3. Start the database

```sh
make up
```

The first start creates the passwords and keys in `.secrets/`, builds the image, and fills the database with fictional data.

**Expected:** the last line says that the container is `Healthy`.

### 4. Compare two users

Open two terminals in the project folder. In the first one, log in as Alice:

```sh
docker compose exec -e PGPASSWORD=alice123 db psql -h 127.0.0.1 -U alice -d neumatishop
```

In the second one, log in as Bob:

```sh
docker compose exec -e PGPASSWORD=bob123 db psql -h 127.0.0.1 -U bob -d neumatishop
```

Run the same statements in both:

```sql
SELECT order_id FROM sales_order;
UPDATE customer SET first_name = 'x' WHERE customer_id = 2;
SELECT * FROM employee_private;
```

| Statement | Alice | Bob |
| --- | --- | --- |
| Orders | 1 and 2 | 3 |
| Update of customer 2 | `UPDATE 0` (the row is hidden) | `UPDATE 1` (his own record) |
| Salaries | `permission denied` | `permission denied` |

Leave `psql` with `\q`. The other logins and their passwords are listed under [Access control](#access-control).

### 5. Check the encryption

A connection without TLS is refused:

```sh
docker compose exec -e PGPASSWORD=alice123 -e PGSSLMODE=disable db psql -h 127.0.0.1 -U alice -d neumatishop
```

**Expected:** `no pg_hba.conf entry for host ... no encryption`.

Even the administrator sees salaries only as ciphertext. Open `psql` as the administrator:

```sh
make psql
```

```sql
SELECT employee_id, left(encode(salary, 'hex'), 32) AS salary FROM employee_private LIMIT 3;
```

**Expected:** three values that start with `c30d04`. After leaving with `\q`, HR can read the salaries with the payroll key:

```sh
./scripts/payroll.sh report
```

**Expected:** 17 employees with readable salaries, the first one 3500.00.

### 6. Back up and recover

Create an encrypted backup:

```sh
sh scripts/backup.sh manual
```

**Expected:** `Backup completed successfully:` and the name of the new file in `backups/manual/`.

Decrypt the newest backup and check its files:

```sh
mkdir -m 700 backups/restore
BACKUP=$(ls -t backups/manual/*.gpg | head -1)
gpg --batch --pinentry-mode loopback --passphrase-file .secrets/backup_passphrase \
    --decrypt "$BACKUP" | tar -xzf - -C backups/restore
(cd backups/restore && shasum -a 256 -c SHA256SUMS)   # or: sha256sum -c SHA256SUMS
```

**Expected:** every line ends with `OK`.

Start a second, separate database with the keys from the backup, delete its orders, and restore the backup into it. Your first database is not touched. Run these lines in a new terminal, in the project folder, because they set variables:

```sh
export COMPOSE_PROJECT_NAME=neumatishop-recovery POSTGRES_PORT=55434 SECRETS_DIR=./backups/restore/secrets
docker compose up --build -d --wait
docker compose exec -T db psql -U neumatishop_admin -d neumatishop -c "DELETE FROM order_line" -c "DELETE FROM sales_order"
docker compose exec -T db pg_restore -U neumatishop_admin -d postgres --clean --if-exists --create < backups/restore/database.dump
docker compose exec -T db psql -U neumatishop_admin -d neumatishop -c "SELECT count(*) FROM sales_order"
docker compose exec -T -e PGPASSWORD=alice123 db psql -h 127.0.0.1 -U alice -d neumatishop -c "SELECT * FROM customer_contact"
```

**Expected:** the administrator counts 75 orders again (if you have not added any), and Alice reads her decrypted e-mail `alice@example.test`. Then delete the recovery database and close this terminal:

```sh
docker compose down -v
rm -r backups/restore
```

### 7. Stop

```sh
make down                # stop and keep the data
docker compose down -v   # stop and delete all data of this database
```

### Details of the local database

`make up` creates `.env`, a random local password in `.secrets/db_password` and the encryption keys in `.secrets/` when needed, then builds and starts PostgreSQL 18. Both local configuration files are ignored by Git. The connection defaults are:

- Host: `127.0.0.1`
- Port: `55432` (change `POSTGRES_PORT` in `.env` if needed)
- Database: `neumatishop`
- User: `neumatishop_admin`
- Password: the value in `.secrets/db_password`
- TLS: required for every TCP connection (`sslmode=disable` is refused)

`database/init/001_schema.sql` defines the tables, types, primary and foreign keys, uniqueness and basic value checks. `002_seed.sql` inserts fictional data. `005_encryption.sql` then encrypts the sensitive columns; see [Encryption](#encryption) for what that changes.

The bootstrap account is an administrative account. Business-role permissions and row security are described below. Customers place orders through a controlled checkout function, which requires at least one line and reserves stock atomically. This rule is enforced through that function; privileged direct writes can bypass it.

Initialization runs only when the data volume is empty. Rebuilding the image does not apply SQL changes to an existing volume. This setup uses `schema_data`, a separate volume from the earlier prototype, so its old operation-protection triggers are not carried over. PostgreSQL 18 stores its version-specific data under the mounted `/var/lib/postgresql` directory.

### If something does not work

- **`Permission denied` for a script:** run `chmod +x scripts/*.sh tests/*.sh`. Some unzip programs remove this right.
- **`port is already allocated`:** another program uses the port. Change `POSTGRES_PORT` in `.env` for step 3, or run `TEST_POSTGRES_PORT=55499 make test-fresh` for step 2.
- **Changes in the SQL files have no effect, or an earlier start failed:** the SQL files run only when the database is empty. Run `docker compose down -v` and then `make up`. This deletes the data.
- **Something else:** `make logs` shows the messages of the database.

## Project documentation

The `report/` directory contains the project documentation:

- `main.tex`: Part 1 – scenario, DBMS selection and initial database design.
- `part2.tex`: Part 2 – installation and configuration analysis, security design and threats, access control, database setup and encryption.

Upload `report/` to Overleaf and select `main.tex` or `part2.tex`, or compile the reports locally:

```sh
make report
```

Requirements: a TeX distribution with `latexmk`, or Tectonic. Generated PDFs are
written to `build/report/`. Add team names and student IDs in `report/team.tex`.
Part 1 contains Sections 1 and 2 followed by its references. Part 2 has
Sections 2–6: installation and analysis, database setup, design and threats,
access control, and encryption. All pages remain portrait.

## Diagrams

There is one drawing source for each diagram in `report/diagrams/`:

- `conceptual.tex`: Chen entities, relationship diamonds and identifying attributes.
- `relational.tex`: eleven tables, keys and relationship cardinalities.
- `actors.tex`: four actors with representative actions on database objects.

The report and standalone diagrams use these exact same TikZ files. The files in `diagrams/` are thin compilation wrappers, not separate drawings.

```sh
make diagrams
```

Cropped PDF exports are written to `build/diagrams/`. Matching SVG exports are also generated if Poppler's `pdftocairo` is available. See [the diagram guide](diagrams/README.md). To change a diagram, edit its source in `report/diagrams/` and rebuild the report and diagrams.

See [the mind map](docs/CODE_GUIDE.md) to find your way around the code.

## Files

- `database/`: Dockerfile, `pg_hba.conf` and ordered SQL initialization files.
- `compose.yaml`: local PostgreSQL service and persistent data volume.
- `report/`: LaTeX reports, cover, blank team rows, logos and shared TikZ drawings.
- `diagrams/`: standalone wrappers that import the shared drawings.
- `scripts/`: database setup, payroll, backup scheduling, backup and recovery helpers.
- `tests/`: offline and database security test suites.
- `.github/workflows/validate.yml`: document compilation and database test checks.

`make clean` removes generated files under `build/`. The university and Cyberus logos are retained for this coursework report; no rights to those marks are implied. Original lecture materials are not redistributed.

## Access control

A fresh initialization creates individual fictional PostgreSQL logins and non-login group roles. `higher_manager_role` inherits `shop_manager`; it also has company-wide permission to change prices and promotions.

Customer access is per login. `customer.login_role` links a PostgreSQL login to one customer record, and `neumatishop.current_customer_id()` resolves it from `session_user`. Row-level security policies let a customer read and update only their own `customer` row and read only their own `sales_order` and `order_line` rows. An update aimed at another customer matches no rows. The mapping column is not in the customer `UPDATE` grant, so a customer cannot re-link their login. A customer login without a linked record sees no customer or order rows.

Staff access is per shop. `employee.login_role` links each staff login to one
employee, whose shop `neumatishop.current_shop_id()` returns. Sales staff read
only their shop's orders, set tracking on them through `set_tracking_number()`, read those orders' lines, and
read contacts of customers who ordered from their shop. Inventory staff read and
adjust only their shop's stock; suppliers and supplier offers stay shared by all
shops. Shop managers read their shop's orders and employees. The higher manager
is company-wide: it reads every shop's orders and employees and changes prices
and promotions. Business roles cannot write to `employee`, so staff cannot move
themselves to another shop. A staff login without a linked employee sees no
shop rows. RLS also hides inactive catalogue products from customers. The tables, views and
functions are owned by `neumatishop_owner`, a role without login or superuser
rights (see Hardening); the administrator is a superuser and is not subject to RLS. Because the e-mail blind index is unique, a customer who tries to take another
customer's address through `update_my_contact` gets a uniqueness error, which
reveals that the address exists.

The individual login passwords are defined in `database/init/003_roles.sql` (and `hr` in `005_encryption.sql`):

| Login | Password |
| --- | --- |
| `alice` | `alice123` |
| `bob` | `bob123` |
| `sales_central` | `sales_central123` |
| `sales_north` | `sales_north123` |
| `inventory` | `inventory123` |
| `manager` | `manager123` |
| `higher_manager` | `higher_manager123` |
| `hr` | `hr123` |

The administrator has a separate local password in `.secrets/db_password`. The user passwords are deliberately simple and stored in the repository, so they must be replaced before any real deployment. For example, connect as Alice:

```sh
psql -h 127.0.0.1 -p 55432 -U alice -d neumatishop
```

Enter `alice123` when prompted. Change the port if needed.

Run `./tests/access.sh` from the repository root after starting a **fresh** instance. It connects as the fictional users and checks representative access boundaries. Run `python3 tests/access_matrix.py` for the broader table and column privilege matrix, row-visibility checks, and rolled-back write attempts.

The tests use the current Compose project and expect fresh sample data. They check the implemented access design; they cannot prove every possible attack.

## Security test suites

The test suites in `tests/` cover the implemented security controls and database behaviour:

- `test_repository.py`: offline checks (no Docker) that login lists agree across files, secrets are ignored, the port binds to loopback, and `setup.sh` creates the private administrator secret idempotently.
- `security_catalog.py`: role attributes and memberships, SCRAM-only TCP authentication, ownership, RLS switches, the exact policy set, the business functions and PUBLIC/default privileges.
- `schema_integrity.py`: every key, check and not-null constraint, plus seed-data rules such as each order having a line.
- `encryption.py`: TLS enforcement, what is actually stored in the encrypted columns, which role may decrypt which class of data, the blind index, the payroll key, tamper detection and every key rotation.
- `rls_scenarios.py`: policies on data beyond the seed (inactive products, customer self-access, staff shop isolation, unlinked and re-linked logins), using `SET SESSION AUTHORIZATION` inside rolled-back transactions.
- `concurrency.py`: coordinated dirty-read, non-repeatable-read, phantom, lost-update and write-skew scenarios, plus concurrent checkout, stock, price and order-status locking and rollback checks.
- `attack_surface.py`: authentication failures, privilege-escalation attempts, leaky-function and temp-table RLS bypasses, server-file access, and permitted versus forbidden writes.
- `business_actions.py`: business operations such as checkout, order cancellation and order-status transitions.

`make test-offline` runs only the offline checks. `make test` runs every suite against the current project. `make test-fresh` builds a separate disposable project (`neumatishop-dbsec-test`, port 55433), runs everything, then removes that project and its volume; your normal instance is not touched.

## Hardening

`database/init/007_hardening.sql` runs last and applies three changes:

- **Object owner.** Every table, view and function in the `neumatishop` and
  `vault` schemas is owned by `neumatishop_owner`, which cannot log in, has no
  members and no superuser rights. The `SECURITY DEFINER` functions therefore
  no longer run as superuser. The only exception is `vault.master_key()`,
  which must read the key file and stays with the superuser.
- **Connections.** `PUBLIC` may no longer connect to any database or create
  temporary objects. `CONNECT` on this database is granted to the six group
  roles; nobody but the administrator can create temporary tables or functions.
- **Limits and timeouts.** Each login has a connection limit (customers 3,
  staff 5, `hr` 2) and the database allows 50 connections. Sessions get
  `statement_timeout = 30s`, `idle_in_transaction_session_timeout = 60s` and
  `idle_session_timeout = 15min`; the administrator is exempt. Users can change
  the timeouts for their own session, so they prevent accidents rather than
  abuse; the connection limits are enforced.

The database also sets `search_path = neumatishop, pg_catalog`, so queries can
use plain table names such as `sales_order`.

A new login needs its own connection limit, for example
`ALTER ROLE carol CONNECTION LIMIT 3;`, because limits are not inherited from
the group role.

## Encryption

Three things are encrypted, for three different reasons. The details and the justification are in Section 6 of `report/part2.tex`.

**In transit.** The image builds a server certificate and `database/pg_hba.conf` has a single TCP rule, `hostssl`, so an unencrypted connection is refused:

```sh
PGSSLMODE=disable psql -h 127.0.0.1 -p 55432 -U alice -d neumatishop
# FATAL: no pg_hba.conf entry for host "127.0.0.1", ... no encryption
```

Any connected session can check what it got:

```sql
SELECT ssl, version, cipher FROM pg_stat_ssl WHERE pid = pg_backend_pid();
```

**Columns with a server-side key.** `customer.email`, `customer.phone` and `supplier_product.cost_price` keep their names but change type from text or numeric to `bytea`: they now hold AES-256 ciphertext. Because an old statement such as `UPDATE customer SET email = 'a@example.test'` is still valid SQL against a `bytea` column and would store the address in clear, the column grants that allowed it are withdrawn; contact details are written only through `update_my_contact`. The keys live in the private `vault` schema, each wrapped with a master key that Docker mounts from `.secrets/master_key`, outside the data volume. Business roles never touch `vault`; they read two views and call wrapper functions:

```sql
-- as alice or a sales login
SELECT * FROM neumatishop.customer_contact;      -- decrypted, still under RLS
SELECT neumatishop.update_my_contact('new@example.test', '+352 123 456');
SELECT customer_id FROM neumatishop.customer
WHERE email_index = neumatishop.email_index('new@example.test');

-- as inventory
SELECT * FROM neumatishop.supplier_offer;
INSERT INTO neumatishop.supplier_product
VALUES (1, 24, neumatishop.encrypt_cost(42.50));
```

`customer.email_index` is a keyed hash (HMAC-SHA256) of the lower-cased address. It keeps e-mail uniqueness and equality lookups working on data the server cannot sort, and a trigger derives it from the stored ciphertext, so the two columns cannot drift apart. Sorting, ranges and `LIKE` on the encrypted columns are no longer possible.

**Salaries, with a key the server never holds.** `employee_private.salary` is encrypted with the payroll key in `.secrets/payroll_key`, which is **not** mounted into the container. The administrator sees ciphertext only. The `hr` login (password `hr123`, member of `payroll_role`) may read that ciphertext and call the payroll functions, but still needs the key:

```sh
./scripts/payroll.sh report       # reads .secrets/payroll_key locally
./scripts/payroll.sh set 3 3450.00
```

```sql
SELECT * FROM neumatishop.payroll_report('wrong-key');
-- ERROR: Wrong payroll key, or the stored value is not intact
```

**Keys and rotation.** `scripts/setup.sh` generates `.secrets/master_key` (random) and `.secrets/payroll_key` (a fixed demo value, because the sample salaries in `005_encryption.sql` were encrypted with it). As administrator:

```sql
SELECT vault.rewrap_data_keys('<previous master key>');  -- after replacing the file
SELECT vault.rotate_data_key('contact');  -- also 'cost' and 'index'
```

HR rotates its own key with `SELECT neumatishop.rotate_payroll_key('<old>', '<new>')`.

All of these values are demonstration material, exactly like the `alice123` passwords above, and must be replaced before any real deployment. Losing the master key means losing the encrypted columns.

Customers can place an order using `neumatishop.checkout(shop_id, product_ids, quantities, address, city, postal_code, country_code)`. The order belongs to the customer linked to the connected login; the caller cannot name another customer. Checkout uses current product prices and immediate stock reservation.

Promotions are not applied automatically. Sales staff can call `neumatishop.advance_order(order_id, new_status)` for their shop's orders; an order of another shop is reported as not found. Supported transitions are NEW → PROCESSING → SHIPPED → COMPLETED. Sales employees can call `neumatishop.cancel_order(order_id)` to cancel their shop's unpaid NEW or PROCESSING order and restore its stock. Paid, refunded, shipped, completed and already-cancelled orders are rejected; payment/refund handling is not implemented. Managers can call `neumatishop.shop_sales_summary(shop_id)`: a shop manager only for their own shop, the higher manager for any shop. It reports non-cancelled order count and gross line totals, including unpaid orders; it is not a payment or revenue report.

For example, after connecting as `alice`, submit a two-product order:

```sql
SELECT neumatishop.checkout(1, ARRAY[1,2]::bigint[], ARRAY[2,1],
    '1 Example Street', 'Luxembourg', '1234', 'LU');
```

A sales user can then call `SELECT neumatishop.advance_order(<order_id>, 'PROCESSING');`. A manager can run `SELECT * FROM neumatishop.shop_sales_summary(1);`.

Run `python3 tests/business_actions.py` and `python3 tests/concurrency.py` only against an isolated fresh test instance. It runs concurrent checkout attempts and temporarily commits an order before cleanup. Like all fresh-seed tests it expects the original sample data.

PostgreSQL initialization scripts run only on an empty data volume. An existing volume will not receive these changes automatically. Preserve any existing data and use a separate fresh Compose project/volume for testing; do not remove an existing volume without deciding its data can be discarded.

Existing volumes keep their previously configured roles and passwords. Use a fresh volume or explicitly migrate the existing roles to use these credentials.

On fresh initialization, TCP connections use SCRAM password authentication. The image's local Unix-socket authentication remains trusted for container administration; Docker/container access must therefore be limited to trusted local users. `POSTGRES_INITDB_ARGS` does not change authentication on existing volumes, which must be migrated or recreated separately.

## Testing, Backup & Recovery

### Testing

The security and integrity test suites were executed successfully.

Test results:
- 31 Python unit tests passed.
- 13 shell-based access checks passed.
- 1,924 Python security assertions/checks passed.

The Python checks cover:
- Access control matrix: 861 assertions
- Security catalog: 202 assertions
- Schema integrity: 66 assertions
- Row-Level Security scenarios: 54 assertions
- Encryption: 184 assertions
- Attack surface: 310 assertions
- Business actions: 43 checks
- Cancellation: 29 assertions
- Concurrency: 175 assertions

All executed test suites completed successfully.

### Backup Strategy

The backup system supports four backup types:

- **Daily:** database dump and PostgreSQL global roles/privileges. Retention: latest 7 backups.
- **Weekly:** database dump and PostgreSQL global roles/privileges. Retention: latest 4 backups.
- **Full:** database dump, global roles/privileges, environment configuration, required secrets and project files. Intended for significant system changes.
- **Manual:** database dump, global roles/privileges, environment configuration and required secrets.

Backups are encrypted using GPG with AES-256. The backup passphrase is stored separately and is not included in the archive.

Daily backups are scheduled at 02:00 and weekly backups on Sundays at 03:00 using Cron. On Windows, the scheduled jobs require WSL and Docker Desktop to be running.

### Backup Integrity and Recovery

Backup archive integrity was checked by decrypting the archives and verifying their SHA-256 checksums.

On 30 November 2026, the latest full backup was successfully restored in an isolated PostgreSQL 18.7 environment.

The recovery verification confirmed:
- The PostgreSQL dump could be inspected using `pg_restore`.
- PostgreSQL roles and global privileges were restored.
- The `neumatishop` and `vault` schemas were present.
- The `pgcrypto` extension was available.
- Data counts matched the expected values:
  - 62 customers
  - 26 products
  - 75 sales orders
- 71 non-null encrypted cost records were present.
- A representative encrypted cost value was successfully decrypted using the recovered key.

The recovery test was performed separately from the main project database to avoid modifying the original database.

Detailed recovery results are documented in `docs/test/backup-recovery-results.txt`.

### Recovery Objectives (RTO and RPO)

The project defines the following recovery objectives:

- **Recovery Time Objective (RTO):** 2 hours.
- **Recovery Point Objective (RPO):** 24 hours.

A timed recovery test was successfully performed on December 2, 2026,
using an encrypted daily backup in an isolated PostgreSQL container.

Measured results:

| Metric | Target | Measured | Result |
|---|---:|---:|---|
| RTO | 2 hours | 13 min 43 sec | PASS |
| RPO | 24 hours | 7 min 16 sec | PASS |

The recovery test verified backup decryption, SHA-256 integrity,
PostgreSQL role restoration, database restoration, schemas and
representative record counts.

The original database was not modified during the test.

Detailed results are available in
`docs/test/backup-recovery-results.txt`.

### Operational Considerations

- Daily and weekly backups do not include encryption keys or project configuration. A valid full backup is therefore important as a recovery baseline.
- The GPG backup passphrase must be stored securely and separately from the backup archives.
- Cron jobs on Windows require WSL and Docker Desktop to be active.