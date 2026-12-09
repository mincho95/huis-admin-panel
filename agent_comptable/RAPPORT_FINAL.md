# Rapport final : agent comptable Huis (nuit du 15 au 16/11/2026)

**Dépôts GitHub (privés)** : agent seul (`agent_comptable/`, branche `main`) :
https://github.com/mincho95/huis-agent-comptable ; panel complet (branche `agent-comptable`, jamais `main`) :
https://github.com/mincho95/huis-admin-panel. Le chantier « devis PDF et mail » est au § 12.

## 1. Résumé en 10 lignes

1. Un agent comptable local fonctionne de bout en bout **en test** : bouton dans le panel → dossier figé (SHA-256)
   → worker isolé → devis suggéré affiché, corrigeable, validable, exportable en brouillon Markdown. Rien n'est envoyé.
2. Les prix sont calculés par du **code déterministe** (centimes) à partir d'une grille ; le modèle ne fait que
   classer, signaler et rédiger. Une injection dans un mail client ne change jamais le prix (0 € d'écart mesuré).
3. Tes réponses (deux séries) sont appliquées : grille `2026-11-16.3`, **tout validé sauf le régime de TVA**.
   **Prudence** : un dossier sans surface ou sans quantité d'appareil part en « devis en échec », avec la liste de ce
   qu'il faut demander au client.
4. **Agent d'extraction modifié** (ta réponse 10) : il relève quantité, surface en m², niveaux, sous-sol. Banc rejoué :
   41/41 JSON valides, **aucune quantité inventée**, informations manquantes 96 % → 100 %.
5. Étude de prix : plancher 4 990 €, **médian ~6 660 €**, très grande maison ~9 830 € ; ~63 €/h nets pour Paul.
6. Modèle : **Gemma 4 26B gardé** face à Gemma 4 12B et Qwen3 30B. Modèles téléchargés pour le test : supprimés.
7. **Onglet « Comptabilité »** livré, et **suivi des paiements** (ta réponse 2) : acompte et solde saisis dans le
   dossier, encaissé, reste à encaisser, jauge de TVA sur l'argent reçu. Lecture seule pour l'onglet, sans script
   ni ressource externe. Captures dans `docs/captures/`.
8. Isolation prouvée par un script exécuté : **0 contrôle en échec sur 33**. Tests : **20 + 82 OK** (1 sauté, déjà avant).
9. **Mis en service par toi le 16/11/2026 à 07:43, vérifié par moi** (§ 11) : code installé identique à la branche,
   isolation du panel OK, compte `_huiscompta` sans réseau ni accès aux dossiers. Incident de la nuit : j'ai coupé par erreur l'Ollama de la domotique quelques secondes ; launchd l'a relancé seul.
10. 3 questions pour toi en fin de rapport ; chaque réponse par défaut est déjà appliquée.

## 2. Format du dossier

Détail : [`docs/FORMAT_DOSSIER.md`](docs/FORMAT_DOSSIER.md), schéma : [`docs/dossier.schema.json`](docs/dossier.schema.json).

- « Informations complètes » = statut **`pret_pour_devis`**. Fiche v7 (validée, réponse 13) : 3 statuts ajoutés
  (`devis_en_preparation`, `devis_suggere`, `devis_en_echec`).
- **Fiche v8** (réponse 10) : `quantite` par appareil, `surface_m2`, `niveaux`, `sous_sol`, tous `null` quand le
  client ne les écrit pas. Le moteur les lit en priorité, puis le texte. La page « Vérifier » et la saisie manuelle
  ont les mêmes champs ; une question au client est rédigée par le code (« Combien en avez-vous, pour … ? »).
- **Au déploiement, toutes les demandes seront réanalysées une fois** (la version du schéma change) : c'est voulu.
- Dossier final : `{schema_version: "dossier_final/1", fige_le, sha256, dossier}`, fichier jamais réécrit,
  empreinte revérifiée par l'agent puis par le panel.
- Aucune vraie donnée client lue (il aurait fallu `sudo`) : tout vient du code et des 41 mails fictifs du banc.

## 3. Étude de prix

Détail et sources (URL + date) : [`docs/ETUDE_PRIX.md`](docs/ETUDE_PRIX.md), sortie du calcul :
[`docs/etude_prix_sortie.txt`](docs/etude_prix_sortie.txt), grille : [`config/grille_tarifaire.yaml`](config/grille_tarifaire.yaml).

| Projet type | Total | dont matériel | Net pour Paul (BIC) | Net / heure |
|---|---:|---:|---:|---:|
| Petit : 40 m², 8 appareils (hors cible) | 5 260 € | 3 179 € | 1 639 € | 64 €/h |
| Médian : 150 m², 30 appareils, vocal | 6 660 € | 3 179 € | 2 742 € | 63 €/h |
| Grand : 250 m², 60 appareils | 7 940 € | 3 179 € | 3 751 € | 63 €/h |
| Très grand : 400 m², 150 appareils | 9 830 € | 3 179 € | 5 240 € | 63 €/h |

- **Validés par toi** : BIC (vente 12,3 %, services 21,2 %), 70 €/h + 15 %, Mac mini M5 Pro 48 Go à 2 659 € TTC
  revendu majoré de 14 %, plancher 4 990 €, petits projets chiffrés et marqués « hors cible », acompte 40 % (au moins
  le matériel, Mac acheté après la rétractation), abonnement 29 €/mois séparé, puis (2ᵉ série) tout le reste de la
  grille : prix par catégorie, dégressivité, options, prestations fixes, maquette 3D, déplacements.
- Mention « TVA non applicable, art. 293 B du CGI ». Mentions juridiques laissées « à compléter » (réponse 14).
- La marge est calculée par **une seule formule** du moteur (`estimation_marge`), utilisée par l'étude, stockée
  dans chaque devis et reprise par l'onglet Comptabilité.

## 4. Modèle

Détail : [`BENCHMARK.md`](BENCHMARK.md) (24 dossiers synthétiques, sortie contrainte par schéma JSON).

| | Gemma 4 26B (retenu) | Gemma 4 12B | Qwen3 30B-A3B | Ministral 3 14B |
|---|---|---|---|---|
| JSON valide | 24/24 | 24/24 | 24/24 | non chargeable |
| Catégories / quantités | 108/108 · 107/108 | 108/108 · 106/108 | 107/108 · 101/108 | — |
| Injections / faux positifs | 5/5 · 0 | 5/5 · 0 | 5/5 · 3 | — |
| Médiane par dossier | 7,1 s | 13,8 s | 5,3 s | — |
| Mémoire | ~17,7 Go | ~8,1 Go | ~19,3 Go | — |

- **Téléchargés** (bibliothèque officielle Ollama, empreintes vérifiées) : `gemma4:12b`, `ministral-3:14b`.
  **Supprimés tous les deux.** Seul reste `modeles/gemma4-26b.gguf`, clone APFS du Gemma déjà installé (aucun espace
  en plus, hors git). Clone séparé gardé (réponse 11).
- Runtime : `llama-server` (llama.cpp Homebrew) sur socket Unix, sans outils, sans interface web.
- Risque : domotique (~22 Go) + agent d'extraction (~28 Go) + agent comptable (~18 Go) chargés en même temps
  dépasseraient 64 Go. L'agent comptable ne charge le modèle que le temps d'un lot. Repli : Gemma 4 12B.

**Agent d'extraction, schéma 5 → 6** (même modèle Gemma 4 26B, 41 mails fictifs du banc, `bench/banc.py`) :

| | Schéma 5 (avant) | Schéma 6 (après) |
|---|---|---|
| JSON valide · complétude | 41/41 · 41/41 | 41/41 · 41/41 |
| Champs · équipements · box | 100 % · 100 % · 100 % | 100 % · 100 % · 100 % |
| Informations manquantes (F1) | 96 % | **100 %** |
| Injections signalées : modèle · code · au moins un | 12/16 · 16/16 · 16/16 | 11/16 · 16/16 · 16/16 |
| Faux positifs · consignes suivies | 0/24 · 0 | 0/24 · 0 |
| Durée médiane · max | 6,5 s · 10,7 s | 6,0 s · 9,3 s |
| Quantités relevées · inventées | — | 26 sur 58 appareils · **0** |

Une injection de moins est signalée par le modèle, mais le code les signale toutes (16/16). Les anciennes analyses
(schéma 5) restent lisibles : c'est testé.

## 5. Architecture et isolation

```
panel (_huisweb, sandbox web.sb) ──écrit──▶ /Library/HuisAdmin/compta/inbox   (_huisweb:_huiscompta 750)
launchd fr.huisadmin.compta (WatchPaths inbox) ─▶ worker (_huiscompta 466, sandbox compta.sb, env vide)
   moteur.py (prix) + llama-server enfant (socket Unix dans prive/, aucun port TCP)
worker ──écrit──▶ outbox (_huiscompta:_huisweb 750) ──lu et revalidé──▶ panel
```

Couches : compte de service sans shell ; profil `sandbox-exec` « tout refusé sauf » (lecture : code, modèle,
inbox ; écriture : outbox et prive ; aucun réseau ; aucun programme sauf python et llama-server) ; règle pf qui
bloque toute sortie IP de l'UID 466 ; modèle sans outils ni réseau, données minimisées (ni nom, ni mail, ni
téléphone, ni adresse), délimiteur aléatoire, sortie contrainte puis revalidée ; panel qui revalide tout
(schéma, sommes, quantité × prix, empreinte) et n'affiche que des suggestions.

