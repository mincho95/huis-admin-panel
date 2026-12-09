"""Données de DÉMONSTRATION de l'onglet Comptabilité : ~120 dossiers SYNTHÉTIQUES sur 8 mois, générés en mémoire
(aucun fichier, aucun vrai client). Les montants sont calculés par le vrai moteur de l'agent comptable.
Activé seulement en local : HUIS_COMPTA_DEMO=1 et panel servi sur 127.0.0.1 (jamais derrière le tunnel)."""
import datetime
import json
import random

from huisadmin import compta

NB = 120
TYPES = [("eclairage", "spots"), ("volets", "volets roulants"), ("chauffage_clim", "clims"), ("thermostat", "thermostat"),
         ("serrure", "serrure connectée"), ("camera", "caméras"), ("enceinte", "enceintes"), ("capteur", "détecteurs"),
         ("prise", "prises connectées"), ("portail", "portail"), ("home_cinema", "home cinéma"), ("alarme", "alarme")]
MARQUES = ["Hue", "Somfy", "Daikin", "Nuki", "Sonos", "Netatmo", "Shelly", "Ring", "Legrand", "Ezviz"]
SURFACES = ["De 50 à 100 m²", "De 100 à 200 m²", "De 100 à 200 m²", "Plus de 200 m²", "45 m²", "130 m²", "320 m²", None]


def enregistrements(maintenant):
    from agent_comptable import moteur  # code de l'agent : présent en local et dans l'app installée
    g = moteur.charger_grille()
    alea = random.Random(2026)
    paie = random.Random(2027)  # générateur à part : les paiements ne changent pas les autres dossiers de démo
    out = []
    for i in range(NB):
        recu = maintenant - datetime.timedelta(days=alea.triangular(0, 240, 20), hours=alea.uniform(0, 12))
        eq = []
        for _ in range(alea.randint(1, 7)):
            typ, mot = alea.choice(TYPES)
            q = alea.choice([1, 2, 3, 4, 6, 8, 12, 20])
            eq.append({"libelle": f"{q} {mot}", "type": typ, "marque_modele": alea.choice(MARQUES)})
        dossier = {"surface": alea.choice(SURFACES), "type_logement": "Maison", "resume": "", "box_et_applications": [],
                   "equipements_existants": eq, "alertes_securite": []}
        f = {"id": f"de{i:014x}", "expediteur": {"nom": f"Client démo {i + 1:03d}"}, "email": None,
             "messages": [{"recu_le": recu.isoformat()}], "equipements_existants": eq, "statut": "nouveau"}
        jobs, complet_le, t = [], None, recu
        x = alea.random()
        if x < 0.12:
            f["statut"] = "nouveau"
        elif x < 0.27 or recu + datetime.timedelta(days=9) >= maintenant:
            f["statut"] = "a_completer"
        elif x < 0.33:
            f["statut"] = alea.choice(["refuse", "archive"])
        else:
            t += datetime.timedelta(days=alea.uniform(0.2, 9))
            complet_le = t.timestamp()
            f["statut"] = "pret_pour_devis"
            if t < maintenant and alea.random() < 0.9:
                depose = t + datetime.timedelta(hours=alea.uniform(1, 72))
                fin = depose + datetime.timedelta(seconds=alea.uniform(6, 40))
                if depose >= maintenant:
                    pass
                elif alea.random() < 0.07:
                    r = {"statut": "devis_en_echec", "raison": "dossier invalide (démo)", "chiffrage": None,
                         "genere_le": fin.isoformat(), "grille_version": g["version"], "modele": None,
                         "classification": None}
                    jobs.append({"job": f"{f['id']}-demo-0", "depose": depose.timestamp(), "resultat": json.dumps(r),
                                 "lignes_modifiees": None, "valide": None})
                    f["statut"] = "devis_en_echec"
                else:
                    c, _ = moteur.chiffrer(dossier, g)
                    manuelle = alea.random() < 0.1
                    r = {"statut": "devis_suggere", "chiffrage": c, "genere_le": fin.isoformat(),
                         "grille_version": g["version"], "modele": {"nom": "gemma4:26b Q4_K_M", "sha256": None},
                         "classification": "manuelle_requise" if manuelle else "modele",
                         "modele_stats": {"duree_s": round(alea.uniform(5, 14), 1),
                                          "appareils_analyses": len(eq), "confiance_faible": alea.choice([0, 0, 0, 1, 2])}}
                    if manuelle:
                        c["alertes"].insert(0, {"type": "classification_manuelle_requise", "detail": "démo"})
                    job = {"job": f"{f['id']}-demo-0", "depose": depose.timestamp(), "resultat": json.dumps(r),
                           "lignes_modifiees": None, "valide": None}
                    f["statut"] = "devis_suggere"
                    valide_le = fin + datetime.timedelta(days=alea.uniform(0.5, 10))
                    if valide_le < maintenant and alea.random() < 0.65:
                        if alea.random() < 0.45:  # Paul a corrigé la suggestion : remise ou ligne ajoutée
                            lignes = [dict(l) for l in c["lignes"]]
                            p = alea.choice([-1, 1]) * alea.randrange(100, 900, 10) * 100
                            lignes.append({"libelle": "Remise" if p < 0 else "Travaux complémentaires", "quantite": 1,
                                           "prix_unitaire_centimes": p, "montant_centimes": p})
                            job["lignes_modifiees"] = json.dumps(lignes)
                        job["valide"] = valide_le.timestamp()
                        f["statut"] = "devis_valide"
                    jobs.append(job)
            else:
                f["statut"] = alea.choice(["pret_pour_devis", "devis_en_cours"])
        pai = []
        if f["statut"] == "devis_valide":  # paiements fictifs : acompte quelques jours après, solde 1 à 3 mois après
            j, r = jobs[-1], json.loads(jobs[-1]["resultat"])
            total = sum(l["montant_centimes"] for l in (json.loads(j["lignes_modifiees"]) if j["lignes_modifiees"]
                                                        else r["chiffrage"]["lignes"]))
            v = datetime.datetime.fromtimestamp(j["valide"], compta.PARIS)
            acompte = min(r["chiffrage"]["acompte_centimes"], total)
            for nature, montant, jours, proba in (("acompte", acompte, paie.uniform(1, 10), 0.85),
                                                  ("solde", total - acompte, paie.uniform(30, 90), 0.8)):
                quand = v + datetime.timedelta(days=jours)
                if montant > 0 and quand < maintenant and paie.random() < proba:
                    pai.append({"nature": nature, "montant_centimes": montant, "recu_le": quand.date().isoformat()})
                else:
                    break
        out.append(compta.enregistrement(f, jobs[::-1], complet_le, pai))
    return out
