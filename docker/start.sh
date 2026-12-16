#!/bin/sh
set -eu
test -f "$MEDIA_STORAGE_ROOT/.watchcove-media-volume" || { echo 'Media volume marker missing' >&2; exit 1; }
python -m backend.preflight
exec uvicorn backend.main:app --host 0.0.0.0 --port 8000 --workers 1
