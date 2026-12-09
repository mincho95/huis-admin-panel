#!/bin/bash
# Lance la passerelle de l'agent d'analyse dans la sandbox (appelé par launchd sous le compte _huisagent).
# Environnement vidé : aucune variable LLAMA_ARG_* ou PYTHON* ne peut modifier le comportement.
set -euo pipefail
APP=${HUIS_APP:-/Library/HuisAdmin/app}
RUN=${HUIS_RUN:-/Library/HuisAdmin/run}
MODELE=${HUIS_MODELE:-/Library/HuisAdmin/modeles/agent.gguf}
cd "$APP"
exec /usr/bin/env -i HOME=/var/empty PATH=/usr/bin:/bin LANG=fr_FR.UTF-8 \
  HUIS_LLM_INACTIVITE="${HUIS_LLM_INACTIVITE:-600}" HUIS_LLM_PLAFOND_HEURE="${HUIS_LLM_PLAFOND_HEURE:-120}" \
  /usr/bin/sandbox-exec -f "$APP/agent.sb" -D APP="$APP" -D MODELE="$MODELE" -D RUN="$RUN" \
  /opt/homebrew/bin/python3 -E -s -m huisadmin.passerelle_llm "$RUN/llm/llm.sock" "$MODELE" "$RUN/prive"
