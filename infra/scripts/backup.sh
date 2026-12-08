#!/usr/bin/env sh
# Back up the MarketLens Postgres database (all app data, including research checkpoints) from the compose stack.
#
#   infra/scripts/backup.sh [backup-dir]        default dir: ./backups, keeps the last $KEEP_DAYS days (default 14)
#
# Writes marketlens-YYYYmmdd-HHMMSS.dump (pg_dump custom format, compressed) and verifies it can be listed.
# Run from the repository root (where docker-compose.yml and .env live). Schedule it with cron, e.g. daily:
#   15 2 * * *  cd /opt/marketlens && infra/scripts/backup.sh /var/backups/marketlens >> /var/log/marketlens-backup.log 2>&1
# Also keep a copy of .env (MARKETLENS_SECRET_KEY decrypts stored API keys) somewhere safe and separate.
set -eu

DIR="${1:-./backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
DB_USER="${POSTGRES_USER:-marketlens}"
DB_NAME="${POSTGRES_DB:-marketlens}"
STAMP="$(date -u +%Y%m%d-%H%M%S)"
FILE="$DIR/marketlens-$STAMP.dump"

mkdir -p "$DIR"
echo "[$(date -u +%FT%TZ)] backing up database '$DB_NAME' to $FILE"
docker compose exec -T postgres pg_dump -U "$DB_USER" -d "$DB_NAME" --format=custom --no-owner > "$FILE.partial"
# A dump that pg_restore cannot list is not a backup.
docker compose exec -T postgres pg_restore --list < "$FILE.partial" > /dev/null
mv "$FILE.partial" "$FILE"
echo "[$(date -u +%FT%TZ)] ok: $(du -h "$FILE" | cut -f1)"

find "$DIR" -name 'marketlens-*.dump' -type f -mtime "+$KEEP_DAYS" -print -delete
