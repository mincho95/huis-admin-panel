# Dossier par client

Un client = une adresse e-mail (règle de l'ingestion, inchangée) = **un dossier**, même avec plusieurs messages
et plusieurs devis. Code : `huisadmin/dossiers.py`. Racine : `HUIS_CLIENTS` (production `/Library/HuisAdmin/clients`,
`_huisweb:_huisweb` 700, hors de tout dossier servi). Sans `HUIS_CLIENTS`, le panel garde l'ancien fonctionnement.

```
clients/<id client>-<nom nettoyé>/
  client.json     identité, e-mail, téléphone, adresse du chantier, statut, messages, devis et mails (historique)
  index.json      inventaire : catégorie, chemin, nom, date, taille, SHA-256, demande / devis / numéro associés
  conversations/  copie de chaque message reçu (data/demandes/<id>.json) ; nouvelle copie si l'analyse le complète
  demandes/       dossiers figés envoyés à l'agent comptable : <job>-dossier_final.json
  devis/          <job>-suggestion.json (agent), <job>-valide.json (lignes validées), DEV-AAAA-NNNN[-vN].pdf + .json
  mails/          DEV-…-<horodatage>.eml (tel que parti, pièce jointe comprise) + .json (métadonnées)
  factures/ acomptes/   prévus, vides (aucune facture n'est générée)
  pieces/         pièces jointes du client (copies de data/pieces), nom d'origine nettoyé
```

- **Identifiant** : l'id du client (16 caractères hexadécimaux, celui de son premier message) ; le nom n'est
  ajouté que pour s'y retrouver et n'est jamais changé ensuite (le dossier est retrouvé par l'id).
- **Écriture sûre** : noms nettoyés (ASCII, `A-Z a-z 0-9 . _ -`, 120 caractères au plus, ni `/` ni `..`) ;
  fichier temporaire + `fsync` + lien dur (échoue si le nom existe : **aucun écrasement possible**) ; contenu
  différent sous un nom pris → nouveau nom `<nom>-<sha12>` ou refus ; verrou `fcntl` par dossier ; création du
  dossier sous verrou puis renommage (jamais de dossier à moitié créé).
- **Accès** : uniquement par la route authentifiée `GET /client/<id>/fichier?chemin=<catégorie>/<nom>`, pour un
  fichier **inscrit dans index.json** ; empreinte revérifiée à chaque téléchargement (fichier modifié → 409 et
  `fichier_altere` au journal) ; toujours en pièce jointe ; chaque téléchargement est au journal d'audit.
- **Mise à jour** : à chaque ouverture de la fiche d'un client, le panel copie ce qui manque (messages, pièces,
  dossiers figés, suggestions, devis validés) et met à jour `index.json` et `client.json`. Les originaux de
  `data/` ne sont jamais déplacés ni modifiés (ils appartiennent à l'ingestion, autre compte).
- **Lecture** : les fichiers du panel (devis, PDF, mails, inventaire) sont lus dans la nouvelle structure. Les
  messages sont lus d'abord dans `data/demandes` (l'ingestion y ajoute l'analyse après coup, la copie peut donc
  être plus ancienne), **avec repli sur leur copie** du dossier client si l'original manque.
- **Doublons** : même adresse = même dossier (automatique). Même nom ou même téléphone avec des adresses
  différentes : signalé par le script de migration, **jamais fusionné**.

## Interface

Fiche d'un client → section **Fichiers** : par catégorie, nom, date, taille, recherche par nom ou numéro de devis,
téléchargement individuel.

## Migration (simulation par défaut)

```bash
sudo -u _huisweb /Library/HuisAdmin/venv/bin/python3 /Library/HuisAdmin/app/agent_comptable/scripts/migrer_vers_dossiers_clients.py --data /Library/HuisAdmin/data --clients /Library/HuisAdmin/clients --db /Library/HuisAdmin/web/panel.sqlite --inbox /Library/HuisAdmin/compta/inbox
```

Affiche ce qui serait copié et les doublons possibles, sans rien écrire. Pour migrer, ajouter
`--appliquer --sauvegarde /Library/HuisAdmin/web/migration` : copie horodatée de `data/`, du dossier clients et
de la base (API de sauvegarde SQLite) **avant** toute écriture, hors des dossiers de données ; puis copie, contrôle
des empreintes (source = copie) et manifeste `clients/.migrations/<horodatage>.json`. Deuxième exécution :
« 0 fichier à copier ». La migration n'est pas indispensable : le panel range chaque client à l'ouverture de sa fiche.

**Retour arrière** : `--annuler clients/.migrations/<horodatage>.json` retire les fichiers créés (seulement s'ils
n'ont pas changé depuis) et les dossiers devenus vides ; ou restaurer la sauvegarde. Rien n'est à faire côté
`data/`, jamais modifié. Désactiver la fonction : retirer `HUIS_CLIENTS` de `deploiement/lancer-web.sh`.

## Inventaire

```bash
sudo -u _huisweb /Library/HuisAdmin/venv/bin/python3 /Library/HuisAdmin/app/agent_comptable/scripts/reindexer_clients.py --clients /Library/HuisAdmin/clients
```

Reconstruit chaque `index.json` depuis le disque, garde les métadonnées des fichiers inchangés, signale les fichiers
nouveaux, disparus et modifiés (code de sortie 1 dans les deux derniers cas ; un fichier modifié reçoit une alerte
dans l'index, visible dans la section Fichiers, et n'est jamais « réparé »).

## Tests

`tests/test_dossiers.py` (40 tests, données synthétiques) : noms dangereux (`../`, accents, caractères interdits,
500 caractères), idempotence, refus d'écrasement, versions, empreintes, réindexation, 8 fils en parallèle,
migration (simulation, refus sans sauvegarde ou sauvegarde dans `data/`, application, empreintes identiques,
originaux intacts, idempotence, retour arrière), section Fichiers, recherche, téléchargement, 404 / 409 / sans
session, repli sur la copie.
