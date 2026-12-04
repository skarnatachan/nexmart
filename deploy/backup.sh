#!/usr/bin/env bash
# Nightly backup of NexMart's Postgres DB + media volume. Install with cron (as the deploy user):
#   0 3 * * * /home/deploy/apps/nexmart/deploy/backup.sh >> /home/deploy/backups/backup.log 2>&1
# Then copy ~/backups off the server (rclone to Backblaze B2 / Google Drive) - same-disk backups don't survive disk loss.
set -euo pipefail

APP_DIR="${APP_DIR:-$HOME/apps/nexmart}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
STAMP="$(date +%F_%H%M)"

mkdir -p "$BACKUP_DIR"
cd "$APP_DIR"
set -a; . ./.env; set +a

docker compose exec -T db pg_dump -U "$DB_USER" "$DB_NAME" | gzip > "$BACKUP_DIR/nexmart_db_$STAMP.sql.gz"

docker run --rm -v nexmart_media:/data:ro -v "$BACKUP_DIR":/out alpine \
    tar czf "/out/nexmart_media_$STAMP.tar.gz" -C /data .

find "$BACKUP_DIR" -type f -mtime +"$KEEP_DAYS" -delete
echo "$(date -Is) backup ok: $STAMP"

# Restore DB:  gunzip -c nexmart_db_X.sql.gz | docker compose exec -T db psql -U $DB_USER $DB_NAME
