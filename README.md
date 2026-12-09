# HuisAdmin — panel des demandes de devis exemple.fr

Les mails reçus sur contact@exemple.fr sont relevés, transformés en données propres par un agent IA local
(Gemma 4, sans aucun pouvoir) puis affichés sur https://admin.exemple.fr. Chaque demande produit une fiche
JSON, prête pour le futur agent comptable ([format des données](docs/format-des-donnees.md)).

Rien de ce projet ne touche le site exemple.fr, la domotique, Ollama ni Jellyfin.

## Architecture

```
 OVH (IMAPS)                                   Internet
     │                                            │
 [B] ingestion  _huisingest ── socket ──► [A] agent _huisagent        Cloudflare : WAF (France seulement,
     │  pf : mail OVH (IMAPS, SMTPS)      llama-server + Gemma 4      limite de débit sur /connexion)
     │  sandbox : écrit data/ seulement   pf : AUCUN réseau           + Access (code par e-mail)
     ▼                                    sandbox                              │
 data/demandes/*.json  (lecture seule pour le panel)                tunnel _huistunnel
     │                                                              pf : Cloudflare seulement
     ▼                                                                         │
 [C] panel  _huisweb ◄──────────── socket Unix run/web/panel.sock ─────────────┘
     pf : AUCUN réseau ; sandbox ; Argon2id + TOTP ; base SQLite, fiches/
```

Chaque bloc a son compte de service caché, sans shell ni mot de passe, son profil `sandbox-exec` et ses
règles pf (ancre `com.apple/250.HuisAdmin`, `/etc/pf.conf` non modifié).

| Compte | UID | Rôle | Réseau autorisé |
|---|---|---|---|
| `_huisagent` | 460 | LLM (analyse des mails) | aucun |
| `_huisingest` | 461 | relève IMAP, file d'analyse, envoi des réponses | IMAPS et SMTPS vers ssl0.ovh.net |
| `_huisweb` | 462 | panel web | aucun (socket Unix seulement) |
| `_huistunnel` | 465 | tunnel Cloudflare | réseau Cloudflare (443, 7844) et DNS |

