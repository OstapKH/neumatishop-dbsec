#!/usr/bin/env python3
"""Encryption (project brief, Section 6): TLS in transit, column encryption at
rest, who may decrypt what, integrity and key management. Needs a fresh
instance; every write is rolled back.
"""
import re

from harness import GROUPS, USERS, Suite, as_admin, as_login, in_container

s = Suite('encryption')
DENIED = re.compile(r'permission denied|must be owner|must be superuser', re.I)
PAYROLL_KEY = 'payroll-demo-key-2026'   # demo value, see .secrets/payroll_key
WRONG_KEY = 'not-the-payroll-key'


def admin(sql, expected, label):
    p = as_admin(f'SET search_path = neumatishop, pg_catalog; BEGIN; {sql}; ROLLBACK;')
    s.check(label, (p.returncode, p.stdout.strip()), (0, str(expected)))
    if p.returncode:
        s.errors.append(f'{label}: {p.stderr.strip()}')


def login(user, sql, expected, label):
    p = as_login(user, sql)
    s.check(f'{user}: {label}', (p.returncode, p.stdout.strip()), (0, str(expected)))
    if p.returncode:
        s.errors.append(f'{user}: {label}: {p.stderr.strip()}')


def denied(user, sql, label):
    p = as_login(user, f'BEGIN; {sql}; ROLLBACK;')
    s.check(f'{user}: {label} is denied', bool(p.returncode and DENIED.search(p.stderr)), True)
    if p.returncode and not DENIED.search(p.stderr):
        s.errors.append(f'{user}: {label}: unexpected error: {p.stderr.strip()}')


def fails(user, sql, message, label):
    p = as_login(user, f'BEGIN; {sql}; ROLLBACK;')
    s.check(f'{user}: {label}', bool(p.returncode and message.lower() in p.stderr.lower()), True)
    if p.returncode == 0 or message.lower() not in p.stderr.lower():
        s.errors.append(f'{user}: {label}: stderr was {p.stderr.strip()!r}')


# ---------------------------------------------------------------------------
# 1. Encryption in transit
# ---------------------------------------------------------------------------
for user in USERS + ['hr']:
    login(user, "SELECT ssl FROM pg_catalog.pg_stat_ssl WHERE pid = pg_backend_pid()",
          't', 'connects over TLS')
    login(user, """SELECT version IN ('TLSv1.2', 'TLSv1.3') AND bits >= 128
                   FROM pg_catalog.pg_stat_ssl WHERE pid = pg_backend_pid()""",
          't', 'TLS version and key length are current')
    p = in_container('export PGPASSWORD="${1}123" PGSSLMODE=disable; '
                     'exec psql -X -w -h 127.0.0.1 -U "$1" -d "$POSTGRES_DB" -Atqc "SELECT 1"', user)
    s.check(f'{user}: an unencrypted connection is refused', p.returncode != 0, True)
    s.check(f'{user}: refused because no rule matches an unencrypted connection',
            'no pg_hba.conf entry' in p.stderr and 'no encryption' in p.stderr, True)

p = in_container('export PGPASSWORD="$(cat /run/secrets/db_password)" PGSSLMODE=disable; '
                 'exec psql -X -w -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Atqc "SELECT 1"')
s.check('the administrator is refused over TCP without TLS as well', p.returncode != 0, True)
admin("SELECT current_setting('ssl')", 'on', 'the server has TLS enabled')

# ---------------------------------------------------------------------------
# 2. What is actually stored
# ---------------------------------------------------------------------------
# No plaintext left in the encrypted columns, and the values are OpenPGP
# messages (0xc3 = symmetric-key encrypted session key packet).
# The value never appears inside its own ciphertext.
admin("""SELECT count(*) FROM customer
         WHERE strpos(encode(email, 'escape'), vault.open_contact(email)) > 0
            OR strpos(encode(email, 'escape'),
                      split_part(vault.open_contact(email), '@', 1)) > 0""",
      0, 'no readable e-mail is left in the customer table')
admin("""SELECT count(*) FROM customer WHERE phone IS NOT NULL
           AND strpos(encode(phone, 'escape'), vault.open_contact(phone)) > 0""",
      0, 'no readable telephone number is left in the customer table')
