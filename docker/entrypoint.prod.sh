#!/bin/sh
set -eu

# Run database schema migrations idempotently before accepting HTTP traffic
python manage.py migrate --noinput

# Hand off PID 1 cleanly to Gunicorn
exec "$@"