Groupes : `_huisdata` (463, lecture des demandes : ingestion et panel), `_huisllm` (464, socket de l'agent).

Emplacements :

| Chemin | Contenu | Propriétaire |
|---|---|---|
| `/Library/HuisAdmin/app` | code, profils sandbox, scripts | root, lecture seule |
| `/Library/HuisAdmin/venv` | Python du panel (dépendances épinglées) | root |
| `/Library/HuisAdmin/modeles/agent.gguf` | modèle Gemma 4 (clone APFS) | root:_huisagent 640 |
| `/Library/HuisAdmin/data` | demandes, pièces jointes, état IMAP | _huisingest:_huisdata 750 |
| `/Library/HuisAdmin/web` | base du panel, `web.env` (clé de session, secrets TOTP) | _huisweb 700 |
| `/Library/HuisAdmin/fiches` | fiches finales pour l'agent comptable | _huisweb 750 |
| `/Library/HuisAdmin/envois` | réponses à envoyer, déposées par le panel | _huisweb:_huisingest 750 |
| `/Library/HuisAdmin/tunnel/huisadmin.json` | identifiants du tunnel | _huistunnel 600 |
| `/Library/HuisAdmin/etc/ingestion.env` | mot de passe IMAP | _huisingest 600 |
| `/Library/HuisAdmin/etc/sauvegarde.phrase` | phrase de passe des sauvegardes | root 600 |
| `/Library/HuisAdmin/sauvegardes` | images disque chiffrées | root 700 |
| `/Library/Logs/HuisAdmin/*.log` | journaux (aucun secret) | un fichier par service |

## Installation

Prérequis (Homebrew) : `python@3.15`, `llama.cpp` (llama-server), `cloudflared`, `qrencode`. Modèle Gemma 4
26B A4B déjà présent dans la domotique (chemin dans `deploiement/installer.sh`, variable `MODELE_SRC`).

1. Mot de passe IMAP, saisie masquée, écrit dans `.env` (600, jamais affiché) :
   ```bash
   ~/Documents/AdminPanel/outils/saisir-secret.sh IMAP_PASSWORD
   ```
2. Identifiants du tunnel : `run/cf/huisadmin.json` (créé avec le tunnel, voir « Cloudflare »).
3. Installation (idempotente, relançable) puis vérification :
   ```bash
   sudo ~/Documents/AdminPanel/deploiement/installer.sh
   ```
   ```bash
   sudo ~/Documents/AdminPanel/deploiement/verifier-isolation.sh
   ```
4. Compte du panel (mot de passe de 12 caractères minimum, QR code TOTP à scanner, code de confirmation) :
   ```bash
   cd /Library/HuisAdmin/app && sudo -u _huisweb /Library/HuisAdmin/venv/bin/python3 -E -s -m huisadmin.comptes creer minoche
   ```
   Supprimer un compte : même commande avec `supprimer <login>`.
5. Phrase de passe des sauvegardes, à copier dans ton gestionnaire de mots de passe :
   ```bash
   sudo cat /Library/HuisAdmin/etc/sauvegarde.phrase
   ```

## Déploiement d'une nouvelle version

Modifier le code dans `~/Documents/AdminPanel`, lancer les tests, puis relancer l'installateur : il recopie le
code, reconstruit l'environnement Python si `requirements.txt` ou Python a changé, et redémarre les services.

```bash
cd ~/Documents/AdminPanel && .venv/bin/python3 -m unittest discover -s tests -t .
```
```bash
sudo ~/Documents/AdminPanel/deploiement/installer.sh
```

Si la version du schéma change (`huisadmin/schema.py`), chaque demande déjà analysée est réanalysée une
fois au cycle suivant ; en cas d'échec, l'ancienne analyse est gardée. La passerelle de l'agent charge le
schéma au démarrage : si tu déploies à la main au lieu de l'installateur, relance-la
(`sudo launchctl kickstart -k system/fr.huisadmin.agent`).

## Exploitation

**Connexion** : https://admin.exemple.fr → Cloudflare Access envoie un code à l'adresse de l'administrateur
(seule adresse autorisée dans la règle Access) → mot de passe + code TOTP du panel. Session Access : 24 h ;
session du panel : 30 min d'inactivité, 12 h au maximum. Après 5 échecs, blocage de 30 s doublé à chaque échec (max 1 h).

**Services** (launchd, relancés automatiquement) :

| Service | Rôle | Fréquence |
|---|---|---|
| `fr.huisadmin.agent` | passerelle LLM | permanent |
| `fr.huisadmin.cycle` | relève des mails + analyse | toutes les 5 min |
| `fr.huisadmin.web` | panel | permanent |
| `fr.huisadmin.tunnel` | tunnel Cloudflare | permanent |
| `fr.huisadmin.pf` | recharge les règles pf | démarrage + toutes les heures |
| `fr.huisadmin.sauvegarde` | sauvegarde chiffrée | chaque jour à 3 h 30 |

```bash
sudo launchctl print system/fr.huisadmin.web | grep -E "state|pid|last exit"
```
```bash
sudo launchctl kickstart -k system/fr.huisadmin.web
```

**Journaux** : `/Library/Logs/HuisAdmin/{agent,cycle,web,tunnel,sauvegarde}.log`, rotation par newsyslog
(1 Mo, 7 archives). Les actions faites dans le panel (connexions, échecs, changements de statut, saisies,
exports) sont dans le journal d'audit, page « Journal » du panel.

```bash
sudo tail -f /Library/Logs/HuisAdmin/cycle.log
```

**Clients** : une adresse e-mail = un client. La liste montre une ligne par client (« réponse reçue » quand
il a écrit après ta dernière réponse) ; sa page réunit le dossier fusionné et le fil des échanges, reçus et
envoyés. Index : `/Library/HuisAdmin/data/clients/<adresse>.json`.

**Répondre à un client** : sur la page d'une demande, section « Réponse au client » : le mail est déjà
rédigé (questions sur ce qui manque comprises). Retouche-le, clique sur « Envoyer », confirme. Le panel le
dépose dans `/Library/HuisAdmin/envois/` ; launchd lance aussitôt l'ingestion, qui l'envoie depuis
contact@exemple.fr (SMTP OVH, port 465) au client qui a écrit (le panel ne peut pas choisir l'adresse).
Résultat et historique sur la même page, quelques secondes plus tard. Au plus 30 envois par 24 h.
Bouton « Relever les mails » (liste des demandes) : relève immédiate au lieu d'attendre 5 minutes.

**Supprimer un dossier** : page du client, carte « Supprimer ce dossier ». « Supprimer » efface le dossier
(demandes, pièces jointes, réponses envoyées, saisies) ; « Spam » fait de même et bloque l'adresse : ses
prochains mails sont ignorés. L'effacement est fait par l'ingestion au cycle suivant (quelques secondes).
Les mails restent dans la boîte OVH. Une demande effacée n'est jamais réimportée
(`data/etat/supprimes.json`) ; les adresses bloquées sont stockées sous forme d'empreinte
(`data/etat/bloques.json`). Purge automatique : un dossier sans échange depuis 3 ans est effacé.

**Mails ignorés** : spam marqué par OVH, mails de plus de 10 Mo, adresses bloquées (bouton « Spam »), et
les codes de connexion Cloudflare Access (`noreply@notify.cloudflare.com`), qui ne sont pas des demandes.

**Formulaire du site** (`DevApp/publication/site/demande.php`), protections avant tout envoi de mail :
origine `https://exemple.fr` ou `www` obligatoire, champ piège invisible (rempli = faux succès, rien
envoyé), puis jeton Cloudflare Turnstile vérifié auprès de Cloudflare. La clé secrète Turnstile est dans
`huis-secrets.php`, à côté du dossier `www` chez OVH (jamais dans `www`, jamais dans le dépôt).

**Mises à jour** :
- `brew upgrade python@3.15` puis relancer l'installateur (il reconstruit l'environnement du panel) ;
- `brew upgrade cloudflared` puis `sudo launchctl kickstart -k system/fr.huisadmin.tunnel` (pas de mise à
  jour automatique de cloudflared) ;
- dépendances Python : changer la version dans `requirements.txt` avec l'empreinte du nouveau fichier,
  obtenue ainsi, puis relancer l'installateur :
  ```bash
  cd ~/Documents/AdminPanel && .venv/bin/python3 -m pip download --no-deps --only-binary :all: -d /private/tmp/whl waitress==X.Y.Z && .venv/bin/python3 -m pip hash /private/tmp/whl/*
  ```

## Calendrier

Onglet « Calendrier » : https://admin.exemple.fr/calendrier

**Vues et saisie** : mois, semaine, jour et planning (planning par défaut sur téléphone). Création en cliquant
sur un créneau ou sur « Nouvel événement ». Déplacement et redimensionnement à la souris (confirmation
demandée). Filtre par type.

| Types | Statuts |
|---|---|
| RDV devis, visite technique, intervention, relance, autre | prévu, confirmé, fait, annulé |

Un chevauchement de créneau est signalé sur la fiche de l'événement, sans bloquer.

**Accueil** : bloc « Cette semaine ». Les relances en retard sont en rouge. Après l'envoi d'un devis, une
relance est proposée 7 jours plus tard, jamais créée sans clic.

**Page d'un client** : carte « Rendez-vous » et bouton « Planifier un RDV » (client, adresse et devis
pré-remplis).

