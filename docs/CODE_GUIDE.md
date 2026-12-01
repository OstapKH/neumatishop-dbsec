# How to read the code

![Mind map of the NeumatiShop code](code-mind-map.svg)

*This mind map helps to find the way around the code faster.*

## Encryption branch

```mermaid
mindmap
  root((NeumatiShop))
    Encryption
      database/pg_hba.conf
      compose.yaml: TLS server flags
      database/init/005_encryption.sql
      vault: master key and wrapped data keys
      Encrypted contact, cost and salary columns (same names, type bytea)
      Blind index for e-mail lookups
      Decrypting views and wrapper functions
      Payroll key held by the HR client
      Key rotation
      database/init/006_rewrite.sh
      scripts/payroll.sh
    Verify behavior
      tests/encryption.py
```

## Suggested reading order

5. **Encryption:** Read `database/pg_hba.conf` and the `command:` block of
   `compose.yaml` first: TCP connections are accepted only over TLS. Then read
   `database/init/005_encryption.sql` top to bottom. It creates the private
   `vault` schema with pgcrypto, reads the master key from the mounted secret
   `/run/secrets/master_key`, stores three data keys wrapped with it, and then
   converts `customer.email`/`phone`, `supplier_product.cost_price` and
   `employee_private.salary` to `bytea` columns holding ciphertext, keeping the
   names of the Part 1 design, and withdraws the write privileges that would
   otherwise let an old statement store plaintext in them. Business roles never touch
   `vault`: they use the wrapper functions and the two `security_invoker` views
   (`customer_contact`, `supplier_offer`). `customer.email_index` is a keyed
   hash that keeps e-mail uniqueness and lookups working on data the server
   cannot sort. Salaries use a key that only the HR client holds, so the seed
   arrives as ciphertext and `scripts/payroll.sh` supplies the key per call.
   `006_rewrite.sh` then rewrites the three tables so the migrated plaintext is
   gone from their files.
6. **Tests:** Start with `tests/access.sh`, then `tests/access_matrix.py` and
   `tests/business_actions.py`. Read `tests/concurrency.py` for coordinated
   concurrent sessions, lock waits and isolation-level examples. Run
   `make test-fresh` for a disposable instance and the complete test runner.
   `tests/encryption.py` covers the encryption layer on its own.

## Current access limitations

`SECURITY DEFINER`
functions run as the owner and bypass RLS, so each one enforces its own
customer or shop rule. Customers may still order from any shop. The encrypted
columns cannot be sorted, range-scanned or searched with `LIKE`; e-mail
supports equality through the blind index only. The administrator can read
every server-side key, so only the salaries, whose key never reaches the
server, are out of that account's reach. Do not use real personal data in this demonstration.
