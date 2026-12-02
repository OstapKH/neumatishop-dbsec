# Fixed base image: the tag names the version, the digest pins the exact build,
# so every machine gets the same image. Update both together.
FROM postgres:18.7-alpine3.24@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71
COPY init/ /docker-entrypoint-initdb.d/

FROM postgres:18.7-alpine3.24@sha256:0115267ab5a509022df9319c77be365cef335adb71556c75f60f5360ee247e71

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