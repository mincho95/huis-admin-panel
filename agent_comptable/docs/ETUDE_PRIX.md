# Étude de prix : agent comptable Huis (16/11/2026)

> Ce n'est pas un avis juridique ni comptable. Tous les paramètres de la grille sont des **hypothèses non validées**.
> Chiffres reproductibles : `python3 -I agent_comptable/scripts/etude_prix.py` (sortie : `etude_prix_sortie.txt`).
> Sources détaillées : `recherche/prix_marche.md`, `recherche/legal_fiscal.md`, `recherche/macmini_modeles.md`
> (rédigées par des sous-agents ; les chiffres repris ci-dessous ont été revérifiés à la main, voir colonne « Vérifié »).

## 1. Conclusion en cinq lignes

1. **Le seuil de ~5 000 € est justifié comme plancher, pas comme prix courant.** Le plus petit projet possible
   (40 m², aucun appareil) coûte déjà 4 990 € avec la grille : Mac mini 2 659 €, environ 25 h de travail, cotisations.
2. **Prix médian proposé : ~6 700 €** (150 m², 30 appareils, 5 marques, commande vocale), et non 5 500 €. À 5 500 €,
   Paul gagnerait environ 42 €/h nets au lieu de 63 €/h nets.
3. **10 000 € correspond à une très grande maison** (400 m², 150 appareils, 10 marques : 9 830 €). Ce n'est pas le prix
   d'un premier client moyen, sauf si le taux horaire visé est relevé à ~137 €/h facturés (~124 €/h nets).
4. **Petit projet** (40 m², 8 appareils) : l'agent le marque « hors cible » et le chiffre au plancher au minimum, jamais
   en dessous (5 260 € avec la grille). C'est à Paul de décider s'il le décline.
5. **Point fiscal majeur** : revendre le Mac mini au prix d'achat coûte ~327 € de cotisations à Paul (12,3 %), et
   ~11 projets médians suffisent à dépasser le seuil de franchise de TVA sur les services (37 500 €).

## 2. Repères de marché (France)

| Repère | Valeur | Source (consultée le 16/11/2026) | Vérifié |
|---|---|---|---|
| Mac mini M5 Pro, CPU 15 cœurs / GPU 16 cœurs, 48 Go, SSD 512 Go | **2 659 € TTC** (1 999 € + 660 € pour 48 Go) ; 64 Go : 3 099 € (+1 100 €) | configurateur https://www.apple.com/fr/shop/buy-mac/mac-mini | **oui, lu sur apple.com** |
| Installation domotique complète | 90 à 200 €/m² (matériel compris) | https://conseils.hellopro.fr/combien-coute-une-maison-connectee-1524.html | sous-agent |
| Forfait maison câblée (~100 m²) | 8 000 à 20 000 € | même page | sous-agent |
| Forfait domotique moyen / premium | 4 000 à 8 000 € TTC ; 8 000 à 15 000 € | https://www.habitatpresto.com/devis-travaux/devis-domotique-maison | sous-agent |
| Taux horaire électricien (France) | 75 € HT en moyenne | https://izi-by-edf.fr/blog/tarif-horaire-electricien | sous-agent |
| Électricien spécialisé domotique | 50 à 80 € HT/h | HelloPro (ci-dessus) | sous-agent |
| Modélisation 3D / numérisation 3D | 40 à 60 €/h / 40 à 150 €/h | https://conseils.hellopro.fr/modelisation-3d-cartographie-3d-numerisation-3d-comment-ca-marche-3290.html | sous-agent |
| Scan laser 3D de bâtiment | 0,80 à 4 €/m² (bâtiment en général) | https://www.lv3dofficiel.fr/post/scanner-laser-3d-batiment | sous-agent |
| Home Assistant infogéré | dès 32,30 € HT/mois | https://dinao.com/conteneur/home-assistant | sous-agent |
| Maintenance domotique | 100 à 500 €/an | https://abctravaux.org/prix-domotique/ | sous-agent |
| Déplacement électricien | gratuit < 15 km, 40 € HT 15–30 km, 70 € HT > 30 km | Izi by EDF (ci-dessus) | sous-agent |
| Onduleur APC Back-UPS 500 VA | 99,95 € TTC | https://www.ldlc.pro/fiche/PB00498183.html | sous-agent |

Limites : sources généralistes (blogs, annuaires) qui chiffrent surtout la **pose de matériel neuf** ; Huis ne pose rien.
Aucun prix public d'intégrateur Home Assistant haut de gamme ni de Control4 / Crestron / Loxone n'a pu être lu
(pages 403). Les repères servent d'ordres de grandeur, pas de grille. Les lignes « sous-agent » ont été relues dans
le fichier de recherche (citation + URL) mais pas rouvertes une à une : à recouper avant de s'en servir en public.

