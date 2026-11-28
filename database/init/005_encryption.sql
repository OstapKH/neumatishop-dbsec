-- Encryption layer (project brief, Section 6).
--
-- Three mechanisms, each for a different threat:
--   1. TLS for every TCP connection: configured outside SQL, in
--      database/pg_hba.conf and the server flags in compose.yaml.
--   2. Column encryption with a server-side key hierarchy: pgcrypto, a master
--      key in a file outside the data directory, and per-purpose data keys
--      wrapped with it. Protects a stolen volume, base backup or dump.
--   3. Column encryption with a client-held key: salaries. The key never
--      reaches the server, so not even the administrator can read them.
--
-- The layer is additive: 001-004 are unchanged. This file migrates the three
-- affected columns, so a fresh volume writes the plaintext only inside this
-- transaction; 006_rewrite.sh then rewrites the heap files.
\set ON_ERROR_STOP on
BEGIN;
SET search_path = neumatishop, pg_catalog;

-- ---------------------------------------------------------------------------
-- 1. Key store
-- ---------------------------------------------------------------------------
-- pgcrypto lives in its own schema. No business role gets USAGE on it, and the
-- default EXECUTE for PUBLIC is revoked at the end of this file, so the
-- primitives are reachable only through the wrappers defined below.
CREATE SCHEMA vault;
CREATE EXTENSION pgcrypto WITH SCHEMA vault;

COMMENT ON SCHEMA vault IS
    'Key store and encryption primitives. Administrator only; business roles '
    'reach it through the SECURITY DEFINER wrappers in schema neumatishop.';

-- Uniform OpenPGP parameters. compress-algo=0 is deliberate: compressing
-- before encrypting makes the ciphertext length depend on the plaintext.
CREATE FUNCTION vault.cipher_options() RETURNS text
LANGUAGE sql IMMUTABLE
AS $$ SELECT 'cipher-algo=aes256, compress-algo=0, s2k-mode=3, s2k-digest-algo=sha512' $$;

-- Master key (key-encryption key). It is read from a file that is mounted as a
-- Docker secret and lives outside PGDATA, so it is not part of the data volume,
-- of a base backup or of a dump. The path is fixed here on purpose: a session
-- setting would be client-controlled and could point the read somewhere else.
CREATE FUNCTION vault.master_key() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog
AS $$
    SELECT nullif(btrim(pg_catalog.convert_from(
        pg_catalog.pg_read_binary_file('/run/secrets/master_key'), 'UTF8'),
        E' \t\r\n'), '')
$$;

-- Data-encryption keys, stored wrapped with the master key (envelope
-- encryption). Rotating the master key only rewraps these rows; rotating a
-- data key re-encrypts the columns that use it.
--   contact  customer e-mail and telephone number
--   cost     supplier cost prices
--   index    HMAC key of the e-mail blind index
CREATE TABLE vault.data_key (
    label text PRIMARY KEY CHECK (label IN ('contact', 'cost', 'index')),
    wrapped_key bytea NOT NULL,
    algorithm text NOT NULL DEFAULT 'aes256',
    created_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    rotated_at timestamptz
);

DO $$
BEGIN
    IF vault.master_key() IS NULL THEN
        RAISE EXCEPTION 'The master key file /run/secrets/master_key is missing or empty. '
                        'Run scripts/setup.sh and start the service again.';
    END IF;
END $$;

INSERT INTO vault.data_key (label, wrapped_key)
SELECT label,
       vault.pgp_sym_encrypt(encode(vault.gen_random_bytes(32), 'hex'),
                             vault.master_key(), vault.cipher_options())
FROM unnest(ARRAY['contact', 'cost', 'index']) AS label;

-- Callers wrap this in a scalar subquery, (SELECT vault.dek('...')), so the
-- planner evaluates it once per query (an InitPlan) instead of once per row.
-- Unwrapping runs the iterated string-to-key derivation, which is the
-- expensive part: on the sample data this is the difference between about
-- 1 ms and about 50 ms for the 62 customer rows.
CREATE FUNCTION vault.dek(p_label text) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
    SELECT vault.pgp_sym_decrypt(wrapped_key, vault.master_key())
    FROM vault.data_key WHERE label = p_label
$$;

