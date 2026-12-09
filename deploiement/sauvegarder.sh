#!/bin/bash
# Sauvegarde chiffrée de HuisAdmin : image disque AES-256 (hdiutil, natif macOS), 30 jours de rétention.
# Contenu : demandes et pièces jointes (data), fiches, base du panel (copie cohérente via sqlite3 .backup)
# et secrets du panel (web.env). Le mot de passe IMAP n'y est pas (tu l'as par ailleurs).
# La phrase de passe est dans etc/sauvegarde.phrase (root, 600), générée à l'installation : garde-la aussi
# dans ton gestionnaire de mots de passe, sinon les sauvegardes sont illisibles si le Mac est perdu.
# Restauration : voir README, section « Sauvegardes ».
set -euo pipefail
R=/Library/HuisAdmin
DEST=$R/sauvegardes
PHRASE=$R/etc/sauvegarde.phrase
GARDER_JOURS=30
[[ $EUID -eq 0 ]] || { echo "À lancer en root." >&2; exit 1; }
tmp=$(mktemp -d /private/tmp/huis-sauvegarde.XXXXXX)
trap 'rm -rf "$tmp"' EXIT
mkdir "$tmp/huisadmin"
# Tests -f : ne jamais créer en root une base ou un fichier absents (le panel ne pourrait plus les ouvrir).
[[ -f $R/web/panel.sqlite ]] && /usr/bin/sqlite3 "$R/web/panel.sqlite" ".backup '$tmp/huisadmin/panel.sqlite'"
[[ -f $R/web/web.env ]] && cp -p "$R/web/web.env" "$tmp/huisadmin/"
cp -Rp "$R/data" "$R/fiches" "$tmp/huisadmin/"
[[ -d $R/clients ]] && cp -Rp "$R/clients" "$tmp/huisadmin/"
nom=$DEST/huisadmin-$(date +%Y%m%d-%H%M).dmg
tr -d '\n' < "$PHRASE" | /usr/bin/hdiutil create -quiet -encryption AES-256 -stdinpass -format UDZO \
  -volname huisadmin -srcfolder "$tmp/huisadmin" "$nom"
chmod 600 "$nom"
find "$DEST" -name 'huisadmin-*.dmg' -mtime +$GARDER_JOURS -delete
echo "$(date '+%F %T') sauvegarde $(basename "$nom") $(du -h "$nom" | cut -f1), $(ls "$DEST" | wc -l | tr -d ' ') conservée(s)"