admin("SELECT count(*) FROM customer WHERE get_byte(email, 0) <> 195", 0,
      'every stored e-mail is an OpenPGP message')
admin("SELECT count(*) FROM supplier_product WHERE get_byte(cost_price, 0) <> 195", 0,
      'every stored cost price is an OpenPGP message')
admin("SELECT count(*) FROM employee_private WHERE get_byte(salary, 0) <> 195", 0,
      'every stored salary is an OpenPGP message')
admin("""SELECT count(*) FROM supplier_product sp JOIN product p USING (product_id)
         WHERE strpos(encode(sp.cost_price, 'escape'), round(p.price * 0.72, 2)::text) > 0""",
      0, 'no cost price is readable in the supplier table')
# The columns keep their names from the design; the type is what changed,
# and nothing in the database holds the plaintext any more.
admin("""SELECT count(*) FROM pg_catalog.pg_attribute a
         WHERE (a.attrelid, a.attname) IN (
                   ('neumatishop.customer'::regclass, 'email'),
                   ('neumatishop.customer'::regclass, 'phone'),
                   ('neumatishop.customer'::regclass, 'email_index'),
                   ('neumatishop.supplier_product'::regclass, 'cost_price'),
                   ('neumatishop.employee_private'::regclass, 'salary'))
           AND NOT a.attisdropped AND format_type(a.atttypid, a.atttypmod) <> 'bytea'""",
      0, 'every encrypted column is stored as bytea, in the design\'s own column')
# Keeping the names means an old statement stays valid SQL, so the write
# privileges that allowed it had to go: nobody can put a value of their own
# choosing into these columns any more.
for role in GROUPS:
    admin(f"""SELECT count(*) FROM pg_catalog.pg_attribute a
             WHERE a.attrelid = 'neumatishop.customer'::regclass
               AND a.attname IN ('email', 'phone', 'email_index')
               AND pg_catalog.has_column_privilege('{role}', a.attrelid, a.attname, 'UPDATE,INSERT')""",
          0, f'{role} cannot write the encrypted contact columns directly')

# Randomised encryption, deterministic blind index.
admin("SELECT vault.seal_contact('same@example.test') = vault.seal_contact('same@example.test')",
      'f', 'encrypting the same value twice gives different ciphertext')
admin("SELECT vault.contact_index('same@example.test') = vault.contact_index('SAME@Example.test ')",
      't', 'the blind index is deterministic and normalised')
admin("SELECT vault.contact_index('a@example.test') = vault.contact_index('b@example.test')",
      'f', 'different values get different blind indexes')
admin("SELECT length(vault.contact_index('a@example.test'))", 32, 'the blind index is a full HMAC-SHA256')
admin("""SELECT count(DISTINCT length(email)) > 1 FROM customer""", 't',
      'ciphertext length still follows the value length, which is why it holds no name')

# ---------------------------------------------------------------------------
# 3. Who may decrypt
# ---------------------------------------------------------------------------
login('alice', "SELECT email || ' / ' || coalesce(phone, '-') FROM neumatishop.customer_contact",
      'alice@example.test / -', 'reads own contact details through the view')
login('alice', "SELECT count(*) FROM neumatishop.customer_contact", 1,
      'the view shows only the rows row-level security allows')
login('bob', "SELECT email FROM neumatishop.customer_contact", 'bob@example.test',
      'each customer sees their own address')

visible = as_admin("""SELECT count(DISTINCT c.customer_id) FROM neumatishop.customer c
    WHERE c.customer_id IN (SELECT customer_id FROM neumatishop.sales_order WHERE shop_id = 1)""")
login('sales_central', "SELECT count(*) FROM neumatishop.customer_contact",
      visible.stdout.strip(), 'sales staff decrypt the contacts of their own shop only')
login('sales_central', """SELECT count(*) FROM neumatishop.customer_contact
                          WHERE email IS NULL OR email = ''""",
      0, 'every row sales staff may see decrypts correctly')

offers = as_admin("SELECT count(*) FROM neumatishop.supplier_product")
login('inventory', "SELECT count(*) FROM neumatishop.supplier_offer", offers.stdout.strip(),
      'inventory staff decrypt every supplier offer')
