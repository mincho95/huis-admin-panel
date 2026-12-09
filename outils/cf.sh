#!/bin/zsh
# Appel à l'API Cloudflare avec le jeton CLOUDFLARE_API_TOKEN du .env.
# Le jeton passe par l'entrée standard de curl (--config -) : jamais dans la ligne de commande (visible par ps),
# jamais affiché, jamais journalisé.
# Usage : outils/cf.sh GET /zones?name=exemple.fr
#         outils/cf.sh POST /zones/<id>/dns_records corps.json     (corps JSON lu dans un fichier)
set -euo pipefail
cd "$(dirname "$0")/.."
methode=$1 chemin=$2 corps=${3:-}
jeton=$(/usr/bin/grep -m1 '^CLOUDFLARE_API_TOKEN=' .env | cut -d= -f2-)
[[ -n $jeton ]] || { print -u2 "CLOUDFLARE_API_TOKEN absent du .env (outils/saisir-secret.sh CLOUDFLARE_API_TOKEN)"; exit 1; }
args=(-sS --max-time 30 -X "$methode" "https://api.cloudflare.com/client/v4$chemin" -H "Content-Type: application/json")
[[ -n $corps ]] && args+=(--data-binary "@$corps")
printf 'header = "Authorization: Bearer %s"\n' "$jeton" | curl --config - "${args[@]}"
