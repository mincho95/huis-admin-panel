"""Chiffres de docs/ETUDE_PRIX.md : prix de 4 projets types, cotisations, net et taux horaire réel.

  python3 -I agent_comptable/scripts/etude_prix.py
Hypothèses (non validées) : cotisations 2026 vérifiées sur service-public (vente 12,3 %, services BIC 21,2 %,
BNC 25,6 %) ; heures = montant des services hors marge / taux horaire de référence de la grille.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from agent_comptable import moteur  # noqa: E402

G = moteur.charger_grille()


def projet(surface, appareils, marques, vocal=False):
    eq = []
    for i, (typ, q) in enumerate(appareils):
        eq.append({"libelle": f"{q} {typ}", "type": typ, "marque_modele": marques[i % len(marques)]})
    return {"surface": surface, "type_logement": "Maison", "resume": "Assistant Alexa." if vocal else "",
            "box_et_applications": [], "equipements_existants": eq, "alertes_securite": []}


PROJETS = {
    "Petit : 40 m² · 8 appareils · 3 marques": projet("40 m²", [("eclairage", 4), ("volets", 2), ("thermostat", 1), ("enceinte", 1)], ["Hue", "Somfy", "Netatmo"]),
    "Médian : 150 m² · 30 appareils · 5 marques · vocal": projet("150 m²", [("eclairage", 8), ("volets", 8), ("chauffage_clim", 3), ("serrure", 1), ("enceinte", 2), ("capteur", 4), ("prise", 2), ("camera", 2)], ["Hue", "Somfy", "Daikin", "Nuki", "Sonos"], True),
    "Grand : 250 m² · 60 appareils · 8 marques · vocal": projet("250 m²", [("eclairage", 20), ("volets", 14), ("chauffage_clim", 5), ("serrure", 2), ("home_cinema", 3), ("capteur", 8), ("prise", 4), ("camera", 4)], ["Hue", "Somfy", "Daikin", "Nuki", "Sonos", "Netatmo", "Shelly", "Ring"], True),
    "Très grand : 400 m² · 150 appareils · 10 marques · vocal": projet("400 m²", [("eclairage", 60), ("volets", 30), ("chauffage_clim", 10), ("serrure", 4), ("home_cinema", 6), ("capteur", 20), ("prise", 12), ("camera", 8)], ["Hue", "Somfy", "Daikin", "Nuki", "Sonos", "Netatmo", "Shelly", "Ring", "Lutron", "Velux"], True),
}
TAUX = {"vente": 0.123, "BIC services": 0.212, "BNC": 0.256}
marge = G["marge_services"]["valeur"]
mat_cout = sum(G["materiel"][k]["cout"] for k in ("mac_mini", "accessoires"))
print(f"Grille {G['version']} ; matériel acheté {mat_cout} € ; taux de référence {G['taux_horaire_reference']['valeur']} €/h\n")
print("| Projet | Total | dont matériel | dont services | Heures estimées | Cotisations (BIC) | Net après matériel et cotisations | Net / heure (BIC) | Net / heure (BNC) |")
print("|---|---:|---:|---:|---:|---:|---:|---:|---:|")
for nom, d in PROJETS.items():
    c, _ = moteur.chiffrer(d, G)
    tot, mat = c["total_centimes"] / 100, c["total_marchandises_centimes"] / 100
    serv = tot - mat
    em = c["estimation_marge"]  # formule unique du moteur (aussi utilisée par l'onglet Comptabilité)
    heures, cot, net = em["heures_estimees"], em["cotisations_centimes"] / 100, em["net_centimes"] / 100
    net_bnc = tot - mat_cout - mat * TAUX["vente"] - serv * TAUX["BNC"]
    print(f"| {nom} | {tot:,.0f} € | {mat:,.0f} € | {serv:,.0f} € | {heures:.0f} h | {cot:,.0f} € | {net:,.0f} € "
          f"| {net / heure if (heure := heures) else 0:.0f} €/h | {net_bnc / heures:.0f} €/h |".replace(",", " "))
# Plancher : le plus petit projet possible (aucun appareil, 40 m²).
c, _ = moteur.chiffrer(projet("40 m²", [], ["x"]), G)
print(f"\nPlus petit projet possible (40 m² · 0 appareil) : {c['total_centimes'] / 100:,.0f} € ; plancher de la grille "
      f"{G['plancher']['valeur']} €".replace(",", " "))
# Revente du Mac au coût : perte de cotisations.
print(f"Mac mini revendu au coût ({G['materiel']['mac_mini']['cout']} €) : cotisations vente "
      f"{G['materiel']['mac_mini']['cout'] * TAUX['vente']:.0f} € à la charge de Paul.")
# Franchise de TVA : nombre de projets médians avant le seuil services (37 500 €).
c, _ = moteur.chiffrer(PROJETS["Médian : 150 m² · 30 appareils · 5 marques · vocal"], G)
s = c["total_services_centimes"] / 100
print(f"Seuil de franchise TVA services 37 500 € : atteint après {37500 / s:.1f} projets médians "
      f"({s:,.0f} € de services chacun) ; seuil vente 85 000 € : {85000 / (c['total_marchandises_centimes'] / 100):.1f} Mac mini.".replace(",", " "))