login('inventory', """SELECT cost_price FROM neumatishop.supplier_offer
                      WHERE supplier_id = 1 AND product_id = 1""",
      '65.00', 'a decrypted cost price matches the seeded value')

# Inventory may write cost prices, but only as ciphertext from encrypt_cost:
# plaintext, junk bytes or another key's ciphertext would break supplier_offer.
login('inventory', """BEGIN;
    UPDATE neumatishop.supplier_product SET cost_price = neumatishop.encrypt_cost(70)
     WHERE supplier_id = 1 AND product_id = 1;
    SELECT cost_price FROM neumatishop.supplier_offer WHERE supplier_id = 1 AND product_id = 1;
    ROLLBACK;""", '70.00', 'updating a cost price through encrypt_cost')
contact_ct = as_admin("SELECT encode(email, 'hex') FROM neumatishop.customer LIMIT 1").stdout.strip()
for value, what in (("convert_to('-5', 'UTF8')", 'a plaintext cost price'),
                    ("'\\xdeadbeef'::bytea", 'arbitrary bytes as a cost price'),
                    (f"decode('{contact_ct}', 'hex')", 'ciphertext under another key')):
    fails('inventory', f"""UPDATE neumatishop.supplier_product SET cost_price = {value}
                           WHERE supplier_id = 1 AND product_id = 1""",
          'must be written with neumatishop.encrypt_cost', f'storing {what} is refused')
fails('inventory', """INSERT INTO neumatishop.supplier_product
                      SELECT 1, product_id, convert_to('12', 'UTF8') FROM neumatishop.product
                      WHERE product_id NOT IN (SELECT product_id FROM neumatishop.supplier_product
                                               WHERE supplier_id = 1) LIMIT 1""",
      'must be written with neumatishop.encrypt_cost', 'inserting a plaintext cost price is refused')

# Separate keys per purpose: a wrapper only opens its own class of data.
denied('inventory', "SELECT neumatishop.decrypt_contact(customer_id, email) FROM neumatishop.customer",
       'decrypting customer contacts')
denied('alice', "SELECT neumatishop.decrypt_cost(supplier_id, product_id, cost_price) FROM neumatishop.supplier_product",
       'decrypting cost prices')
for user in ('manager', 'higher_manager'):
    denied(user, "SELECT neumatishop.decrypt_contact(1, '\\x00'::bytea)", 'decrypting contacts')
    denied(user, "SELECT neumatishop.decrypt_cost(1, 1, '\\x00'::bytea)", 'decrypting cost prices')
    denied(user, "SELECT * FROM neumatishop.customer_contact", 'reading the contact view')
    denied(user, "SELECT * FROM neumatishop.supplier_offer", 'reading the offer view')

# The key store itself is out of reach for everyone but the administrator.
for user in USERS + ['hr']:
    denied(user, "SELECT vault.dek('contact')", 'reading a data key')
    denied(user, "SELECT vault.master_key()", 'reading the master key')
    denied(user, "SELECT * FROM vault.data_key", 'reading the key store')
    denied(user, "SELECT vault.pgp_sym_decrypt('\\x00'::bytea, 'x')", 'calling pgcrypto directly')
    denied(user, "SELECT vault.rotate_data_key('contact')", 'rotating a data key')

# Customers cannot write ciphertext of their own choosing.
for user in ('alice', 'bob'):
    denied(user, "UPDATE neumatishop.customer SET email = email", 'writing the raw ciphertext')
    denied(user, "UPDATE neumatishop.customer SET email_index = email_index", 'writing the blind index')

# ---------------------------------------------------------------------------
# 4. Changing encrypted contact details
# ---------------------------------------------------------------------------
login('alice', """BEGIN; SELECT neumatishop.update_my_contact('alice.new@example.test', '+352 1');
                  SELECT email || ',' || phone FROM neumatishop.customer_contact; ROLLBACK;""",
      'alice.new@example.test,+352 1', 'changes own contact details through the function')
admin("""SET SESSION AUTHORIZATION alice;
         SELECT neumatishop.update_my_contact('alice.new@example.test', NULL);
         RESET SESSION AUTHORIZATION;
         SELECT count(*) FROM customer
         WHERE email_index = vault.contact_index('alice.new@example.test')""",
      1, 'the blind index follows the new value automatically')
