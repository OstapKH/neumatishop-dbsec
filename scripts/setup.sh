#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ ! -f .env ]; then cp .env.example .env; fi
mkdir -p .secrets
chmod 700 .secrets

# Administrator password and the master key of the column-encryption hierarchy.
# Both are random, local and git-ignored. The master key is mounted into the
# container (see compose.yaml) but never stored in the database: the data keys
# are kept wrapped with it, so a copy of the volume without this file is
# ciphertext only.
for secret in db_password master_key; do
    if [ ! -f ".secrets/$secret" ]; then
        (umask 077; openssl rand -hex 32 > ".secrets/$secret")
    fi
done

# Payroll key of the HR client. It encrypts the salaries and is deliberately
# NOT mounted into the container, so not even the administrator can read them.
# The demo value is fixed because the sample salaries in the repository were
# encrypted with it; a real deployment keeps this key in HR's password manager
# or a key-management service and never writes it to a repository.
if [ ! -f .secrets/payroll_key ]; then
    (umask 077; printf '%s\n' 'payroll-demo-key-2026' > .secrets/payroll_key)
fi

# The administrator password is read by the entrypoint while it still runs as
# root, so 0600 is enough for it. The master key is different: it is read by
# the PostgreSQL server process itself, which runs as the unprivileged postgres
# account inside the container, and a bind-mounted file keeps the ownership it
# has on the host. It therefore has to be readable by others, or the server
# cannot decrypt anything. On a shared machine the key would instead be owned
# by the account the database runs as, or delivered by a secrets manager.
chmod 600 .secrets/db_password .secrets/payroll_key
chmod 644 .secrets/master_key
printf '%s\n' 'Local configuration ready. Start PostgreSQL with: make up'
