# Onglet « Comptabilité » du panel

Adresse : `/comptabilite` (lien « Comptabilité » dans l'en-tête). Code : `huisadmin/compta.py` (calculs),
`huisadmin/gabarits/comptabilite.html` (page), `huisadmin/compta_demo.py` (démo). Tests : `tests/test_compta.py`.
Captures (mode démo, et carte « Paiements reçus » sur un dossier fictif) : [`captures/`](captures/).

## Règles tenues

- **Vocabulaire** : « suggéré » et « validé » sont des devis. « Encaissé » = somme des paiements (acompte, solde)
  **saisis à la main** par Paul dans le dossier (carte « Paiements reçus »), à la date où l'argent est arrivé. Le mot
  « chiffre d'affaires » n'est pas employé : le panel n'est pas le livre des recettes.
- **Lecture seule** : l'onglet ne modifie aucun dossier, aucun paiement, aucun statut, aucun fichier. Il n'appelle pas la liste des
  dossiers, qui, elle, relit les devis arrivés et fait du ménage. Un résultat déjà posé dans `outbox/` mais pas encore
  relu par le panel reste donc « en préparation » ici, jusqu'à l'ouverture de la liste ou du dossier. Seule écriture :
  chaque **export CSV** est inscrit au journal d'audit, comme l'export d'un dossier.
  Un test compare l'empreinte des fichiers et des tables avant et après.
- **Accès** : même session, même contrôle que le reste du panel. Sans session : redirection vers `/connexion`.
  Pas de formulaire (GET seulement), donc pas de jeton CSRF à vérifier ; le POST est refusé (405).
- **Données personnelles** : les graphiques ne montrent que des agrégats. Le nuage « suggéré contre validé » montre
  un point par devis, mais sans nom ni identifiant. Les noms ne sont que dans le tableau. Ils n'entrent dans l'export
  que par le lien explicite « dossiers avec noms ». Les noms exportés sont protégés contre l'injection de formules
  (`=`, `+`, `-`, `@` → préfixe `'`).
- **Aucune ressource externe** : graphiques en SVG produits par le serveur, couleurs par classes CSS. Aucun script,
  aucun style inline : la CSP stricte du panel (`default-src 'none'`) est inchangée.
- **Calculs côté serveur**, une fonction par indicateur ; les statuts viennent de `fiche.STATUTS` et les montants de
  la table `devis` (résultat de l'agent déjà contrôlé par le panel, lignes corrigées par Paul).

## Période

Les périodes « 7 jours », « 30 jours », « 90 jours » (par défaut) et « tout » portent sur la **date de réception** du
premier message du client, à partir de minuit, heure de Paris. Chaque dossier reçu dans la période est ensuite
suivi jusqu'à aujourd'hui : c'est une cohorte. Les semaines vont du lundi au dimanche, heure de Paris. Un dossier
dont la date de réception est illisible ne compte que dans « tout ».

## Indicateurs : formule et source

Notations : D = dossiers reçus dans la période. Les montants sont en centimes et affichés arrondis à l'euro.

| Indicateur | Formule | Source |
|---|---|---|
| Demandes reçues | nombre de D | `messages[0].recu_le` de la fiche |
| Dossiers par statut | effectif de D par statut actuel | `decisions.statut` (via la fiche) |
| Informations complètes | D passés par « prêt pour devis » : statut actuel parmi prêt / en préparation / suggéré / en échec / en cours / validé, ou date connue | statut + journal d'audit |
| Taux d'informations complètes | complets / demandes | — |
| Devis suggérés | D ayant au moins un résultat « devis suggéré » de l'agent | `devis.resultat` |
| Devis validés | D au statut « devis validé » | statut |
| Taux suggéré / validé | suggérés / complets ; validés / suggérés | — |
| Hors cible | dernier devis marqué `hors_cible` par le moteur | `chiffrage.hors_cible` |
| En échec | D au statut « devis en échec » | statut |
| Total des devis suggérés | somme des lignes du **dernier** devis suggéré de chaque dossier | `chiffrage.lignes` |
| Total des devis validés | somme des lignes finales (corrigées par Paul si besoin) des devis validés | `devis.lignes_modifiees` ou lignes d'origine |
| Devis moyen / médian | moyenne / médiane des totaux suggérés | — |
| Écart validé − suggéré | moyenne de (validé − suggéré) ; écart absolu moyen en % de la suggestion | dossiers ayant les deux, suggestion > 0 |
| Marge estimée | somme de `estimation_marge.net_centimes`, heures estimées, net par heure | **calculée par le moteur de l'agent** (`moteur.estimation_marge`) au moment du devis |
| Délais | moyenne et médiane, en jours, de : réception → complet ; complet → 1ʳᵉ suggestion ; suggestion → validation ; réception → validation | complet = 1ᵉʳ passage à « prêt pour devis » (journal d'audit) ou 1ᵉʳ envoi à l'agent ; suggestion = `genere_le` ; validation = `devis.valide` |
| Entonnoir | demandes → complets → suggérés → validés ; % de l'étape précédente | — |
| Par semaine | demandes par semaine de réception ; montant suggéré par semaine de 1ʳᵉ suggestion | — |
| Par surface / nb d'appareils | devis suggérés par tranche de surface retenue / d'appareils chiffrés | `chiffrage.surface_m2_retenue`, `chiffrage.nb_appareils` |
| Appareils par catégorie | lignes d'appareils déclarées, par type (une ligne peut couvrir plusieurs appareils) | `equipements_existants[].type` |
| Suggéré contre validé | un point par devis validé | — |
| Santé de l'agent | résultats reçus (succès / échecs), classement manuel requis, délai envoi → résultat (médiane, max), durée du modèle, part d'appareils à confiance faible, alertes les plus fréquentes, modèles et versions de grille | tous les jobs relus : `devis.depose`, `resultat.genere_le`, `resultat.modele_stats`, `chiffrage.alertes` |
| Encaissé (saisi) | somme des paiements des dossiers de la période ; acomptes, soldes | table `paiements` |
| Reste à encaisser | somme, sur les devis validés, de max(0, validé − encaissé) ; part des devis validés payée ; devis validés sans aucun paiement | `paiements` + total validé |
| Seuil de franchise de TVA | paiements **reçus** dans l'année civile (date saisie), part « prestations » au prorata du devis du moteur (`total_services ÷ total`), ou tout le paiement si le dossier n'a pas de devis chiffré ; face à 37 500 €. À côté, la projection « si tous les devis validés de l'année étaient payés » | `paiements`, `chiffrage.total_services_centimes` ; seuil vérifié sur service-public.fr (F21746) le 16/11/2026 |

Marge estimée = total du devis − coût du matériel (montant marchandises ÷ (1 + majoration)) − cotisations
(vente 12,3 %, services BIC 21,2 %, paramètres de la grille). Heures = services ÷ (1 + marge) ÷ taux horaire.
C'est la formule de l'étude de prix (`scripts/etude_prix.py` l'utilise aussi).

## Paiements reçus (saisie dans le dossier)

Carte « Paiements reçus » de la page du dossier, visible au statut « devis validé », « devis en cours », « archivé »
ou dès qu'un paiement existe. Champs : nature (acompte ou solde), montant en euros (« 1 234,56 », 1 000 000 € au plus),
date de réception (entre le 01/01/2020 et aujourd'hui). Même session, même jeton CSRF que le reste du panel ; une
saisie invalide est refusée et renvoyée à l'écran. Chaque ajout et chaque suppression (saisie erronée) est inscrit
au journal d'audit avec le montant et la date. Les paiements sont effacés avec le dossier, comme ses notes : le
livre des recettes, obligatoire, se tient ailleurs. Code : `base.paiements`, `panel.lire_paiement`,
`panel.paiement_ajouter`, `panel.paiement_supprimer`. Tests : `tests/test_compta.py` (`test_lire_paiement`,
`test_encaissements`, `test_jauge_tva_seulement_annee_civile`, `test_paiements_saisie_suppression_et_onglet`).

## Export CSV

`/comptabilite.csv?quoi=indicateurs|dossiers[&noms=1]`, avec la période et le filtre de la page. Format :
séparateur `;`, UTF-8 avec BOM (lisible par Excel), montants en euros avec un point décimal.

## Mode démo

À lancer uniquement en local, avec `HUIS_COMPTA_DEMO=1`. Il n'est actif que si le panel tourne en développement
(pas de socket du tunnel) **et** que la requête vient de `127.0.0.1`. Il produit 120 dossiers synthétiques sur
8 mois, générés en mémoire ; leurs montants sont calculés par le vrai moteur ; des acomptes et des soldes fictifs
sont ajoutés aux devis validés. Un bandeau « MODE DÉMO » est affiché,
il n'y a pas de lien vers des dossiers, et les exports portent le suffixe `-demo`. En production, l'option est
ignorée, même si la variable est posée.

## Limites connues

- **La marge porte sur la suggestion d'origine** : les corrections de Paul (remise, ligne ajoutée) changent le total
  validé, mais pas la marge estimée. Il n'y a pas non plus de séparation matériel / service sur les lignes modifiées.
- **Coût des calculs** : chaque affichage relit tous les dossiers, comme la liste : environ 1 s pour quelques milliers.
  Le test de performance calcule 3 600 dossiers en moins de 2 s. Au-delà, il faudra un index SQLite.
- **Résultats anciens** : ceux produits avant cette version n'ont ni `modele_stats` ni `estimation_marge`. Ils
  comptent alors dans les succès et les échecs, mais pas dans la durée du modèle, la confiance ni la marge.
- **Statut « devis validé » posé à la main** (sans l'agent) : compté comme validé, mais sans montant.
- **L'encaissé dépend de la saisie** : un paiement oublié n'existe pas pour le panel. Rien n'est relié à la banque.
- **Jauge de TVA** : la répartition prestations / matériel d'un paiement suit le devis suggéré par le moteur, pas
  les lignes corrigées par Paul ; le seuil peut changer chaque année. Estimation : seul le livre des recettes fait foi.
