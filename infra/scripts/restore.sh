#!/usr/bin/env sh
# Restore a MarketLens backup made by backup.sh into the compose stack's Postgres.
#
#   infra/scripts/restore.sh backups/marketlens-YYYYmmdd-HHMMSS.dump
#
# REPLACES the current database contents. The backend and worker are stopped during the restore and started again
# afterwards; the backend then applies any newer migrations. Use the .env (MARKETLENS_SECRET_KEY) that matches the
# backup, otherwise stored API keys cannot be decrypted and must be re-entered in Settings.
set -eu

FILE="${1:?usage: restore.sh <backup.dump>}"
DB_USER="${POSTGRES_USER:-marketlens}"
DB_NAME="${POSTGRES_DB:-marketlens}"
[ -f "$FILE" ] || { echo "no such file: $FILE" >&2; exit 1; }

if [ "${CONFIRM:-}" != "yes" ]; then
  printf "This replaces all data in database '%s' with %s. Type 'yes' to continue: " "$DB_NAME" "$FILE"
  read -r answer
  [ "$answer" = "yes" ] || { echo "aborted"; exit 1; }
fi

docker compose exec -T postgres pg_restore --list < "$FILE" > /dev/null  # readable before touching anything
docker compose --profile app stop backend worker
echo "[$(date -u +%FT%TZ)] restoring $FILE into '$DB_NAME'"
docker compose exec -T postgres pg_restore -U "$DB_USER" -d "$DB_NAME" --clean --if-exists --no-owner \
  --single-transaction < "$FILE"
docker compose --profile app start backend worker
echo "[$(date -u +%FT%TZ)] restore complete; check http://<host>:${FRONTEND_PORT:-8080} and Settings > System & audit"