-- ---------------------------------------------------------------------------
-- 2. Encryption primitives, one pair per purpose
-- ---------------------------------------------------------------------------
-- Separate keys per purpose: a role that may decrypt cost prices cannot
-- decrypt customer contacts with the same wrapper.
CREATE FUNCTION vault.seal_contact(p_value text) RETURNS bytea
LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
    SELECT CASE WHEN nullif(btrim(p_value), '') IS NULL THEN NULL
                ELSE vault.pgp_sym_encrypt(btrim(p_value), (SELECT vault.dek('contact')),
                                           vault.cipher_options()) END
$$;

CREATE FUNCTION vault.open_contact(p_value bytea) RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
    SELECT CASE WHEN p_value IS NULL THEN NULL
                ELSE vault.pgp_sym_decrypt(p_value, (SELECT vault.dek('contact'))) END
$$;

-- Blind index: deterministic HMAC-SHA256 of the normalised value. It supports
-- equality lookups and a UNIQUE constraint on data we cannot read, and leaks
-- only equality, never order or content. Normalising to lower case makes
-- e-mail uniqueness case-insensitive, which the plaintext column was not.
CREATE FUNCTION vault.contact_index(p_value text) RETURNS bytea
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
    SELECT CASE WHEN nullif(btrim(p_value), '') IS NULL THEN NULL
                ELSE vault.hmac(lower(btrim(p_value)), (SELECT vault.dek('index')), 'sha256') END
$$;

-- A CHECK constraint cannot inspect ciphertext, so the value rule that the
-- plaintext column carried moves into the function that writes it.
CREATE FUNCTION vault.seal_cost(p_value numeric) RETURNS bytea
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
BEGIN
    IF p_value IS NULL THEN
        RAISE EXCEPTION 'A cost price is required';
    END IF;
    IF p_value < 0 THEN
        RAISE EXCEPTION 'A cost price cannot be negative';
    END IF;
    RETURN vault.pgp_sym_encrypt(round(p_value, 2)::text, (SELECT vault.dek('cost')),
                                 vault.cipher_options());
END $$;

CREATE FUNCTION vault.open_cost(p_value bytea) RETURNS numeric
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
    SELECT CASE WHEN p_value IS NULL THEN NULL
                ELSE vault.pgp_sym_decrypt(p_value, (SELECT vault.dek('cost')))::numeric END
$$;

-- Salaries use a key that the caller supplies and the server never stores.
-- There is no vault.data_key row for it and no file to read.
CREATE FUNCTION vault.seal_salary(p_value numeric, p_key text) RETURNS bytea
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
BEGIN
    IF nullif(btrim(coalesce(p_key, '')), '') IS NULL THEN
        RAISE EXCEPTION 'The payroll key is required';
    END IF;
    IF p_value IS NULL OR p_value < 0 THEN
        RAISE EXCEPTION 'A salary must be a non-negative amount';
    END IF;
    RETURN vault.pgp_sym_encrypt(round(p_value, 2)::text, p_key, vault.cipher_options());
END $$;

-- Wrong key and tampered ciphertext are reported the same way: pgp_sym_decrypt
-- verifies the OpenPGP integrity check (MDC) before returning anything.
CREATE FUNCTION vault.open_salary(p_value bytea, p_key text) RETURNS numeric
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
BEGIN
    IF nullif(btrim(coalesce(p_key, '')), '') IS NULL THEN
        RAISE EXCEPTION 'The payroll key is required';
    END IF;
    IF p_value IS NULL THEN
        RETURN NULL;
    END IF;
    BEGIN
        RETURN vault.pgp_sym_decrypt(p_value, p_key)::numeric;
    EXCEPTION WHEN others THEN
        RAISE EXCEPTION 'Wrong payroll key, or the stored value is not intact';
    END;
END $$;

-- ---------------------------------------------------------------------------
-- 3. Customer contact data: Confidential (personal)
-- ---------------------------------------------------------------------------
-- The columns keep the names they have in the design of Part 1; what changes
-- is their type, from text to bytea, because a ciphertext is not text. The
-- blind index is derived from the address before the column is converted.
--
-- UNIQUE moves with it: a randomised ciphertext is different every time, so a
-- unique index on the encrypted column would enforce nothing. Uniqueness of an
-- address is enforced on the blind index instead.
ALTER TABLE customer DROP CONSTRAINT customer_email_key;

