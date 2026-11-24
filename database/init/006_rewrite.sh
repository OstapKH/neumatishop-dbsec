#!/bin/sh
# Runs after 005_encryption.sql, outside a transaction.
#
# Dropping a column does not erase the values already written to the heap, and
# the migration in 005 wrote the plaintext seed before replacing it. VACUUM FULL
# rewrites the three tables into new files so the old tuples are gone, and the
# checkpoint flushes the result. A migration of a live database would also have
# to discard WAL segments and backups taken before this point.
#
# No `set -e` here: the entrypoint runs this file directly when it is
# executable and sources it when it is not, and it already stops on error.
# PGHOST is cleared so psql uses the local socket of the temporary server.
PGHOST= PGHOSTADDR= psql -v ON_ERROR_STOP=1 \
    --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
VACUUM (FULL, ANALYZE) neumatishop.customer;
VACUUM (FULL, ANALYZE) neumatishop.supplier_product;
VACUUM (FULL, ANALYZE) neumatishop.employee_private;
CHECKPOINT;
SQL