# The refusal must not confirm that an account already holds the address.
fails('alice', "SELECT neumatishop.update_my_contact('bob@example.test', NULL)",
      'cannot be used', 'cannot take over another customer address')
fails('alice', "SELECT neumatishop.update_my_contact('BOB@Example.test', NULL)",
      'cannot be used', 'cannot take it over by changing the capitals either')
p = as_login('alice', "SELECT neumatishop.update_my_contact('bob@example.test', NULL)")
s.check('alice: the refusal names neither the address nor the constraint',
        'bob@example.test' not in p.stderr and 'duplicate key' not in p.stderr.lower(), True)
fails('alice', "SELECT neumatishop.update_my_contact('not-an-address', NULL)",
      'not a valid e-mail', 'rejects a malformed address')
fails('alice', "SELECT neumatishop.update_my_contact('', NULL)",
      'e-mail address is required', 'rejects an empty address')
# Computing a blind index is itself a small oracle against a leaked table, so
# only the staff who look customers up may do it.
denied('alice', "SELECT neumatishop.email_index('bob@example.test')", 'computing a blind index')
login('sales_central', "SELECT customer_id FROM neumatishop.customer WHERE email_index = neumatishop.email_index('alice@example.test')",
      1, 'finds a customer of its own shop through the blind index')
# A customer of no interest to the north shop stays invisible to it, however
# the lookup is phrased: the index is a filter, not a way around the policies.
hidden = as_admin("""SELECT c.customer_id || ' ' || vault.open_contact(c.email)
    FROM neumatishop.customer c
    WHERE NOT EXISTS (SELECT 1 FROM neumatishop.sales_order o
                      WHERE o.customer_id = c.customer_id
                        AND o.shop_id = (SELECT shop_id FROM neumatishop.employee
                                         WHERE login_role = 'sales_north'))
    ORDER BY c.customer_id LIMIT 1""").stdout.split()
login('sales_north', f"SELECT count(*) FROM neumatishop.customer WHERE email_index = neumatishop.email_index('{hidden[1]}')",
      0, 'the blind index does not reach past row-level security')
login('sales_north', f"SELECT count(*) FROM neumatishop.customer WHERE customer_id = {hidden[0]}",
      0, 'and that customer is indeed invisible to it')

# An unmapped login gets nothing, as in Section 4.
setup = ("CREATE ROLE enc_unlinked LOGIN; "
         "GRANT customer_role TO enc_unlinked WITH INHERIT TRUE, SET FALSE;")
p = as_admin(f"""SET search_path = neumatishop, pg_catalog; BEGIN; {setup}
    SET SESSION AUTHORIZATION enc_unlinked;
    SELECT count(*) FROM customer_contact;
    SELECT update_my_contact('x@example.test', NULL);
    ROLLBACK;""")
s.check('a customer login without a record sees no contact and cannot write one',
        (p.returncode != 0, 'No customer account is linked' in p.stderr), (True, True))

# ---------------------------------------------------------------------------
# 5. Payroll: the key is held by the client, not by the server
# ---------------------------------------------------------------------------
admin("SELECT count(*) FROM vault.data_key WHERE label LIKE '%salar%' OR label LIKE '%payroll%'",
      0, 'there is no server-side key for salaries')
admin("""SELECT count(*) FROM pg_catalog.pg_proc p
         WHERE p.pronamespace = 'vault'::regnamespace AND p.proname = 'open_salary'
           AND p.pronargs = 1""",
      0, 'there is no way to decrypt a salary without passing a key')

login('hr', f"SELECT count(*) FROM neumatishop.payroll_report('{PAYROLL_KEY}')", 17,
      'reads the payroll with the key the HR client holds')
login('hr', f"SELECT salary FROM neumatishop.payroll_report('{PAYROLL_KEY}') WHERE employee_id = 1",
      '3500.00', 'a decrypted salary matches the value HR encrypted')
login('hr', "SELECT count(*) FROM neumatishop.employee_private", 17,
      'sees the ciphertext rows')
fails('hr', f"SELECT * FROM neumatishop.payroll_report('{WRONG_KEY}')",
      'wrong payroll key', 'a wrong key decrypts nothing')
