#!/bin/sh
# Start as root only long enough to fix /config ownership, then drop to PUID:PGID.
# If the container is already started as a normal user (compose `user:`), just run.
set -e

CMD="python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-9789} --no-server-header"

if [ "$(id -u)" = "0" ]; then
  mkdir -p /config
  chown -R "${PUID}:${PGID}" /config
  export HOME=/config
  exec setpriv --reuid="${PUID}" --regid="${PGID}" --clear-groups --no-new-privs $CMD
fi

exec $CMD
