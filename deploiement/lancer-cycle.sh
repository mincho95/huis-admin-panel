#!/bin/bash
# Lance un cycle d'ingestion + analyse dans la sandbox (appelé par launchd sous le compte _huisingest).
set -euo pipefail
APP=${HUIS_APP:-/Library/HuisAdmin/app}
DATA=${HUIS_DATA:-/Library/HuisAdmin/data}
ENV=${HUIS_ENV:-/Library/HuisAdmin/etc/ingestion.env}
LLM=${HUIS_LLM_SOCK:-/Library/HuisAdmin/run/llm/llm.sock}
ENVOIS=${HUIS_ENVOIS:-/Library/HuisAdmin/envois}
cd "$APP"
exec /usr/bin/env -i HOME=/var/empty PATH=/usr/bin:/bin LANG=fr_FR.UTF-8 \
  HUIS_DATA="$DATA" HUIS_ENV="$ENV" HUIS_LLM_SOCK="$LLM" HUIS_ENVOIS="$ENVOIS" \
  /usr/bin/sandbox-exec -f "$APP/ingestion.sb" -D APP="$APP" -D DATA="$DATA" -D ENV="$ENV" -D LLM="$LLM" -D ENVOIS="$ENVOIS" \
  /opt/homebrew/bin/python3 -E -s -m huisadmin.cycle "$@"
