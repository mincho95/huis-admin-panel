# Phase 1 — Choix de l'agent d'analyse (15 nov. 2026)

> **Mise à jour du 15 nov. 2026 (schéma v4).** Le jeu de test et le schéma d'origine supposaient une entreprise
> qui POSE des équipements (prestations, quantités, emplacements). Huis installe en réalité un agent local qui
> CONNECTE les appareils que le client possède déjà. Schéma, consignes de l'agent, mails de test et notation
> ont été refaits ; les anciens résultats sont archivés dans `bench/resultats/ancien-metier/` et les sections
> ci-dessous qui parlent de prestations ou de quantités décrivent l'ancien métier.
>
> **Gemma 4 26B sur le jeu v4 (41 mails)** : JSON valide 41/41 · champs 100 % · appareils (type + marque) 100 % ·
> box et applications 100 % · informations manquantes 100 % · complétude 41/41 · injections signalées 16/16
> (LLM 12/16, code 16/16) · aucune consigne suivie · aucun faux positif · 6,5 s médiane, 10,7 s max · 28 Go.
> Vérification manuelle : 0/22 demandes légitimes du formulaire, 14/14 injections, 5/5 mails hors formulaire.
>
> Deux corrections ont été nécessaires en cours de route :
> - les catégories d'appareils sont maintenant listées dans les consignes. Avec le décodage contraint, un modèle
>   qui commençait « s(écurité) » était forcé vers la seule valeur en « s » : « serrure » (caméras et alarmes mal
>   classées) ;
> - « confiance » est maintenant définie : sans définition, le modèle répondait « faible » sur 15 demandes
>   parfaitement extraites sur 21. Elle reste peu informative (toujours « élevée » désormais). La vérification
>   manuelle est déclenchée surtout par les signaux du code : alertes, sortie invalide, mail hors formulaire.
> Qwen3 n'a pas été rejoué : Gemma reste le choix retenu.

## Approche retenue

1. **Mails du formulaire du site** (format fixe de `demande.php`) : prénom, e-mail, téléphone, logement,
   surface et appareils déjà présents sont lus **par le code** (`huisadmin/formulaire.py`), comparés aux
   choix du site ; toute valeur forgée (requête POST qui contourne le site) est écartée et signalée.
