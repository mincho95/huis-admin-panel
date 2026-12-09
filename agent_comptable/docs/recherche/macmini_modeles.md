# Mac mini M5 Pro et modèles de langage locaux (recherche du 16/11/2026)

Convention : [A1]=https://www.apple.com/fr/shop/buy-mac/mac-mini ; [A2]=https://www.apple.com/fr/mac-mini/specs/ ; [A3]=https://www.apple.com/fr/mac-mini/ ; tout est « consulté le 16/11/2026 ».
Lecture via WebFetch (résumé automatique de page) : les valeurs sont celles rapportées par l'outil, non revérifiées visuellement.

## PARTIE A — Mac mini

### A.1 Gamme Apple (page Mac mini)
| Élément | Valeur |
|---|---|
| Puces proposées | M6 et M5 Pro ; pas de M5 simple [A3, 16/11/2026] |
| Mémoire max | M6 : 32 Go ; M5 Pro : 64 Go [A3, 16/11/2026] |
| M5 Pro de base | CPU 15 cœurs (5 super + 10 performance), GPU 16 cœurs [A2, 16/11/2026] |
| M5 Pro option | CPU 18 cœurs / GPU 20 cœurs [A2, 16/11/2026] |
| Mémoire M5 Pro | base 24 Go ; options 48 Go ou 64 Go [A2, 16/11/2026] |
| SSD M5 Pro | base 512 Go ; options 1, 2, 4, 8 To [A2, 16/11/2026] |

### A.2 Configurations prêtes à l'achat listées sur la page d'achat (sans prix lisible)
| Puce | Mémoire | SSD |
|---|---|---|
| M5 Pro 15c CPU/16c GPU | 24 Go | 512 Go [A1, 16/11/2026] |
| M5 Pro 18c CPU/20c GPU | 64 Go | 1 To [A1, 16/11/2026] |

**Prix Apple TTC : NON LUS.** La page d'achat ne rapporte aucun prix de configuration (seulement AppleCare+ 99 €/259 €, exemples de financement) [A1, 16/11/2026]; la page spécifications a un champ « Prix » vide [A2, 16/11/2026]; la page produit n'affiche pas de « à partir de » [A3, 16/11/2026]. Le configurateur dynamique est illisible par cet outil. Aucun prix Apple n'est donc recopié.

