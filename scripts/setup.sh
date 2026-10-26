#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if [ ! -f .env ]; then cp .env.example .env; fi
mkdir -p .secrets
chmod 700 .secrets
if [ ! -f .secrets/db_password ]; then
    (umask 077; openssl rand -hex 32 > .secrets/db_password)
fi
chmod 600 .secrets/db_password
printf '%s\n' 'Local configuration ready. Start PostgreSQL with: make up'
