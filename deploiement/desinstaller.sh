#!/bin/bash
# Retour arrière de installer.sh : arrête et retire les services, les règles pf et les comptes.
# Les DONNÉES (data, web, fiches, sauvegardes) et les secrets sont conservés sauf si --tout est passé.
# Les ressources Cloudflare (tunnel, DNS, Access, règles WAF) ne sont pas touchées : voir README.
# À lancer : sudo ./deploiement/desinstaller.sh [--tout]
set -uo pipefail
[[ $EUID -eq 0 ]] || { echo "À lancer avec sudo." >&2; exit 1; }
for s in sauvegarde tunnel web cycle agent pf; do
  launchctl bootout system /Library/LaunchDaemons/fr.huisadmin.$s.plist 2>/dev/null
  rm -f /Library/LaunchDaemons/fr.huisadmin.$s.plist
done
/sbin/pfctl -q -a com.apple/250.HuisAdmin -F all 2>/dev/null  # vide l'ancre ; pf reste dans son état
rm -f /etc/newsyslog.d/huisadmin.conf
rm -rf /Library/HuisAdmin/app /Library/HuisAdmin/venv /Library/HuisAdmin/run /Library/HuisAdmin/modeles
if [[ ${1:-} == --tout ]]; then
  rm -rf /Library/HuisAdmin /Library/Logs/HuisAdmin
  for u in _huisagent _huisingest _huisweb _huistunnel; do dscl . -delete /Users/$u 2>/dev/null; done
  for g in _huisagent _huisingest _huisweb _huistunnel _huisdata _huisllm; do dscl . -delete /Groups/$g 2>/dev/null; done
  echo "Tout est retiré (données comprises)."
else
  echo "Services, règles et code retirés ; données, secrets, sauvegardes, journaux et comptes conservés."
fi
