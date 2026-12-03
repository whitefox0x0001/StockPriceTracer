#!/bin/sh
set -eu
if [ "$#" -ne 1 ]; then
  echo "Usage: $0 backups/backup_file.sql" >&2
  exit 1
fi
docker compose exec -T mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"' < "$1"
echo "Restore completed."
