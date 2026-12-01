#!/bin/sh
set -eu

# Load shared project configuration.
PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
. "$PROJECT_ROOT/scripts/common.sh"

if [ ! -f .env ]; then cp .env.example .env; fi
mkdir -p "$SECRETS_DIR"
chmod 700 "$SECRETS_DIR"
# Administrator password and the master key of the column-encryption hierarchy.
# Both are random, local and git-ignored. The master key is mounted into the
# container (see compose.yaml) but never stored in the database: the data keys
# are kept wrapped with it, so a copy of the volume without this file is
# ciphertext only.
for secret in db_password master_key; do
    if [ ! -f "$SECRETS_DIR/$secret" ]; then
        (umask 077; openssl rand -hex 32 > "$SECRETS_DIR/$secret")
    fi
done

# Payroll key of the HR client. It encrypts the salaries and is deliberately
# NOT mounted into the container, so not even the administrator can read them.
# The demo value is fixed because the sample salaries in the repository were
# encrypted with it; a real deployment keeps this key in HR's password manager
# or a key-management service and never writes it to a repository.
if [ ! -f "$SECRETS_DIR/payroll_key" ]; then
    (umask 077; printf '%s\n' 'payroll-demo-key-2026' > "$SECRETS_DIR/payroll_key")
fi

# Local passphrase used to encrypt database backups with GPG (AES-256).
# It is randomly generated only once and preserved across subsequent setup runs,
# so existing backups remain decryptable.
# This local file is excluded from Git. In CI/CD environments, the alternative
# is to provide the BACKUP_PASSPHRASE environment variable through GitHub
# Actions Secrets, avoiding the storage of the passphrase in the repository.
if [ ! -f "$SECRETS_DIR/backup_passphrase" ]; then
    (umask 077; openssl rand -hex 32 > "$SECRETS_DIR/backup_passphrase")
fi

# The administrator password is read by the entrypoint while it still runs as
# root, so 0600 is enough for it. The master key is different: it is read by
# the PostgreSQL server process itself, which runs as the unprivileged postgres
# account inside the container, and a bind-mounted file keeps the ownership it
# has on the host. It therefore has to be readable by others, or the server
# cannot decrypt anything. On a shared machine the key would instead be owned
# by the account the database runs as, or delivered by a secrets manager.
chmod 600 "$SECRETS_DIR/db_password" "$SECRETS_DIR/payroll_key" "$SECRETS_DIR/backup_passphrase"
chmod 644 "$SECRETS_DIR/master_key"
printf '%s\n' 'Local configuration ready. Start PostgreSQL with: make up'