ALTER TABLE customer ADD COLUMN email_index bytea;
UPDATE customer SET email_index = vault.contact_index(email);

ALTER TABLE customer
    ALTER COLUMN email TYPE bytea USING vault.seal_contact(email),
    ALTER COLUMN phone TYPE bytea USING vault.seal_contact(phone),
    ALTER COLUMN email_index SET NOT NULL,
    ADD CONSTRAINT customer_email_index_key UNIQUE (email_index);

COMMENT ON COLUMN customer.email IS 'AES-256 ciphertext under data key "contact" (was text until Section 6).';
COMMENT ON COLUMN customer.email_index IS 'HMAC-SHA256 blind index: equality lookups and uniqueness.';
COMMENT ON COLUMN customer.phone IS 'AES-256 ciphertext under data key "contact"; NULL when unknown.';

-- Keeping the original names has one hazard: a statement written for the old
-- schema, such as UPDATE customer SET email = 'a@example.test', is still valid
-- SQL against a bytea column and would store the address in clear. So the
-- column grants that allowed it are withdrawn here. From now on the only write
-- path is update_my_contact below, which encrypts the value itself.
REVOKE UPDATE (email, phone) ON customer FROM customer_role;

-- The blind index can never drift from the ciphertext: it is always derived
-- from the value actually stored, whoever writes the row.
CREATE FUNCTION vault.customer_index_sync() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
BEGIN
    NEW.email_index := vault.contact_index(vault.open_contact(NEW.email));
    RETURN NEW;
END $$;

CREATE TRIGGER customer_email_index
    BEFORE INSERT OR UPDATE OF email ON customer
    FOR EACH ROW EXECUTE FUNCTION vault.customer_index_sync();

-- ---------------------------------------------------------------------------
-- 4. Supplier cost prices: Confidential (business)
-- ---------------------------------------------------------------------------
-- The CHECK constraint goes: it cannot inspect ciphertext. The rule it carried
-- moves into vault.seal_cost, which is the only way to write the column.
ALTER TABLE supplier_product DROP CONSTRAINT supplier_product_cost_price_check;
ALTER TABLE supplier_product
    ALTER COLUMN cost_price TYPE bytea USING vault.seal_cost(cost_price);
COMMENT ON COLUMN supplier_product.cost_price IS 'AES-256 ciphertext under data key "cost" (was numeric until Section 6).';

-- Inventory staff keep their INSERT and UPDATE rights on supplier_product
-- (Section 4), so nothing in the privileges stops them from writing arbitrary
-- bytes, or a plaintext price, into cost_price. That would skip the rules in
-- seal_cost and leave a value that breaks every read of supplier_offer. The
-- trigger accepts only ciphertext that decrypts under the current cost key to
-- a valid price, which in practice means a value produced by encrypt_cost.
CREATE FUNCTION vault.supplier_cost_check() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
DECLARE
    v_cost numeric;
BEGIN
    BEGIN
        v_cost := vault.open_cost(NEW.cost_price);
    EXCEPTION WHEN OTHERS THEN
        v_cost := NULL;
    END;
    IF v_cost IS NULL OR v_cost < 0 THEN
        RAISE EXCEPTION 'cost_price must be written with neumatishop.encrypt_cost()'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION vault.supplier_cost_check() FROM PUBLIC;

CREATE TRIGGER supplier_cost_ciphertext
    BEFORE INSERT OR UPDATE OF cost_price ON supplier_product
    FOR EACH ROW EXECUTE FUNCTION vault.supplier_cost_check();

-- ---------------------------------------------------------------------------
-- 5. Salaries: Restricted
-- ---------------------------------------------------------------------------
-- The ciphertext below was produced outside the database by the payroll tool,
-- with the demo key in .secrets/payroll_key. The server has never held that
-- key, which is why the seed arrives already encrypted. Equivalent to:
--   SELECT encode(pgp_sym_encrypt(salary::text, :'key',
--          'cipher-algo=aes256, compress-algo=0, s2k-mode=3, s2k-digest-algo=sha512'), 'hex')
-- The column is emptied, not converted: the server cannot encrypt these values,
-- because it does not have the key. The ciphertext is supplied ready-made.
ALTER TABLE employee_private DROP CONSTRAINT employee_private_salary_check;
ALTER TABLE employee_private
    ALTER COLUMN salary DROP NOT NULL,
    ALTER COLUMN salary TYPE bytea USING NULL::bytea;