**Heures** : stockées en UTC (table `evenements` de la base du panel), affichées et saisies en heure de Paris.
Une heure qui n'existe pas (passage à l'heure d'été, entre 2 h et 3 h fin mars) est refusée.

**Mail au client** : après création, modification d'horaire ou d'adresse, ou annulation d'un RDV lié à un
client, la fiche affiche un aperçu modifiable (destinataire : adresse du dossier client, objet, texte). Rien
ne part sans clic sur « Envoyer ». « Ne pas prévenir le client » retire la proposition.

- Pièce jointe `.ics` : même identifiant à chaque envoi, numéro de séquence incrémenté ; annulation = `.ics` de type CANCEL.
- Aucun montant ni devis dans le mail. Les relances ne sont jamais annoncées au client.
- Envoi par le chemin des devis : le panel dépose `<id>-<horodatage>-rdv.eml` dans la boîte d'envoi, l'ingestion le contrôle et l'envoie depuis contact@exemple.fr.
- Réglages identiques au mail de devis : `ENVOI_MAIL_ACTIF=true` dans `web.env` ET dans `ingestion.env` ; `ENVOI_MAIL_SIMULATION=true` dans `web.env` pour tester (le mail est seulement archivé).
- Copie du mail envoyé dans le dossier du client (catégorie Mails, nom `RDV-<n>-<nature>-…`).
- En cas d'échec : message sur la fiche, événement conservé, aperçu reproposé pour renvoyer.
- Client sans adresse fiable : envoi bloqué.

