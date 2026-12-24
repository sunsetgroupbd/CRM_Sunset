#!/bin/sh
set -e

# Started as root only to fix ownership of the uploads volume (older volumes were created
# by root), then everything runs as the unprivileged "app" user.
if [ "$(id -u)" = "0" ]; then
  mkdir -p "${UPLOAD_DIR:-/app/uploads}"
  chown -R app:app "${UPLOAD_DIR:-/app/uploads}"
  exec setpriv --reuid=app --regid=app --init-groups "$0" "$@"
fi

# Apply migrations, then run the idempotent seed.
alembic upgrade head
python -m app.seed

# Trust X-Forwarded-For from the reverse proxy so audit logs and sign-in limits see the
# real client IP. Keep the published port bound to 127.0.0.1 (BIND_HOST) so only the
# proxy on the VPS can reach it.
exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers \
  --forwarded-allow-ips "${FORWARDED_ALLOW_IPS:-*}"
