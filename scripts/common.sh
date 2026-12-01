#!/bin/sh
# Shared configuration for all project scripts.

set -eu

# Project root (the parent directory of scripts/).
# Project root, supplied by the calling script.
PROJECT_ROOT=${PROJECT_ROOT:-$(pwd)}
cd "$PROJECT_ROOT"

# Load .env if present.
if [ -f .env ]; then
    set -a
    . ./.env
    set +a
fi

# Default configuration.
POSTGRES_DB=${POSTGRES_DB:-neumatishop}
POSTGRES_USER=${POSTGRES_USER:-neumatishop_admin}
POSTGRES_PORT=${POSTGRES_PORT:-55432}

TEST_POSTGRES_PORT=${TEST_POSTGRES_PORT:-55433}
RECOVERY_POSTGRES_PORT=${RECOVERY_POSTGRES_PORT:-55434}

SECRETS_DIR=${SECRETS_DIR:-.secrets}
BACKUP_DIR=${BACKUP_DIR:-backups}

export PROJECT_ROOT
export POSTGRES_DB POSTGRES_USER POSTGRES_PORT
export TEST_POSTGRES_PORT RECOVERY_POSTGRES_PORT
export SECRETS_DIR BACKUP_DIR