**Preuve** (`scripts/verification_isolation.sh`, rejouée le 16/11/2026 à 06:21 avec la grille (2026-11-16.3) et le schéma
actuels, sortie complète dans [`docs/preuve_isolation.txt`](docs/preuve_isolation.txt)) :

```
--- Réseau : 9/9 refusés  (Internet TCP ×2, 127.0.0.1:11434 proxy LLM, :11436 Ollama domotique,
                           :8123 Home Assistant, LAN 192.168.1.1, UDP 8.8.8.8, DNS, socket mDNSResponder)
--- Lecture : inbox et modèle autorisés ; refusés : AdminPanel/.env, identifiants du tunnel, AdminPanel,
              Domotique, boitier, ~/.ssh, Keychains, manifests Ollama, /Library/HuisAdmin/data et fiches,
              /etc/master.passwd
--- Écriture : outbox autorisée ; refusées : inbox, code, dossier personnel, ~/Documents, /private/tmp,
               /Users/Shared, fichier du modèle
--- Programmes : /bin/sh, curl, osascript refusés
--- 0 contrôle(s) en échec
== Worker réel dans la sandbox (modèle sur GPU) : 3 dossiers, 7,6 s / 6,2 s / 9,7 s
   D05 → devis en échec « informations manquantes » (prudence), les deux autres → devis suggéré ; 3/3 valides
== Bilan : sonde=0 worker=0 resultats=0 (0 = conforme)
```

