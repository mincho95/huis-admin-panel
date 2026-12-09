# Format des données (dossier client v5)

Huis installe chez le client un agent domotique local qui **connecte les appareils qu'il possède déjà** :
le dossier décrit donc l'existant (types, marques) et les box et applications utilisées. Rien n'est vendu
ni posé.

**Une adresse e-mail = un client.** Tous les messages venant de la même adresse (le formulaire du site, puis
ses réponses à nos mails) forment un seul dossier. L'adresse est déterminée par le code, jamais par l'agent :
e-mail saisi dans le formulaire, sinon Reply-To, sinon l'expéditeur. Sans adresse fiable (formulaire avec
téléphone seul), chaque message est son propre dossier.

## Où sont les données, qui les écrit

| Emplacement | Écrit par | Lu par | Contenu |
|---|---|---|---|
| `/Library/HuisAdmin/data/demandes/<id>.json` | ingestion (`_huisingest`) | panel | mail brut + analyse de l'agent ; jamais modifié après l'analyse |
| `/Library/HuisAdmin/data/clients/<adresse>.json` | ingestion | panel | index léger du client : `id` (= id de son premier message), `email`, liste ordonnée de ses messages |
| `/Library/HuisAdmin/data/pieces/<id>/<sha256>` | ingestion | panel (téléchargement) | pièces jointes, octets bruts, sans extension, jamais ouvertes |
| base SQLite du panel | panel (`_huisweb`) | panel | statuts, notes, saisies manuelles, comptes, sessions, journal d'audit |
| `/Library/HuisAdmin/fiches/<id client>.json` | panel, à chaque changement | **futur agent comptable** | **dossier client** (ci-dessous) |
| `/Library/HuisAdmin/envois/<id>-<horodatage>.json` | panel (bouton « Envoyer ») | ingestion | texte de la réponse au client, rien d'autre |
| `/Library/HuisAdmin/data/envois/<même nom>` | ingestion, après l'envoi | panel | résultat : envoyé ou non (raison), destinataire, objet, texte, Message-ID |

`<id>` = 16 caractères hexadécimaux tirés du Message-ID (un même mail relu ne crée pas de doublon).

## Le dossier client

Fusion de tous les messages du client, du plus ancien au plus récent : pour chaque champ, la dernière
information connue l'emporte ; un appareil déjà cité reçoit la marque donnée dans une réponse (pas de
doublon) ; les listes (box et applications) s'additionnent. Une saisie manuelle remplace tout ce qui la précède, et
les messages arrivés après la complètent. Informations manquantes, questions et complétude sont recalculées
sur le dossier fusionné. `messages[]` liste chaque mail (id, date, objet, source, ticket, résumé, pièces
jointes) ; chaque alerte indique le `message` concerné.

Schéma complet : [`schema-fiche.json`](schema-fiche.json) (JSON Schema 2020-12, généré par
`python3 -m huisadmin.fiche --schema`). Exemple réel : [`exemple-fiche.json`](exemple-fiche.json).

| Champ | Qui le remplit | Remarque |
|---|---|---|
| `version_du_schema`, `id`, `email`, `messages` | code | `id` = id du premier message du client |
| `statut` | toi (panel) | `nouveau` à l'arrivée ; voir plus bas |
| `origine_des_donnees` | code | `agent`, `saisie_manuelle` (ta saisie remplace l'agent) ou `null` |
| `a_verifier`, `doutes` | code | raisons : sortie invalide, confiance faible, alerte, hors formulaire |
| `expediteur` (nom, email, telephone), `type_logement`, `surface` | **code** (formulaire du site) | le LLM ne complète que ce que le formulaire laisse vide |
| `equipements_existants` | agent + **code** | appareils décrits dans le texte, plus les cases « Appareils déjà présents » cochées que le texte ne décrit pas (marque inconnue) |
| `resume`, `nature`, `box_et_applications`, `adresse`, `budget_indicatif`, `delai_souhaite` | agent (ou ta saisie) | jamais de valeur inventée : absent = `null` ou liste vide |
| `informations_manquantes`, `questions_a_poser_au_client`, `niveau_de_completude` | **code** | règles fixes à partir des champs `null` |
| `alertes_securite` | agent + code | chaque alerte indique son `origine` |
| `pieces_jointes` | code | nom, type déclaré, taille, SHA-256, stockée ou non |

`equipements_existants[]` : `libelle` (mots du client), `type` (volets, eclairage, chauffage_clim, thermostat,
home_cinema, enceinte, camera, alarme, interphone, serrure, portail, prise, capteur, electromenager, autre),
`marque_modele` (`null` si non écrite : c'est ce qui décide de la compatibilité).

## Règles

- **Rien n'est inventé** : une information absente du mail vaut `null` et apparaît dans `informations_manquantes`.
- **Aucun prix** n'est produit. `budget_indicatif` recopie seulement le budget écrit par le client.
- `niveau_de_completude` : `complet` si nom, un moyen de contact, ville, au moins un appareil et la marque de
  chaque appareil sont connus ;
  `inexploitable` si ce n'est pas une demande (publicité, message vide, consignes seulement) ; sinon `incomplet`.
- Une question par information manquante, écrite par le code (modèles fixes, vouvoiement). On ne demande
  jamais au client ce qu'il attend de l'agent, et on ne le relève pas : l'agent est le même pour tous et
  apprend ensuite chez chacun.
- **Réponse au client** : le panel prépare un mail (salutation, appareils notés, questions, signature), écrit
  par le code à partir de la fiche, jamais par l'agent IA. Tu le retouches puis tu l'envoies depuis le panel.
  L'envoi est fait par l'ingestion (SMTP OVH) ; destinataire et objet sont recalculés depuis le mail d'origine
  (e-mail du formulaire du site, sinon Reply-To, sinon l'expéditeur ; jamais une adresse extraite par l'agent).
  Au plus 30 envois par 24 h. Copie dans le dossier « Envoyés » de la boîte si le serveur l'annonce.
- Si l'agent doute, la demande passe par le **formulaire de vérification** du panel, pré-rempli. Ta saisie est
  contrôlée par le même validateur que l'agent, puis les champs calculés sont refaits.

## Statuts

`nouveau` → `a_completer` (questions envoyées au client) → `pret_pour_devis` → `devis_en_cours` →
`devis_valide` ; à tout moment `refuse` ou `archive`. Les changements sont manuels et journalisés.
Le futur agent comptable ne traitera que les fiches `pret_pour_devis` ; il rédigera un projet de devis que tu valideras.
