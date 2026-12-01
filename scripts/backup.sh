
#!/bin/sh
# Create encrypted PostgreSQL data or full-system backups.
set -eu

# Load shared project configuration.
PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
. "$PROJECT_ROOT/scripts/common.sh"

umask 077

# Select backup type.
BACKUP_TYPE=${1:-manual}

case "$BACKUP_TYPE" in
    daily|weekly)
        INCLUDE_CONFIG=0
        INCLUDE_PROJECT=0
        ;;
    manual)
        INCLUDE_CONFIG=1
        INCLUDE_PROJECT=0
        ;;
    full)
        INCLUDE_CONFIG=1
        INCLUDE_PROJECT=1
        ;;
    *)
        echo "Usage: $0 [daily|weekly|full|manual]" >&2
        exit 1
        ;;
esac

TARGET_DIR="$BACKUP_DIR/$BACKUP_TYPE"
mkdir -p "$TARGET_DIR"
chmod 700 "$BACKUP_DIR" "$TARGET_DIR"

# Check required tools.
for tool in docker gpg tar; do
    command -v "$tool" >/dev/null 2>&1 || {
        echo "ERROR: required tool not found: $tool" >&2
        exit 1
    }
done

# Select SHA-256 utility.
if command -v sha256sum >/dev/null 2>&1; then
    SHA256_CMD="sha256sum"
elif command -v shasum >/dev/null 2>&1; then
    SHA256_CMD="shasum -a 256"
else
    echo "ERROR: sha256sum or shasum is required." >&2
    exit 1
fi

[ -f .env ] || {
    echo "ERROR: .env not found. Run make setup first." >&2
    exit 1
}

# Configuration and keys are required for manual and full backups.
if [ "$INCLUDE_CONFIG" -eq 1 ]; then
    for secret in db_password master_key payroll_key; do
        [ -f "$SECRETS_DIR/$secret" ] || {
            echo "ERROR: $SECRETS_DIR/$secret not found." >&2
            exit 1
        }
    done
fi

# Get backup encryption passphrase.
if [ -n "${BACKUP_PASSPHRASE:-}" ]; then
    passphrase_source="environment variable"
else
    [ -f "$SECRETS_DIR/backup_passphrase" ] || {
        echo "ERROR: backup passphrase not found." >&2
        exit 1
    }
    BACKUP_PASSPHRASE=$(cat "$SECRETS_DIR/backup_passphrase")
    passphrase_source="local $SECRETS_DIR/backup_passphrase"
fi

[ -n "$BACKUP_PASSPHRASE" ] || {
    echo "ERROR: backup passphrase is empty." >&2
    exit 1
}

timestamp=$(date +%Y%m%d_%H%M%S)
workdir=$(mktemp -d "$TARGET_DIR/.backup.XXXXXX")
encrypted_tmp="$TARGET_DIR/.neumatishop_$timestamp.tar.gz.gpg.tmp"
output="$TARGET_DIR/neumatishop_$timestamp.tar.gz.gpg"

cleanup() {
    rm -rf "$workdir"
    rm -f "$encrypted_tmp"
}
trap cleanup 0
trap 'exit 130' INT
trap 'exit 143' TERM

mkdir -p "$workdir/secrets"

# Create database and global objects dumps.
echo "Creating PostgreSQL database dump..."
docker compose exec -T db sh -c \
    'exec pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc' \
    > "$workdir/database.dump"

echo "Creating global roles and privileges dump..."
docker compose exec -T db sh -c \
    'exec pg_dumpall -U "$POSTGRES_USER" --globals-only' \
    > "$workdir/globals.sql"

# Include configuration and keys in manual and full backups.
if [ "$INCLUDE_CONFIG" -eq 1 ]; then
    echo "Copying environment configuration and recovery keys..."
    cp .env "$workdir/.env"
    cp "$SECRETS_DIR/db_password" "$workdir/secrets/"
    cp "$SECRETS_DIR/master_key" "$workdir/secrets/"
    cp "$SECRETS_DIR/payroll_key" "$workdir/secrets/"
fi

# Include project sources only in full backups.
if [ "$INCLUDE_PROJECT" -eq 1 ]; then
    echo "Copying project configuration, source files and recovery scripts..."

    mkdir -p "$workdir/project"

    cp -R .devcontainer .github database diagrams docs report scripts tests \
        "$workdir/project/"

    cp .dockerignore .env.example .gitignore Makefile README.md compose.yaml \
        "$workdir/project/"

    # Remove generated report files and the temporary pre-change script copy.
    find "$workdir/project/report" -type f \
        \( -name '*.aux' -o -name '*.fdb_latexmk' \
        -o -name '*.fls' -o -name '*.log' \
        -o -name '*.out' -o -name '*.toc' \
        -o -name '*.pdf' \) -delete

    rm -f "$workdir/project/scripts/backup.sh.before-full"
fi

# Create backup manifest.
cat > "$workdir/MANIFEST.txt" <<MANIFEST
NeumatiShop backup
Type: $BACKUP_TYPE
Created: $(date -Is)
Database: $POSTGRES_DB
PostgreSQL dump format: custom
Configuration included: $INCLUDE_CONFIG
Project source included: $INCLUDE_PROJECT
MANIFEST

# Generate checksums for every file in the backup.
echo "Calculating SHA-256 checksums..."
(
    cd "$workdir"
    find . -type f ! -name SHA256SUMS -print |
        sort |
        while IFS= read -r file; do
            $SHA256_CMD "$file"
        done
) > "$workdir/SHA256SUMS"

# Build the archive.
archive="$workdir/backup.tar.gz"

if [ "$INCLUDE_PROJECT" -eq 1 ]; then
    tar -czf "$archive" -C "$workdir" \
        database.dump globals.sql MANIFEST.txt SHA256SUMS \
        .env secrets project
elif [ "$INCLUDE_CONFIG" -eq 1 ]; then
    tar -czf "$archive" -C "$workdir" \
        database.dump globals.sql MANIFEST.txt SHA256SUMS \
        .env secrets
else
    tar -czf "$archive" -C "$workdir" \
        database.dump globals.sql MANIFEST.txt SHA256SUMS
fi

# Encrypt archive with GPG AES-256.
echo "Encrypting backup with GPG AES-256..."
echo "Using passphrase from: $passphrase_source"

printf '%s' "$BACKUP_PASSPHRASE" | gpg --batch --yes \
    --pinentry-mode loopback \
    --passphrase-fd 0 \
    --symmetric --cipher-algo AES256 \
    --s2k-digest-algo SHA512 \
    --output "$encrypted_tmp" "$archive"

unset BACKUP_PASSPHRASE

mv "$encrypted_tmp" "$output"
chmod 600 "$output"

echo
echo "Backup completed successfully:"
echo "$output"

# Apply retention only to automatic backups.
case "$BACKUP_TYPE" in
    daily) KEEP=7 ;;
    weekly) KEEP=4 ;;
    manual|full) KEEP=0 ;;
esac

if [ "$KEEP" -gt 0 ]; then
    echo "Applying retention policy: keeping the latest $KEEP $BACKUP_TYPE backups..."

    find "$TARGET_DIR" -maxdepth 1 -type f \
        -name 'neumatishop_*.tar.gz.gpg' \
        -printf '%f\n' |
        sort -r |
        tail -n "+$((KEEP + 1))" |
        while IFS= read -r old_backup; do
            [ -n "$old_backup" ] || continue
            rm -f "$TARGET_DIR/$old_backup"
            echo "Removed old backup: $old_backup"
        done
fi
