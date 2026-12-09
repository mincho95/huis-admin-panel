# Décisions prises pendant la nuit du 15 au 16/11/2026

Chaque décision est une **hypothèse non validée**. Format : décision ; alternative écartée ; comment revenir en arrière.

## Cadre et sécurité

1. **Copie de sauvegarde** de `~/Documents/AdminPanel` en `~/Documents/AdminPanel_backup_2026-11-16` (`cp -Rp`),
   puis commit `968ab91` « avant agent comptable » sur `main` (le dépôt du panel n'avait pas de commit de l'état
   courant). Écarté : travailler sans copie. Retour : supprimer la copie quand tout est validé.
2. **Branche `agent-comptable`** dans le dépôt du panel ; `main` n'est pas modifiée. Retour : `git checkout main`.
3. **Aucune donnée client lue.** `/Library/HuisAdmin/data` et `/fiches` ne sont lisibles qu'avec `sudo` ; je ne
   m'en suis pas servi (sudo = changement système). Le format a été établi depuis le code et les 41 mails
   **fictifs** de `run/dev/data/demandes/`. Écarté : lire les vraies fiches pour mieux calibrer.
4. **Aucun `sudo`, aucun service installé, rien de déployé.** L'installation (`deploiement/installer-compta.sh`)
   est écrite, relue, mais **pas exécutée** : à lancer par Paul. Écarté : installer pour prouver l'isolation sous
   le vrai compte de service.

## Format (phase 1)

5. **Statut « informations complètes » = `pret_pour_devis`** (le seul existant). Écarté : créer un nouveau statut.
6. **Trois statuts ajoutés** (`devis_en_preparation`, `devis_suggere`, `devis_en_echec`), fiche passée en
   **version 7**. `devis_valide` existait. Écarté : stocker l'état du devis hors statut (invisible dans la liste).
   Retour : revenir à `VERSION = "6"` dans `huisadmin/fiche.py` et retirer les trois statuts (aucun dossier ne
   les a encore).
7. **Les champs proposés (quantité, `surface_m2`, niveaux…) ne sont pas ajoutés** : ni au schéma, ni au prompt de
   Gemma (consigne : l'agent d'extraction ne doit pas changer). Le moteur lit le texte à la place. Proposition
   écrite dans `docs/FORMAT_DOSSIER.md` §3.
8. **Dossier figé** = enveloppe `{schema_version, fige_le, sha256, dossier}` ; SHA-256 de la forme canonique
   JSON ; nom de fichier `<id>-<sha16>-<n>.json`, jamais réécrit. Écarté : signer (HMAC) — clé à partager entre
   comptes, pour un gain faible vu que les droits Unix empêchent déjà l'écriture.

## Prix (phase 2)

