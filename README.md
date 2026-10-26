# NeumatiShop Database Security Part 1

Part 1 database-design report for the University of Luxembourg, academic year
2026–2027. The scenario is a tyre retailer operating several shops.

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
The bootstrap account is an administrative account. This setup does not
implement business-role permissions, row security, operation-protection
triggers, checkout logic, or status-transition enforcement. The requirement
that each submitted order contain a line remains a design rule, not a
cross-table constraint in this basic setup.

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

Upload `report/` to Overleaf and select `main.tex`, or compile locally:

```sh
make report
```

Requirements: a TeX distribution with `latexmk`, or Tectonic. Generated PDFs are
written to `build/report/`. Add team names and student IDs in `report/team.tex`.
The report contains Sections 1 and 2 followed by its references. All pages
remain portrait.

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

## Files

- `database/`: Dockerfile and ordered SQL initialization files.
- `compose.yaml`: local PostgreSQL service and persistent data volume.
- `report/`: LaTeX report, cover, blank team rows, logos and shared TikZ drawings.
- `diagrams/`: standalone wrappers that import the shared drawings.
- `scripts/`: local compilation and personal-account publication helpers.
- `.github/workflows/validate.yml`: document compilation checks.

`make clean` removes generated files under `build/`. The university and Cyberus
logos are retained for this coursework report; no rights to those marks are
implied. Original lecture materials are not redistributed.
