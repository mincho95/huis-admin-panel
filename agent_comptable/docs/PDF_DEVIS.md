# Devis PDF

> Ce n'est pas un avis juridique. Les mentions ci-dessous ont été vérifiées sur des sources officielles le
> 16/11/2026 ; elles restent à faire relire par un professionnel du droit (liste en fin de page).

## Fonctionnement

Fiche d'un client au statut « Devis validé » → carte **Devis PDF et mail** → **Générer le PDF**. Le panel :

1. rassemble les **données figées** du devis (`huisadmin/devis_pdf.py`, `donnees()`) : lignes du devis validé
   telles quelles (centimes), acompte du moteur (plafonné au total, comme l'export Markdown), identité de l'entreprise,
   conditions. Sous-total (lignes positives), remises (lignes négatives) et solde (total − acompte) sont de simples
   regroupements, contrôlés : total = somme des lignes, quantité × prix unitaire = montant, sinon refus ;
2. attribue le numéro, met en page (`huisadmin/devis_gabarit.py`, sur `huisadmin/pdfmini.py`) et écrit
   `clients/<client>/devis/DEV-AAAA-NNNN.pdf` + `.json` (données figées), inscrits dans `index.json` ;
3. enregistre la version (table `devis_pdf`) et passe le dossier au statut **Devis généré** ; journal d'audit.

Aucun montant n'est recalculé par le générateur. Le PDF ne contient que ce qui est dans les données figées.

**Aperçu** (statut « Devis suggéré » ou validé) : « Aperçu PDF (brouillon filigrané) » produit un PDF marqué
« BROUILLON : NON VALIDÉ », numéro « BROUILLON », jamais archivé, aucun numéro consommé.

## Numérotation, versions, immutabilité

- `DEV-<année>-<NNNN>` (compteur annuel en base, table `compteurs`), attribué à la **première génération** dans la
  même transaction SQLite (`BEGIN IMMEDIATE`) que l'écriture du fichier et l'enregistrement de la version : si l'une
  échoue, tout est annulé et le numéro n'est pas consommé (pas de trou). Deux générations simultanées sont
  sérialisées (testé avec 2 fils).
- Un numéro par client. Devis modifié puis revalidé → **nouvelle version** `DEV-2026-0001-v2` ; l'ancienne reste dans
  `devis/` et dans la liste « Versions » (avec « envoyée » si un mail est parti avec elle). Contenu identique → pas de
  nouvelle version. Modifier les lignes annule la validation (il faut revalider).
- Fichier figé : SHA-256, taille, date, version de grille et du modèle de PDF en base ; écriture sans écrasement
  possible (lien dur) ; empreinte revérifiée à chaque téléchargement (fichier modifié → refus 409, journal) ; la base
  refuse toute modification d'une version (déclencheur `devis_pdf_fige`).
- Journal d'audit (ajout seul) : `devis_pdf_genere`, `devis_pdf_refuse`, `devis_pdf_telecharge`, `devis_apercu`,
  `mail_prepare`, `mail_modifie`, `mail_eml_telecharge`, `mail_depose`, `mail_envoye`, `mail_echec`,
  `mail_marque_envoye`, avec les empreintes.

## Choix technique (étape 3)

| Approche | Pour | Contre |
|---|---|---|
| **Bibliothèque standard + polices standard PDF (retenue)** | aucune dépendance, aucun réseau possible, ~6–13 Ko, code relu en entier (270 lignes) | Helvetica non embarquée (rendu par la police équivalente du lecteur), alphabet WinAnsi (français complet, € « » œ ; pas de caractères hors Europe de l'Ouest : remplacés), pas PDF/A |
| reportlab ou fpdf2 | mise en page riche, sous-ensembles de polices | nouvelles dépendances à épingler ; Pillow sans roue garantie pour Python 3.15 |
| WeasyPrint (HTML/CSS) | gabarit HTML | Pango/Cairo via Homebrew, gros volume de code natif |
| Chromium sans interface | rendu HTML fidèle | non installé ; ~300 Mo ; processus lourd dans la sandbox du panel |

Polices : Helvetica et Helvetica-Bold, polices standard du format PDF, **non embarquées** (zéro octet de police : plus
léger qu'un sous-ensemble). Largeurs exactes tirées des métriques AFM de Nimbus Sans (Ghostscript) et figées dans le
code. Logo vectoriel (tracé), aucune image. Flux compressés (zlib), polices définies une fois pour tout le document,
métadonnées réduites à Titre (« Devis DEV-… ») et Auteur (« Huis : <nom> ») : ni chemin, ni machine, ni modèle de
langage. Rendu entièrement en mémoire, aucune requête réseau (testé). Installation : rien à installer.

## Poids mesurés

| Devis | Pages | Poids |
|---|---:|---:|
| 1 ligne | 2 | 6,5 Ko |
| exemple courant (7 lignes, remise, abonnement) | 3 | 7,7 Ko |
| 60 lignes, libellés de 190 caractères | 7 | 12,3 Ko |

Objectif < 100 Ko, plafond dur 250 Ko : appliqué par le panel (refus au-delà) et par les tests.

## Contenu

En-tête (logo, Huis, identité légale), bloc devis (n°, date, validité, dossier), client, objet et description du
projet (surface, niveaux, logement, appareils, prestation comprise : maquette 3D 1:1, Mac mini, installation,
configuration, formation), tableau (désignation, quantité, prix unitaire, total), sous-total, remises, **Total**,
mention de TVA, abonnement mensuel dans un bloc séparé « non compris dans le total », conditions (acompte et solde,
paiement, calendrier, hypothèses du moteur, exclusions, limites, garanties, rétractation, médiation, assurance),
**Bon pour accord** (date, nom, signature), case facultative **Démarrage immédiat** (demande expresse de
commencer avant la fin du délai de rétractation, date et signature), formulaire de rétractation, pied de page (identité légale, « Devis n° ·
page i / N ») sur chaque page. Donnée facultative absente : ligne retirée. Mention obligatoire absente de
`config/entreprise.yaml` : génération refusée avec la liste de ce qui manque.

## Mentions légales et sources (vérifiées le 16/11/2026)

| Mention | Texte retenu | Source |
|---|---|---|
| TVA (franchise en base) | « TVA non applicable, art. L. 223 et s. du code des impositions sur les biens et services (CIBS) » ; l'ancienne mention « art. 293 B du CGI » est tolérée jusqu'au 31/12/2027 | [F23208](https://entreprendre.service-public.gouv.fr/vosdroits/F23208) (vérifié le 07/08/2026) ; [F31808](https://entreprendre.service-public.gouv.fr/vosdroits/F31808) cite encore 293 B |
| Rétractation | 14 jours, à compter du lendemain de la conclusion (service) ou de la réception (bien) ; hors établissement : aucun paiement, même un acompte, avant 7 jours ; formulaire type obligatoire | [F23224](https://entreprendre.service-public.gouv.fr/vosdroits/F23224) (vérifié le 11/08/2026) ; [F10485](https://www.service-public.gouv.fr/particuliers/vosdroits/F10485) ; art. L. 221-18, L. 221-10, L. 221-25 ; formulaire : annexe à l'art. R. 221-1 ([Légifrance](https://www.legifrance.gouv.fr/codes/article_lc/LEGIARTI000045418600)) |
| Acompte, pas arrhes | somme non qualifiée = arrhes ; le devis écrit « acompte » | [F31187](https://www.service-public.gouv.fr/particuliers/vosdroits/F31187) |
| Médiateur de la consommation | obligatoire, coordonnées à communiquer ; amende jusqu'à 3 000 € (EI) | [F33338](https://entreprendre.service-public.gouv.fr/vosdroits/F33338) |
| Devis : contenu | identité, date, détail et prix, durée de validité (libre) | [F31144](https://entreprendre.service-public.gouv.fr/vosdroits/F31144), [DGCCRF](https://www.economie.gouv.fr/dgccrf/les-fiches-pratiques/devis) |
| Garanties du Mac mini | conformité 2 ans (art. L. 217-3 et s. C. conso), vices cachés (art. 1641 et s. C. civ.) | [F11094](https://www.service-public.gouv.fr/particuliers/vosdroits/F11094) |

Détail et citations : `docs/recherche/pdf_mail_legal.md` (sous-agent Sonnet ; TVA, rétractation et SMTP revérifiés
par moi sur les pages officielles).

**Conséquence** : « acompte à la signature » est devenu « acompte à la commande », avec la réserve des 7 jours en
cas de signature au domicile.

**À faire valider par un professionnel du droit** : mention CIBS (choix fait de l'appliquer dès maintenant) ;
textes de rétractation et le sort du Mac mini déjà acheté en cas de rétractation ; exécution anticipée sur demande
expresse ; obligation d'assurance (RC pro, décennale ?) et sa mention ; médiateur choisi ; durée de validité ;
conditions par défaut (calendrier, exclusions, limites) ; abonnement « sans engagement ».

## Configuration

`config/entreprise.yaml` (hors dépôt, `.gitignore`), modèle `config/entreprise.exemple.yaml` à champs fictifs.
Production : `/Library/HuisAdmin/web/entreprise.yaml` (`HUIS_ENTREPRISE`), copié par `deploiement/installer.sh`.
Champs obligatoires : nom + « EI », adresse, SIRET (14 chiffres), e-mail, mention de TVA, médiateur (nom et
coordonnées). Facultatifs : téléphone, site, assurance, textes des conditions.

## Limites

- Polices non embarquées : rendu par l'équivalent d'Helvetica du lecteur (Arial, Liberation Sans…) ; pas PDF/A.
- Caractères hors WinAnsi (ex. « ł », écritures non latines) : translittérés sans accent ou « ? ».
- Le signe moins s'imprime « – » (le « − » mathématique n'existe pas en WinAnsi).
- Un seul numéro par client : un second projet distinct du même client serait une version du même numéro (question).
