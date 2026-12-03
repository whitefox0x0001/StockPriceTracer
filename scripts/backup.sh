#!/bin/sh
set -eu
mkdir -p backups
docker compose exec -T mysql sh -c 'exec mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" --single-transaction "$MYSQL_DATABASE"' > "backups/stock_tracer_$(date +%Y%m%d_%H%M%S).sql"
echo "Backup written to backups/"
