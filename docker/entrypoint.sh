#!/bin/sh
# Container entrypoint. Only the "web" service runs migrate/collectstatic
# (RUN_MIGRATIONS=1) so the Celery worker never races it.
set -e

if [ "${RUN_MIGRATIONS:-0}" = "1" ]; then
    python manage.py migrate --noinput
    python manage.py collectstatic --noinput
fi

exec "$@"