**Abonnement depuis un agenda externe** : carte « Abonnement depuis votre agenda », en bas de la page
Calendrier, bouton « Créer / Régénérer l'adresse ». L'adresse `https://admin.exemple.fr/agenda/<jeton>.ics`
n'est affichée qu'une fois (seule son empreinte est gardée). La régénérer révoque l'ancienne.
Contenu : titre, date, heure, lieu (60 derniers jours et à venir). Ni notes, ni téléphone, ni montant.

⚠️ À faire dans Cloudflare avant qu'un agenda externe puisse s'abonner :
- Access protège tout `admin.exemple.fr` : il faut une application Access « Bypass » limitée au chemin `admin.exemple.fr/agenda/` ;
- la règle WAF « France seulement » bloquera les serveurs de Google Agenda ou d'iCloud situés hors de France : ajouter une exception pour ce chemin.

Le jeton (256 bits) reste la seule protection de ce chemin.

**Rappels** : à chaque cycle (toutes les 5 min), l'ingestion lit `envois/agenda.json` (publié par le panel à
chaque modification). Pour chaque événement prévu ou confirmé, relances comprises, elle envoie un rappel :
- la veille à 18 h ;
- le jour même à 7 h (heure de Paris).

Un rappel manqué de plus de 6 h n'est pas envoyé. Rappels déjà envoyés : `data/etat/rappels.json`.
Nécessite `ENVOI_MAIL_ACTIF=true` dans `ingestion.env`. Destinataire : `RAPPEL_A` dans `ingestion.env`
(sinon contact@exemple.fr). Pour le définir, remplacer l'adresse par la sienne :

```bash
sudo sh -c 'echo RAPPEL_A=ton.adresse@example.com >> /Library/HuisAdmin/etc/ingestion.env'
```

**Bibliothèque** : FullCalendar 5.11.5 est servie localement (`huisadmin/statique/fullcalendar/`, licence MIT,
empreinte npm vérifiée). Version 5 et non 6 : la v6 injecte ses styles, ce que la CSP du panel interdit. La
police d'icônes a été retirée (voir `huisadmin/statique/fullcalendar/MODIFICATIONS.txt`).

