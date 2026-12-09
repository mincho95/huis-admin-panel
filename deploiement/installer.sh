#!/bin/bash
# Installation système de HuisAdmin : agent d'analyse isolé, cycle d'ingestion, panel web, tunnel Cloudflare,
# sauvegardes chiffrées.
# À lancer PAR L'ADMINISTRATEUR : sudo ./deploiement/installer.sh
# Idempotent : peut être relancé (mise à jour du code, des règles et des services).
#
# Ce que fait ce script (et rien d'autre) :
#   1. crée les comptes de service cachés, sans shell ni mot de passe :
#        _huisagent (460) : LLM ; _huisingest (461) : relève IMAP + file d'analyse ;
#        _huisweb (462) : panel ; _huistunnel (465) : tunnel Cloudflare
#      et les groupes _huisdata (463 : lecture des demandes) et _huisllm (464 : accès au socket de l'agent) ;
#   2. crée /Library/HuisAdmin (app, venv, modeles, etc, run, data, web, fiches, envois, tunnel, sauvegardes)
#      et /Library/Logs/HuisAdmin ;
#   3. copie le code (lecture seule, root) et crée l'environnement Python du panel (dépendances vérifiées
#      par empreinte SHA-256, --require-hashes) ;
#   4. clone le modèle GGUF (copie APFS instantanée, sans espace disque supplémentaire) ;
#   5. installe les secrets, jamais affichés : etc/ingestion.env (IMAP, _huisingest 600),
#      web/web.env (clé de session générée ici si absente, _huisweb 600), tunnel/huisadmin.json
#      (identifiants du tunnel, _huistunnel 600), etc/sauvegarde.phrase (générée ici si absente, root 600) ;
#   6. active pf et charge les règles HuisAdmin (ancre com.apple/250.HuisAdmin, /etc/pf.conf NON modifié) ;
#   7. installe et démarre les services launchd fr.huisadmin.{pf,agent,cycle,web,tunnel,sauvegarde} ;
#   8. installe la rotation des journaux (/etc/newsyslog.d/huisadmin.conf).
# Rien n'est modifié dans la domotique, dans Ollama ni dans le site exemple.fr.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "À lancer avec sudo." >&2; exit 1; }

SRC=$(cd "$(dirname "$0")/.." && pwd)
R=/Library/HuisAdmin
MODELE_SRC=${MODELE_SRC:-/Users/macminim5pro64go/Documents/Domotique/IA/models/blobs/sha256-a8bdd07a49b895083bb1420bb895ad9ab3e3b8f7d5cc42c7582ca0fa765eede2}
etape() { printf '\n== %s\n' "$*"; }

etape "Vérifications"
TUNNEL_ID=af3ca2d8-8daa-4477-a74d-3a78fc2765e8
for f in /opt/homebrew/bin/python3 /opt/homebrew/bin/llama-server /opt/homebrew/bin/cloudflared /usr/bin/sandbox-exec \
         "$MODELE_SRC" "$SRC/.env" "$SRC/run/cf/huisadmin.json" "$SRC/requirements.txt"; do
  [[ -e $f ]] || { echo "Manquant : $f" >&2; exit 1; }
done
grep -q '^IMAP_PASSWORD=.' "$SRC/.env" || { echo "IMAP_PASSWORD absent de $SRC/.env (outils/saisir-secret.sh)" >&2; exit 1; }

groupe() {  # nom gid
  dscl . -read "/Groups/$1" >/dev/null 2>&1 && return
  dscl . -create "/Groups/$1"; dscl . -create "/Groups/$1" PrimaryGroupID "$2"
  dscl . -create "/Groups/$1" RealName "HuisAdmin $1"; dscl . -create "/Groups/$1" Password '*'
  echo "groupe $1 ($2) créé"
}
compte() {  # nom uid gid
  dscl . -read "/Users/$1" >/dev/null 2>&1 && return
  dscl . -create "/Users/$1"
  dscl . -create "/Users/$1" UniqueID "$2"; dscl . -create "/Users/$1" PrimaryGroupID "$3"
  dscl . -create "/Users/$1" UserShell /usr/bin/false; dscl . -create "/Users/$1" NFSHomeDirectory /var/empty
  dscl . -create "/Users/$1" RealName "HuisAdmin $1"; dscl . -create "/Users/$1" Password '*'
  dscl . -create "/Users/$1" IsHidden 1
  echo "compte $1 ($2) créé"
}
etape "Comptes et groupes"
for id in 460 461 462 463 464 465; do  # refuse d'écraser un compte ou groupe existant qui n'est pas à nous
  for t in Users:UniqueID Groups:PrimaryGroupID; do
    n=$(dscl . -search "/${t%%:*}" "${t##*:}" $id 2>/dev/null | awk 'NR==1{print $1}')
    [[ -z $n || $n == _huis* ]] || { echo "ID $id déjà pris par $n : arrêt." >&2; exit 1; }
  done
