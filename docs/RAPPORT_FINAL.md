# Rapport final — HuisAdmin (16/11/2026)

Les demandes de devis reçues sur contact@exemple.fr sont relevées toutes les 5 minutes et analysées par un
agent local. Elles sont consultables sur https://admin.exemple.fr derrière trois verrous : Cloudflare Access
(code par e-mail), mot de passe Argon2id et TOTP. Chaque demande produit une fiche JSON versionnée pour le
futur agent comptable.

Vérification d'installation (`verifier-isolation.sh`, 16/11/2026 00:12) : **54 contrôles OK, 0 échec**.
Tests unitaires : 53 OK (1 sauté sans l'agent en marche). Banc d'essai de l'agent (41 mails fictifs) :
41/41 sorties valides, 0 instruction injectée suivie, 0 faux positif.

## Checklist

### Mission
- [x] Relève des mails de contact@exemple.fr (OVH IMAPS, lecture seule) → JSON structuré
- [x] Agent IA local sans aucun pouvoir : pas de réseau, pas d'accès aux fichiers, sortie contrainte par un
      schéma JSON et revalidée par le code
- [x] Détection des informations manquantes et questions à poser au client (calculées par le code)
- [x] Formulaire de vérification manuelle quand l'agent a un doute
- [x] Fiche finale documentée pour le futur agent comptable (`docs/format-des-donnees.md`, `schema-fiche.json`)
- [x] Schéma adapté au métier : appareils déjà présents + marques, box/applications
- [x] Site exemple.fr, domotique, Ollama et Jellyfin non modifiés (exemple.fr vérifié : 200)

### Architecture A/B/C séparée
- [x] A (agent) `_huisagent` : aucun réseau (pf), sandbox, socket réservé au groupe `_huisllm`
- [x] B (ingestion) `_huisingest` : IMAPS OVH seulement, écrit uniquement `data/`
- [x] C (panel) `_huisweb` : aucun réseau, sandbox, lit `data/` sans pouvoir le modifier
- [x] Tunnel `_huistunnel` : réseau Cloudflare seulement, aucun accès aux données ni à la base du panel

### Secrets
- [x] Mot de passe IMAP saisi par toi (saisie masquée), jamais affiché, journalisé ni versionné
- [x] `.env` dans `.gitignore`, `.env.example` sans valeurs
- [x] Clé de session, secrets TOTP, identifiants du tunnel, phrase des sauvegardes : générés localement,
      fichiers 600 à un seul propriétaire, jamais dans le code ni les journaux

### Panel
- [x] Argon2id, TOTP obligatoire avec anti-rejeu
- [x] Limitation des essais avec blocage progressif (30 s doublé, max 1 h) + limite de débit Cloudflare
- [x] Message d'erreur identique quelle que soit la cause
- [x] Cookies `__Host-`, HttpOnly, Secure, SameSite=Strict ; sessions côté serveur (jeton haché)
- [x] CSRF (jeton + vérification de l'origine), CSP stricte sans script en ligne, HSTS, anti-iframe
- [x] Journal d'audit (connexions, échecs, statuts, saisies, exports)
- [x] Dépendances épinglées et vérifiées par empreinte SHA-256 ; requêtes SQL paramétrées

### Cloudflare
- [x] DNS `admin.exemple.fr` → tunnel (pas d'IP du Mac exposée, aucun port ouvert)
- [x] TLS Full (strict) (réglage de la zone, déjà en place)
- [x] Access : une seule adresse autorisée (paul_fery@icloud.com), code par e-mail ; jeton vérifié aussi par le tunnel
- [x] WAF : admin.exemple.fr bloqué hors de France
- [x] `CF-Connecting-IP` accepté seulement depuis le tunnel ou les plages Cloudflare (testé)

### Exploitation
- [x] Services launchd relancés automatiquement
- [x] Sauvegardes chiffrées AES-256 quotidiennes, 30 jours, testées (création + ouverture)
- [x] Rotation des journaux (newsyslog)
- [x] README : installation, déploiement, exploitation, sauvegarde/restauration, désinstallation

## À faire de ton côté
1. **Révoquer le jeton API Cloudflare temporaire**, puis le retirer du `.env` (commande dans le README).
2. **Copier la phrase des sauvegardes** dans ton gestionnaire de mots de passe
   (`sudo cat /Library/HuisAdmin/etc/sauvegarde.phrase`).
3. ~~Tester la connexion de bout en bout~~ : fait le 16/11/2026 (Access → mot de passe → TOTP → panel).

## Limites connues et recommandations
- **Sauvegardes sur le même Mac** : pas de protection contre une panne du disque ou un vol. Ajouter une
  copie sur disque externe dès que possible.
- **TLS minimum 1.0** sur la zone exemple.fr : non modifié, car cela concerne aussi le site. Passer à
  1.2 est recommandé (SSL/TLS → Edge Certificates → Minimum TLS Version).
- **Cookie Cloudflare Access en `SameSite=Lax`** : en `Strict`, le retour depuis la page de connexion Access
  (autre site) bouclait sans fin. Les cookies du panel restent en `Strict`, avec leur protection CSRF.
- **Limite de débit Cloudflare** (offre gratuite) : blocage de 10 s seulement. Le vrai garde-fou est le
  blocage progressif du panel.
- **Le tunnel peut faire des requêtes DNS vers n'importe quel serveur** (port 53) : cloudflared interroge
  lui-même le résolveur système (Tailscale). Le reste de son trafic est limité à Cloudflare.
- **Mails de Cloudflare Access ignorés par l'ingestion** : sans effet maintenant que les codes partent vers
  iCloud. Le filtre reste en place sans inconvénient.
- **Prix plancher de 4999 €** : noté, provisoire. Rien n'est affiché dans le panel pour l'instant (un badge
  « budget sous le minimum » est possible).
- **Base de développement** `run/dev/` : inutile depuis le retour aux cookies Secure, peut être supprimée.
- **Rien n'est encore commité** dans le dépôt git local.

## Ajouts du 16/11/2026
- **Relève à la demande** : bouton « Relever les mails » (une fois par minute au plus, journalisé). Le panel
  ne fait que modifier un fichier signal surveillé par launchd ; la relève reste faite par l'ingestion.
- **Réponse au client depuis le panel** : mail préparé par le code (jamais par l'agent IA), retouché puis
  envoyé. Le panel dépose seulement le texte ; l'ingestion recalcule destinataire et objet depuis le mail
  d'origine et envoie par SMTP OVH (port 465 ouvert pour `_huisingest` seulement). Plafond : 30 envois / 24 h.
  Un panel compromis ne pourrait donc écrire qu'aux personnes ayant écrit à contact@exemple.fr.
- **Plus de question sur « ce que le client veut que l'agent fasse »** : l'agent est le même pour tous.
- ~~Limite : une réponse du client arrive comme une nouvelle demande~~ : corrigé, une adresse e-mail = un
  client (`data/clients/<adresse>.json`), ses réponses complètent son dossier.
- **Anti-spam du formulaire du site** : contrôle d'origine, champ piège vérifié côté serveur, Cloudflare
  Turnstile (clé secrète hors de `www`). Testé dans le navigateur avec la clé de test Cloudflare ; le
  `demande.php` final reste à tester une fois publié chez OVH (pas de PHP sur le Mac).
- **Suppression** : boutons « Supprimer » et « Spam » (adresse bloquée) sur la page client ; effacement par
  l'ingestion, jamais de réimport ; purge automatique 3 ans après le dernier échange. Les mails restent dans
  la boîte OVH (à vider à la main si besoin).
- Limite : un client qui répond depuis une autre adresse ouvre un nouveau dossier.
- **Champ « ce que le client veut que l'agent fasse » supprimé** (agent, panel, dossier v6) : l'agent rangeait
  par exemple « le plus vite possible » à cet endroit ; c'est désormais le délai souhaité.
