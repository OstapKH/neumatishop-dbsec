#!/bin/sh
# Catch up missed daily and weekly backups when WSL starts.
set -eu

PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
. "$PROJECT_ROOT/scripts/common.sh"

DAILY_DIR="$BACKUP_DIR/daily"
WEEKLY_DIR="$BACKUP_DIR/weekly"

mkdir -p "$DAILY_DIR" "$WEEKLY_DIR"

run_daily=0
run_weekly=0
failed=0

# Daily: only catch up after the scheduled 02:00 time.
current_time=$(date +%H%M)
today=$(date +%Y%m%d)

if [ "$current_time" -ge 0200 ]; then
    latest_daily=$(find "$DAILY_DIR" -maxdepth 1 -type f \
        -name 'neumatishop_*.tar.gz.gpg' -printf '%f\n' |
        sort | tail -n 1)

    case "$latest_daily" in
        "neumatishop_${today}_"*)
            echo "Catch-up: today's daily backup already exists."
            ;;
        *)
            echo "Catch-up: today's daily backup is missing."
            run_daily=1
            ;;
    esac
else
    echo "Catch-up: before 02:00; daily backup is not due yet."
fi

# Weekly: catch up if no weekly backup exists or the latest is
# at least seven days old.
latest_weekly=$(find "$WEEKLY_DIR" -maxdepth 1 -type f \
    -name 'neumatishop_*.tar.gz.gpg' \
    -printf '%T@ %p\n' | sort -nr | head -n 1 | cut -d ' ' -f 2-)

if [ -z "$latest_weekly" ]; then
    echo "Catch-up: no weekly backup exists."
    run_weekly=1
else
    latest_epoch=$(stat -c %Y "$latest_weekly")
    current_epoch=$(date +%s)

    if [ $((current_epoch - latest_epoch)) -ge 604800 ]; then
        echo "Catch-up: latest weekly backup is at least 7 days old."
        run_weekly=1
    else
        echo "Catch-up: weekly backup is still recent."
    fi
fi

# Nothing to do.
if [ "$run_daily" -eq 0 ] && [ "$run_weekly" -eq 0 ]; then
    echo "Catch-up: no backup is required."
    exit 0
fi

# Wait up to 5 minutes for Docker to become available.
echo "Catch-up: waiting for Docker..."
docker_ready=0
attempt=1

while [ "$attempt" -le 30 ]; do
    if docker info >/dev/null 2>&1; then
        docker_ready=1
        break
    fi
    sleep 10
    attempt=$((attempt + 1))
done

if [ "$docker_ready" -ne 1 ]; then
    echo "ERROR: Docker did not become available within 5 minutes."
    exit 1
fi

# Run each required backup and record failures.
if [ "$run_daily" -eq 1 ]; then
    echo "Catch-up: creating daily backup..."
    if "$PROJECT_ROOT/scripts/backup.sh" daily; then
        echo "Catch-up: daily backup completed."
    else
        echo "ERROR: daily catch-up backup failed."
        failed=1
    fi
fi

if [ "$run_weekly" -eq 1 ]; then
    echo "Catch-up: creating weekly backup..."
    if "$PROJECT_ROOT/scripts/backup.sh" weekly; then
        echo "Catch-up: weekly backup completed."
    else
        echo "ERROR: weekly catch-up backup failed."
        failed=1
    fi
fi

exit "$failed"