## 3. Cadre fiscal et légal (micro-entrepreneur, 2026)

| Élément | Valeur | Source | Vérifié |
|---|---|---|---|
| Cotisations vente de marchandises (BIC) | 12,3 % du CA | https://entreprendre.service-public.gouv.fr/vosdroits/F36232 | **oui (page « Vérifié le 01/01/2026 »)** |
| Cotisations prestations de services BIC | 21,2 % | même page | **oui** |
| Cotisations libéral non réglementé (BNC) | 25,6 % | même page | **oui** |
| Versement libératoire | 1 % / 1,7 % / 2,2 % | F36232 (sous-agent) | sous-agent |
| Plafonds micro 2026 | 203 100 € (vente) / 83 600 € (services) ; activité mixte : seuil global + seuil services | https://entreprendre.service-public.gouv.fr/vosdroits/F32353 | sous-agent |
| Franchise de TVA 2026 | vente 85 000 € (majoré 93 500 €) ; services 37 500 € (majoré 41 250 €) | https://entreprendre.service-public.gouv.fr/vosdroits/F21746 | **oui** |
| Mention sur devis et factures | « TVA non applicable - article 293 B du CGI » | F21746 | **oui** |
| Contrat hors établissement | rétractation 14 jours ; **aucun paiement ni prestation avant 7 jours** | https://entreprendre.service-public.gouv.fr/vosdroits/F23224 | sous-agent |
| Contrat à distance | rétractation 14 jours ; démarrage anticipé sur demande expresse | https://www.service-public.gouv.fr/particuliers/vosdroits/F10485 | sous-agent |
| Acompte / arrhes | une somme non qualifiée est présumée être des arrhes | https://www.service-public.gouv.fr/particuliers/vosdroits/F31187 | sous-agent |
| Médiateur de la consommation | obligatoire ; amende 3 000 € pour une EI | https://entreprendre.service-public.gouv.fr/vosdroits/F33338 | sous-agent |

**Hypothèse retenue** : la prestation relève des services **BIC (21,2 %)** et le Mac mini de la **vente (12,3 %)**, en
lignes séparées sur le devis (activité mixte). Si l'URSSAF classe la prestation en BNC (25,6 %), le net horaire
baisse de ~63 à ~60 €/h (colonne BNC du tableau 4).

**Mentions de devis** (dans le brouillon exporté, entre crochets quand Paul doit les compléter) : nom + « EI »,
adresse, SIRET, client, date, numéro, durée de validité, détail des lignes, total, mention TVA, acompte écrit
« acompte » (et non arrhes), rétractation 14 jours + formulaire, médiateur, assurance. Le devis n'est pas obligatoire
pour cette activité d'après la liste lue (F31144), mais il est recommandé. **À faire valider** : catégorie URSSAF,
assurance (RC pro, décennale ?), traitement du Mac mini en cas de rétractation, mention CIBS annoncée à la place de
293 B par des sources non officielles.

## 4. Structure de coûts réelle de Paul et prix plancher

Temps (hypothèses, à corriger par Paul) : préparation du serveur 4 h, installation sur place 3 h, formation 2 h,
gestion et suivi du premier mois 4 h, scan + maquette : 1 h de mise en place + 0,08 h/m² (référence : sa maison de
200 m² modélisée en ~14 h, soit 0,07 h/m², + 0,01 h/m² de scan), 1 h par écosystème (marque / passerelle), 0,1 à
0,5 h par appareil selon la catégorie, 2 visites de 1,5 h aller-retour.

Taux visé : **55 €/h nets de cotisations**, soit 55 / (1 − 0,212) ≈ **70 €/h facturés** (le marché de l'électricien est
à 75 € HT ; Paul n'ayant pas de TVA, 70 € TTC reste en dessous). Marge de 15 % sur les services (imprévus,
garantie, temps commercial non facturé). Matériel majoré de 14 % (cotisations de 12,3 % sur la revente + avance de
trésorerie).

| Projet type | Total | Matériel | Services | Heures | Cotisations | Net (après Mac et cotisations) | Net/h BIC | Net/h BNC |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Petit : 40 m², 8 appareils, 3 marques | 5 260 € | 3 179 € | 2 081 € | 26 h | 832 € | 1 639 € | 64 €/h | 60 €/h |
| Médian : 150 m², 30 appareils, 5 marques, vocal | 6 660 € | 3 179 € | 3 481 € | 43 h | 1 129 € | 2 742 € | 63 €/h | 60 €/h |
| Grand : 250 m², 60 appareils, 8 marques, vocal | 7 940 € | 3 179 € | 4 761 € | 59 h | 1 400 € | 3 751 € | 63 €/h | 60 €/h |
| Très grand : 400 m², 150 appareils, 10 marques | 9 830 € | 3 179 € | 6 651 € | 83 h | 1 801 € | 5 240 € | 63 €/h | 60 €/h |