fails('hr', "SELECT * FROM neumatishop.payroll_report('')",
      'payroll key is required', 'an empty key is refused')
login('hr', f"""BEGIN; SELECT neumatishop.set_salary(1, 4000, '{PAYROLL_KEY}');
                SELECT salary FROM neumatishop.payroll_report('{PAYROLL_KEY}') WHERE employee_id = 1;
                ROLLBACK;""",
      '4000.00', 'writes a new salary with the same key')
fails('hr', f"SELECT neumatishop.set_salary(1, 4000, '{WRONG_KEY}')",
      'wrong payroll key', 'cannot overwrite a salary with a key it cannot read')
fails('hr', f"SELECT neumatishop.set_salary(1, -1, '{PAYROLL_KEY}')",
      'non-negative', 'the amount rule that the CHECK constraint used to enforce still applies')
login('hr', f"""BEGIN; SELECT neumatishop.rotate_payroll_key('{PAYROLL_KEY}', 'next-payroll-key');
                SELECT salary FROM neumatishop.payroll_report('next-payroll-key') WHERE employee_id = 1;
                ROLLBACK;""",
      '17\n3500.00', 'rotates the payroll key by re-encrypting every salary')
fails('hr', f"SELECT neumatishop.rotate_payroll_key('{WRONG_KEY}', 'next-payroll-key')",
      'wrong payroll key', 'cannot rotate without the current key')
fails('hr', f"SELECT neumatishop.rotate_payroll_key('{PAYROLL_KEY}', '{PAYROLL_KEY}')",
      'must differ', 'rotating to the same key is refused')
denied('hr', "SELECT * FROM neumatishop.customer", 'reading customers')
denied('hr', "SELECT * FROM neumatishop.sales_order", 'reading orders')
denied('hr', "SELECT * FROM neumatishop.stock", 'reading stock')

# Nobody else gets near the payroll, with or without the key.
for user in USERS:
    denied(user, f"SELECT * FROM neumatishop.payroll_report('{PAYROLL_KEY}')", 'reading the payroll')
    denied(user, f"SELECT neumatishop.set_salary(1, 1, '{PAYROLL_KEY}')", 'writing a salary')
    denied(user, "SELECT * FROM neumatishop.employee_private", 'reading salary ciphertext')

# ---------------------------------------------------------------------------
# 6. Integrity
# ---------------------------------------------------------------------------
# OpenPGP carries an integrity check, so a modified value cannot be decrypted
# into something else: it is refused.
p = as_admin("""SET search_path = neumatishop, pg_catalog; BEGIN;
    SELECT vault.open_contact(set_byte(email, 40, get_byte(email, 40) # 1))
    FROM customer WHERE customer_id = 1; ROLLBACK;""")
s.check('a tampered e-mail ciphertext is refused, not decrypted into something else',
        bool(p.returncode and 'Wrong key or corrupt data' in p.stderr), True)
p = as_admin("""SET search_path = neumatishop, pg_catalog; BEGIN;
    SELECT vault.open_cost(set_byte(cost_price, 30, get_byte(cost_price, 30) # 255))
    FROM supplier_product LIMIT 1; ROLLBACK;""")
s.check('a tampered cost price is refused', 'Wrong key or corrupt data' in p.stderr, True)
p = as_admin(f"""SET search_path = neumatishop, pg_catalog; BEGIN;
    SELECT vault.open_salary(set_byte(salary, 35, get_byte(salary, 35) # 1), '{PAYROLL_KEY}')
    FROM employee_private WHERE employee_id = 1; ROLLBACK;""")
s.check('a tampered salary is refused even with the right key',
        bool(p.returncode and 'not intact' in p.stderr), True)
login('hr', f"SELECT count(DISTINCT salary) > 1 FROM neumatishop.payroll_report('{PAYROLL_KEY}')",
      't', 'the untouched payroll still decrypts to distinct amounts')
admin("SELECT current_setting('data_checksums')", 'on',
      'data checksums are on, so corruption of the files is detected (fresh volume)')

# ---------------------------------------------------------------------------
# 7. Key management
# ---------------------------------------------------------------------------
admin("SELECT string_agg(label, ',' ORDER BY label) FROM vault.data_key", 'contact,cost,index',
      'one data key per purpose')
