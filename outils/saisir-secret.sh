#!/bin/zsh
# Saisie masquée d'un secret dans ../.env (droits 600).
# Le secret n'est jamais affiché, jamais passé en argument (invisible pour `ps`), jamais journalisé.
# Usage : outils/saisir-secret.sh IMAP_PASSWORD
set -eu
cle=${1:-IMAP_PASSWORD}
[[ $cle =~ '^[A-Z][A-Z0-9_]*$' ]] || { print -u2 "Nom de clé invalide : $cle"; exit 1 }
cd ${0:A:h}/..
umask 077
read -rs "val?Valeur de $cle (la saisie ne s'affiche pas) : "; print
[[ -n $val ]] || { print -u2 "Valeur vide : rien n'a été écrit."; exit 1 }
[[ $val != *$'\n'* ]] || { print -u2 "Retour à la ligne interdit."; exit 1 }
touch .env && chmod 600 .env
{ grep -v "^$cle=" .env || true; print -r -- "$cle=$val" } > .env.tmp
mv .env.tmp .env && chmod 600 .env
unset val
print "$cle enregistré dans $PWD/.env (droits $(stat -f %Lp .env))."
