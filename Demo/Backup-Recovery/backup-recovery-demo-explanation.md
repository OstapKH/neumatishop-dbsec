# Demo Part 7 - Backup and Recovery

This document describes the commands used in the demo relative to the backup and recovery part. 

## 1. Initial setup

### Create a temporary working directory and select the latest daily backup

``` bash
WORKDIR=$(mktemp -d /tmp/neumatishop-demo.XXXXXX)

BACKUP=$(find backups/daily -maxdepth 1 -type f -name '*.tar.gz.gpg' | sort | tail -n 1)
```

Creates a unique temporary directory for the decrypted archive and
extracted files. It then searches the daily backup directory for
encrypted `.tar.gz.gpg` archives, sorts their filenames, and selects the
last entry.

------------------------------------------------------------------------

## 2. Backup check

This stage verifies that the selected backup exists, can be decrypted,
and contains files that match their recorded SHA-256 checksums.

### Decrypt the backup

``` bash
gpg --batch --yes --pinentry-mode loopback \
  --passphrase-file .secrets/backup_passphrase \
  --decrypt "$BACKUP" > "$WORKDIR/backup.tar.gz"
```

Decrypts the GPG-protected archive using the passphrase stored in
`.secrets/backup_passphrase`. The decrypted archive is written to the
temporary working directory. Batch and loopback options allow the
command to run non-interactively.

### Extract the archive

``` bash
mkdir -p "$WORKDIR/extracted"

tar -xzf "$WORKDIR/backup.tar.gz" -C "$WORKDIR/extracted"
```

Creates a directory for the extracted files and unpacks the decrypted
gzip-compressed tar archive into it.

### Verify SHA-256 integrity

``` bash
cd "$WORKDIR/extracted"

sha256sum -c SHA256SUMS
```

Changes into the extraction directory and verifies each file against the
SHA-256 hashes recorded in `SHA256SUMS`.

Output:

``` text
./MANIFEST.txt: OK
./database.dump: OK
./globals.sql: OK
```

This confirms that the extracted files match the checksums recorded in
the backup. It verifies file integrity; it does not prove by itself that
the database can be restored successfully.

------------------------------------------------------------------------

## 3. Recovery

This stage restores the PostgreSQL backup into a separate container
using a dedicated Docker volume. The main project database is not used
as the restore target.

### Start the RTO timer

``` bash
date +%s > "$WORKDIR/rto-start"
```

Stores the current Unix timestamp as the recovery start time. This timestamp is used later to calculate the measured Recovery Time Objective (RTO).

### Create an isolated Docker volume

``` bash
docker volume create neumatishop_demo_data
```

Creates a dedicated Docker volume named `neumatishop_demo_data` to store
the recovered PostgreSQL data independently of the main database volume.

### Start a temporary PostgreSQL container

``` bash
docker run -d \
  --name neumatishop-demo-db \
  -p 127.0.0.1:55436:5432 \
  -v neumatishop_demo_data:/var/lib/postgresql \
  -e POSTGRES_USER=rto_admin \
  -e POSTGRES_DB=postgres \
  -e POSTGRES_HOST_AUTH_METHOD=trust \
  postgres:18-alpine
```

Starts PostgreSQL 18 in the background. The container is named
`neumatishop-demo-db`, uses the dedicated recovery volume, and exposes
PostgreSQL on localhost port `55436`. The `rto_admin` role is created as
the initial administrative user.

### Wait until PostgreSQL is ready

``` bash
until docker exec neumatishop-demo-db pg_isready -U rto_admin -d postgres; do
  sleep 2
done
```

Repeatedly checks whether PostgreSQL accepts connections. If it is not
ready, the command waits two seconds and tries again. The recovery steps
continue once the database responds.

### Restore PostgreSQL roles

``` bash
sed '/^GRANT /d' "$WORKDIR/extracted/globals.sql" \
  > "$WORKDIR/globals-roles.sql"

docker exec -i neumatishop-demo-db \
  psql -v ON_ERROR_STOP=1 -U rto_admin -d postgres \
  < "$WORKDIR/globals-roles.sql"
```

The first command creates a copy of `globals.sql` without lines
beginning with `GRANT`. The second imports the role definitions into the
temporary PostgreSQL instance. Separating role creation from role
membership grants avoids grantor-permission issues. `ON_ERROR_STOP=1` makes `psql` stop if an SQL error occurs.

### Restore role memberships

