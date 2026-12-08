#!/bin/sh
# Replace the database with a backup:  sh deploy/restore.sh backups/<file>.dump
# Run from the folder that holds docker-compose.yml.
set -eu

file=${1:?"Usage: sh deploy/restore.sh backups/<file>.dump"}
test -s "$file" || { echo "No such backup: $file" >&2; exit 1; }

printf 'This REPLACES all current data with %s.\nType restore to continue: ' "$file"
read -r answer
[ "$answer" = "restore" ] || { echo "Nothing changed."; exit 1; }

docker compose stop app worker

# Keep what is there now, in case this was the wrong file.
mkdir -p backups
safety="backups/before-restore-$(date +%Y%m%d-%H%M%S).dump"
(umask 077; docker compose exec -T db pg_dump -U traction -Fc traction > "$safety")
echo "Current data saved to $safety"

docker compose exec -T db dropdb -U traction --force traction
docker compose exec -T db createdb -U traction traction
docker compose exec -T db pg_restore -U traction -d traction --exit-on-error --no-owner < "$file"

docker compose up -d
echo "Restored."
