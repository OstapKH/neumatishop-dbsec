FROM postgres:18-alpine
COPY init/ /docker-entrypoint-initdb.d/

FROM postgres:18-alpine

# Server certificate for TLS. Self-signed, generated at build time.
RUN apk add --no-cache openssl \
    && mkdir -p /etc/postgresql/tls \
    && openssl req -new -x509 -days 365 -nodes -newkey rsa:2048 \
        -subj "/CN=neumatishop-db" \
        -addext "subjectAltName=DNS:db,DNS:localhost,IP:127.0.0.1" \
        -keyout /etc/postgresql/tls/server.key \
        -out /etc/postgresql/tls/server.crt \
    && chown postgres:postgres /etc/postgresql/tls/server.key /etc/postgresql/tls/server.crt \
    && chmod 600 /etc/postgresql/tls/server.key \
    && chmod 644 /etc/postgresql/tls/server.crt

COPY pg_hba.conf /etc/postgresql/pg_hba.conf
COPY init/ /docker-entrypoint-initdb.d/