#!/usr/bin/env bash
# Render build step: install packages, gather static files, update the database schema.
set -o errexit
pip install -r requirements.txt
python manage.py collectstatic --no-input
python manage.py migrate --no-input
