#!/bin/sh
# PGHOST/PGUSER/PGDATABASE and a private PGPASSFILE select the source.
# Only a newly created local, disposable container receives the restore.
set -eu
umask 077
[ "$#" -eq 1 ] && [ ! -e "$1" ] || { echo 'Choose a new backup filename' >&2; exit 2; }
set -C
if [ "${SPACEFORGE_DUMP_STDIN:-0}" = "1" ]; then
  cat > "$1"
else
  pg_dump --no-owner --no-acl -Fc > "$1"
fi
[ -s "$1" ] || { echo 'Empty backup' >&2; exit 1; }
cid=$(docker run --pull=never --network none --rm -d -e POSTGRES_HOST_AUTH_METHOD=trust postgres:16-alpine)
trap 'docker stop "$cid" >/dev/null' EXIT
i=0
until docker exec "$cid" pg_isready -h 127.0.0.1 -U postgres >/dev/null; do
  i=$((i+1)); [ "$i" -lt 60 ] || exit 1
  sleep 1
done
docker exec -i "$cid" pg_restore --exit-on-error --no-owner --no-acl -U postgres -d postgres < "$1"
docker exec "$cid" psql -U postgres -v ON_ERROR_STOP=1 -c 'SELECT version_num FROM alembic_version; SELECT count(*) FROM ent_audit;'
sha256sum "$1"
