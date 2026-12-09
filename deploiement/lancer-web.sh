#!/bin/bash
# Lance le panel dans la sandbox (appelé par launchd sous le compte _huisweb).
# Environnement vidé ; le panel n'écoute que sur un socket Unix, lu uniquement par le tunnel Cloudflare.
set -euo pipefail
R=/Library/HuisAdmin
APP=$R/app VENV=$R/venv DATA=$R/data WEB=$R/web FICHES=$R/fiches RUNWEB=$R/run/web ENVOIS=$R/envois CLIENTS=$R/clients
CI=$R/compta/inbox CO=$R/compta/outbox
# Agent comptable activé seulement s'il est installé (agent_comptable/deploiement/installer-compta.sh).
COMPTA=(); [[ -d $CI && -d $APP/agent_comptable ]] && COMPTA=(HUIS_COMPTA_INBOX="$CI" HUIS_COMPTA_OUTBOX="$CO")
cd "$APP"
exec /usr/bin/env -i HOME=/var/empty PATH=/usr/bin:/bin LANG=fr_FR.UTF-8 \
  HUIS_DATA="$DATA" HUIS_WEB_DB="$WEB/panel.sqlite" HUIS_WEB_ENV="$WEB/web.env" HUIS_FICHES="$FICHES" \
  HUIS_ORIGINE=https://admin.exemple.fr HUIS_PANEL_SOCK="$RUNWEB/panel.sock" HUIS_RELEVE="$RUNWEB/releve-demandee" HUIS_ENVOIS="$ENVOIS" \
  HUIS_CLIENTS="$CLIENTS" HUIS_ENTREPRISE="$WEB/entreprise.yaml" \
  ${COMPTA[@]+"${COMPTA[@]}"} /usr/bin/sandbox-exec -f "$APP/web.sb" -D APP="$APP" -D VENV="$VENV" -D DATA="$DATA" -D WEB="$WEB" \
  -D FICHES="$FICHES" -D RUNWEB="$RUNWEB" -D ENVOIS="$ENVOIS" -D COMPTA_INBOX="$CI" -D COMPTA_OUTBOX="$CO" -D CLIENTS="$CLIENTS" \
  "$VENV/bin/python3" -E -s -m huisadmin.panel
