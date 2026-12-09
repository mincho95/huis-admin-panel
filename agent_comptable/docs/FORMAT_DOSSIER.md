# Format du dossier client (observé le 16/11/2026)

Sources : le code du panel (`huisadmin/schema.py`, `huisadmin/fiche.py`, `huisadmin/formulaire.py`,
`docs/format-des-donnees.md`) et les 41 demandes de `run/dev/data/demandes/` (mails **fictifs** du banc d'essai).
Les vraies demandes (`/Library/HuisAdmin/data`, compte `_huisingest`) et les fiches publiées
(`/Library/HuisAdmin/fiches`, compte `_huisweb`) n'ont **pas** été lues : il aurait fallu `sudo`, et ce sont des
données clients. Rien de ce document n'en provient.

## 1. Ce qui existe

- Le dossier (« fiche ») est **calculé** à chaque affichage par `fiche.dossier()` : fusion des messages du client
  (`data/demandes/<id>.json`, analysés par Gemma) + décision du panel (statut, saisie manuelle) en SQLite.
  Il est publié dans `/Library/HuisAdmin/fiches/<id>.json` à chaque changement de statut ou saisie.
- Version du schéma : **7** depuis cette branche (6 avant). Seul changement : trois statuts ajoutés pour l'agent
  comptable (`devis_en_preparation`, `devis_suggere`, `devis_en_echec`). Rétrocompatible pour un lecteur qui
  ignore les statuts inconnus ; le validateur strict du panel est à jour.
- Machine d'états (`fiche.STATUTS`), changements manuels et journalisés :
  `nouveau` → `a_completer` → **`pret_pour_devis`** (c'est le statut « informations complètes » : aucune autre
  variante de nom n'existe dans le code) → `devis_en_preparation` → `devis_suggere` | `devis_en_echec` →
  `devis_valide` ; `devis_en_cours` (manuel, existant), `refuse`, `archive` à tout moment.
  Attention : `niveau_de_completude = "complet"` (calculé) est différent du statut `pret_pour_devis` (choisi par Paul).

| Champ | Type | Optionnel | Valeurs / remarques |
|---|---|---|---|
| `version_du_schema` | énum | non | `"7"` |
| `id` | texte 16 hex | non | id du 1er message du client |
| `email` | texte ≤ 254 | null possible | |
| `statut` | énum | non | voir ci-dessus |
| `origine_des_donnees` | énum | null possible | `agent`, `saisie_manuelle` |
| `a_verifier`, `doutes` | booléen, liste | non | |
| `expediteur` | `{nom, email, telephone}` | champs null possibles | **non transmis au modèle** |
| `resume` | texte ≤ 400 | null possible | écrit par Gemma : texte de tiers |
| `nature` | énum | null possible | `demande_de_prestation`, `autre` |
| `equipements_existants[]` | ≤ 25 × `{libelle ≤ 120, type, marque_modele ≤ 120 \| null}` | liste vide possible | `type` ∈ volets, eclairage, chauffage_clim, thermostat, home_cinema, enceinte, camera, alarme, interphone, serrure, portail, prise, capteur, electromenager, autre |
| `box_et_applications[]` | ≤ 15 textes ≤ 80 | liste vide possible | Home Assistant, TaHoma, Alexa… |
| `adresse` | texte ≤ 200 | null possible | une ville suffit |
| `type_logement` | texte ≤ 60 | null possible | libre : « Maison », « maison », « local professionnel » |
| `surface` | texte ≤ 40 | null possible | tranches du formulaire (« De 100 à 200 m² ») ou texte libre (« 110 m² ») |
| `budget_indicatif`, `delai_souhaite` | texte ≤ 120 | null possible | recopiés du client, jamais utilisés pour le prix |
| `informations_manquantes`, `questions_a_poser_au_client`, `niveau_de_completude` | calculés par le code | | |
| `alertes_securite[]` | ≤ 30 × `{message, origine, type, extrait}` | | injections détectées par Gemma ou par le code |
| `messages[]` | ≤ 500 | | id, date, objet, source, ticket, résumé, pièces jointes |

## 2. Incohérences et limites constatées

1. **Pas de quantité** : la quantité n'existe que dans le texte du libellé (« 3 camras ezviz »). Sur les 58 appareils
   des 41 demandes fictives, 21 seulement contiennent un nombre. Le moteur lit ce nombre ; sinon il applique une
   quantité par défaut par catégorie, signalée comme hypothèse.
2. **Surface textuelle** et souvent en tranche : 9 demandes sur 41 sans surface, 18 « De 100 à 200 m² ». Le moteur
   prend le milieu de la tranche, la borne pour « Plus de / Moins de », 120 m² si absente (signalé).
3. `type_logement` sans liste fermée (casse variable, valeurs libres).
4. Une même catégorie peut apparaître deux fois (fusion des messages : « 8 volets » puis « 12 volets ») : doublon
   possible, relevé par le modèle, jamais résolu automatiquement.
5. `resume`, `libelle`, `delai_souhaite`, `budget_indicatif`, `box_et_applications` contiennent du texte écrit
   par un inconnu : traités comme potentiellement hostiles (injection).

## 3. Champs nécessaires au chiffrage face aux champs fournis

| Besoin pour chiffrer | Fourni aujourd'hui ? | Ce que fait le moteur | Évolution minimale proposée (rétrocompatible) |
|---|---|---|---|
| Surface habitable | texte, souvent tranche | milieu de tranche ; défaut 120 m² | ajouter `surface_m2: entier \| null` (habitable) ; garder `surface` texte |
| Surface totale (dépendances, extérieur) | non | — | `surface_totale_m2: entier \| null` |
| Nombre de niveaux | non (texte libre seulement) | cherche « 2 étages », « R+1 », « duplex » ; sinon 1 (hypothèse) | `niveaux: entier \| null` |
| Sous-sol | non | cherche « sous-sol », « cave » | `sous_sol: booléen \| null` |
| Extérieur (jardin, portail) | indirect (appareil `portail`) | — | `exterieur: booléen \| null` |
| Pièces | non | — | `pieces: entier \| null` (et, plus tard, liste de pièces) |
| Appareil : type | oui (15 types) | correspondance fixe vers 10 catégories | — |
| Appareil : marque | oui (`marque_modele`) | compte les écosystèmes | — |
| Appareil : quantité | **non** | lue dans le libellé ; défaut sinon | `quantite: entier \| null` par appareil |
| Appareil : pièce | non | — | `piece: texte \| null` par appareil |
| Appareil : protocole (Zigbee, Wi-Fi, KNX…) | non | — | `protocole: énum \| null` par appareil |
| Home Assistant existant | indirect (`box_et_applications`) | hypothèse notée, pas d'effet sur le prix | `home_assistant_existant: booléen \| null` |
| Commande vocale | indirect (`box_et_applications`) | option si Alexa / Google / Siri cité | `commande_vocale: booléen \| null` |
| Home cinéma | indirect (type `home_cinema`) | option si cité | — |
| Accès extérieur | non | non inclus, proposé (hypothèse) | `acces_exterieur: booléen \| null` |
| Serrures | oui (type `serrure`) | ligne dédiée, commande locale uniquement | — |
| Besoin de scan LiDAR | non (toujours vrai pour la maquette) | toujours compté | `plans_existants: booléen \| null` |
| Délais | texte libre | non utilisé pour le prix | — |
| Distance du client | ville seulement | forfait 2 visites, 50 km (hypothèse) | `distance_km: entier \| null` (calculé par Paul, jamais par le modèle) |

Tous ces ajouts sont des champs **nouveaux, facultatifs, `null` par défaut** : un ancien dossier reste valide,
le moteur garde ses règles actuelles quand ils sont absents.

### Proposition écrite pour le prompt de l'agent d'extraction (NON appliquée)

À ajouter dans `huisadmin/analyse.py` (règle 5 et schéma v6 de l'agent), après accord de Paul :

> 5 bis. Pour chaque appareil, `quantite` : le nombre écrit par le client (« trois volets » → 3,
> « une dizaine de spots » → 10), null s'il n'est pas écrit. `piece` : la pièce si elle est écrite, sinon null.
> 9 bis. `surface_m2` : la surface habitable en m² si un nombre est écrit, sinon null ; `niveaux` : le nombre de
> niveaux s'il est écrit (« maison de plain-pied » → 1, « R+1 » → 2), sinon null ; `sous_sol` : true / false s'il
> est mentionné, sinon null.

Changer ce schéma fait réanalyser toutes les demandes une fois (comportement prévu de `cycle.py`) : à décider.

## 4. Le « dossier final » (`dossier_final.json`)

Figé par le panel au clic sur « Envoyer à l'agent comptable » (`agent_comptable/schemas.py:figer`) :

```json
{"schema_version": "dossier_final/1", "fige_le": "2026-11-16T05:40:00+01:00",
 "sha256": "<SHA-256 de la forme canonique de dossier>", "dossier": { …fiche v7… }}
```

- Forme canonique : `json.dumps(dossier, ensure_ascii=False, sort_keys=True, separators=(",", ":"))` en UTF-8.
- Nom du fichier dans `inbox/` : `<id>-<16 premiers caractères du SHA-256>-<n° d'envoi>.json` ; jamais réécrit.
- Le worker recalcule l'empreinte : un dossier modifié après coup est refusé (« devis en échec »).
- JSON Schema 2020-12 : [`dossier.schema.json`](dossier.schema.json) (régénéré par `scripts/exporter_schema.py`,
  un test vérifie qu'il ne diverge pas du panel).
