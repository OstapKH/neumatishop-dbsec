#!/bin/sh
# HR payroll client: reads and writes the encrypted salaries.
#
# The payroll key is read from .secrets/payroll_key on this machine and sent as
# a query parameter; the server never stores it. It travels inside the TLS
# session (sslmode=require), and log_statement is off, so it is not written to
# the server log. The client connects as the `hr` login, which may read the
# ciphertext in employee_private and call the two payroll functions, nothing else.
#
#   ./scripts/payroll.sh report
#   ./scripts/payroll.sh set <employee_id> <salary>
set -eu
cd "$(dirname "$0")/.."
[ -f .secrets/payroll_key ] || { printf 'No .secrets/payroll_key. Run ./scripts/setup.sh\n' >&2; exit 1; }
key=$(cat .secrets/payroll_key)
env_value() { sed -n "s/^$1=//p" .env 2>/dev/null | tail -1; }
port=$(env_value POSTGRES_PORT); port=${port:-55432}
database=$(env_value POSTGRES_DB); database=${database:-neumatishop}

if command -v psql >/dev/null 2>&1; then
    # SQL arrives on standard input, so the key is bound as a psql variable
    # instead of being pasted into the statement text.
    run() {
        PGPASSWORD=hr123 PGSSLMODE=require psql -X -h 127.0.0.1 -p "$port" \
            -U hr -d "$database" -v ON_ERROR_STOP=1 -v key="$key" -f -
    }
else
    # No psql on this machine: run the same client inside the container, still
    # over TCP and TLS as the hr login.
    run() {
        docker compose exec -T db sh -c \
            'export PGPASSWORD=hr123 PGSSLMODE=require; exec psql -X -h 127.0.0.1 -U hr \
                -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -v key="$1" -f -' \
            sh "$key"
    }
fi

case "${1:-report}" in
report)
    run <<'SQL'
SELECT * FROM neumatishop.payroll_report(:'key');
SQL
    ;;
set)
    [ $# -eq 3 ] || { printf 'usage: payroll.sh set <employee_id> <salary>\n' >&2; exit 1; }
    run <<SQL
SELECT neumatishop.set_salary($2, $3, :'key');
SELECT * FROM neumatishop.payroll_report(:'key') WHERE employee_id = $2;
SQL
    ;;
*)
    printf 'usage: payroll.sh [report|set <employee_id> <salary>]\n' >&2; exit 1
    ;;
esac
