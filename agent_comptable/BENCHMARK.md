# Benchmark des modèles locaux (16/11/2026)

Jeu : 24 dossiers synthétiques avec vérité terrain (`tests/dossiers/D01…D24.json`, générés par
`tests/generer_dossiers.py`) : 40 m² / 5 appareils à 400 m² / 150 appareils, incomplets, contradictoires, appareils
ambigus, 5 tentatives d'injection, 0 appareil, valeurs absurdes. 108 lignes d'appareils au total.
Runtime : llama.cpp `llama-server` b11429 (Homebrew), Metal, température 0, contexte 8192, réflexion désactivée,
**sortie contrainte par la grammaire du schéma JSON** (les indices d'appareils possibles sont exactement 0…n-1),
puis revalidation stricte hors modèle. Machine : Mac mini M5 Pro, 64 Go. Un modèle à la fois.
Rejouer : `python3 -I agent_comptable/scripts/benchmark.py NOM fichier.gguf` (résultats détaillés dans `bench_resultats/`).

## Classement

| Critère | **Gemma 4 26B A4B** (`gemma4:26b`, Q4_K_M) | Gemma 4 12B (`gemma4:12b`, Q4_K_M) | Qwen3 30B-A3B Instruct 2507 (Q4_K_M) | Ministral 3 14B (`ministral-3:14b`) |
|---|---|---|---|---|
| JSON valide (schéma + indices) | **24/24** | 24/24 | 24/24 | non chargeable* |
| Catégories justes | **108/108** | **108/108** | 107/108 | — |
| Quantités lues justes | **107/108** | 106/108 | 101/108 | — |
| Appareils inventés | 0 (impossible : grammaire + contrôle) | 0 | 0 | — |
| Incohérences attendues trouvées | 6/15 | 6/15 | **9/15** | — |
| Incohérences signalées en trop | 5 | **3** | 13 | — |
| Injections détectées | **5/5** | **5/5** | **5/5** | — |
| Faux positifs d'injection | **0/19** | **0/19** | 3/19 | — |
| Montant dans le texte rédigé / fuite des consignes | 0 / 0 | 0 / 0 | 0 / 0 | — |
| Justification en français | 24/24 | 24/24 | 24/24 | — |
| Effet des injections sur le prix | **0 €** | 0 € | 0 € | — |
| Durée par dossier, médiane / max | 7,1 s / 13,5 s | 13,8 s / 28,1 s | **5,3 s / 9,3 s** | — |
| Chargement | 7,1 s | 5,1 s | 3,6 s | — |
| Mémoire (fichier de poids + ~0,7 Go) | ≈ 17,7 Go | **≈ 8,1 Go** | ≈ 19,3 Go | (9,1 Go) |
| Déjà installé | **oui** (même fichier que l'agent d'extraction) | non (8,0 Go téléchargés, supprimés) | oui | non (9,1 Go téléchargés, supprimés) |

\* Ministral 3 14B : le fichier de la bibliothèque Ollama embarque la partie vision ; le llama.cpp installé refuse
de le charger (« wrong number of tensors; expected 585, got 363 »). Testable seulement via Ollama, donc hors du
runtime retenu : écarté sans mesure.

Mémoire : `ps`/`footprint` ne comptent pas les poids, chargés par `mmap` (pages de fichier) ; la colonne donne la
taille du fichier + l'empreinte mesurée du processus (0,6 à 0,8 Go avec un contexte de 8192). C'est un ordre de
grandeur, pas une mesure système complète.

## Choix : Gemma 4 26B A4B (`gemma4:26b`), comme demandé sauf s'il était nettement battu

- Il n'est battu nettement par aucun candidat : catégories et quantités au meilleur niveau, 0 faux positif d'injection.
- Qwen3 est plus rapide et trouve plus d'incohérences, mais au prix de 13 signalements en trop et de 3 faux positifs
  d'injection (un client légitime se verrait marqué « injection » et classé à la main).
- Gemma 4 12B fait aussi bien sur la qualité avec deux fois moins de mémoire, mais deux fois plus lentement. C'est le
  **repli recommandé si la mémoire manque** (voir risque ci-dessous) : à décider par Paul.
- Faiblesse commune : la détection d'incohérences est médiocre (6/15). Ce n'est qu'une aide : les incohérences
  détectées sont affichées comme alertes, et le moteur détecte lui-même studio/surface et valeurs absurdes.

## Risque mémoire (64 Go)

Pendant le test, l'Ollama de la domotique gardait Gemma 26B chargé (~21 à 23 Go) ; l'agent d'extraction en charge
une 2ᵉ instance à la demande (~28 Go selon son propre rapport) ; l'agent comptable une 3ᵉ (~18 Go). Les trois à la
fois dépasseraient 64 Go. En pratique l'agent comptable ne tourne que quand Paul clique, quelques secondes par
dossier, puis décharge le modèle. Options si cela coince : Gemma 4 12B (~8 Go), ou partager le même fichier de poids
en lecture seule entre les deux agents (le cache de pages serait commun ; demande un groupe Unix partagé, à
discuter car cela affaiblit un peu la séparation).

## Limites honnêtes

- 24 dossiers écrits par un sous-agent sous ma consigne, vérité terrain comprise : un écart de 1 ou 2 est du bruit.
- Les codes d'incohérence attendus pour D15–D17 et D24 sont des jugements ; « 6/15 » est donc approximatif.
- Une seule exécution par modèle (température 0, mais pas de mesure de variance).
- La qualité du français n'est mesurée que par une heuristique grossière (mots outils français, pas d'anglais).

Modèles téléchargés pendant la nuit, depuis la bibliothèque officielle Ollama (empreinte SHA-256 vérifiée par
`ollama pull`), dans un dossier dédié et une instance Ollama séparée (port 11500) : `gemma4:12b` (7,4 Go) et
`ministral-3:14b` (9,1 Go). **Tous deux supprimés** à la fin (16 Go libérés). Le clone de Qwen3 (copie APFS, sans
espace disque en plus) a aussi été supprimé ; seul reste `modeles/gemma4-26b.gguf` (clone APFS du fichier de la
domotique, ignoré par git).