done
groupe _huisagent 460; groupe _huisingest 461; groupe _huisweb 462; groupe _huisdata 463; groupe _huisllm 464
groupe _huistunnel 465
compte _huisagent 460 460; compte _huisingest 461 461; compte _huisweb 462 462; compte _huistunnel 465 465
dseditgroup -o edit -a _huisingest -t user _huisdata
dseditgroup -o edit -a _huisweb -t user _huisdata     # le panel LIT les demandes (jamais d'écriture)
dseditgroup -o edit -a _huisingest -t user _huisllm

etape "Dossiers"
install -d -o root -g wheel -m 755 $R $R/app $R/app/huisadmin $R/modeles $R/run /Library/Logs/HuisAdmin
install -d -o root -g _huisingest -m 750 $R/etc
install -d -o _huisagent -g _huisllm -m 750 $R/run/llm
install -d -o _huisagent -g _huisagent -m 700 $R/run/prive
install -d -o _huisingest -g _huisdata -m 750 $R/data
install -d -o _huisweb -g _huisweb -m 700 $R/web          # base du panel + web.env
install -d -o _huisweb -g _huisweb -m 750 $R/fiches       # fiches pour le futur agent comptable
install -d -o _huisweb -g _huisingest -m 750 $R/envois    # réponses déposées par le panel, envoyées par l'ingestion
install -d -o _huisweb -g _huisweb -m 700 $R/clients      # un dossier par client (devis PDF, mails archivés)
install -d -o _huisweb -g _huistunnel -m 750 $R/run/web   # socket du panel : seul le tunnel peut s'y connecter
install -d -o _huistunnel -g _huistunnel -m 700 $R/tunnel
install -d -o root -g wheel -m 700 $R/sauvegardes
L=/Library/Logs/HuisAdmin
for x in agent:_huisagent:_huisagent cycle:_huisingest:_huisdata web:_huisweb:_huisweb \
         tunnel:_huistunnel:_huistunnel sauvegarde:root:wheel; do
  IFS=: read -r n u g <<<"$x"; touch $L/$n.log; chown $u:$g $L/$n.log; chmod 640 $L/$n.log
done