**Agents IA** : aucun accès au calendrier (ni la passerelle LLM, ni l'agent comptable).

## Sauvegardes et restauration

Chaque nuit, `sauvegarder.sh` crée `/Library/HuisAdmin/sauvegardes/huisadmin-AAAAMMJJ-HHMM.dmg` : image
disque chiffrée AES-256 contenant les demandes et pièces jointes, les fiches, la base du panel (copie
cohérente) et `web.env`. 30 jours conservés. Pas dedans : le mot de passe IMAP (à ressaisir) et les
identifiants du tunnel (récupérables chez Cloudflare).

⚠️ Les sauvegardes sont pour l'instant sur le même Mac : elles protègent d'une erreur ou d'une corruption,
pas d'une panne du disque ou d'un vol. Prévu : copie sur disque externe.

Sauvegarde immédiate :
```bash
sudo /Library/HuisAdmin/app/sauvegarder.sh
```

Restauration (remplacer `AAAAMMJJ-HHMM`) :
```bash
sudo launchctl bootout system/fr.huisadmin.web; sudo launchctl bootout system/fr.huisadmin.cycle
```
```bash
sudo sh -c 'tr -d "\n" < /Library/HuisAdmin/etc/sauvegarde.phrase | hdiutil attach -readonly -stdinpass -mountpoint /private/tmp/huis-restau /Library/HuisAdmin/sauvegardes/huisadmin-AAAAMMJJ-HHMM.dmg'
```
```bash
sudo sh -c 'R=/Library/HuisAdmin S=/private/tmp/huis-restau; rm -f $R/web/panel.sqlite-wal $R/web/panel.sqlite-shm; cp -Rp $S/data/. $R/data/; cp -Rp $S/fiches/. $R/fiches/; cp -p $S/panel.sqlite $S/web.env $R/web/; hdiutil detach $S'
```
```bash
sudo launchctl bootstrap system /Library/LaunchDaemons/fr.huisadmin.web.plist; sudo launchctl bootstrap system /Library/LaunchDaemons/fr.huisadmin.cycle.plist
```
Sur un autre Mac : installer d'abord (étapes 1 à 3), recréer `etc/sauvegarde.phrase` avec la phrase gardée
dans le gestionnaire de mots de passe, puis restaurer.

## Cloudflare

Ressources créées (compte 82986c0c…4943, zone exemple.fr 24a864a1…d706) :

| Ressource | Identifiant | Détail |
|---|---|---|
| Tunnel « huisadmin » | af3ca2d8-8daa-4477-a74d-3a78fc2765e8 | configuration locale `deploiement/tunnel.yml` |
| DNS `admin.exemple.fr` | 70088d1897518a3e95bc37bf84ca9767 | CNAME proxifié vers `af3ca2d8-….cfargotunnel.com` |
| Application Access « HuisAdmin » | 2dcc4013-542c-4bea-b538-f1bab8731f42 | code par e-mail, session 24 h, une seule adresse autorisée |
| Règle WAF personnalisée | ruleset b16de829fc2e494a8bb2909429572ff5 | bloque admin.exemple.fr hors de France |
| Limite de débit | ruleset 97c7ae3ba3c74984b6004975a32645b8 | POST /connexion : 5 / 10 s par IP |
| DNS DKIM (OVH MX Plan) | `ovhmo-selector-1/2._domainkey` | CNAME DNS only vers `…ov.dkim.mail.ovh.net` |
| DNS DMARC | `_dmarc` | TXT `v=DMARC1; p=none` (passer à `p=quarantine` une fois `dkim=pass` constaté) |
| Widget Turnstile « exemple.fr » | clé publique 0x4AAAAAAGClmizn-lxPECnc | formulaire du site, mode géré, domaine exemple.fr |

Le tunnel vérifie lui-même le jeton Access (`audTag` dans `tunnel.yml`) : une requête qui contourne Access
n'atteint jamais le panel. Le panel ne fait confiance à l'en-tête `CF-Connecting-IP` que s'il vient du tunnel
(socket) ou d'une adresse Cloudflare.

Changer l'adresse autorisée : Zero Trust → Access → Applications → HuisAdmin → Policies.
Pays autorisés : Security → WAF → Custom rules.

**Jeton API temporaire** : il n'a servi qu'à créer ces ressources ; le tunnel n'en a pas besoin. Une fois
révoqué (dash.cloudflare.com → My Profile → API Tokens → Roll/Delete), le retirer du `.env` :
```bash
sed -i '' '/^CLOUDFLARE_API_TOKEN=/d' ~/Documents/AdminPanel/.env
```

## Désinstallation

```bash
sudo ~/Documents/AdminPanel/deploiement/desinstaller.sh
```
Retire services, règles pf, code et environnement Python ; garde données, secrets, sauvegardes et comptes.
Avec `--tout`, retire aussi les données et les comptes. Les ressources Cloudflare restent (à supprimer dans
le tableau de bord).

## Développement

```bash
cd ~/Documents/AdminPanel && python3 -m venv .venv && .venv/bin/pip install --require-hashes -r requirements.txt
```
```bash
cd ~/Documents/AdminPanel && .venv/bin/python3 -m unittest discover -s tests -t .
```
Banc d'essai de l'agent (41 mails fictifs) : `bench/` et [rapport de la phase 1](bench/RAPPORT_PHASE1.md).
Le panel refuse de démarrer sans origine `https://` : cookies `__Host-` toujours `Secure`.
