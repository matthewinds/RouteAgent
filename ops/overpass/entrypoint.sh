#!/bin/bash
set -euo pipefail
# The HTTP worker must traverse this new runtime volume. No experiment volume
# is mounted here. The upstream image owns all database initialization/updates.
chmod 755 /db
if [[ ! -f /db/init_done ]]; then
  # Import first; do not hold the query service offline while downloading a
  # multi-day replication backlog. The supervised updater catches up online.
  OVERPASS_DIFF_URL='' OVERPASS_STOP_AFTER_INIT=true \
    /docker-entrypoint.sh /app/docker-entrypoint.sh
fi
if [[ ! -s /db/replicate_id ]]; then
  # This state belongs to the checksum-verified regional extract, not the
  # current replication head. Replaying one overlapping minute is safe.
  sequence=$(sed -n 's/^sequenceNumber=//p' /source/singapore.state.txt)
  [[ "$sequence" =~ ^[0-9]+$ ]] && [[ "$sequence" -gt 0 ]]
  printf '%s\n' "$((sequence - 1))" > /db/replicate_id
  chown overpass:overpass /db/replicate_id
fi
exec /docker-entrypoint.sh /app/docker-entrypoint.sh
