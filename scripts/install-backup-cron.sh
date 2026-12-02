
#!/bin/sh
# Install NeumatiShop automatic backup schedules.
set -eu

PROJECT_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

if ! command -v crontab >/dev/null 2>&1; then
    echo "ERROR: crontab is not installed." >&2
    exit 1
fi

TEMP_CRON=$(mktemp)
trap 'rm -f "$TEMP_CRON"' EXIT HUP INT TERM

# Preserve unrelated cron jobs and replace NeumatiShop entries.
(crontab -l 2>/dev/null || true) |
    grep -v 'NEUMATISHOP_BACKUP_' > "$TEMP_CRON" || true

{
    printf '0 2 * * * cd "%s" && ./scripts/backup.sh daily >> "%s/backups/cron.log" 2>&1 # NEUMATISHOP_BACKUP_DAILY\n' "$PROJECT_ROOT" "$PROJECT_ROOT"

    printf '0 3 * * 0 cd "%s" && ./scripts/backup.sh weekly >> "%s/backups/cron.log" 2>&1 # NEUMATISHOP_BACKUP_WEEKLY\n' "$PROJECT_ROOT" "$PROJECT_ROOT"

    printf '@reboot cd "%s" && ./scripts/backup-catchup.sh >> "%s/backups/cron.log" 2>&1 # NEUMATISHOP_BACKUP_CATCHUP\n' "$PROJECT_ROOT" "$PROJECT_ROOT"
} >> "$TEMP_CRON"

crontab "$TEMP_CRON"

echo "NeumatiShop backup schedules installed:"
echo "- Daily: 02:00"
echo "- Weekly: Sunday at 03:00"
echo "- Catch-up: at cron/WSL startup"
echo
crontab -l