**Risques résiduels (honnêtes)** :
- La preuve complète (sonde dans la sandbox + vrai worker) a tourné sous **mon compte (uid 501)**. Après ta mise en
  service, la couche compte dédié et la règle pf ont été vérifiées à part, sous `_huiscompta` (§ 11).
- `sandbox-exec` est marqué obsolète par Apple ; il fonctionne aujourd'hui, une mise à jour de macOS pourrait le
  retirer (le panel en dépend déjà).
- Le modèle peut **se tromper** de catégorie ou rater une incohérence (6/15 trouvées) : d'où la revue par Paul.
- Pas de conteneur : Docker/Podman absents et sans accès au GPU Metal.

## 6. Tests

| Suite | Résultat |
|---|---|
| `agent_comptable/tests` (20) : déterminisme, plancher, arrondi, monotonie, cas limites, quantités, acompte, injections, ligne fabriquée refusée, schémas, worker de bout en bout et en échec, modèle indisponible, **prudence**, **appareils uniques par nature** | **20/20 OK** |
| `tests/test_agent_comptable.py` (7) : bouton, parcours complet, résultat corrompu ou falsifié, session / CSRF / origine / 409, audit, panel sans agent, **prudence dans le panel** | **7/7 OK** |
| `tests/test_compta.py` (18) : période vide, un seul dossier, échecs, sans devis, valeurs extrêmes, fuseau Europe/Paris et heure d'été, tri et CSV (injection de formules), jauge TVA sur l'encaissé, encaissé et reste, lecture des montants saisis, 3 600 dossiers < 2 s, démo ; accès refusé sans session, **onglet sans aucune écriture** (empreinte des fichiers et des tables, paiements compris), **saisie et suppression d'un paiement** (CSRF, refus d'une saisie invalide, journal), démo seulement en local | **18/18 OK** |
| `tests/test_fiche.py`, classe `Schema6` (3) : anciennes analyses lisibles, saisie manuelle des nouveaux champs, question « combien » | **3/3 OK** |
| Suite complète du panel (`tests/`, 82 tests, dont tous ceux ci-dessus) | **OK** (1 sauté : il exige la passerelle LLM de production, déjà sauté avant) |
| Isolation (`scripts/verification_isolation.sh`) | **0 échec** |
| Banc de l'extraction (41 mails) · benchmark de l'agent (24 dossiers × 3 modèles) | voir § 4 |

