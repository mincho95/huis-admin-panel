#!/bin/bash
# Installation de l'agent comptable, À LANCER PAR PAUL APRÈS RELECTURE : sudo ./installer-compta.sh MODELE.gguf NOM
#   ex. : sudo agent_comptable/deploiement/installer-compta.sh agent_comptable/modeles/gemma4-26b.gguf "gemma4:26b Q4_K_M"
# Prérequis : HuisAdmin déjà installé (deploiement/installer.sh) avec la branche agent-comptable.
# Ce que fait ce script (et rien d'autre) :
#   1. crée le compte de service caché _huiscompta (466), sans shell ni mot de passe, et son groupe ;
#   2. crée /Library/HuisAdmin/compta/{app,inbox,outbox,prive} :
#        inbox  _huisweb:_huiscompta 750 (le panel dépose, l'agent lit) ;
#        outbox _huiscompta:_huisweb 750 (l'agent écrit, le panel lit) ; prive _huiscompta 700 ;
#   3. copie le code (lecture seule, root) dans compta/app ET dans /Library/HuisAdmin/app (schémas lus par le panel) ;
#   4. clone le modèle (copie APFS) en /Library/HuisAdmin/modeles/compta.gguf, root:_huiscompta 640 ;
#   5. recharge les règles pf (deploiement/pf-huisadmin.conf, qui bloque toute sortie IP de l'UID 466) ;
#   6. installe le service launchd fr.huisadmin.compta (déclenché par inbox/) et relance le panel.
# Rien n'est modifié dans la domotique, Ollama, Home Assistant ni le site.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "À lancer avec sudo." >&2; exit 1; }
[[ $# -eq 2 && -f $1 ]] || { echo "Usage : sudo $0 MODELE.gguf \"nom du modèle\"" >&2; exit 1; }
SRC=$(cd "$(dirname "$0")/../.." && pwd)
R=/Library/HuisAdmin C=/Library/HuisAdmin/compta
[[ -d $R/app/huisadmin ]] || { echo "HuisAdmin n'est pas installé." >&2; exit 1; }
for t in Users:UniqueID Groups:PrimaryGroupID; do
  n=$(dscl . -search "/${t%%:*}" "${t##*:}" 466 2>/dev/null | awk 'NR==1{print $1}')
  [[ -z $n || $n == _huiscompta ]] || { echo "ID 466 déjà pris par $n : arrêt." >&2; exit 1; }
done
if ! dscl . -read /Groups/_huiscompta >/dev/null 2>&1; then
  dscl . -create /Groups/_huiscompta; dscl . -create /Groups/_huiscompta PrimaryGroupID 466
  dscl . -create /Groups/_huiscompta Password '*'
fi
if ! dscl . -read /Users/_huiscompta >/dev/null 2>&1; then
  dscl . -create /Users/_huiscompta; dscl . -create /Users/_huiscompta UniqueID 466
  dscl . -create /Users/_huiscompta PrimaryGroupID 466; dscl . -create /Users/_huiscompta UserShell /usr/bin/false
  dscl . -create /Users/_huiscompta NFSHomeDirectory /var/empty; dscl . -create /Users/_huiscompta Password '*'
  dscl . -create /Users/_huiscompta IsHidden 1; dscl . -create /Users/_huiscompta RealName "HuisAdmin agent comptable"
fi
install -d -o root -g wheel -m 755 $C $C/app $C/app/agent_comptable $C/app/agent_comptable/config $C/app/agent_comptable/docs
install -d -o _huisweb -g _huiscompta -m 750 $C/inbox
install -d -o _huiscompta -g _huisweb -m 750 $C/outbox
install -d -o _huiscompta -g _huiscompta -m 700 $C/prive
touch /Library/Logs/HuisAdmin/compta.log; chown _huiscompta:_huiscompta /Library/Logs/HuisAdmin/compta.log
chmod 640 /Library/Logs/HuisAdmin/compta.log
for d in $C/app $R/app; do
  install -d -o root -g wheel -m 755 $d/agent_comptable $d/agent_comptable/config $d/agent_comptable/docs
  install -o root -g wheel -m 644 "$SRC"/agent_comptable/*.py $d/agent_comptable/
  install -o root -g wheel -m 644 "$SRC/agent_comptable/config/grille_tarifaire.yaml" $d/agent_comptable/config/
  install -o root -g wheel -m 644 "$SRC/agent_comptable/docs/dossier.schema.json" $d/agent_comptable/docs/
done
install -o root -g wheel -m 644 "$SRC/agent_comptable/deploiement/compta.sb" $C/app/
install -o root -g wheel -m 755 "$SRC/agent_comptable/deploiement/lancer-compta.sh" $C/app/
printf '%s\n' "$2" > $C/app/modele.nom
case $(basename "$1") in sha256-*) basename "$1" | cut -c8- > $C/app/modele.sha256;; *) shasum -a 256 "$1" | cut -c1-64 > $C/app/modele.sha256;; esac
chmod 644 $C/app/modele.nom $C/app/modele.sha256
rm -f $R/modeles/compta.gguf; cp -c "$1" $R/modeles/compta.gguf
chown root:_huiscompta $R/modeles/compta.gguf; chmod 640 $R/modeles/compta.gguf
install -o root -g wheel -m 644 "$SRC/deploiement/pf-huisadmin.conf" $R/app/
install -o root -g wheel -m 644 "$SRC/deploiement/web.sb" $R/app/
install -o root -g wheel -m 755 "$SRC/deploiement/lancer-web.sh" $R/app/
/sbin/pfctl -q -a com.apple/250.HuisAdmin -f $R/app/pf-huisadmin.conf
/sbin/pfctl -a com.apple/250.HuisAdmin -s rules | grep 466
p=/Library/LaunchDaemons/fr.huisadmin.compta.plist
launchctl bootout system "$p" 2>/dev/null || true
install -o root -g wheel -m 644 "$SRC/agent_comptable/deploiement/fr.huisadmin.compta.plist" "$p"
launchctl bootstrap system "$p"
launchctl kickstart -k system/fr.huisadmin.web
echo "Agent comptable installé. Vérification : sudo -u _huiscompta (voir README de agent_comptable)."