UPDATE employee_private p
   SET salary = v.salary::bytea
  FROM (VALUES
    (1, '\xc30d0409030ac9942777f171f43961d238014a7fd2278f33a1a45039323829383cdb4856b24f9c59782f4534aef3382047e61bad9384a9e11ccdddf7ea03e1dd945c40a49ffc33cfde'),
    (2, '\xc30d0409030a8bf745030744910d6ed238013c500e7500d9e92d5e83691fa5e58799ed1ba179138edc470acd25910517f426c80007ab23a63b866d132eecdad03ccb50b4133374aed4'),
    (3, '\xc30d0409030a4af8d5ae0cdea4c87ed23801692981634a08dce2ac576cb8c3ec4b52910c7cc22e52c39e98b117874072f2726612eaf59e493973f46baccf188fbeb9251f4151090f88'),
    (4, '\xc30d0409030aa5a9f801eddac3c165d238012ca50794d1a48e3636bc5c8d87129295831a7f2fcee40e77bfaf5526c10f4e6761b033da351e76b05eb5fb2288c29112ebad3874fab411'),
    (5, '\xc30d0409030aece40d595769edbc71d2380118cc3e74f3fcc38134f62593ef22ac32fb1fbf5a38aacd086988c5efd42c7723727770c05636d055db31a70b414a6c101b4916ae32fa6e'),
    (6, '\xc30d0409030ab660aeb8ce4b61106fd238018e56ec13e7f3aedacacd47c91db51bae0b0faf2612973facf3fd3f6a313a50d5cec6002490b1360c8d8fa875165dccbc30570dbedfeab0'),
    (7, '\xc30d0409030a03cec67fcecb2aed65d2380166fc13521622c6614a685633ea93fc64747415d1d878e32cde3cc7b1520442283cc7bd2bacdf5dcf0686a459db4c0fa078b021cea3cb31'),
    (8, '\xc30d0409030aaee6ff4ee711544077d23801b8376884985979485b576809fd4db83e4747f3c4a58e53eef2b6d974366f02935f806d2a189fc3ff52f21e57760c8d263820aff4faeda6'),
    (9, '\xc30d0409030acdb79360d64eb25872d23801e9c34ed652f7c38b24aa72adfdc606d8377c9fd01f565d469559c4fb3af1dcbe4ded39d2f9dd2d1ab56018eb0d4ae51aaf2b896417b8fa'),
    (10, '\xc30d0409030ae6f6081478aba3d06cd23801180ed9cb1dcd4aedb8ec67a97568b665ca4d095c00602d0ff0ac04daaa04aa9d020fac23a699b7d95f3589d398abb280088bc6174b8b5c'),
    (11, '\xc30d0409030ade3aaf2e3a798ec16dd23801ce8a91b3c5f63c0a180e4de3cb690f32327b00a5826df4e702826d7d455310fcab0958fdd0e0c2270cc6b050f8a6d45dabb87db54c36b3'),
    (12, '\xc30d0409030a8088e48e9cb048e978d23801c5da4284fc1c58c5dfca2bfe77528f45aed871f7200a2241771236c608cde9f52ff8ee71d960a4ee0a580c55989c48eb188f07b7a0a78a'),
    (13, '\xc30d0409030aa8c41d069dcb475066d238015974587fbbe7e097f52fd44b6d1c4508948690b214f364939ac5d6d0363fc357efa5b487f64b7df955e3754fce2e1b819b40260db06a1d'),
    (14, '\xc30d0409030af5cbf50e6e78fe2f6fd238015cce69734afd3a28c102dc8587d5257dcd3d185b365f1081cc6897128d2bf30787a8241b3da6db3cdc4b54efea68336f330d0156f8e64c'),
    (15, '\xc30d0409030ad2d59b1bd5f3c1d462d23801cd951011ffb3ae837ccc6a3a8f091733dfc5a053062d1cb3cd78a79e95ff713b65c07660db8bae72c1769814a17e8c7c5a5612f3e66462'),
    (16, '\xc30d0409030af83962b0a78730956ad238011916d080872f7f0a87cffcb80b4fa39212299451a6aceca3778f9b2531ddf49a9e7c6e074394d96475318f7d3796921389ff94393bbadc'),
    (17, '\xc30d0409030a8af766ff371d7fe470d238012c5fd0bef3b4b98aca2b1ba838b340d1267e7905b0960bb15f9162e4b3ac24b557423ee9cbfa38c325ad5e60991d40e8a3b26d924f4df8')
       ) AS v(employee_id, salary)
 WHERE p.employee_id = v.employee_id;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM employee_private WHERE salary IS NULL) THEN
        RAISE EXCEPTION 'No payroll ciphertext for some employees. The seed data in '
                        '002_seed.sql changed; regenerate the values in 005_encryption.sql.';
    END IF;
