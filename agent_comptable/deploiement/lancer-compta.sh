#!/bin/bash
# Lance le worker de l'agent comptable dans la sandbox compta.sb (appelé par launchd sous _huiscompta,
# quand le dossier inbox/ change). Traite les dossiers en attente puis s'arrête (modèle déchargé).
# Environnement vidé : aucune variable LLAMA_ARG_* ou PYTHON* ne peut modifier le comportement.
set -euo pipefail
C=/Library/HuisAdmin/compta
APP=$C/app MODELE=/Library/HuisAdmin/modeles/compta.gguf INBOX=$C/inbox OUTBOX=$C/outbox PRIVE=$C/prive
NOM_MODELE=$(cat $C/app/modele.nom 2>/dev/null || echo inconnu)
SHA_MODELE=$(cat $C/app/modele.sha256 2>/dev/null || echo "")
cd "$APP"
exec /usr/bin/env -i HOME="$PRIVE" PATH=/usr/bin:/bin LANG=fr_FR.UTF-8 TMPDIR="$PRIVE/" \
  /usr/bin/sandbox-exec -f "$APP/compta.sb" -D APP="$APP" -D MODELE="$MODELE" -D INBOX="$INBOX" \
  -D OUTBOX="$OUTBOX" -D PRIVE="$PRIVE" \
  /opt/homebrew/bin/python3 -E -s -m agent_comptable.worker --inbox "$INBOX" --outbox "$OUTBOX" --prive "$PRIVE" \
  --modele "$MODELE" --nom-modele "$NOM_MODELE" ${SHA_MODELE:+--sha-modele "$SHA_MODELE"}
