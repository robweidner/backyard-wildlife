#!/bin/sh
# Starts, checks or stops the sharing service on this computer only.
#   cloud/tests/local.sh start | test | stop
# It uses ports 55421 and up. Stop removes only this project's containers and data.
set -eu
cd "$(dirname "$0")/../.."
case "${1:-}" in
  start)
    free=$(awk '/MemAvailable/ {print int($2 / 1024)}' /proc/meminfo 2>/dev/null || echo 9999)
    if [ "$free" -lt "${NEED_MB:-1200}" ]; then
      echo "Only ${free} MB of memory is available. Not starting." >&2
      exit 1
    fi
    env=cloud/supabase/functions/.env
    umask 077
    secret() { od -An -tx1 -N24 /dev/urandom | tr -d ' \n'; }
    add() { grep -q "^$1=" "$env" 2>/dev/null || printf '%s=%s\n' "$1" "$2" >> "$env"; }
    add CLEANUP_TOKEN "$(secret)"
    add SHARING_SITE http://127.0.0.1:8790/link
    add SERVICE_HOST 127.0.0.1:55421
    add HASH_KEY "$(secret)"
    # The local gateway writes over this header. A test sends a false one.
    add SENDER_HEADER x-real-ip
    supabase start --workdir cloud --yes \
      -x realtime,imgproxy,studio,logflare,vector,supavisor,postgres-meta < /dev/null
    ;;
  test) node --test cloud/tests/service.test.mjs ;;
  stop) supabase stop --workdir cloud --no-backup --yes < /dev/null ;;
  *) echo "Use start, test or stop" >&2; exit 2 ;;
esac
