#!/bin/sh
set -eu

is_true() {
  case "$(printf '%s' "${1:-}" | tr '[:upper:]' '[:lower:]')" in
    1|true|yes|on) return 0 ;;
    *) return 1 ;;
  esac
}

RUNTIME_USER="${OGI_RUNTIME_USER:-ogi}"

# When the container starts as root, repair ownership of the writable runtime
# directories (these are usually mounted volumes that may be root-owned from an
# earlier root-running image) and then drop to the unprivileged runtime user.
# On the re-exec the uid is no longer 0, so this block is skipped and execution
# continues as the runtime user.
if [ "$(id -u)" = "0" ]; then
  chown -R "$RUNTIME_USER":"$RUNTIME_USER" /app/media /app/data 2>/dev/null || true
  exec gosu "$RUNTIME_USER" "$0" "$@"
fi

RUN_DB_MIGRATIONS="${OGI_RUN_DB_MIGRATIONS:-false}"
DB_MIGRATION_RETRIES="${OGI_DB_MIGRATION_RETRIES:-30}"
DB_MIGRATION_DELAY_SECONDS="${OGI_DB_MIGRATION_DELAY_SECONDS:-2}"

if is_true "$RUN_DB_MIGRATIONS"; then
  echo "Running database migrations"
  i=0
  while :; do
    if python -m ogi.db.alembic_runner; then
      break
    fi
    i=$((i + 1))
    if [ "$i" -ge "$DB_MIGRATION_RETRIES" ]; then
      echo "Database migrations failed after $DB_MIGRATION_RETRIES attempts"
      exit 1
    fi
    echo "Migration attempt $i failed, retrying in ${DB_MIGRATION_DELAY_SECONDS}s"
    sleep "$DB_MIGRATION_DELAY_SECONDS"
  done
fi

exec "$@"
