#!/bin/sh
# HR payroll client: reads and writes the encrypted salaries.
#
# The payroll key is read from .secrets/payroll_key on this machine and the
# server never stores it. Three things keep it from leaking on the way there:
#
#   * it is not a command-line argument, so it does not appear in `ps`;
#   * it reaches psql on standard input, as a psql variable, and is sent to the
#     server as a bind parameter rather than inside the statement text. A
#     failing statement is written to the server log by default
#     (log_min_error_statement = error), and that log would otherwise contain
#     the key;
#   * the connection is TLS, as pg_hba.conf allows nothing else.
#
# The client connects as the `hr` login, which may read the ciphertext in
# employee_private and call the payroll functions, nothing else.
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

# Both values are pasted into the SQL that follows, so they are checked here:
# an unchecked argument would run as the hr login.
is_id() { case "$1" in ''|*[!0-9]*) return 1 ;; *) return 0 ;; esac; }
is_amount() { case "$1" in ''|*[!0-9.]*|*.*.*|.*|*.) return 1 ;; *) return 0 ;; esac; }

if command -v psql >/dev/null 2>&1; then
    run() {
        PGPASSWORD=hr123 PGSSLMODE=require psql -X -h 127.0.0.1 -p "$port" \
            -U hr -d "$database" -v ON_ERROR_STOP=1 -f -
    }
else
    # No psql on this machine: run the same client inside the container, still
    # over TCP and TLS as the hr login. The key still travels on stdin.
    run() {
        docker compose exec -T db sh -c \
            'export PGPASSWORD=hr123 PGSSLMODE=require; exec psql -X -h 127.0.0.1 -U hr \
                -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -f -'
    }
fi

case "${1:-report}" in
report)
    # \set is handled by psql itself: the key never reaches the server as text,
    # only as the value bound to $1.
    run <<SQL
\\set key '$key'
SELECT * FROM neumatishop.payroll_report(\$1) \\bind :key \\g
SQL
    ;;
set)
    [ $# -eq 3 ] || { printf 'usage: payroll.sh set <employee_id> <salary>\n' >&2; exit 1; }
    is_id "$2" || { printf 'employee_id must be a whole number\n' >&2; exit 1; }
    is_amount "$3" || { printf 'salary must be a number, for example 3450 or 3450.00\n' >&2; exit 1; }
    run <<SQL
\\set key '$key'
SELECT neumatishop.set_salary(\$1, \$2, \$3) \\bind $2 $3 :key \\g
SELECT * FROM neumatishop.payroll_report(\$1) WHERE employee_id = $2 \\bind :key \\g
SQL
    ;;
*)
    printf 'usage: payroll.sh [report|set <employee_id> <salary>]\n' >&2; exit 1
    ;;
esac