etape "Code (lecture seule)"
install -o root -g wheel -m 644 "$SRC"/huisadmin/*.py $R/app/huisadmin/
for d in gabarits statique; do
  rm -rf $R/app/huisadmin/$d; cp -R "$SRC/huisadmin/$d" $R/app/huisadmin/
  chown -R root:wheel $R/app/huisadmin/$d; chmod -R u=rwX,go=rX $R/app/huisadmin/$d
done
install -d -o root -g wheel -m 755 $R/app/agent_comptable $R/app/agent_comptable/scripts  # outils des dossiers clients
for f in migrer_vers_dossiers_clients.py reindexer_clients.py; do
  install -o root -g wheel -m 644 "$SRC/agent_comptable/scripts/$f" $R/app/agent_comptable/scripts/
done
for f in agent.sb ingestion.sb web.sb pf-huisadmin.conf tunnel.yml; do
  install -o root -g wheel -m 644 "$SRC/deploiement/$f" $R/app/
done
for f in lancer-agent.sh lancer-cycle.sh lancer-web.sh sauvegarder.sh; do
  install -o root -g wheel -m 755 "$SRC/deploiement/$f" $R/app/
done
grep -q "^tunnel: $TUNNEL_ID$" $R/app/tunnel.yml || { echo "tunnel.yml ne correspond pas au tunnel $TUNNEL_ID" >&2; exit 1; }

etape "Environnement Python du panel (dépendances épinglées, empreintes vérifiées)"
if ! cmp -s "$SRC/requirements.txt" $R/venv/requirements.txt 2>/dev/null \
   || [[ $($R/venv/bin/python3 -V 2>&1) != $(/opt/homebrew/bin/python3 -V) ]]; then
  rm -rf $R/venv
  /opt/homebrew/bin/python3 -m venv $R/venv
  $R/venv/bin/python3 -m pip install -q --disable-pip-version-check --no-cache-dir --no-deps --require-hashes \
    --only-binary :all: -r "$SRC/requirements.txt"
  install -o root -g wheel -m 644 "$SRC/requirements.txt" $R/venv/requirements.txt
  chown -R root:wheel $R/venv; chmod -R go-w $R/venv
fi
$R/venv/bin/python3 -m pip list --disable-pip-version-check 2>/dev/null | grep -iE "argon2|jinja2|waitress"

etape "Modèle"
if [[ ! -f $R/modeles/agent.gguf || $(stat -f %z "$MODELE_SRC") != $(stat -f %z $R/modeles/agent.gguf) ]]; then
  rm -f $R/modeles/agent.gguf
  cp -c "$MODELE_SRC" $R/modeles/agent.gguf  # clone APFS : copie indépendante, sans espace en plus
fi
chown root:_huisagent $R/modeles/agent.gguf; chmod 640 $R/modeles/agent.gguf
echo "modèle : $(stat -f %z $R/modeles/agent.gguf) octets"

etape "Secret IMAP (jamais affiché)"
( umask 077; grep '^IMAP_' "$SRC/.env" > $R/etc/ingestion.env.tmp )
chown _huisingest:_huisingest $R/etc/ingestion.env.tmp; chmod 600 $R/etc/ingestion.env.tmp
mv $R/etc/ingestion.env.tmp $R/etc/ingestion.env
ls -l $R/etc/ingestion.env

etape "Secrets du panel, du tunnel et des sauvegardes (jamais affichés)"
nouveau_secret() { /opt/homebrew/bin/python3 -I -c "import secrets; print(secrets.token_urlsafe(48))"; }
if ! grep -q '^SESSION_KEY=.' $R/web/web.env 2>/dev/null; then
  ( umask 077; { cat $R/web/web.env 2>/dev/null || true; printf 'SESSION_KEY=%s\n' "$(nouveau_secret)"; } > $R/web/web.env.tmp )
  mv $R/web/web.env.tmp $R/web/web.env; echo "clé de session du panel créée"
fi
chown _huisweb:_huisweb $R/web/web.env; chmod 600 $R/web/web.env
# Identité légale pour les devis PDF (hors dépôt) : copiée si elle existe, sinon la génération du PDF le signale.
[[ -f "$SRC/config/entreprise.yaml" ]] && install -o _huisweb -g _huisweb -m 600 "$SRC/config/entreprise.yaml" $R/web/entreprise.yaml
install -o _huistunnel -g _huistunnel -m 600 "$SRC/run/cf/huisadmin.json" $R/tunnel/huisadmin.json
if [[ ! -s $R/etc/sauvegarde.phrase ]]; then
  ( umask 077; nouveau_secret > $R/etc/sauvegarde.phrase ); echo "phrase de passe des sauvegardes créée"
fi
chown root:wheel $R/etc/sauvegarde.phrase; chmod 600 $R/etc/sauvegarde.phrase
ls -l $R/web/web.env $R/tunnel/huisadmin.json $R/etc/sauvegarde.phrase

etape "Pare-feu pf (ancre com.apple/250.HuisAdmin)"
/sbin/pfctl -e 2>/dev/null || true
/sbin/pfctl -q -a com.apple/250.HuisAdmin -f $R/app/pf-huisadmin.conf
/sbin/pfctl -a com.apple/250.HuisAdmin -s rules

etape "Rotation des journaux"
install -o root -g wheel -m 644 "$SRC/deploiement/newsyslog-huisadmin.conf" /etc/newsyslog.d/huisadmin.conf

etape "Services launchd"
for s in pf agent cycle web tunnel sauvegarde; do
  p=/Library/LaunchDaemons/fr.huisadmin.$s.plist
  launchctl bootout system "$p" 2>/dev/null || true
  install -o root -g wheel -m 644 "$SRC/deploiement/fr.huisadmin.$s.plist" "$p"
  launchctl bootstrap system "$p"
  echo "fr.huisadmin.$s démarré"
done

etape "Terminé"
cat <<FIN
Vérification :            sudo $SRC/deploiement/verifier-isolation.sh
Compte du panel :         cd $R/app && sudo -u _huisweb $R/venv/bin/python3 -E -s -m huisadmin.comptes creer <login>
Phrase des sauvegardes :  sudo cat $R/etc/sauvegarde.phrase   (à copier dans ton gestionnaire de mots de passe)
FIN
