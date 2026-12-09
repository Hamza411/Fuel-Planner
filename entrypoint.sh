#!/bin/sh
set -e

echo "Applying database migrations..."
python manage.py migrate --noinput

echo "Loading fuel stations (if not already present)..."
python manage.py load_stations --if-empty

echo "Collecting static files..."
python manage.py collectstatic --noinput

echo "Starting server..."
exec "$@"
