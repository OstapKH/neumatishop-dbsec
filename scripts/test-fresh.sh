#!/bin/sh
# Build a disposable instance in its own Compose project and volume, run all
# tests, then remove that project. The normal `make up` project is untouched.
set -eu
cd "$(dirname "$0")/.."
./scripts/setup.sh >/dev/null
COMPOSE_PROJECT_NAME=${TEST_PROJECT:-neumatishop-dbsec-test}
POSTGRES_PORT=${TEST_POSTGRES_PORT:-55433}
export COMPOSE_PROJECT_NAME POSTGRES_PORT
cleanup() { docker compose down -v --remove-orphans >/dev/null 2>&1 || true; }
trap cleanup EXIT INT TERM
cleanup
# The container starts detached, so a failure during initialisation would only
# appear in its log. Print it whenever anything goes wrong: a failed init script
# makes PostgreSQL exit, the restart policy starts it again, and the second
# start skips initialisation and reports healthy, which otherwise looks like a
# test failure rather than a broken instance.
show_logs() { echo '--- container log ---'; docker compose logs db 2>&1 | tail -n 120; }
docker compose up --build -d --wait --wait-timeout 120 || { show_logs; exit 1; }
./tests/run_all.sh || { show_logs; exit 1; }