9. **Taux horaire de référence 70 €/h**, marge services 15 % → ~63 €/h nets après cotisations BIC. Écarté :
   55 €/h (prix d'électricien). Retour : `taux_horaire_reference` dans la grille.
10. **Mac mini 48 Go à 2 659 € TTC** (lu sur apple.com/fr), majoré de 14 % (couvre cotisations vente 12,3 % +
    risque). Écarté : revente au coût (Paul perd ~327 €). Alternative signalée : le client achète le Mac lui-même.
11. **Prix des prestations par catégorie et dégressivité** (10 premiers × 1 ; 11–30 × 0,75 ; au-delà × 0,5).
12. **Plancher 4 990 €**, arrondi à la dizaine supérieure, **hors cible** si < 60 m² et < 10 appareils (le devis
    est fait mais marqué). Écarté : refuser automatiquement.
13. **Acompte 40 %, jamais inférieur au matériel** ; achat du Mac après l'acompte et la fin du délai de
    rétractation. Écarté : 30 % (ne couvre pas le Mac sur un petit projet).
14. **Abonnement 29 €/mois, hors devis** (affiché à part, jamais ajouté au total).
15. **Quantités par défaut** par catégorie quand le client n'en écrit pas ; surface par défaut 120 m² ; forfait
    2 déplacements × 120 €. Toutes signalées en hypothèses dans le devis.
16. **Mention TVA** : franchise en base (art. 293 B du CGI) ; à revoir si les seuils sont dépassés.
17. **Grille en YAML au format JSON** (lue par la bibliothèque standard, pas de dépendance PyYAML). Commentaires
    `#` en début de ligne seulement. Écarté : PyYAML (dépendance de plus à auditer).

## Modèle et moteur (phase 3)

18. **Les prix sont calculés par du code déterministe** (centimes entiers, `moteur.py`). Le modèle ne fait que :
    classer (seulement pour les appareils de type `autre`, si confiance ≥ moyenne et sans alerte), lire la
    quantité (comparée au moteur ; écart = alerte, le moteur garde sa valeur), signaler incohérences et injections,
    rédiger les libellés. Écarté : laisser le modèle proposer des montants.
19. **Gemma 4 26B A4B gardé** (voir `BENCHMARK.md`) ; repli Gemma 4 12B si la mémoire manque.
20. **Runtime llama.cpp `llama-server`** (Homebrew, déjà installé) sur **socket Unix**, sortie contrainte par le
    schéma JSON, sans outils, sans interface web, sans slots, réflexion coupée. Écarté : passer par l'Ollama de la
    domotique (port TCP partagé, autre compte, et ce serait toucher la domotique).
21. **Modèle = clone APFS** du fichier `gemma4:26b` de la domotique (`modeles/gemma4-26b.gguf`, aucun espace disque
    en plus, ignoré par git). L'installateur le clone de nouveau dans `/Library/HuisAdmin/modeles/`.
22. **Si le modèle échoue** (absent, JSON invalide, délai) : le devis est quand même calculé par le moteur seul,
    avec l'alerte « revue manuelle ». Écarté : « devis en échec » dans ce cas (bloquerait Paul pour rien).
    « Devis en échec » est réservé aux dossiers illisibles, falsifiés ou trop gros.
23. **Données minimisées** : nom, mail, téléphone et adresse ne sont jamais envoyés au modèle.

## Isolation (phase 4)

24. **`sandbox-exec` + compte dédié `_huiscompta` (466) + règle pf** plutôt qu'un conteneur : Docker/Podman ne sont
    pas installés et n'accèdent pas au GPU Metal (le modèle serait 10× plus lent). Le panel utilise déjà ce
    mécanisme. `sandbox-exec` est marqué obsolète par Apple mais fonctionne sur macOS 27.0.1.
25. **Échange par dossiers** `inbox/` (panel écrit, agent lit) et `outbox/` (inverse), droits Unix croisés. Le
    worker est lancé par launchd quand `inbox/` change, traite et s'arrête (modèle déchargé). Écarté : service
    permanent avec modèle en mémoire (~18 Go bloqués).

## Panel (phase 5)

26. **Le panel ne fait confiance à rien de `outbox/`** : il revalide le schéma, l'égalité total = somme des lignes,
    quantité × prix unitaire, l'empreinte du dossier ; sinon « devis en échec ».
27. **Journal d'audit en ajout seul** : deux déclencheurs SQLite refusent `UPDATE`/`DELETE` sur `audit`
    (renforcement). `oublier` (suppression d'un dossier) ne touchait déjà pas `audit` ; il efface maintenant aussi
    les lignes `devis`. Les lignes d'audit de l'agent ne contiennent que l'id, des empreintes, la version de grille,
    le nom du modèle et le total. Retour : `DROP TRIGGER audit_sans_modification; DROP TRIGGER audit_sans_suppression;`.
28. **Bouton visible seulement en `pret_pour_devis`** ; renvoyer après un échec = remettre le statut à
    `pret_pour_devis` puis cliquer (nouveau n° d'envoi, l'ancien fichier reste).
29. **Rien n'est envoyé au client** : la page affiche « SUGGESTION : non envoyée, à valider par Paul » ;
    « Valider » ne fait que figer les lignes et passer le statut à `devis_valide` ; l'export est un brouillon
    Markdown avec les mentions légales à compléter.
30. **Le panel fonctionne sans l'agent** : variables `HUIS_COMPTA_INBOX/OUTBOX` absentes → section masquée.

## GitHub

31. **Dépôt privé `mincho95/huis-agent-comptable`** créé avec `gh`, contenant **seulement** `agent_comptable/`
    (`git subtree split`). Le code du panel n'est pas poussé (il n'a pas de dépôt distant). Visibilité vérifiée :
    PRIVATE. Pas de release, Pages ni Actions. Retour : `gh repo delete mincho95/huis-agent-comptable`.
32. **Un seul gros commit initial** au lieu d'un commit par phase : le travail avait avancé sur plusieurs phases
    avant la création du dépôt. Écart à la consigne, assumé.

## Délégation à des sous-agents (aucun n'a poussé sur GitHub ni touché au code)

| Tâche | Modèle | Vérification faite par moi |
|---|---|---|
| Repères de prix du marché → `docs/recherche/prix_marche.md` | Sonnet | sources relues ; prix Apple revérifié dans le navigateur |
| Fiscal / légal micro-entreprise 2026 → `docs/recherche/legal_fiscal.md` | Sonnet | taux de cotisations, seuils et mention TVA revérifiés sur service-public.fr |
| Prix Mac mini et candidats modèles → `docs/recherche/macmini_modeles.md` | Sonnet | prix Apple relu ; tailles de modèles vérifiées au téléchargement |
| 24 dossiers synthétiques avec vérité terrain → `tests/` | Sonnet | relus ; une vérité terrain corrigée (D21) |

Tâches lourdes (téléchargements, benchmark) : en série, par moi, un modèle à la fois.

## Incident

33. En arrêtant mon Ollama temporaire (port 11500), la commande `pkill -f "ollama serve" -n` a tué **l'Ollama de la
    domotique** (pid 837) : le mien s'était déjà arrêté. launchd (`fr.maison.ollama`) l'a relancé en quelques
    secondes (05:25:22, pid 74923, même configuration) ; le modèle de la domotique a été déchargé puis rechargé à
    la demande suivante. Coupure brève des réponses vocales/IA de la domotique, aucune donnée touchée. Leçon : tuer
    par pid mémorisé, jamais par motif.

## Réponses de Paul (16/11/2026, en cours de nuit) et ce qu'elles ont changé

| Question | Réponse | Effet |
|---|---|---|
| 1. URSSAF | BIC | inchangé ; `cotisations` (vente 12,3 %, services 21,2 %) ajoutées à la grille, marquées validées |
| 2. 70 €/h + 15 % | oui | `taux_horaire_reference`, `marge_services` : `valide_par_paul` |
| 3. Mac mini | revendu | `majoration` 14 % : validée |
| 4. 48 Go | oui | `mac_mini` 2 659 € : validé |
| 5. Plancher 4 990 € | oui | validé |
| 6. Hors cible | par défaut (chiffrer et marquer) | validé |
| 7. Acompte 40 % | oui | validé |
| 8. Abonnement 29 € séparé | oui | validé |
| 9. Valeurs par défaut | **prudence** | nouvelle règle `informations_manquantes.politique = "echec"` (décision 34) |
| 10. Agent d'extraction | **oui** | schéma d'extraction 6, fiche v8 (décision 35) |
| 11. Modèle | par défaut | clone séparé de Gemma 4 26B : inchangé |
| 12. Installer | « pas compris, Gemma est déjà installé » | rien installé : la question portait sur le **service** de l'agent comptable (compte `_huiscompta`, sandbox, launchd, mise en production du panel), pas sur Gemma. Reposée plus clairement dans le rapport |
| 13. Fiche v7 | oui | fiche v7 validée ; elle passe ensuite en v8 (décision 35) |
| 14. Validation juridique | pour l'instant non | champs « à compléter » gardés dans le brouillon |

La grille passe en version `2026-11-16.2`, avec le statut global `partiellement_validee`. Les prix unitaires par
catégorie, la dégressivité, les options, la maquette 3D au m², les déplacements et les quantités par défaut
restent `hypothese_non_validee`.

34. **Prudence (Q9)** : le moteur liste ce qu'il a dû supposer : surface absente, quantité d'un appareil non écrite,
    aucun appareil. Avec la politique `echec`, le worker rend « devis en échec », avec pour raison « informations
    manquantes, à demander au client : … ». Paul complète alors le dossier (« Corriger les informations ») et le
    renvoie. **Interprétation** : le nombre de niveaux et les déplacements restent des forfaits signalés, car aucun
    dossier ne les contient ; sinon tous les devis échoueraient. Les appareils uniques par nature (portail,
    interphone, home cinéma, alarme, thermostat), écrits au singulier, comptent pour 1. Alternative écartée :
    échec dès qu'une valeur par défaut est utilisée. Retour arrière : `"politique": "defaut"` dans la grille.
35. **Agent d'extraction (Q10)** : le schéma d'extraction passe en version 6. Champs ajoutés : `quantite` par
    appareil, `surface_m2`, `niveaux`, `sous_sol`, tous `null` s'ils ne sont pas écrits, avec la consigne de ne
    jamais compter ni deviner. La fiche passe en v8. Le moteur lit ces champs en priorité, puis le texte. Les
    analyses déjà faites restent lisibles (champs à `null`) ; au déploiement, `cycle.py` réanalyse une fois toutes
    les demandes, parce que la version du schéma change. La saisie manuelle reçoit les mêmes champs. Une nouvelle
    question au client est rédigée par le code : « Combien en avez-vous, pour vos volets… ? ». Le banc de
    l'extraction a été rejoué avec Gemma 26B (voir le rapport). Retour arrière : revenir au commit précédent ; il
    n'y a aucune donnée à migrer.

## Onglet « Comptabilité » (demande de Paul en cours de nuit)

36. **Graphiques SVG faits maison**, calculés côté serveur. Écarté : une bibliothèque de graphiques embarquée
    (Chart.js…) : du JavaScript à auditer, et un assouplissement de la CSP. Retour : aucun, rien n'en dépend.
37. **Période = cohorte par date de réception**, 90 jours par défaut. Écarté : filtrer chaque indicateur sur sa
    propre date (un devis validé ce mois-ci pour une demande ancienne). Plus juste pour certains indicateurs, mais
    les chiffres de la page deviennent incohérents entre eux.
38. **Lecture strictement seule** : l'onglet n'appelle pas `tous()`, la fonction de la liste qui synchronise les
    devis. Seuls les exports CSV écrivent une ligne au journal d'audit.
39. **Marge = `moteur.estimation_marge`**, calculée et stockée par l'agent au moment du devis (`chiffrage.
    estimation_marge`) : une seule formule, aussi reprise par `scripts/etude_prix.py`. Le petit projet passe de
    63 à 64 €/h dans l'étude, à cause de l'arrondi des heures.
40. **Pas de jauge de chiffre d'affaires**, faute de paiements enregistrés. À la place : une jauge « devis validés
    face au seuil de TVA des services », présentée comme une projection. Le suivi des acomptes est proposé, mais pas
    activé.
41. **Mode démo** : données générées en mémoire, jamais de fichier. Actif seulement en développement et depuis
    127.0.0.1 ; ignoré derrière le tunnel.
42. **Captures** produites avec un petit outil WebKit local (`swift`, dans mon dossier temporaire, hors dépôt),
    parce que Chrome n'est pas installé et que le panneau du navigateur limite la taille des captures. Vérification
    faite aussi dans le panneau du navigateur.
43. **Aperçu démo jetable** (`scripts/apercu_demo.py`) : panel lancé sur un dossier temporaire vide, sur
    127.0.0.1, avec une session créée d'office pour cette seule instance. Écarté : documenter le lancement du vrai
    panel en démo, qui demande un compte, le TOTP et un cookie `Secure` impossible en http local. Retour : supprimer
    le script, rien n'en dépend.
44. **Preuve d'isolation et prudence** : D05 n'écrit pas ses quantités, il doit donc finir en « devis en échec »
    (informations manquantes). Le contrôle final du script accepte cet échec-là, et seulement lui. Retour : remettre
    `"politique": "defaut"` dans la grille, D05 redevient un devis suggéré.

## Réponses de Paul, 2ᵉ série (16/11/2026)

| Question | Réponse | Effet |
|---|---|---|
| 1. Mettre en service l'agent comptable | oui | préparé, **pas lancé par moi** (décision 47) |
| 2. Suivi des acomptes | oui | carte « Paiements reçus » + encaissé dans l'onglet (décision 46) |
| 3. Indicateurs | défaut | inchangés, plus ceux de l'encaissé |
| 4. Période par défaut | défaut | 90 jours |
| 5. Grille non validée gardée telle quelle | oui | grille `2026-11-16.3` (décision 45) |
| 6. Prudence | défaut | inchangée |

45. **Grille (Q5)** : « oui » à « les garder tels quels » est lu comme une validation explicite. Tous les paramètres
    passent `valide_par_paul`, **sauf le régime de TVA** (franchise en base), qui relève de la validation juridique
    refusée pour l'instant (Q14). Le statut global reste `partiellement_validee`. Le devis n'affiche plus
    « hypothèses non validées » mais le statut réel de la grille. Retour : remettre `hypothese_non_validee` sur les
    lignes concernées (version précédente : `2026-11-16.2`).
46. **Suivi des acomptes (Q2)** : table `paiements` (nature acompte/solde, montant en centimes > 0, date de
    réception), saisie et suppression dans la page du dossier, chaque geste au journal d'audit. Pas de lien avec la
    banque. Écartés : un champ unique « acompte reçu » dans `decisions` (pas d'historique, pas de solde) et la
    modification d'un paiement (supprimer puis ressaisir suffit et laisse une trace claire). L'onglet affiche
    l'encaissé, le reste à encaisser et une jauge de TVA sur l'argent reçu, au prorata prestations / matériel du devis
    du moteur (tout en prestations s'il n'y a pas de devis chiffré, par prudence). Les paiements sont effacés avec le
    dossier, comme ses notes. Retour : la table peut rester vide ; retirer la carte du gabarit suffit à masquer la
    saisie.
47. **Mise en service (Q1)** : je ne lance pas `installer.sh` ni `installer-compta.sh` moi-même, même si `sudo`
    répond sans mot de passe sur cette session : ils créent un compte système, chargent des règles de pare-feu pf et
    remplacent le panel en production. Ce sont des réglages de sécurité du système : c'est à Paul de les lancer.
    Tout est prêt : tests verts, preuve d'isolation à 0 échec, commandes exactes dans le rapport (§ 7).


# PDF de devis, mail prêt à envoyer, dossier client unifié (16/11/2026)

Même règle : chaque décision est une **hypothèse non validée** (décision ; alternative écartée ; retour arrière).

## Analyse de l'existant (étape 1, lecture seule)

- **Stockage** : un fichier par mail reçu, `data/demandes/<id>.json` (écrit par l'ingestion `_huisingest`, puis
  complété par l'analyse) ; pièces jointes `data/pieces/<id mail>/<sha256>` (sans extension, jamais ouvertes) ;
  index `data/clients/<adresse>.json` (**une adresse e-mail = un client**, id client = id de son premier mail,
  plusieurs messages possibles) ; réponses : boîte `envois/` (panel) → résultats `data/envois/` (ingestion).
  Fiche pour l'agent : `fiches/<id client>.json`. Base SQLite du panel : statuts (`decisions`), notes, jobs de
  l'agent comptable (`devis` : résultat, lignes modifiées, date de validation), paiements, journal d'audit
  (ajout seul, déclencheurs). Dossiers figés : `compta/inbox/<job>.json` ; suggestions : `compta/outbox/<job>.json`.
- **Devis validé** : statut `devis_valide` posé par `Panel.devis_valider` ; lignes = `lignes_modifiees` sinon
  `chiffrage.lignes` (libellé, quantité, prix unitaire et montant en centimes) ; total = somme des lignes ;
  acompte du moteur ; abonnement mensuel séparé ; hypothèses et alertes du moteur.
- **Stack** : Python 3.15, WSGI maison servi par waitress, Jinja2 (autoéchappement), CSP stricte sans script
  inline, CSRF par session + Origin. Aucune bibliothèque PDF ni de mail installée en dehors de la bibliothèque
  standard. `pdftotext` et Ghostscript sont présents sur la machine (outils de test seulement).
- **Mail** : le panel (`_huisweb`, UID 462) n'a **aucun accès réseau** (règle pf + sandbox). C'est l'ingestion
  (`_huisingest`, 461) qui lit `contact@exemple.fr` en IMAP (ssl0.ovh.net:993) et envoie en SMTP SSL (465, pf
  l'autorise vers OVH seulement), avec le mot de passe de `etc/ingestion.env`. Elle recalcule elle-même le
  destinataire depuis le mail d'origine.

## Décisions

48. **Dépôts** : travail sur `agent-comptable` du dépôt du panel (`mincho95/huis-admin-panel`, privé, poussé ; la
    décision 31 disait « pas de dépôt distant » : ce n'est plus vrai) ; `agent_comptable/` est republié sur `main` de
    `mincho95/huis-agent-comptable` par `git subtree split` (branche locale `export-agent-comptable`). Docs du chantier
    dans `agent_comptable/docs/` pour qu'elles soient dans les deux dépôts ; scripts dans `agent_comptable/scripts/`
    (comme `apercu_demo.py`).
49. **Envoi des devis par l'ingestion, pas par le panel** : le panel prépare le `.eml` complet et le dépose dans la
    boîte `envois/` ; l'ingestion le contrôle (destinataire = adresse du mail d'origine, expéditeur, aucune copie,
    une seule pièce PDF, < 1 Mo, quota 30/24 h partagé avec les réponses) puis l'envoie **octet pour octet** en
    SMTP SSL 465 vers OVH. Écarté : donner le réseau et le mot de passe SMTP au panel (casse l'isolation, qui est
    hors périmètre). Conséquence : l'envoi part au prochain cycle (≤ 5 min, ou tout de suite avec « Relever »).
    Retour : `ENVOI_MAIL_ACTIF=false` (défaut) dans `web.env` et `ingestion.env`.
50. **PDF écrit avec la bibliothèque standard** (`huisadmin/pdfmini.py`), polices standard PDF Helvetica non
    embarquées (WinAnsi). Voir `docs/PDF_DEVIS.md` pour la comparaison. Écartés : reportlab/fpdf2 (dépendances
    nouvelles, Pillow sans roue garantie pour Python 3.15), WeasyPrint (Pango via Homebrew), Chromium (absent).
51. **Dossier client = vue d'archive rangée par le panel** (`HUIS_CLIENTS`, `_huisweb` 700), pas un déplacement :
    `data/` appartient à l'ingestion (autre compte, droits croisés) et reste la source des messages. Le panel lit
    d'abord `data/demandes` (l'analyse y arrive après coup) et se replie sur la copie ; c'est l'inverse du « repli sur
    l'ancienne structure » demandé, pour ne jamais afficher une analyse périmée. Écarté : faire écrire l'ingestion
    dans les dossiers clients (élargit ses droits). Retour : retirer `HUIS_CLIENTS` du lanceur.
52. **Rangement à l'ouverture de la fiche** (et migration par script, même code `dossiers.sources`). Écarté : un
    service de plus. Coût : relit les fichiers du client à chaque affichage (quelques ms).
53. **Pièces jointes copiées sous leur nom d'origine nettoyé** (téléchargement en pièce jointe, jamais ouvertes
    par le panel). Écarté : garder le nom en empreinte seule (illisible pour Paul).
54. **Course à la création d'un dossier** trouvée par le test de concurrence (sous-agent Sonnet) : création sous
    verrou dans un dossier caché puis renommage. Corrigé avant tout commit.
55. **Mention de TVA « CIBS »** dans `config/entreprise.exemple.yaml` et le PDF : « TVA non applicable, art. L. 223
    et s. du CIBS » (en vigueur depuis le 01/09/2026, F23208 vérifiée). Écarté : « art. 293 B du CGI », tolérée
    jusqu'au 31/12/2027 et toujours dans la grille (export Markdown, non modifié : hors périmètre). Retour : changer
    `mention_tva` dans `config/entreprise.yaml`, rien d'autre.
56. **« Acompte à la commande »** et non « à la signature », avec la réserve « au plus tôt 7 jours après la
    signature si le devis est signé à domicile » (art. L. 221-10 : aucun paiement, même un acompte, avant 7 jours
    hors établissement). Rétractation : 14 jours **à compter du lendemain**. Écarté : le texte d'origine du gabarit,
    inexact. Retour : textes `conditions` de `config/entreprise.yaml`.
57. **Validité 30 jours** par défaut (`validite_jours`, 1 à 365). Écarté : 15 ou 60 jours. Retour : la config.
58. **Un numéro par client** (`DEV-AAAA-NNNN`), versions `-v2`, `-v3` pour les devis modifiés et revalidés ; contenu
    identique → pas de nouvelle version. Écarté : un numéro par génération (des trous de sens pour Paul) ou par projet
    (pas de notion de projet dans le panel). Retour : `Panel.devis_pdf_generer`.
59. **Modifier les lignes annule la validation** (`valide=NULL`) : un PDF ne peut être produit que depuis un devis
    revalidé. Écarté : garder la validation (le PDF figerait des lignes jamais validées).
60. **Version du format de fiche gardée à « 8 »** malgré les 4 nouveaux statuts (`devis_genere`, `mail_prepare`,
    `devis_envoye`, `echec_envoi`) : passer à 9 faisait refuser les fiches par l'agent déjà installé. Copie du schéma
    de l'agent régénérée (`exporter_schema.py`). Retour : `fiche.VERSION`.
61. **Double interrupteur d'envoi** : `ENVOI_MAIL_ACTIF=true` requis dans `web.env` (bouton) **et** dans
    `ingestion.env` (envoi), tous deux absents par défaut. `ENVOI_MAIL_SIMULATION=true` (web.env) l'emporte : aucun
    serveur contacté. Écarté : un seul interrupteur (un panel compromis pourrait l'activer seul).
62. **Une simulation compte comme « envoyé »** (statut « Devis envoyé », indicateur de la Comptabilité), marquée
    « simulation » partout. Écarté : un statut à part (plus de code pour un mode de démonstration). À trancher (question).
63. **Pas de copie cachée à Paul** : la copie dans « Envoyés » (IMAP) et l'archive `.eml` du dossier client suffisent.
64. **Aperçu brouillon** : exige la config d'entreprise (mêmes mentions que le vrai PDF), jamais archivé, aucun
    numéro consommé.
65. **Pas de relance automatique** ni de nouvelle tentative après échec : un échec reste affiché jusqu'au prochain
    clic de Paul.

### Délégation (ce chantier)

| Tâche | Modèle | Vérification faite par moi |
|---|---|---|
| Recherche légale PDF / mail / SMTP OVH → `docs/recherche/pdf_mail_legal.md` | Sonnet | TVA (F23208), rétractation (F23224) et SMTP OVH revérifiés sur les pages officielles ; 2 textes du gabarit corrigés |
| Moteur PDF minimal `huisadmin/pdfmini.py` | Sonnet | relu en entier ; métriques de police vérifiées contre les AFM ; rendu contrôlé (pdftoppm) |
| Gabarit `huisadmin/devis_gabarit.py` | Sonnet | relu ; textes légaux réécrits par moi ; pages vérifiées à l'œil (1, 7 et 60 lignes) |
| Tests `tests/test_dossiers.py` (40) | Sonnet | relus ; ont trouvé la course de la décision 54 ; un test ajusté |
| Tests `tests/test_devis_pdf.py` (21) | Sonnet | relus ; relancés par moi ; aucun bug trouvé |
| Tests `tests/test_mail_devis.py` | Sonnet | voir RAPPORT_FINAL.md §12 |

Par moi seul (Opus) : choix techniques, modèle de données, numérotation, immutabilité, envoi du mail et sa
sécurité, migration, intégration au panel, relecture des chiffres et des mentions, rapport. Haiku : aucune tâche
(rien d'assez simple pour être délégué sans relecture équivalente).

## Réponses de Paul, 3ᵉ série (16/11/2026) et ce qu'elles ont changé

- Identité légale : remplie plus tard (après le dépôt de la marque). D'ici là, aucun PDF ne peut être généré.
- **Validées** : mention TVA CIBS (55), validité 30 jours et acompte « à la commande » (56, 57), un numéro par client
  (58), envoi direct (61 : à activer dans les deux fichiers ; utile seulement une fois l'identité remplie).
- Simulations : Paul supprime ses dossiers d'essai, la question du décompte (62) ne se pose plus.
- Conditions : pas de relecture juridique pour l'instant (reste une limite connue).
66. **Supprimer un dossier met ses mails à la Corbeille de la messagerie** (demande de Paul). L'ingestion (seul
    compte avec l'accès IMAP) déplace dans la Corbeille (attribut `\Trash`) : de la boîte de réception, les mails
    dont From/Reply-To est l'adresse du client ; d'« Envoyés », ceux dont To/Cc la contient ; partout, ceux dont le
    Message-ID est connu du dossier (mails reçus, réponses et devis envoyés par le panel). Adresse comparée
    **exactement** sur les en-têtes (la recherche IMAP est une sous-chaîne : `xkevin@…` n'est pas `kevin@…`).
    Écarté : effacement définitif (irréversible, une erreur de correspondance serait sans retour) ; Paul vide la
    Corbeille. Sans MOVE : copie puis effacement limité à ces UID (UIDPLUS), jamais d'EXPUNGE global. Boîte
    injoignable : le dossier est gardé et la suppression retentée au cycle suivant. Ne s'applique qu'aux suppressions
    demandées dans le panel (« Supprimer », « Spam »), pas à l'effacement automatique après 3 ans. Retour :
    `supprimer(imap=False)` dans `cycle.main`.
67. **Supprimer un dossier efface aussi son dossier client** (`clients/<id>-…` : copies, devis PDF, mails archivés),
    oubli corrigé. Le numéro de devis reste consommé (compteur). Quand des factures existeront, elles devront être
    conservées 10 ans : la suppression devra alors les épargner.
68. **Case « Démarrage immédiat (facultatif) »** sur le devis, sous le « Bon pour accord » (demande de Paul) : le
    client demande expressément que la prestation commence avant la fin du délai de rétractation et reconnaît
    devoir la part exécutée s'il se rétracte (art. L. 221-25) et perdre son droit sur la prestation une fois
    celle-ci entièrement exécutée (art. L. 221-28 1°) ; le texte précise que le matériel (Mac mini) reste
    retournable 14 jours après sa réception. Écarté : une renonciation générale au droit de rétractation (clause
    réputée non écrite hors exceptions légales). Calendrier par défaut et mail ajustés ; modèle de PDF `2026-11-16.2`.
    Non relu par un juriste. Retour : retirer le bloc « 7 bis » de `devis_gabarit.py`.

