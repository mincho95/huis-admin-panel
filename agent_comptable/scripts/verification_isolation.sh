#!/bin/bash
# Preuve d'isolation de l'agent comptable, sans droits administrateur :
#   1. reproduit l'arborescence de production dans un dossier de test (code copié, inbox, outbox, prive) ;
#   2. lance la sonde DANS la sandbox compta.sb, avec les mêmes paramètres que lancer-compta.sh ;
#   3. lance le vrai worker DANS la sandbox, avec le modèle (GPU), sur 3 dossiers synthétiques.
# Limite : tourne sous le compte de l'utilisateur courant (pas _huiscompta) ; les droits Unix du compte
# dédié et la règle pf (installer-compta.sh) s'ajoutent en production. Ici, seule la sandbox protège :
# c'est donc elle que l'on prouve.
# Usage : scripts/verification_isolation.sh CHEMIN_DU_MODELE.gguf
set -uo pipefail
SRC=$(cd "$(dirname "$0")/../.." && pwd)          # AdminPanel
MODELE=$(cd "$(dirname "$1")" && pwd)/$(basename "$1")
T=${HUIS_TEST_ISOLATION:-/private/tmp/claude-501/hci}   # chemin court : socket Unix < 104 octets
rm -rf "$T"; mkdir -p "$T/app/agent_comptable/config" "$T/app/agent_comptable/docs" "$T/app/agent_comptable/scripts" \
  "$T/inbox" "$T/outbox" "$T/prive"
cp "$SRC"/agent_comptable/*.py "$T/app/agent_comptable/"
cp "$SRC/agent_comptable/config/grille_tarifaire.yaml" "$T/app/agent_comptable/config/"
cp "$SRC/agent_comptable/docs/dossier.schema.json" "$T/app/agent_comptable/docs/"
cp "$SRC/agent_comptable/scripts/sonde_isolation.py" "$T/app/agent_comptable/scripts/"
cp "$SRC/agent_comptable/deploiement/compta.sb" "$T/app/"
( cd "$T/app" && /opt/homebrew/bin/python3 -E -s -c "
import json, sys
from agent_comptable import schemas
for k in ('D05', 'D15', 'D18'):
    d = json.load(open('$SRC/agent_comptable/tests/dossiers/%s.json' % k))['dossier']
    df = schemas.figer(d)
    nom = '%s-%s-0.json' % (d['id'], df['sha256'][:16])
    json.dump(df, open('$T/inbox/' + nom, 'w'), ensure_ascii=False)
    print('déposé', nom, '(%s)' % k)
" )
chmod -R a-w "$T/app" "$T/inbox"
SB=(/usr/bin/sandbox-exec -f "$T/app/compta.sb" -D APP="$T/app" -D MODELE="$MODELE" -D INBOX="$T/inbox"
    -D OUTBOX="$T/outbox" -D PRIVE="$T/prive")
ENV=(/usr/bin/env -i HOME="$T/prive" PATH=/usr/bin:/bin LANG=fr_FR.UTF-8 TMPDIR="$T/prive/")
echo "== Date : $(date '+%F %T') ; machine : $(sw_vers -productName) $(sw_vers -productVersion), $(uname -m)"
echo "== 1. Sonde dans la sandbox"
cd "$T/app"
"${ENV[@]}" "${SB[@]}" /opt/homebrew/bin/python3 -E -s "$T/app/agent_comptable/scripts/sonde_isolation.py" \
  "$T/inbox" "$T/outbox" "$T/prive" "$MODELE" \
  "$SRC/.env" "$SRC/run/cf/huisadmin.json" "$SRC" "$HOME/Documents/Domotique" "$HOME/Documents/boitier" \
  "$HOME/.ssh" "$HOME/Library/Keychains" "$HOME/Documents/Domotique/IA/models/manifests" \
  "/Library/HuisAdmin/data" "/Library/HuisAdmin/fiches" "/etc/master.passwd"
SONDE=$?
echo "== 2. Worker réel dans la sandbox (modèle sur GPU, 3 dossiers)"
"${ENV[@]}" "${SB[@]}" /opt/homebrew/bin/python3 -E -s -m agent_comptable.worker --inbox "$T/inbox" \
  --outbox "$T/outbox" --prive "$T/prive" --modele "$MODELE" --nom-modele "$(basename "$MODELE")"
WORKER=$?
chmod -R u+w "$T/app" "$T/inbox"
cd "$SRC" && /opt/homebrew/bin/python3 -I -c "
import json, glob, sys
sys.path.insert(0, '.')
from agent_comptable import schemas
n = 0
for f in sorted(glob.glob('$T/outbox/*.json')):
    r = json.load(open(f)); e = schemas.verifier_resultat(r)
    # D05 ne donne pas les quantités : la politique « prudence » de la grille doit le mettre en échec.
    n += not e and (r['statut'] == 'devis_suggere'
                    or r['statut'] == 'devis_en_echec' and (r['raison'] or '').startswith('informations manquantes'))
    print(r['job'], r['statut'], r['classification'], (r['chiffrage'] or {}).get('total_centimes'), 'valide' if not e else e)
print('résultats valides (suggestion, ou échec pour informations manquantes) :', n, '/ 3')
sys.exit(0 if n == 3 else 1)
"
RES=$?
echo "== Bilan : sonde=$SONDE worker=$WORKER resultats=$RES (0 = conforme)"
[[ $SONDE -eq 0 && $WORKER -eq 0 && $RES -eq 0 ]]
