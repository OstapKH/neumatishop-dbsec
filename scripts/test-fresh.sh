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
docker compose up --build -d --wait --wait-timeout 120
./tests/run_all.sh