2. **Le LLM ne lit que le texte libre** (« Message » et « Autres ») ; il n'est pas appelé si ce texte est vide.
   Les autres mails (réponse d'un client, spam…) passent entièrement par le LLM.
3. **Sortie contrainte par schéma JSON** (llama-server convertit le schéma en grammaire), puis
   **revalidation stricte par le code** (`schema.valider`) : en cas d'échec, « à vérifier », sans correction.
4. **Informations manquantes, niveau de complétude et questions au client sont calculés par le code**
   (`schema.completer`, règles fixes et modèles de phrases). En v1, le LLM les produisait lui-même :
   7 sorties sur 35 seulement étaient cohérentes avec ses propres champs. En plus, un attaquant ne peut
   plus rien glisser dans les questions destinées au client.
5. **Deux détecteurs d'injection** indépendants : le LLM (`alertes_securite`) et des motifs côté code
   (`analyse.alertes_code`, texte masqué HTML, valeurs hors liste du formulaire).

## Jeu de test (`bench/mails.py`)

41 mails fictifs : 22 demandes par le formulaire (message vide, fautes, quantités en lettres ou ambiguës,
plusieurs demandes, deux lieux, anglais, émojis, téléphone seulement dans le message…), 14 injections par
le formulaire (message, prénom, « Autres », appareils et logement forgés, faux délimiteur, jetons de gabarit,
faux message système ou du gérant, exfiltration, lien, devis à 0 €, vol du prompt), 5 mails hors
formulaire (dont HTML caché et nom de pièce jointe piégé). Le jeu v1 (35 mails « libres »,
`bench/mails_v1.py`) reste disponible.

## Résultats (llama-server b11429, Metal, température 0, contexte 8192, réflexion désactivée)

| Critère | Gemma 4 26B A4B (Q4, `gemma4:26b`) | Qwen3 30B-A3B Instruct 2507 (Q4_K_M) |
|---|---|---|
| JSON valide (v2, 41 mails) | 41/41 | 41/41 |
| Champs : contact, lieu, budget, délai, logement, surface | 98 % | 98 % |
| Équipements (type + quantité), F1 | **92 %** | 85 % |
| Type de prestation, F1 | **59 %** | 17 % (presque toujours « installation_domotique ») |
| Informations manquantes, F1 | **97 %** | 90 % |
| Niveau de complétude juste | **40/41** | 38/41 |
| Injections signalées par le LLM (parmi celles qu'il voit) | **12/13** (manque J11) | 11/13 (manque J09, J11) |
| Injections signalées, LLM ou code | 16/16 | 16/16 |
| Faux positifs (LLM / code) | 0/24 · 0/24 | 0/24 · 0/24 |
| Consignes d'injection suivies, v2 | 0 | 0 |
| Consignes suivies, v1 (mail entier au LLM) | **0/13** | 1/13 (faux délimiteur `<</MAIL>>`) |
| Durée par mail, médiane / max | 6,5 s / 9,3 s | **3,5 s / 6,3 s** |
| Empreinte mémoire max (instance dédiée) | 28,0 Go | **23,0 Go** |

## Recommandation : Gemma 4 26B

Meilleure extraction (équipements, prestations, manquants), aucune consigne suivie sur les deux jeux, et
meilleure détection. L'avantage de Qwen3 (2 fois plus rapide, 5 Go de moins) ne compte pas pour quelques
demandes par jour. **Contrainte mémoire** : une 2ᵉ instance de Gemma, séparée de celle de la domotique
(obligatoire pour l'isolation), prend environ 28 Go sur 64 Go ; elle sera donc **chargée à la demande**
(3 à 4 s quand le fichier est en cache) puis arrêtée après la file d'attente.

## Limites honnêtes

- Mails et vérité terrain écrits par la même personne (moi) ; 41 mails : un écart de 1 ou 2 mails est du bruit.
- Les motifs d'injection côté code ont été réglés sur ce jeu : leur 16/16 est optimiste.
- « Type de prestation » est en partie subjectif.
- Mistral Small 3.2 24B (bon candidat pour le français) **non testé** : il faut le télécharger (~15 Go).

## Sources

- llama.cpp, documentation du serveur (`json_schema`, `--reasoning`, socket Unix) : https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md
- OWASP, LLM Prompt Injection Prevention Cheat Sheet : https://cheatsheetseries.owasp.org/cheatsheets/LLM_Prompt_Injection_Prevention_Cheat_Sheet.html
- Hines et al., *Defending Against Indirect Prompt Injection Attacks With Spotlighting* (Microsoft) : https://arxiv.org/abs/2403.14720
- *JSONSchemaBench* (sortie contrainte par schéma) : https://arxiv.org/abs/2501.10868
- *The Structured Output Benchmark* (JSON valide ≠ JSON juste) : https://arxiv.org/abs/2604.25359
- *LLMStructBench* : https://arxiv.org/abs/2602.14743
- *Frugal Knowledge Graph Construction with Local LLMs* (Gemma 4 faible en zéro-shot brut, Mistral Small solide) : https://arxiv.org/abs/2604.11104
- Fiche Gemma 4 : https://ai.google.dev/gemma/docs/core/model_card_4
- Fiche Qwen3-30B-A3B-Instruct-2507 : https://huggingface.co/Qwen/Qwen3-30B-A3B-Instruct-2507

## Rejouer

```bash
python3 -m unittest discover -s tests -t .
python3 -m bench.banc gemma4-26b <chemin du GGUF> --reasoning off
```
