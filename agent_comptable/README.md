# Agent comptable Huis

Transforme un dossier client figé (« informations complètes ») en **suggestion de devis**, que Paul relit, corrige
et valide dans le panel. Rien n'est jamais envoyé au client. Grille validée par Paul le 16/11/2026, sauf le régime de TVA (hypothèse non validée).

```
panel (_huisweb) ──dossier figé + SHA-256──▶ inbox/ ──▶ worker (_huiscompta, sandbox, sans réseau)
                                                          ├─ moteur.py : prix en centimes, déterministe
                                                          └─ llama-server (socket Unix) : classement,
                                                             incohérences, injections, libellés
panel ◀──revalidation complète── outbox/ ◀── devis_suggere / devis_en_echec (JSON)
```

| Fichier | Rôle |
|---|---|
| `config/grille_tarifaire.yaml` | tous les tarifs (format JSON + commentaires `#`) |
| `moteur.py` | calcul du devis ; le modèle ne fournit jamais de montant ni de quantité retenue |
| `modele.py` | appel du modèle local (llama.cpp), prompt anti-injection, sortie contrainte par schéma |
| `worker.py` | lit `inbox/`, écrit `outbox/` de façon atomique ; produit toujours un résultat valide |
| `schemas.py` | figer / vérifier un dossier, schémas de la sortie du modèle et du résultat |
| `deploiement/` | profil sandbox, lanceur, service launchd, installateur (non exécuté) |
| `docs/` | format du dossier, étude de prix, preuve d'isolation, recherches |
| `BENCHMARK.md`, `DECISIONS.md`, `RAPPORT_FINAL.md` | choix du modèle, décisions, rapport de la nuit |

## Tester (depuis `~/Documents/AdminPanel`, branche `agent-comptable`)

```bash
.venv/bin/python3 -m unittest discover -s agent_comptable/tests -t .
```

```bash
.venv/bin/python3 -m unittest discover -s tests
```

```bash
agent_comptable/scripts/verification_isolation.sh agent_comptable/modeles/gemma4-26b.gguf
```

La 3ᵉ commande lance la sonde et le vrai worker (avec le modèle, ~20 s) dans la sandbox, sous ton compte, dans
`/private/tmp/claude-501/hci`. Elle a besoin de `agent_comptable/modeles/gemma4-26b.gguf` (clone local du modèle
de la domotique, non versionné) ; pour le recréer sans utiliser d'espace disque :

```bash
cp -c ~/Documents/Domotique/IA/models/blobs/sha256-a8bdd07a49b8* agent_comptable/modeles/gemma4-26b.gguf
```

Aperçu de l'onglet Comptabilité avec les données de démonstration (120 dossiers synthétiques ; panel jetable sur
un dossier temporaire vide, 127.0.0.1 uniquement), puis ouvrir http://127.0.0.1:8792/comptabilite :

```bash
.venv/bin/python3 agent_comptable/scripts/apercu_demo.py
```

Captures : `docs/captures/`. Indicateurs et formules : `docs/ONGLET_COMPTABILITE.md`.

Chiffres de l'étude de prix : `python3 -I agent_comptable/scripts/etude_prix.py`.
Benchmark : `python3 -I agent_comptable/scripts/benchmark.py NOM fichier.gguf`.

## Installer (à faire par Paul, après relecture)

Pré-requis : le panel installé depuis la branche `agent-comptable` (son `deploiement/installer.sh` habituel).

```bash
sudo agent_comptable/deploiement/installer-compta.sh agent_comptable/modeles/gemma4-26b.gguf "gemma4:26b Q4_K_M"
```

Le script crée le compte `_huiscompta` (466), les dossiers `/Library/HuisAdmin/compta/{app,inbox,outbox,prive}`,
copie le code et le modèle, recharge pf (blocage réseau de l'UID 466), installe `fr.huisadmin.compta` et relance
le panel. Il ne touche ni la domotique, ni Ollama, ni Home Assistant.

## Lancer / arrêter

Il n'y a rien à lancer : launchd démarre le worker quand le panel dépose un dossier dans `inbox/` ; il traite,
puis s'arrête et décharge le modèle. Pour forcer un passage, ou arrêter l'agent :

```bash
sudo launchctl kickstart system/fr.huisadmin.compta
```

```bash
sudo launchctl bootout system/fr.huisadmin.compta
```

Sans l'agent, le panel continue de fonctionner (la section devis est masquée si `HUIS_COMPTA_INBOX` n'est pas
défini). Journal : `/Library/Logs/HuisAdmin/compta.log`.

## Utiliser

Dans le panel, sur un dossier en statut « Prêt pour devis » : **Envoyer à l'agent comptable** → statut « Devis en
préparation » → quelques secondes plus tard « Devis suggéré » (ou « Devis en échec » avec la raison). S'il manque
la surface ou la quantité d'un appareil, le devis est « en échec » et la raison liste les questions à poser au
client (choix « prudence » de Paul ; `informations_manquantes.politique` dans la grille). Paul corrige
les lignes, **Valide** (statut « Devis validé »), puis exporte un **brouillon Markdown**.
Quand l'argent arrive, Paul saisit l'acompte ou le solde dans la carte **Paiements reçus** du dossier.
L'onglet **Comptabilité** (`/comptabilite`) résume l'activité de devis et l'encaissé saisi ; il ne modifie rien. Chaque étape est inscrite au journal d'audit (ajout seul).

## Devis PDF, mail et dossier client

Une fois le devis **validé**, la carte **Devis PDF et mail** du dossier : **Générer le PDF** (numéro
`DEV-AAAA-NNNN`, ~8 Ko, rangé dans le dossier du client) → **Préparer le mail** (objet et texte écrits d'après le
devis, à relire et retoucher) → **Télécharger en .eml** (à envoyer depuis ta messagerie, puis « Marquer comme
envoyé ») ou **Envoyer** si l'envoi direct est activé. La section **Fichiers** liste tout le dossier du client.
Détails : `docs/PDF_DEVIS.md`, `docs/MAIL_DEVIS.md`, `docs/DOSSIERS_CLIENTS.md` ; exemple :
`docs/exemple-devis-EXEMPLE.pdf`.

Réglages (rien à installer, bibliothèque standard seule) :

- `config/entreprise.yaml` (copie de `config/entreprise.exemple.yaml`, hors dépôt) : nom + EI, adresse, SIRET,
  e-mail, mention de TVA, médiateur ; sans elle, la génération est refusée avec la liste de ce qui manque.
  `deploiement/installer.sh` la copie vers `/Library/HuisAdmin/web/entreprise.yaml`.
- Envoi direct : désactivé par défaut. `ENVOI_MAIL_ACTIF=true` dans `web/web.env` **et** `etc/ingestion.env` ;
  `ENVOI_MAIL_SIMULATION=true` (web.env) pour tout essayer sans rien envoyer.
- Migration des dossiers existants : `scripts/migrer_vers_dossiers_clients.py` (simulation par défaut, puis
  `--appliquer --sauvegarde …`, annulable avec `--annuler`) ; commandes exactes dans `docs/DOSSIERS_CLIENTS.md`.
  Contrôle d'intégrité : `scripts/reindexer_clients.py`.

Essai local sans compte ni vraie donnée (envoi en simulation), puis ouvrir l'adresse affichée :

```bash
.venv/bin/python3 agent_comptable/scripts/apercu_devis.py
```
