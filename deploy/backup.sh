#!/usr/bin/env bash
# Nightly backup of NexMart's Postgres DB + media volume. Install with cron (as the deploy user):
#   0 3 * * * /home/deploy/apps/nexmart/deploy/backup.sh >> /home/deploy/backups/backup.log 2>&1
# Then copy ~/backups off the server (rclone to Backblaze B2 / Google Drive) - same-disk backups don't survive disk loss.
set -euo pipefail
umask 077   # backups contain customer data: owner-only

APP_DIR="${APP_DIR:-$HOME/apps/nexmart}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
STAMP="$(date +%F_%H%M)"

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"
cd "$APP_DIR"

# Read only the two values we need. Do NOT `source` .env: it holds secrets and is not valid shell.
env_get() { grep -E "^$1=" .env | tail -n1 | cut -d= -f2- | sed -e "s/^['\"]//" -e "s/['\"]$//"; }
DB_USER="$(env_get DB_USER)"
DB_NAME="$(env_get DB_NAME)"
[ -n "$DB_USER" ] && [ -n "$DB_NAME" ] || { echo "DB_USER/DB_NAME missing in .env" >&2; exit 1; }

# Write to a temp name and rename only on success, so a failed dump never looks like a backup.
DB_FILE="$BACKUP_DIR/nexmart_db_$STAMP.sql.gz"
docker compose exec -T db pg_dump -U "$DB_USER" "$DB_NAME" | gzip > "$DB_FILE.tmp"
gzip -t "$DB_FILE.tmp"
mv "$DB_FILE.tmp" "$DB_FILE"

MEDIA_FILE="nexmart_media_$STAMP.tar.gz"
docker run --rm -v nexmart_media:/data:ro -v "$BACKUP_DIR":/out alpine \
    tar czf "/out/$MEDIA_FILE.tmp" -C /data .
mv "$BACKUP_DIR/$MEDIA_FILE.tmp" "$BACKUP_DIR/$MEDIA_FILE"

# Only prune our own backup files, never anything else in the directory.
find "$BACKUP_DIR" -type f \( -name 'nexmart_db_*.sql.gz' -o -name 'nexmart_media_*.tar.gz' \) \
    -mtime +"$KEEP_DAYS" -delete
echo "$(date -Is) backup ok: $STAMP ($(du -h "$DB_FILE" | cut -f1) db, $(du -h "$BACKUP_DIR/$MEDIA_FILE" | cut -f1) media)"

# Restore DB:  gunzip -c nexmart_db_X.sql.gz | docker compose exec -T db psql -U "$DB_USER" "$DB_NAME"
# Restore media: docker run --rm -v nexmart_media:/data -v ~/backups:/in alpine tar xzf /in/nexmart_media_X.tar.gz -C /data
