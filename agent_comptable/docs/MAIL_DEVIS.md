# Mail d'envoi du devis

Un PDF ne s'insère pas dans le corps d'un mail : il est **joint**, et le corps résume le devis.

## Parcours

Carte **Devis PDF et mail** d'un devis dont le PDF est généré :

1. **Préparer le mail** : brouillon écrit par le code d'après les données figées du devis (jamais par le modèle de
   langage) : objet `Devis DEV-2026-0001 : Installation d'un agent domotique local Huis`, corps en français
   (remerciement, résumé : objet, total, acompte et solde, abonnement à part, validité ; comment accepter : devis
   signé ou réponse « bon pour accord » ; proposition d'un échange ; signature avec l'identité professionnelle).
   Statut **Mail préparé**.
2. Paul **retouche l'objet et le texte** ; « Enregistrer le brouillon » les garde (table `mails_devis`).
3. Au choix :
   - **Télécharger en .eml** : le mail complet, PDF joint, à ouvrir dans la messagerie (Mail sur macOS l'ouvre comme
     un message prêt à envoyer), puis **Marquer comme envoyé** (date) ;
   - **Envoyer** (si activé) : fenêtre de confirmation qui rappelle destinataire, objet, nom et poids de la pièce
     jointe.

Destinataire : l'adresse du mail d'origine du client, calculée par le code (`reponse.destinataire`, la même que
pour les réponses) ; absente ou invalide → envoi bloqué, message à l'écran. Réponses dirigées vers
`contact@exemple.fr` (Reply-To). Aucune copie (Cc/Bcc) n'est jamais ajoutée.

## Message

`huisadmin/mail_devis.py` : `multipart/mixed` = (`multipart/alternative` = texte brut + HTML simple) + PDF.
HTML dérivé du texte, tout échappé, aucune image, aucune ressource distante, aucun pixel de suivi, aucun lien
raccourci. Objet sur une seule ligne (retour à la ligne ou caractère de contrôle → refus : aucune injection
d'en-tête), en-têtes encodés (accents, €) par la bibliothèque standard, fins de ligne CRLF. Mail complet < 1 Mo
(contrôlé ; un devis courant fait ~15 Ko).

## Envoi direct : désactivé par défaut

Le panel n'a ni réseau ni mot de passe du mail (isolation existante, inchangée). L'envoi passe donc par
l'ingestion (`_huisingest`), qui a déjà l'accès SMTP pour les réponses :

1. « Envoyer » : verrou (transaction SQLite + index unique « un seul envoi en cours ou fait par version ») ; le
   panel enregistre l'état **en cours** et dépose `envois/<id>-<horodatage>-devis.eml` **avant** de rendre la main ;
   le bouton disparaît. Il demande un passage immédiat de l'ingestion (comme « Relever »).
2. L'ingestion (`cycle.envoyer_devis`) **contrôle** le message (`mail_devis.verifier`) : destinataire = adresse du
   mail d'origine recalculée par elle, expéditeur = sa boîte, en-têtes autorisés seulement (aucun Cc/Bcc), texte +
   HTML + un seul PDF, < 1 Mo, quota de 30 mails par 24 h partagé avec les réponses ; puis l'envoie **octet pour
   octet** (enveloppe : ce seul destinataire) en SMTP SSL/TLS, certificat vérifié, et en dépose une copie dans
   « Envoyés » (IMAP).
3. Résultat dans `data/envois/<nom>.json` (empreinte du .eml comprise). À l'ouverture suivante de la fiche, le panel
   archive le mail tel que parti (`clients/<client>/mails/DEV-…-<horodatage>.eml` + `.json` : date, destinataire,
   objet, Message-ID, empreintes du mail et du PDF) et passe le dossier à **Devis envoyé**, ou **Échec d'envoi**
   avec la raison. **Aucune nouvelle tentative automatique**, aucune relance automatique ; après un échec, seul un
   nouveau clic de Paul renvoie.

Un devis envoyé reste figé : toute modification crée une nouvelle version, et la liste des versions indique
laquelle est partie.

### Activer

Deux interrupteurs, tous deux à `false` par défaut (il faut les deux) :

- panel : `ENVOI_MAIL_ACTIF=true` dans `/Library/HuisAdmin/web/web.env` ;
- ingestion : `ENVOI_MAIL_ACTIF=true` dans `/Library/HuisAdmin/etc/ingestion.env`.

Le mot de passe reste celui de la boîte, déjà dans `ingestion.env` (droits 600, jamais dans git, jamais journalisé
ni affiché). Paramètres du serveur d'envoi, vérifiés sur la documentation OVHcloud
([généralités MX Plan](https://docs.ovhcloud.com/fr/guides/web-cloud/email-and-collaborative-solutions/mx-plan/email-generalities),
consultée le 16/11/2026) : serveur `smtp.mail.ovh.net` (ou `ssl0.ovh.net`), port **465**, **SSL/TLS**,
identifiant = adresse complète. Le code utilise `SMTP_HOST` (défaut : `IMAP_HOST`, soit `ssl0.ovh.net`) et
`SMTP_PORT` (défaut 465). La règle pf existante autorise déjà l'ingestion vers OVH sur 465.

### Mode simulation

`ENVOI_MAIL_SIMULATION=true` dans `web.env` : « Envoyer (simulation) » écrit le mail dans `mails/` comme s'il était
parti (métadonnées marquées `simulation`), statut « Devis envoyé », **sans contacter aucun serveur**. Bandeau
« MODE SIMULATION » sur la carte et mention « (simulation) » sur l'envoi. La simulation l'emporte sur l'envoi réel.

## Délivrabilité (à vérifier par Paul ; aucun DNS n'a été modifié)

Le DNS de exemple.fr est chez Cloudflare :

- **SPF** : un seul enregistrement TXT sur `exemple.fr`, contenant `include:mx.ovh.com`, par exemple
  `v=spf1 include:mx.ovh.com ~all` (à fusionner avec les autres expéditeurs éventuels du domaine) —
  [OVHcloud SPF](https://docs.ovhcloud.com/fr/guides/web-cloud/domains/dns-zone-spf).
- **DKIM** : à activer dans l'espace client OVHcloud (MX Plan) ; comme la zone est chez Cloudflare, créer d'abord
  dans Cloudflare les 2 enregistrements CNAME affichés par OVH, puis activer —
  [OVHcloud DKIM](https://docs.ovhcloud.com/fr/guides/web-cloud/domains/dns-zone-dkim).
- **DMARC** : TXT `_dmarc.exemple.fr`, commencer par `v=DMARC1; p=none; rua=mailto:contact@exemple.fr`, puis
  durcir (`quarantine`) une fois SPF et DKIM alignés —
  [OVHcloud DMARC](https://docs.ovhcloud.com/fr/guides/web-cloud/domains/dns-zone-dmarc).
- Test conseillé : s'envoyer d'abord un devis de démonstration à une adresse personnelle et lire les en-têtes
  `Authentication-Results` (spf=pass, dkim=pass, dmarc=pass).

## Tests

`tests/test_mail_devis.py` : structure MIME, encodage, poids, injection d'en-têtes, adresses invalides, HTML
échappé, envoi désactivé sans aucune connexion réseau, faux serveur SMTP **local** en TLS (certificat de test
autosigné, vérifié), double clic, échec du serveur sans nouvelle tentative, archivage, simulation. Aucun mail réel
n'a été envoyé pendant le travail ni par les tests.