``` bash
sed -n '/^GRANT /p' "$WORKDIR/extracted/globals.sql" \
  | sed 's/ GRANTED BY neumatishop_admin//g' \
  > "$WORKDIR/grants.sql"

docker exec -i neumatishop-demo-db \
  psql -v ON_ERROR_STOP=1 -U rto_admin -d postgres \
  < "$WORKDIR/grants.sql"
```

Extracts the `GRANT` statements from the global export, removes the
explicit `GRANTED BY neumatishop_admin` clause, and saves the resulting
statements. It then applies those role memberships in the temporary
PostgreSQL instance.

### Create the application database

``` bash
docker exec neumatishop-demo-db \
  createdb -U rto_admin -O neumatishop_admin neumatishop
```

Creates the `neumatishop` database and assigns ownership to the restored
`neumatishop_admin` role.

### Restore the database dump

``` bash
docker exec -i neumatishop-demo-db \
  pg_restore -U rto_admin -d neumatishop --exit-on-error \
  < "$WORKDIR/extracted/database.dump"
```

Restores the PostgreSQL custom-format dump into the newly created
`neumatishop` database.

------------------------------------------------------------------------

## 4. Recovery check

This stage validates that the recovered PostgreSQL instance is
responding and that the expected schemas, tables, records, and roles are
present.

### Check PostgreSQL availability

``` bash
docker exec neumatishop-demo-db \
  pg_isready -U rto_admin -d neumatishop
```

Checks that the recovered PostgreSQL database accepts connections.

### Check the schemas

``` bash
docker exec neumatishop-demo-db \
  psql -U rto_admin -d neumatishop -c "\dn"
```

Lists the schemas in the recovered database.

Expected schemas:

-   `neumatishop`
-   `public`
-   `vault`

### Check the application tables

``` bash
docker exec neumatishop-demo-db \
  psql -U rto_admin -d neumatishop -c "\dt neumatishop.*"
```

Lists the tables in the `neumatishop` application schema. This helps
confirm that the application database objects were restored.

### Check the vault tables

``` bash
docker exec neumatishop-demo-db \
  psql -U rto_admin -d neumatishop -c "\dt vault.*"
```

Lists the tables in the `vault` schema, including the database key table
if it is present in the restored backup.

### Verify representative record counts

``` bash
docker exec neumatishop-demo-db \
  psql -U rto_admin -d neumatishop -c "
  SELECT 'customer' AS tabella, COUNT(*) FROM neumatishop.customer
  UNION ALL
  SELECT 'product', COUNT(*) FROM neumatishop.product
  UNION ALL
  SELECT 'sales_order', COUNT(*) FROM neumatishop.sales_order;
  "
```

Counts records in three representative application tables. The counts
are combined into one result so they can be shown together during the
demonstration.

Expected results from the previous successful recovery test:

  Table             Records
  --------------- ---------
  `customer`             62
  `product`              26
  `sales_order`          75

### Verify PostgreSQL roles

``` bash
docker exec neumatishop-demo-db \
  psql -U rto_admin -d postgres -c "\du"
```

Lists PostgreSQL roles and their attributes. This allows the
demonstration to show that the database roles were restored.

### Stop the RTO timer

Run this only after all recovery checks have completed.

``` bash
echo "Recovery completed:"
date

echo "RTO in seconds:"
echo $(( $(date +%s) - $(cat "$WORKDIR/rto-start") ))

echo "RTO in minutes:"
echo "scale=2; ($(date +%s) - $(cat "$WORKDIR/rto-start")) / 60" | bc
```

Displays the recovery completion time and calculates the elapsed time
since the timestamp recorded at the beginning of the recovery stage. The
result is shown in seconds and minutes.

This timer starts at the beginning of the
recovery stage, after backup decryption and SHA-256 verification. It
includes the isolated PostgreSQL setup, role restoration, database
restoration, and recovery checks.

------------------------------------------------------------------------

## 5. RPO check

The Recovery Point Objective (RPO) check compares the selected backup's
timestamp with the simulated incident/recovery start timestamp.

``` bash
echo "Backup timestamp:"
date -d "@$(stat -c %Y "$BACKUP")"

echo "Simulated incident timestamp:"
date -d "@$(cat "$WORKDIR/rto-start")"

echo "Recovery point age in seconds:"
echo $(( $(cat "$WORKDIR/rto-start") - $(stat -c %Y "$BACKUP") ))
```

Displays the backup file's modification timestamp and the simulated incident timestamp, then calculates the age of the backup in seconds at the time the recovery timer started.

The purpose is to compare the recovery point age from this example with our project's RPO.