END $$;

ALTER TABLE employee_private ALTER COLUMN salary SET NOT NULL;
COMMENT ON COLUMN employee_private.salary IS
    'AES-256 ciphertext under the payroll key, which is held by HR and never stored on the server.';

-- ---------------------------------------------------------------------------
-- 6. Business access to encrypted columns
-- ---------------------------------------------------------------------------
-- Wrappers in schema neumatishop, so no business role needs any privilege in
-- schema vault. Each is granted to the roles that already see the plaintext
-- under the access-control rules of Section 4.
-- A decryption wrapper that takes any bytea is an oracle: a caller who obtains
-- ciphertext elsewhere, from a stolen dump for instance, could feed it back and
-- have the server decrypt it. These wrappers therefore decrypt only a value
-- that the named row actually holds, and only for a caller entitled to that row
-- under the rules of Section 4. The row-level policies still filter what the
-- views return; this is the second check, on the value itself.
CREATE FUNCTION decrypt_contact(p_customer bigint, p_value bytea) RETURNS text
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
BEGIN
    IF p_value IS NULL THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM neumatishop.customer c
        WHERE c.customer_id = p_customer
          AND (c.email = p_value OR c.phone = p_value)
          AND (c.customer_id = neumatishop.current_customer_id()
               OR EXISTS (SELECT 1 FROM neumatishop.sales_order o
                          WHERE o.customer_id = c.customer_id
                            AND o.shop_id = neumatishop.current_shop_id()))
    ) THEN
        RAISE EXCEPTION 'Not allowed to read that contact detail';
    END IF;
    RETURN vault.open_contact(p_value);
END $$;

CREATE FUNCTION email_index(p_email text) RETURNS bytea
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$ SELECT vault.contact_index(p_email) $$;

CREATE FUNCTION decrypt_cost(p_supplier bigint, p_product bigint, p_value bytea)
RETURNS numeric
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
BEGIN
    IF p_value IS NULL THEN
        RETURN NULL;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM neumatishop.supplier_product sp
        WHERE sp.supplier_id = p_supplier AND sp.product_id = p_product
          AND sp.cost_price = p_value
    ) THEN
        RAISE EXCEPTION 'Not allowed to read that cost price';
    END IF;
    RETURN vault.open_cost(p_value);
END $$;

CREATE FUNCTION encrypt_cost(p_value numeric) RETURNS bytea
LANGUAGE sql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$ SELECT vault.seal_cost(p_value) $$;

-- security_invoker: the policies of Section 4 and the privileges of the caller
-- are applied to the underlying table, not those of the view owner. Without it
-- the view would run as the owner, who is exempt from row-level security, and
-- every customer would read every row.
CREATE VIEW customer_contact WITH (security_invoker = true) AS
SELECT customer_id, first_name, last_name,
       decrypt_contact(customer_id, email) AS email,
       decrypt_contact(customer_id, phone) AS phone
FROM customer;

CREATE VIEW supplier_offer WITH (security_invoker = true) AS
SELECT supplier_id, product_id,
       decrypt_cost(supplier_id, product_id, cost_price) AS cost_price
FROM supplier_product;

COMMENT ON VIEW customer_contact IS 'Decrypted contact details; row-level security of customer still applies.';
COMMENT ON VIEW supplier_offer IS 'Decrypted cost prices; inventory staff only.';

