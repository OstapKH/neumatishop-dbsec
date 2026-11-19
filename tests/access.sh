#!/bin/sh
# quick demo checks, read-only
set -eu
query() {
  docker compose exec -T db sh -c 'export PGPASSWORD="${1}123"; exec psql -X -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" -Atq -v ON_ERROR_STOP=1 -c "$2"' sh "$1" "$2"
}
expect() {
  actual=$(query "$1" "$2")
  if [ "$actual" != "$3" ]; then printf 'FAIL: %s: expected %s, got %s\n' "$4" "$3" "$actual" >&2; exit 1; fi
  printf 'PASS: %s\n' "$4"
}
expect alice 'SELECT count(*) FROM neumatishop.sales_order WHERE customer_id = 2' 0 'Alice cannot see Bob'\''s orders'
expect alice 'SELECT count(*) FROM neumatishop.sales_order' 2 'Alice sees her own orders'
expect alice 'SELECT count(*) FROM neumatishop.customer' 1 'Alice sees only her customer record'
expect bob 'SELECT count(*) FROM neumatishop.sales_order WHERE customer_id = 2' 1 'Bob sees his order'
expect sales_central 'SELECT count(*) FROM neumatishop.sales_order WHERE shop_id = 2' 0 'Central sales cannot see North orders'
expect sales_north 'SELECT count(*) FROM neumatishop.sales_order WHERE shop_id = 2' 14 'North sales sees North orders'
expect inventory 'SELECT count(*) FROM neumatishop.stock WHERE shop_id = 2' 0 'Inventory cannot see North stock'
expect inventory 'SELECT count(*) FROM neumatishop.stock WHERE shop_id = 1' 26 'Inventory sees Central stock'
expect manager 'SELECT count(*) FROM neumatishop.employee WHERE shop_id = 2' 0 'Shop manager cannot see North staff'
expect manager "SELECT has_column_privilege(current_user, 'neumatishop.product', 'price', 'UPDATE')" f 'Shop manager cannot change prices'
expect higher_manager "SELECT has_column_privilege(current_user, 'neumatishop.product', 'price', 'UPDATE')" t 'Higher manager can change prices'
expect higher_manager 'SELECT count(*) FROM neumatishop.employee WHERE shop_id = 2' 3 'Higher manager sees staff company-wide'
expect higher_manager "SELECT has_table_privilege(current_user, 'neumatishop.employee_private', 'SELECT')" f 'Higher manager cannot read salaries'
printf 'Access checks passed.\n'
