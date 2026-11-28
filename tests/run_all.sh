#!/bin/sh
# all suites, expects fresh seed data
set -eu
cd "$(dirname "$0")/.."
status=0
run() { printf '\n== %s\n' "$*"; "$@" || status=1; }
run python3 -m unittest discover -s tests -p 'test_*.py'
run ./tests/access.sh
run python3 tests/access_matrix.py
run python3 tests/security_catalog.py
run python3 tests/schema_integrity.py
run python3 tests/rls_scenarios.py
run python3 tests/encryption.py
run python3 tests/attack_surface.py
run python3 tests/business_actions.py
run python3 tests/cancellation.py
run python3 tests/concurrency.py
if [ "$status" -ne 0 ]; then printf '\nSome suites failed.\n' >&2; exit 1; fi
printf '\nAll suites passed.\n'