-- Customers change their own contact details through this function: the
-- ciphertext is produced inside the database, so the UPDATE grant on the raw
-- columns is not needed and nobody can store a value they chose themselves.
CREATE FUNCTION update_my_contact(p_email text, p_phone text) RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
DECLARE
    v_customer bigint := neumatishop.current_customer_id();
BEGIN
    IF v_customer IS NULL THEN
        RAISE EXCEPTION 'No customer account is linked to this login';
    END IF;
    IF nullif(btrim(coalesce(p_email, '')), '') IS NULL THEN
        RAISE EXCEPTION 'An e-mail address is required';
    END IF;
    IF btrim(p_email) !~ '^[^@[:space:]]+@[^@[:space:]]+[.][^@[:space:]]+$' THEN
        RAISE EXCEPTION 'That is not a valid e-mail address';
    END IF;

    BEGIN
        UPDATE neumatishop.customer
           SET email = vault.seal_contact(p_email),
               phone = vault.seal_contact(p_phone)
         WHERE customer_id = v_customer;
    EXCEPTION WHEN unique_violation THEN
        -- The uniqueness error names the address and so confirms that an
        -- account holds it. Answer the same way whatever the reason is.
        RAISE EXCEPTION 'That e-mail address cannot be used';
    END;
END $$;

-- ---------------------------------------------------------------------------
-- 7. Payroll: ciphertext in the database, key at HR
-- ---------------------------------------------------------------------------
CREATE ROLE payroll_role NOLOGIN;
CREATE ROLE hr LOGIN PASSWORD 'hr123';
GRANT payroll_role TO hr WITH INHERIT TRUE, SET FALSE;

GRANT USAGE ON SCHEMA neumatishop TO payroll_role;
GRANT SELECT ON employee_private TO payroll_role;

CREATE FUNCTION payroll_report(p_key text)
RETURNS TABLE (employee_id bigint, employee text, shop_id bigint, salary numeric)
LANGUAGE plpgsql STABLE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
BEGIN
    RETURN QUERY
    SELECT e.employee_id, e.first_name || ' ' || e.last_name, e.shop_id,
           vault.open_salary(p.salary, p_key)
    FROM neumatishop.employee_private p
    JOIN neumatishop.employee e USING (employee_id)
    ORDER BY e.employee_id;
END $$;

CREATE FUNCTION set_salary(p_employee bigint, p_salary numeric, p_key text) RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
DECLARE
    v_current bytea;
BEGIN
    SELECT salary INTO v_current
    FROM neumatishop.employee_private WHERE employee_id = p_employee
    FOR UPDATE;

    IF NOT FOUND THEN
        RAISE EXCEPTION 'Employee not found';
    END IF;

    -- The new value must be written with the same key the record already uses,
    -- so a wrong key cannot silently replace readable payroll data.
    PERFORM vault.open_salary(v_current, p_key);

    UPDATE neumatishop.employee_private
       SET salary = vault.seal_salary(p_salary, p_key)
     WHERE employee_id = p_employee;
END $$;

-- Rotating the payroll key is the client's job as well: both keys are supplied
-- by HR and the server keeps neither. Every salary is re-encrypted in one
-- transaction, so the column is never half old and half new.
CREATE FUNCTION rotate_payroll_key(p_old text, p_new text) RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, neumatishop
AS $$
DECLARE
    v_rows integer;
BEGIN
    IF nullif(btrim(coalesce(p_new, '')), '') IS NULL THEN
        RAISE EXCEPTION 'The new payroll key is required';
    END IF;
    IF p_old = p_new THEN
        RAISE EXCEPTION 'The new payroll key must differ from the current one';
    END IF;

    UPDATE neumatishop.employee_private
       SET salary = vault.seal_salary(vault.open_salary(salary, p_old), p_new);
    GET DIAGNOSTICS v_rows = ROW_COUNT;
    RETURN v_rows;
END $$;

-- ---------------------------------------------------------------------------
-- 8. Key rotation
-- ---------------------------------------------------------------------------
-- Master-key rotation: replace the file, then rewrap the data keys with the
-- previous master key passed here. The encrypted columns are not touched.
CREATE FUNCTION vault.rewrap_data_keys(p_previous_master text) RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
DECLARE
    v_rows integer;