admin("SELECT count(DISTINCT wrapped_key) FROM vault.data_key", 3, 'the data keys differ')
admin("SELECT count(*) FROM vault.data_key WHERE get_byte(wrapped_key, 0) <> 195", 0,
      'the data keys are stored wrapped with the master key')
admin("SELECT count(DISTINCT vault.dek(label)) FROM vault.data_key", 3,
      'each wrapped key unwraps to a different data key')
admin("""SELECT left('/run/secrets/master_key', length(current_setting('data_directory')))
         <> current_setting('data_directory')""",
      't', 'the master key is stored outside the data directory')
admin("SELECT length(vault.master_key()) >= 32", 't', 'the master key is long enough')

# Rotating a data key re-encrypts the data and keeps it readable.
admin("""CREATE TEMP TABLE before AS SELECT customer_id, email, email_index FROM customer;
         SELECT vault.rotate_data_key('contact');
         SELECT count(*) FROM customer c JOIN before b USING (customer_id)
         WHERE c.email = b.email""",
      '62\n0', 'rotating the contact key re-encrypts every row')
admin("""CREATE TEMP TABLE before AS SELECT customer_id, email_index FROM customer;
         SELECT vault.rotate_data_key('contact') IS NOT NULL;
         SELECT count(*) FROM customer c JOIN before b USING (customer_id)
         WHERE c.email_index <> b.email_index;
         SELECT vault.open_contact(email) FROM customer WHERE customer_id = 1""",
      't\n0\nalice@example.test',
      'rotating the contact key leaves the blind index and the plaintext unchanged')
admin("""CREATE TEMP TABLE before AS SELECT customer_id, email_index FROM customer;
         SELECT vault.rotate_data_key('index') IS NOT NULL;
         SELECT count(*) FROM customer c JOIN before b USING (customer_id)
         WHERE c.email_index = b.email_index;
         SELECT count(*) FROM customer WHERE email_index = vault.contact_index('alice@example.test')""",
      't\n0\n1', 'rotating the index key rebuilds every blind index and lookups keep working')
admin("""SELECT vault.rotate_data_key('cost') IS NOT NULL;
         SELECT cost_price FROM neumatishop.supplier_offer WHERE supplier_id = 1 AND product_id = 1""",
      't\n65.00', 'rotating the cost key keeps the cost prices readable')
p = as_admin("SET search_path = neumatishop, pg_catalog; BEGIN; SELECT vault.rotate_data_key('nope'); ROLLBACK;")
s.check('rotating an unknown data key is refused', 'Unknown data key' in p.stderr, True)

# Rotating the master key only rewraps the data keys; the columns are untouched.
admin("""CREATE TEMP TABLE before AS SELECT customer_id, email FROM customer;
         SELECT vault.rewrap_data_keys(vault.master_key());
         SELECT count(*) FROM customer c JOIN before b USING (customer_id)
         WHERE c.email <> b.email;
         SELECT vault.open_contact(email) FROM customer WHERE customer_id = 1""",
      '3\n0\nalice@example.test',
      'rewrapping the data keys leaves the encrypted columns alone')
p = as_admin("SET search_path = neumatishop, pg_catalog; BEGIN; SELECT vault.rewrap_data_keys('wrong-master'); ROLLBACK;")
s.check('rewrapping with the wrong previous master key fails',
        bool(p.returncode and 'Wrong key or corrupt data' in p.stderr), True)

# ---------------------------------------------------------------------------
# 8. Key material in transit and in the logs
# ---------------------------------------------------------------------------
admin("SELECT current_setting('log_statement')", 'none',
      'statements are not logged, so a client-supplied payroll key is not written to disk')
login('hr', """SELECT count(*) FROM pg_catalog.pg_stat_activity
               WHERE pid <> pg_backend_pid() AND query NOT IN ('<insufficient privilege>', '')""",
      0, 'cannot read the queries, and therefore the keys, of other sessions')
for group in GROUPS + ['payroll_role']:
    admin(f"SELECT pg_catalog.pg_has_role('{group}', 'pg_read_server_files', 'MEMBER')", 'f',
          f'{group} cannot read server files such as the master key')

s.finish()