### A.3 Prix indicatifs (sources tierces, PAS apple.com)
| Configuration | Prix | Source |
|---|---|---|
| M5 Pro 15c/16c, 48 Go, 512 Go : « prix de lancement » 2 659 € | 2 659 € | refurb.me, via extrait de recherche, page non lisible (403) [https://www.refurb.me/fr/stats/mac-mini/mac-mini-m5-pro-fin-2026, 16/11/2026] |
| M5 Pro 15c/16c, 64 Go, 512 Go : « prix de lancement » | 3 099 € | même source [idem, 16/11/2026] |
| M5 Pro 48 Go / 1 To, revendeur LDLC Pro | 2 988,96 € TTC | [https://www.ldlc.pro/fiche/PB00756995.html, 16/11/2026] |
| Même fiche LDLC, variante 64 Go (affichée, probablement HT, non précisé) | 3 040,83 € | [idem, 16/11/2026] |

### A.4 Réponse aux questions
- **2 659 €** correspond, selon refurb.me, au **M5 Pro 15c CPU/16c GPU, 48 Go, SSD 512 Go** (prix de lancement). Cohérent avec le « 48 Go » de l'autre document. Non confirmé sur apple.com/fr.
- M5 Pro 48 Go, SSD de base 512 Go : 2 659 € ; 64 Go, SSD 512 Go : 3 099 € (soit +440 € entre 48 et 64 Go) [refurb.me, 16/11/2026]. Suppléments mémoire Apple (24 → 48 → 64 Go) : non lus.
- Attention : la configuration Apple « toute faite » à 24 Go/512 Go existe ; le 48 Go se configure sur mesure (CTO) [A1, A2].

### A.5 Accessoires (prix indicatifs revendeurs français)
| Article | Prix | Source |
|---|---|---|
| Onduleur APC Back-UPS 500VA, 230V, AVR, IEC | 99,95 € TTC | [https://www.ldlc.pro/fiche/PB00498183.html, 16/11/2026] |
| Onduleur APC BX500MI (IEC) | 112,08 € TTC | RS Online, extrait de recherche [https://fr.rs-online.com/web/p/onduleurs/2153215, 16/11/2026] (lien exact à vérifier) |
| Câble Ethernet Goobay Cat 6a 2 m (U/UTP noir) | 2,30 € (+0,02 € éco-part) | extrait de recherche LDLC, TTC non confirmé [https://www.ldlc.com/fiche/PB00633358.html, 16/11/2026] (association fiche/prix non vérifiée) |
| Câble Goobay Cat 6a S/FTP 2 m violet | 4,90 € | extrait LDLC [idem, 16/11/2026] |

Note : un onduleur 500 VA suffit-il à un Mac mini M5 Pro sous charge ? Non vérifié.

## PARTIE B — Modèles Ollama

Contexte visé : 16 à 24 Go de mémoire disponible. Les tailles ci-dessous sont des fichiers téléchargés ; prévoir marge pour le cache KV.

### B.1 Candidats
| Modèle | Tag Ollama exact | Taille | Quantification | Contexte | Licence | Date | Français / sortie structurée | URL |
|---|---|---|---|---|---|---|---|---|
| Mistral Small 3.2 (24B) | `mistral-small3.2:24b` | 15 Go [U1, 16/11/2026] | non indiquée sur la page | 128K [U1] | non indiquée sur cette page (la page `mistral-small` indique Apache 2.0) | « 2506 » dans le nom (juin 2025) ; page : « il y a 1 an » | « function calling template is more robust » ; JSON/français non mentionnés sur cette page [U1] ; français et JSON : page mistral-small [U2] | U1=https://ollama.com/library/mistral-small3.2 ; U2=https://ollama.com/library/mistral-small |
| Gemma 4 12B | `gemma4:12b` (ou `gemma4:12b-it-q4_K_M`, 8,0 Go ; `-it-q8_0`, 13 Go) | 7,7–8,0 Go [U3] | variantes Q4_K_M, QAT, Q8_0, BF16 (défaut non indiqué) | 256K | non indiquée sur la page | « il y a 1 mois » (maj) | « native function-calling support » ; français non mentionné explicitement | U3=https://ollama.com/library/gemma4/tags ; page : https://ollama.com/library/gemma4 |
| Gemma 4 26B (MoE, a4b) | `gemma4:26b` (ou `gemma4:26b-a4b-it-qat`, 16 Go) | 16–19 Go [U3] | QAT 16 Go ; Q4_K_M 18 Go | 256K | non indiquée | idem | idem | U3 |
| Ministral 3 14B | `ministral-3:14b` | 9,1 Go | non indiquée | 256K | Apache 2.0 | page : « il y a 11 mois » (exige Ollama 0.13.1) | « dozens of languages, including English, French » ; « native function calling and JSON outputting » | https://ollama.com/library/ministral-3 |
| Qwen3 14B / 30B-A3B | `qwen3:14b` (9,3 Go, 40K) ; `qwen3:30b` (19 Go, 256K) | voir tag | non indiquée | 40K / 256K | non indiquée sur la page | « il y a 1 an » | « 100+ languages » ; structuré non mentionné ; tags « tools », « thinking » | https://ollama.com/library/qwen3 |

Valeurs lues [U1–U3 et pages citées, 16/11/2026]. Citation courte : « Supports a 256k context window » (Ministral 3).

### B.2 Page « gemma4 » : tags et tailles [https://ollama.com/library/gemma4/tags, 16/11/2026]
| Tag | Taille | Contexte |
|---|---|---|
| `gemma4:latest` = `e4b` | 6,6–9,5 Go | 128K |
| `gemma4:e2b` | 4,6–7,5 Go | 128K |
| `gemma4:e4b` | 6,6–9,5 Go (it-q4_K_M 6,6 ; it-q8_0 9,0 ; it-qat 6,1 ; bf16 16) | 128K |
| `gemma4:12b` | 7,7–8,0 Go (it-qat 7,2 ; q4_K_M 8,0 ; q8_0 13 ; bf16 24) | 256K |
| `gemma4:26b` (= `26b-a4b`) | 16–19 Go (it-qat 16 ; q4_K_M 18 ; q8_0 28 ; bf16 52) | 256K |
| `gemma4:31b` | 19–20 Go (it-qat 19 ; q4_K_M 20 ; q8_0 34) | 256K |
| `gemma4:cloud`, `31b-cloud` | non indiquée | 256K |
Existent aussi des variantes MLX/nvfp4/mxfp8 (ex. `gemma4:12b-nvfp4` 7,7 Go). Entrées : texte et image.

### B.3 Recommandation (sans test)
Pour 16–24 Go : `gemma4:12b-it-q8_0` (13 Go) ou `mistral-small3.2:24b` (15 Go) ; `ministral-3:14b` en solution légère. Résistance aux injections de prompt : non testée ; à évaluer sur un jeu de tests maison.

## Non vérifié / incertain
- Aucun prix Mac mini lu sur apple.com/fr (configurateur dynamique, pages sans prix). Les 2 659 € et 3 099 € viennent de refurb.me, relayés par un extrait de recherche (page en 403) : à confirmer sur Apple.
- Les suppléments mémoire Apple exacts (48/64 Go) ne sont pas lus ; le prix LDLC est revendeur et diffère.
- Lien RS Online du BX500MI et association prix/fiche des câbles LDLC : extraits de recherche, non relus.
- Licences Gemma 4, Qwen3 et Mistral Small 3.2 : non affichées sur les pages Ollama lues ; ne pas les supposer (vérifier sur Hugging Face officiel). Gemma 4 : licence à confirmer avant usage commercial.
- Dates de publication : seules des mentions relatives (« il y a 1 an/1 mois ») ; « 11 mois » pour Ministral 3 contredit peut-être sa date réelle.
- Quantification par défaut des tags non indiquée sur les pages principales.
- Qualité en français, JSON contraint et résistance aux injections : non évaluées.
- Résumés produits par WebFetch (modèle intermédiaire) : risque d'erreur de transcription.