BEGIN
    IF nullif(btrim(coalesce(p_previous_master, '')), '') IS NULL THEN
        RAISE EXCEPTION 'The previous master key is required';
    END IF;

    UPDATE vault.data_key
       SET wrapped_key = vault.pgp_sym_encrypt(
               vault.pgp_sym_decrypt(wrapped_key, p_previous_master),
               vault.master_key(), vault.cipher_options()),
           rotated_at = CURRENT_TIMESTAMP;
    GET DIAGNOSTICS v_rows = ROW_COUNT;
    RETURN v_rows;
END $$;

-- Data-key rotation: new key, then re-encrypt every column that uses it. The
-- new key is stored first, so the blind-index trigger reads the new key when
-- the customer rows are rewritten.
CREATE FUNCTION vault.rotate_data_key(p_label text) RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER
SET search_path = pg_catalog, vault
AS $$
DECLARE
    v_old text := vault.dek(p_label);
    v_new text := encode(vault.gen_random_bytes(32), 'hex');
    v_rows integer;
BEGIN
    IF v_old IS NULL THEN
        RAISE EXCEPTION 'Unknown data key %', p_label;
    END IF;

    UPDATE vault.data_key
       SET wrapped_key = vault.pgp_sym_encrypt(v_new, vault.master_key(), vault.cipher_options()),
           rotated_at = CURRENT_TIMESTAMP
     WHERE label = p_label;

    IF p_label = 'contact' THEN
        UPDATE neumatishop.customer
           SET email = vault.pgp_sym_encrypt(
                   vault.pgp_sym_decrypt(email, v_old), v_new, vault.cipher_options()),
               phone = CASE WHEN phone IS NULL THEN NULL ELSE
                   vault.pgp_sym_encrypt(
                       vault.pgp_sym_decrypt(phone, v_old), v_new, vault.cipher_options())
                   END;
    ELSIF p_label = 'cost' THEN
        UPDATE neumatishop.supplier_product
           SET cost_price = vault.pgp_sym_encrypt(
                   vault.pgp_sym_decrypt(cost_price, v_old), v_new, vault.cipher_options());
    ELSIF p_label = 'index' THEN
        -- Touching email fires the trigger, which recomputes the index.
        UPDATE neumatishop.customer SET email = email;
    END IF;

    GET DIAGNOSTICS v_rows = ROW_COUNT;
    RETURN v_rows;
END $$;

-- ---------------------------------------------------------------------------
-- 9. Privileges on the new objects
-- ---------------------------------------------------------------------------
-- Functions are executable by PUBLIC by default; schema vault stays private.
REVOKE ALL ON ALL FUNCTIONS IN SCHEMA vault FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA vault FROM PUBLIC;

REVOKE ALL ON FUNCTION
    decrypt_contact(bigint, bytea), email_index(text),
    decrypt_cost(bigint, bigint, bytea),
    encrypt_cost(numeric), update_my_contact(text, text),
    payroll_report(text), set_salary(bigint, numeric, text),
    rotate_payroll_key(text, text)
    FROM PUBLIC;

-- Customers: their own contact details. Sales staff: the contacts of customers
-- who ordered from their shop. Row-level security decides which rows; these
-- grants only decide who may read a plaintext value at all.
GRANT EXECUTE ON FUNCTION decrypt_contact(bigint, bytea) TO customer_role, sales_role;
-- Only staff look a customer up by address; a customer has one record and
-- reaches it through the view. Computing blind indexes is itself a small
-- oracle against a leaked table, so it is granted no wider than needed.
GRANT EXECUTE ON FUNCTION email_index(text) TO sales_role;
GRANT SELECT ON customer_contact TO customer_role, sales_role;
GRANT EXECUTE ON FUNCTION update_my_contact(text, text) TO customer_role;

GRANT EXECUTE ON FUNCTION decrypt_cost(bigint, bigint, bytea), encrypt_cost(numeric)
    TO inventory_role;
GRANT SELECT ON supplier_offer TO inventory_role;

GRANT EXECUTE ON FUNCTION payroll_report(text) TO payroll_role;
GRANT EXECUTE ON FUNCTION set_salary(bigint, numeric, text) TO payroll_role;
GRANT EXECUTE ON FUNCTION rotate_payroll_key(text, text) TO payroll_role;

COMMIT;