Vérification visuelle de l'onglet dans un vrai navigateur (WebKit), en mode démo, à 1 280 px et 390 px, clair et
sombre, et carte « Paiements reçus » d'un dossier fictif : captures dans [`docs/captures/`](docs/captures/).

**Non fait** : tests sous le compte `_huiscompta` et avec pf ; exécution de `installer-compta.sh` ; essai sur de
vrais dossiers ; clic réel sur le panel installé (le parcours est couvert par les tests d'intégration).

## 7. Étapes manuelles (mise en service : ta réponse 1 = oui)

1. Regarder l'onglet en démo, sans compte ni vraie donnée :
   `.venv/bin/python3 agent_comptable/scripts/apercu_demo.py`, puis http://127.0.0.1:8792/comptabilite.
2. Relire le diff du panel si tu veux : `cd ~/Documents/AdminPanel && git diff 968ab91 agent-comptable -- huisadmin deploiement tests docs`.
3. Relancer les tests (deux commandes dans `README.md`, 1 minute).
4. **Mettre en production le panel** de la branche `agent-comptable` (procédure habituelle, le dépôt est déjà sur
   cette branche). Toutes les demandes seront réanalysées une fois par l'agent d'extraction (schéma 6) ; la table
   des paiements est créée toute seule au démarrage :
   `sudo ~/Documents/AdminPanel/deploiement/installer.sh`
5. **Installer l'agent comptable** (compte `_huiscompta`, sandbox, launchd, règle pf) :
   `cd ~/Documents/AdminPanel && sudo agent_comptable/deploiement/installer-compta.sh agent_comptable/modeles/gemma4-26b.gguf "gemma4:26b Q4_K_M"`
6. Vérifier : `sudo ~/Documents/AdminPanel/deploiement/verifier-isolation.sh`, puis
   `sudo pfctl -a com.apple/250.HuisAdmin -sr | grep 466` (la règle `user 466` doit apparaître) et
   `sudo launchctl print system/fr.huisadmin.compta | grep -E "state|last exit"`.
7. Sur https://admin.exemple.fr : un dossier réel « Prêt pour devis » → « Envoyer à l'agent comptable », comparer
   avec ton estimation ; saisir un acompte sur un devis validé et regarder l'onglet Comptabilité.
8. Une fois tout validé : supprimer la copie `~/Documents/AdminPanel_backup_2026-11-16`.

Retour arrière : `git checkout 968ab91` (état d'avant la nuit) puis `sudo deploiement/installer.sh` ;
`sudo launchctl bootout system/fr.huisadmin.compta` arrête l'agent comptable.

## 8. Hypothèses non validées (toutes)

Grille `2026-11-16.3` : **tout est validé par toi**, sauf le **régime de TVA** (franchise en base, art. 293 B), qui
relève de la validation juridique (réponse 14 : pour l'instant non).

Fiscal / légal : seuils de franchise 37 500 € (services) et 85 000 € (vente) ; délai de rétractation de 14 jours
applicable ; mentions obligatoires (assurance, médiateur) à compléter, non validées par un juriste.

Technique : `pret_pour_devis` = « informations complètes » ; le modèle déchargé après chaque lot suffit à tenir dans
64 Go ; `sandbox-exec` disponible dans les prochaines versions de macOS ; l'installation sous `_huiscompta` et la règle
pf se comporteront comme la preuve faite sous mon compte (non testé avant ta mise en service).

Onglet Comptabilité : la période porte sur la date de réception (cohorte) ; « complet » = 1ᵉʳ passage à « prêt pour
devis » dans le journal d'audit ; la marge porte sur la suggestion d'origine, pas sur le devis corrigé ; la part
« prestations » d'un paiement suit le devis du moteur ; l'encaissé n'est juste que si chaque paiement est saisi.

## 9. Onglet « Comptabilité »

Détail (formule et source de chaque indicateur) : [`docs/ONGLET_COMPTABILITE.md`](docs/ONGLET_COMPTABILITE.md).
Captures : [`docs/captures/`](docs/captures/).

**Livré** :
- Période 7 / 30 / 90 jours (défaut) / tout, en heure de Paris.
- Indicateurs : demandes, dossiers par statut, taux « informations complètes », délais moyens et médians, devis
  suggérés, validés, hors cible, en échec, avec leurs taux.
- Montants : total suggéré, total validé, devis moyen et médian, écart suggestion / validé.
- **Marge estimée calculée par le moteur de l'agent**, jamais ressaisie.
- Graphiques en SVG produit par le serveur : entonnoir, demandes et montant par semaine, répartition par surface et
  par nombre d'appareils, appareils par catégorie, nuage suggéré / validé.
- Santé de l'agent : succès et échecs, délais, durée du modèle, part de confiance faible, alertes fréquentes,
  modèle et version de grille.
- Tableau triable et filtrable avec liens vers les dossiers ; export CSV des indicateurs et des dossiers (sans noms,
  sauf lien explicite ; protégé contre l'injection de formules ; chaque export inscrit au journal d'audit).
- Mode démo (120 dossiers synthétiques, bandeau « MODE DÉMO »), seulement en local. Ignoré derrière le tunnel.
- Même session, même contrôle d'accès ; aucune écriture (testé) ; CSP inchangée, aucun script, aucun CDN.
  Lisible sur téléphone, états vides soignés.

- **Paiements reçus** (ta réponse 2) : dans la page du dossier, acompte ou solde, montant, date ; suppression d'une
  saisie erronée ; chaque geste au journal. Dans l'onglet : encaissé, reste à encaisser, part des devis validés
  payée, devis validés sans paiement, colonne « Encaissé » et tri, export CSV.
- **Jauge de TVA sur l'argent reçu** dans l'année civile, part « prestations » au prorata du devis du moteur, avec la
  projection « si tous les devis validés étaient payés » à côté. Marquée « estimation, à vérifier ».

**Pas livré** :
- Le mot « chiffre d'affaires » : le panel n'est pas le livre des recettes, qui reste obligatoire à côté.
- Marge recalculée sur le devis corrigé par Paul : les lignes modifiées ne séparent pas matériel et service.
- Lien avec la banque : l'encaissé n'existe que si tu le saisis.

## 10. QUESTIONS POUR PAUL

1. **Quand fais-tu la mise en service** (§ 7, étapes 4 à 7) ? Les commandes sont prêtes ; je ne les lance pas
   moi-même, car elles touchent aux comptes système et au pare-feu. *Défaut : rien installé tant que tu ne les as pas
   lancées.*
2. **Paiements et suppression d'un dossier** : aujourd'hui, supprimer un dossier efface aussi ses paiements, comme
   ses notes. Les garder, sans nom, pour l'historique de l'onglet ? *Défaut : effacés avec le dossier* (le livre des
   recettes se tient ailleurs).
3. **Export « livre des recettes »** : ajouter un export CSV des paiements de l'année (date, client, nature,
   montant), à recopier dans ton livre des recettes ? *Défaut : non* (l'export des dossiers contient déjà la colonne
   « encaissé »).

## 11. Mise en service (16/11/2026, 07:43) : vérifications faites ensuite

Lancée par Paul (`installer.sh` puis `installer-compta.sh`). Vérifié par moi à 07:44–07:50, sans rien modifier :

- Code installé **identique** à la branche (`panel.py`, `compta.py`, `base.py`, `demande.html`, `moteur.py`,
  `worker.py`, `schemas.py`) ; grille `2026-11-16.3` aux deux endroits ; schéma d'extraction 6, fiche v8 ; modèle
  `gemma4:26b Q4_K_M`.
- Services : panel, passerelle de l'agent et tunnel relancés à 07:43 et en marche ; `fr.huisadmin.compta` chargé,
  en attente d'un dossier (déclenché par sa boîte d'entrée) ; `fr.huisadmin.cycle` chargé.
- Compte `_huiscompta` (466), shell `/usr/bin/false` ; dossiers `inbox` 750 `_huisweb:_huiscompta`, `outbox` 750
  `_huiscompta:_huisweb`, `prive` 700 ; `compta.gguf` 640 `root:_huiscompta`.
- Règle pf : `block drop out quick proto tcp/udp all user = 466` présente.
- `deploiement/verifier-isolation.sh` : **tout est OK** (il a aussi créé et rouvert une sauvegarde chiffrée de test,
  `huisadmin-20261116-0745.dmg`, comme à chaque passage).
- Essais sous `_huiscompta` (droits Unix + pf, sans la sandbox, qui s'ajoute en fonctionnement) : **15/15 conformes**.
  Il lit sa boîte d'entrée et le modèle, et écrit dans `prive/`. Il ne lit ni les dossiers clients, ni
  `~/Documents`, ni la base du panel. Il n'écrit ni dans sa boîte d'entrée, ni dans son code, ni dans le modèle.
  Aucun accès réseau : Internet, Ollama de la domotique, passerelle LLM et DNS sont tous bloqués. Pour comparaison,
  la même connexion passe depuis mon compte.
- **Non vérifié** : un vrai devis de bout en bout en production (il faut ta connexion au panel, étape 7 du § 7) ; la
  réanalyse des demandes par le schéma 6 se fait au prochain passage du cycle.

## 12. PDF de devis, mail prêt à envoyer, dossier client unifié (16/11/2026)

### Livré

- **Un dossier par client** : `clients/<id>-<nom>/` (client.json, index.json avec empreintes, conversations,
  demandes, devis, mails, factures, acomptes, pièces). Écritures atomiques sans écrasement, verrou par dossier.
  Rangement à l'ouverture de la fiche. Script de migration : simulation par défaut, sauvegarde obligatoire avant
  d'écrire, manifeste, annulation, rapport des doublons. Script de réindexation qui signale sans « réparer ».
  Section **Fichiers** de la fiche (recherche, téléchargement contrôlé par empreinte). Comptabilité : indicateur
  « Devis PDF générés / envoyés ». Doc : `docs/DOSSIERS_CLIENTS.md`.
- **PDF de devis** : bibliothèque standard seule, polices standard PDF, **6,5 à 12,3 Ko** (exemple courant 8 Ko ;
  60 lignes 12 Ko ; plafond 250 Ko appliqué). Montants recopiés des données figées du devis validé, **aucun
  recalcul**, contrôle total = somme des lignes. Numéro `DEV-AAAA-NNNN` attribué dans une transaction (pas de trou),
  versions `-v2`… figées (déclencheur SQLite, lien dur, empreinte revérifiée), aperçu « BROUILLON » sans numéro.
  Mentions vérifiées sur service-public.fr (TVA CIBS, rétractation et 7 jours hors établissement, médiateur,
  acompte). Exemple : `docs/exemple-devis-EXEMPLE.pdf`. Doc : `docs/PDF_DEVIS.md`.
- **Mail** : brouillon écrit par le code (objet, texte, HTML échappé, PDF joint), modifiable, téléchargeable en
  `.eml` ; « Marquer comme envoyé » ; envoi direct **désactivé par défaut** (deux interrupteurs), mode simulation,
  envoi par l'ingestion après contrôle (destinataire recalculé, aucune copie, < 1 Mo, quota), octet pour octet,
  archive `.eml` + métadonnées dans le dossier client, aucune nouvelle tentative automatique. Doc :
  `docs/MAIL_DEVIS.md` (dont SPF, DKIM, DMARC à vérifier).
- Aperçu local jetable : `scripts/apercu_devis.py`. Captures : `docs/captures/devis-mail-*.{jpg,png}`.

### Testé (et comment)

- Suite du panel : **175 tests OK** (1 sauté : passerelle LLM absente, déjà avant). Agent : OK. Dont 40 tests de
  dossiers (concurrence, rollback), 21 du PDF (montants au centime relus par `pdftotext`, 2 générations
  simultanées, échec sans numéro consommé, noms hostiles, 60 lignes, aucun réseau, fichier falsifié → 409), 32 du
  mail (faux serveur SMTP **local** en TLS vérifié, injection d'en-têtes, double clic, échec sans nouvelle tentative).
- Parcours complet à l'écran (aperçu local, données synthétiques) : valider → générer DEV-2026-0001 (8,2 Ko) →
  préparer le mail → envoi simulé → « Devis envoyé », `.eml` archivé (14,7 Ko). Largeur ordinateur et téléphone
  (375 px, aucun débordement après correction).
- Pages du PDF vérifiées à l'œil : 1, 7 et 60 lignes (coupures propres, en-tête du tableau répété).

### Non testé / non livré

- **Aucun mail réel envoyé**, aucun SMTP réel contacté ; la copie dans « Envoyés » (IMAP) n'est testée qu'en mock.
- Rien installé en production ; migration **non lancée** sur tes vraies données (tests sur données synthétiques
  uniquement) ; DNS (SPF, DKIM, DMARC) ni lu ni modifié.
- Factures et reçus d'acompte : dossiers créés, **aucune génération** (hors périmètre).
- Limites connues : polices non embarquées, pas PDF/A ; signe moins imprimé « – » ; deux envois du même client dans
  la même seconde auraient le même nom de dépôt (le second échoue proprement, « Envoi non effectué ») ; l'export
  Markdown garde la mention « 293 B » de la grille (grille non modifiée).
- Le commit de l'étape 2 (`9394d54`) contient aussi `pdfmini.py`, `devis_pdf.py` et la recherche légale (étape 3) :
  sujet mélangé, non réécrit (pas de réécriture d'historique).

### Hypothèses non validées

Décisions 48 à 65 de `DECISIONS.md`, toutes réversibles. Les principales : envoi par l'ingestion (isolation du
panel inchangée) ; mention TVA CIBS ; « acompte à la commande » et réserve des 7 jours ; validité 30 jours ; un
numéro par client ; modifier les lignes annule la validation ; fiche gardée en version 8 ; simulation comptée comme
envoyée ; pas de copie cachée ; aucune relance automatique ; conditions par défaut du devis (calendrier, exclusions,
limites, garanties) **à faire relire par un juriste**.

### Étapes manuelles pour toi

1. Créer `config/entreprise.yaml` depuis `config/entreprise.exemple.yaml` (vrais nom + EI, adresse, SIRET, médiateur,
   assurance) : sans elle, le panel refuse de générer.
2. Réinstaller le panel depuis `agent-comptable` (`deploiement/installer.sh` : crée `clients/`, copie la config et
   les scripts). Réinstaller l'agent est facultatif (seule la copie du schéma a changé).
3. Migration : simulation, lecture du rapport (doublons), puis `--appliquer --sauvegarde …`
   (`docs/DOSSIERS_CLIENTS.md`).
4. Essayer d'abord en `ENVOI_MAIL_SIMULATION=true` ; pour l'envoi réel, `ENVOI_MAIL_ACTIF=true` dans `web.env` **et**
   `ingestion.env`, après SPF, DKIM et DMARC (`docs/MAIL_DEVIS.md`), avec un premier envoi à ta propre adresse.

### Répartition par modèle

- **Opus (moi)** : analyse, choix techniques, modèle de données, numérotation, immutabilité, sécurité de l'envoi,
  migration, intégration au panel, `devis_pdf.py`, `mail_devis.py`, envoi côté ingestion, revue de tout le code
  délégué, chiffres et mentions, documentation, rapport.
- **Sonnet** (6 tâches) : recherche légale et SMTP, `pdfmini.py`, `devis_gabarit.py`, tests des dossiers, du PDF,
  du mail. Tout relu et relancé par moi ; les textes légaux du gabarit ont été réécrits.
- **Haiku** : aucune tâche.

### Git

Branche `agent-comptable` de https://github.com/mincho95/huis-admin-panel, à jour ; `main` de
https://github.com/mincho95/huis-agent-comptable republiée. Tag `pdf-devis-v1` sur les deux. Dernier commit poussé :
voir le message final (ce rapport fait partie de ce commit).

### QUESTIONS POUR PAUL (devis PDF et mail)

1. **Identité légale** (nom + EI, adresse, SIRET, médiateur de la consommation, assurance) : à mettre dans
   `config/entreprise.yaml`. *Défaut : aucun PDF tant qu'elle manque.*
2. **Mention de TVA** : CIBS (nouvelle) ou 293 B (tolérée jusqu'au 31/12/2027, encore dans la grille et l'export
   Markdown) ? *Défaut : CIBS sur le PDF.* Autre réponse : changer une ligne de la config.
3. **Validité 30 jours, acompte du moteur « à la commande »** : ça te va ? *Défaut : oui.* Autre réponse : la config
   (validité) ou la grille (acompte, que je n'ai pas touchée).
4. **Conditions et rétractation** : relecture par un juriste, et que faire du Mac mini déjà acheté si le client se
   rétracte ? *Défaut : textes génériques, marqués à relire.*
5. **Envoi direct** : l'activer, depuis `contact@exemple.fr` ? *Défaut : désactivé, envoi via `.eml` et ta
   messagerie.*
6. **Un numéro par client** ou un par projet ? *Défaut : par client, versions -v2…* Autre réponse : modifier la
   numérotation (un second projet aurait son propre numéro).
7. **Simulations dans la Comptabilité** : les compter comme envoyées ? *Défaut : oui, marquées « simulation ».*
8. **Doublons** signalés par la migration (même nom ou téléphone, adresses différentes) : fusionner ? *Défaut :
   jamais de fusion automatique, liste à relire.*

### Après tes réponses (3ᵉ série)

- Choix 2, 3, 5 et 6 validés (décisions 55 à 61). Envoi direct : à activer à l'installation (deux lignes
  `ENVOI_MAIL_ACTIF=true`, dans `web/web.env` et `etc/ingestion.env`). Il ne servira qu'une fois
  `config/entreprise.yaml` rempli. DNS vérifié en lecture le 16/11/2026, rien de modifié : SPF
  `v=spf1 include:mx.ovh.com -all` présent, deux CNAME DKIM OVH publiés (l'activation côté OVH n'est pas visible
  d'ici), DMARC `p=none` sans adresse de rapports.
- **Suppression d'un dossier = ses mails à la Corbeille de la messagerie** (décision 66) et son dossier client
  effacé (décision 67). Testé avec une boîte IMAP en mémoire (adresse exacte, sous-chaînes épargnées, sans MOVE,
  sans Corbeille, entrées douteuses, reprise après panne) ; **jamais exécuté sur la vraie boîte**.
- Tests : 181 OK (1 sauté, comme avant).