(« Heures » = services hors marge / 70 €/h. Le net par heure est constant parce que la grille est proportionnelle au
temps : c'est voulu, chaque ligne paie son temps.)

**Prix plancher** = matériel (2 789 € d'achat) + ~25 h incompressibles × 70 €/h + cotisations ≈ **4 990 €**.
→ Le seuil de ~5 000 € de Paul est **juste** : c'est le coût d'un projet minimal payé correctement, **sans marge de
sécurité** au-delà des 15 %. Il est trop bas comme prix « médian » (5 500 €) : un projet médian réel demande ~43 h.
→ L'estimation de ~10 000 € pour un premier client est **haute** pour une maison moyenne, cohérente pour 400 m² et
150 appareils, ou si Paul facture ~137 €/h sur un projet médian (~124 €/h nets ; niveau intégrateur haut de gamme, non sourcé).

## 5. Petit projet (ex. 40 m², 8 appareils)

L'agent **ne chiffre jamais sous le plancher**. Règle retenue : surface < 60 m² **et** < 10 appareils → alerte
« hors cible », prix = max(calcul, plancher). Alternative écartée : refuser de chiffrer (Paul perd l'information).
À décider par Paul : proposer quand même (5 260 €, peu crédible pour un studio), décliner, ou créer une offre
« sans maquette 3D » (non chiffrée ici).

## 6. Acompte

Le Mac mini est avancé par Paul. Proposition : **acompte = max(40 % du total, prix du matériel)**, arrondi aux 10 €
(3 180 € pour tous les projets types ci-dessus), écrit « acompte » (engage les deux parties) et non « arrhes ».
Contrainte légale : contrat signé **chez le client** → aucun paiement avant 7 jours ; contrat à distance (devis envoyé
par mail et signé à distance) → paiement possible, mais remboursable pendant 14 jours. **Recommandation** : n'acheter
le Mac mini qu'après l'encaissement de l'acompte **et** la fin du délai de rétractation (ou une demande expresse écrite
de démarrage anticipé). Alternative à étudier : le client achète lui-même le Mac mini chez Apple (facture et garantie à
son nom, plus de vente de marchandises pour Paul, plus de cotisations de 12,3 % ni de seuil vente) ; le total facturé
par Paul baisserait de ~3 180 €.

## 7. Abonnement mensuel

Ligne **séparée, récurrente, facultative**, jamais incluse dans le total de la prestation : **29 €/mois** (mises à
jour de l'application et du modèle, sauvegardes, assistance à distance). Repère : Home Assistant hébergé dès 32,30 € HT
par mois (DINAO), maintenance domotique 100 à 500 €/an. 29 €/mois = 348 €/an : dans le haut de la fourchette
« maintenance », justifié seulement si l'assistance à distance est réelle (prévoir son temps : ~2 h/mois par client
à 70 €/h coûterait 140 €). **À valider** : contenu exact, sans engagement, et accès à distance compatible avec le
« 100 % local » promis au client.

## 8. Grille proposée (`config/grille_tarifaire.yaml`, version 2026-11-16.1)

`prix = socle (Mac mini + accessoires majorés, préparation, installation, formation, gestion, maquette 3D jusqu'à
50 m²) + 5,60 €/m² au-delà + 70 € par écosystème + Σ(appareils × prix de la catégorie, 100 % du 1er au 10e, 75 % du
11e au 30e, 50 % au-delà) + options (vocal 210 €, home cinéma 280 €, accès extérieur 210 €, niveau supplémentaire
140 €, sous-sol 105 €) + déplacements 2 × 120 €`, marge de 15 % incluse dans les prix des services, puis plancher
4 990 € et arrondi aux 10 € supérieurs.

| Catégorie | €/appareil (base) | Quantité par défaut si non écrite |
|---|---:|---:|
| Lumières | 7 | 6 |
| Volets / stores | 10,50 | 4 |
| Clim / chauffage | 21 | 2 |
| Serrures / portes (commande locale uniquement, ligne dédiée) | 35 | 1 |
| Audio / vidéo / home cinéma | 28 | 2 |
| Capteurs (dont alarme) | 10,50 | 3 |
| Prises | 7 | 3 |
| Caméras (alerte vie privée systématique) | 28 | 2 |
| Électroménager | 17,50 | 1 |
| Autre / inconnu (revue manuelle) | 35 | 1 |
