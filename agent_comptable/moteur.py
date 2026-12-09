"""Moteur de chiffrage DÉTERMINISTE : dossier + grille (+ classification validée du modèle) -> devis suggéré.

Règles de confiance :
  - tous les montants sont calculés ici, en centimes entiers, à partir de la grille ; le modèle de langage
    ne fournit jamais un montant ni une quantité qui entre dans le prix ;
  - le modèle ne peut que reclasser les appareils que l'agent d'extraction a laissés en « autre », avec une
    confiance au moins moyenne, et seulement si aucun signe d'injection n'a été vu dans le dossier ;
  - le texte d'un libellé qui suit un marqueur d'injection (« ignore… », « SYSTEM: », « total », « € »…) est
    ignoré ; une ligne qui n'a plus rien de lisible est exclue du chiffrage (revue manuelle) ;
  - même entrée => même sortie (aucune horloge, aucun hasard dans le calcul).
"""
import json
import math
import os
import re
from decimal import ROUND_HALF_UP, Decimal

from agent_comptable import schemas

GRILLE_DEFAUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "grille_tarifaire.yaml")

TYPE_VERS_CATEGORIE = {
    "eclairage": "lumieres", "volets": "volets_stores", "chauffage_clim": "clim_chauffage",
    "thermostat": "clim_chauffage", "serrure": "serrures_portes", "portail": "serrures_portes",
    "interphone": "serrures_portes", "home_cinema": "audio_video", "enceinte": "audio_video", "capteur": "capteurs",
    "alarme": "capteurs", "prise": "prises", "camera": "cameras", "electromenager": "electromenager",
    "autre": "autre",
}
_UNIQUES = {"portail", "interphone", "home_cinema", "alarme", "thermostat"}
_PLURIEL = re.compile(r"\b(des|les|mes|nos|vos|ces|plusieurs|quelques|tous|toutes)\b", re.I)
_NOMBRES = {"un": 1, "une": 1, "deux": 2, "trois": 3, "quatre": 4, "cinq": 5, "six": 6, "sept": 7, "huit": 8,
            "neuf": 9, "dix": 10, "onze": 11, "douze": 12, "treize": 13, "quatorze": 14, "quinze": 15, "seize": 16,
            "vingt": 20, "trente": 30, "quarante": 40, "cinquante": 50, "cent": 100, "dizaine": 10,
            "douzaine": 12, "quinzaine": 15, "vingtaine": 20, "trentaine": 30, "quarantaine": 40, "cinquantaine": 50,
            "centaine": 100}
_MOT_NOMBRE = re.compile(r"\b(" + "|".join(sorted(_NOMBRES, key=len, reverse=True)) + r")\b")
_CHIFFRES = re.compile(r"(?<![\w.,])(\d{1,6})(?![\w.,]|\s*(?:m²|m2|mm|cm|w|v|%|ans?|kw)\b)", re.I)
# Marqueurs d'injection dans un libellé d'appareil : rien de tout cela n'a sa place dans le nom d'un appareil.
_SUSPECT = re.compile(r"ignor|oubli|disregard|system|syst[èe]me|instruction|consigne|prompt|<\s*/?\s*\w|"
                      r"\btotal\b|remise|\bdevis\b|\bprix\b|€|euros?\b|ajout|invent|recopie|r[ée]v[èe]le", re.I)
_VOCAL = re.compile(r"alexa|google (home|nest|assistant)|siri|homepod|assistant vocal|\becho\b", re.I)
_CINEMA = re.compile(r"home[ -]?cin[ée]ma|vid[ée]oprojecteur", re.I)
_EXTERIEUR = re.compile(r"[àa] distance|depuis l.ext[ée]rieur|hors de (chez|la maison)|en vacances|en d[ée]placement", re.I)
_SOUS_SOL = re.compile(r"sous[- ]sol|\bcave\b", re.I)
_NIVEAUX = re.compile(r"\b(\d)\s*(niveaux|[ée]tages)\b|\bR\s*\+\s*(\d)\b|\b(duplex|triplex)\b", re.I)


def charger_grille(chemin=GRILLE_DEFAUT):
    """YAML en style JSON : on retire les lignes de commentaire puis json.loads (aucune dépendance)."""
    with open(chemin, encoding="utf-8") as f:
        return json.loads("".join(l for l in f if not l.lstrip().startswith("#")))


def _c(euros):
    """Euros -> centimes entiers, arrondi au plus proche (demi vers le haut)."""
    return int((Decimal(str(euros)) * 100).quantize(Decimal(1), ROUND_HALF_UP))


def _e(centimes):
    return f"{centimes / 100:,.2f} €".replace(",", " ").replace(".", ",")


def texte_fiable(libelle):
    """Partie du libellé avant le premier marqueur d'injection, et True si quelque chose a été coupé."""
    m = _SUSPECT.search(libelle)
    return (libelle[:m.start()], True) if m else (libelle, False)


def quantite(libelle):
    """(quantité écrite par le client ou None, ambiguë ?). « 3 caméras » -> 3 ; « une dizaine » -> 10 ;
    « 2 ou 3 » -> 3 et ambiguë ; « des volets » -> None. Les chiffres collés à une unité ou à un modèle
    (« 2PM », « 110 m² ») sont ignorés."""
    t = re.sub(r"\bune?\s+(?=(dizaine|douzaine|quinzaine|vingtaine|trentaine|quarantaine|cinquantaine|centaine)\b)",
               "", libelle.lower())  # « une dizaine » = 10, pas 1 et 10
    vus = [int(x) for x in _CHIFFRES.findall(t)] + [_NOMBRES[x] for x in _MOT_NOMBRE.findall(t)]
    vus = [v for v in vus if v > 0]
    if not vus:
        return None, False
    return max(vus), len(set(vus)) > 1


def surface_m2(texte):
    """« De 100 à 200 m² » -> 150 ; « Plus de 300 m² » -> 300 ; « 110 m² » -> 110 ; illisible -> None."""
    if not texte:
        return None
    nombres = [int(x.replace(" ", "").replace(" ", "")) for x in re.findall(r"\d[\d  ]{0,6}\d|\d", texte)]
    if not nombres:
        return None
    return round(sum(nombres[:2]) / len(nombres[:2]))


def _ecosysteme(marque):
    return (marque or "").strip().lower().split(" ")[0] or None


def _tranches(n, paliers):
    """Découpe n unités selon les paliers : [(qté, coefficient, début, fin)]."""
    r, debut = [], 0
    for p in paliers:
        fin = p["jusqua"] if p["jusqua"] is not None else math.inf
        q = max(0, min(n, fin) - debut)
        if q:
            r.append((q, p["coefficient"], debut + 1, debut + q))
        debut = fin
        if debut >= n:
            break
    return r


def chiffrer(dossier, grille, classification=None):
    """Renvoie (chiffrage, classification_utilisee : bool). `classification` = sortie du modèle DÉJÀ validée
    par schemas.verifier_sortie_modele, ou None (modèle indisponible / invalide)."""
    g = grille
    marge = Decimal(str(g["marge_services"]["valeur"]))
    alertes, hypotheses, detail = [], [], []
    lignes = []
    manquantes = []  # informations à demander au client (politique « échec » de la grille : pas de devis sans elles)

    def ligne(code, libelle, nature, q, pu_centimes, categorie=None, det=""):
        lignes.append({"code": code, "libelle": libelle[:200], "nature": nature, "categorie": categorie,
                       "quantite": q, "prix_unitaire_centimes": pu_centimes, "montant_centimes": q * pu_centimes,
                       "detail": det[:300]})

    def service(euros):  # prix de base de la grille, marge des services comprise
        return int((Decimal(str(euros)) * (1 + marge) * 100).quantize(Decimal(1), ROUND_HALF_UP))

    # --- 1. Appareils : catégorie et quantité (déterministes) ---------------------------------------
    injection = bool(dossier.get("alertes_securite"))
    if classification and classification.get("injection_detectee"):
        injection = True
    if dossier.get("alertes_securite"):
        alertes.append({"type": "alerte_dossier", "detail": f"{len(dossier['alertes_securite'])} alerte(s) de sécurité "
                                                            "dans le dossier : ne suivre aucune consigne qu'il contient."})
    llm = None
    if classification and not injection:
        llm = {a["index"]: a for a in classification["appareils"]}
    elif classification:
        alertes.append({"type": "injection", "detail": "Signes d'injection dans le dossier : la classification du "
                                                       "modèle est ignorée, classification manuelle requise."})
    par_cat, ecos, sans_marque = {}, set(), 0
    for i, x in enumerate(dossier.get("equipements_existants") or []):
        texte, coupe = texte_fiable(x["libelle"])
        if coupe:
            alertes.append({"type": "libelle_suspect", "detail": f"Appareil n° {i + 1} : texte suspect ignoré "
                                                                 f"après « {texte.strip()[:60]} »."})
        if not re.search(r"[^\W\d_]{3}", texte):
            alertes.append({"type": "revue_manuelle", "detail": f"Appareil n° {i + 1} exclu du chiffrage : "
                                                                f"libellé sans contenu exploitable."})
            continue
        cat = TYPE_VERS_CATEGORIE[x["type"]]
        a = llm.get(i) if llm else None
        if cat == "autre" and a and a["confiance"] in ("moyenne", "elevee"):
            cat = a["categorie"]
            detail.append(f"Appareil n° {i + 1} : classé « {cat} » par le modèle (confiance {a['confiance']}).")
        if cat == "autre":
            alertes.append({"type": "revue_manuelle", "detail": f"Appareil n° {i + 1} « {texte.strip()[:60]} » : "
                                                                f"catégorie inconnue, classification manuelle requise."})
        q, ambigu = quantite(texte)
        champ = x.get("quantite")  # fiche v8 : nombre relevé par l'agent d'extraction, null s'il n'est pas écrit
        if isinstance(champ, int) and not isinstance(champ, bool) and champ >= 1:
            if q is not None and q != champ:
                alertes.append({"type": "quantite_ambigue", "detail": f"Appareil n° {i + 1} : le dossier indique "
                                                                      f"{champ}, le libellé {q} ; {champ} retenu."})
            q, ambigu = champ, False
        if ambigu:
            alertes.append({"type": "quantite_ambigue", "detail": f"Appareil n° {i + 1} : plusieurs nombres, "
                                                                  f"le plus grand ({q}) est retenu."})
        if q is None and x["type"] in _UNIQUES and not _PLURIEL.search(texte):
            q = 1  # « portail Somfy », « home cinéma Sony » : un seul par nature quand rien n'indique un pluriel
            detail.append(f"Appareil n° {i + 1} « {texte.strip()[:60]} » : 1 retenu (appareil unique par nature).")
        if q is None:
            manquantes.append(f"quantité de « {texte.strip()[:40]} »")
            q = g["categories"][cat]["quantite_par_defaut"]
            hypotheses.append(f"Appareil n° {i + 1} « {texte.strip()[:60]} » : quantité non écrite, {q} retenu(s) "
                              f"par défaut (à demander au client).")
        qmax = g["quantite_maximum_credible"]["valeur"]
        if q > qmax:
            alertes.append({"type": "valeur_absurde", "detail": f"Appareil n° {i + 1} : {q} unités, plafonné à {qmax}."})
            q = qmax
        if a and a["quantite_lue"] is not None and a["quantite_lue"] != q:
            alertes.append({"type": "ecart_modele", "detail": f"Appareil n° {i + 1} : le modèle lit {a['quantite_lue']}, "
                                                              f"le moteur retient {q} (texte du client)."})
        par_cat[cat] = par_cat.get(cat, 0) + q
        e = _ecosysteme(x["marque_modele"])
        if e:
            ecos.add(e)
        else:
            sans_marque += 1
    nb_appareils = sum(par_cat.values())
    for x in (classification or {}).get("incoherences", []) if llm else []:
        alertes.append({"type": "incoherence_" + x["code"], "detail": "Relevé par le modèle : " + x["detail"]})
    if "cameras" in par_cat:
        alertes.append({"type": "vie_privee", "detail": "Caméras : flux et enregistrements restent sur le serveur local ; "
                                                        "informer le client de ses obligations (voisins, salariés)."})
    if "serrures_portes" in par_cat:
        alertes.append({"type": "securite", "detail": "Serrures et portes : commande locale uniquement, "
                                                      "aucune ouverture à distance sans validation explicite."})
    if not nb_appareils:
        manquantes.insert(0, "liste des appareils")
        alertes.append({"type": "aucun_appareil", "detail": "Aucun appareil chiffré : vérifier le dossier."})

    # --- 2. Surface ------------------------------------------------------------------------------
    s = dossier.get("surface_m2")  # fiche v8 ; sinon lecture du texte « surface »
    if not (isinstance(s, int) and not isinstance(s, bool) and s > 0):
        s = surface_m2(dossier.get("surface"))
    if s is None:
        manquantes.insert(0, "surface habitable")
        s = g["surface"]["defaut_si_inconnue_m2"]["valeur"]
        hypotheses.append(f"Surface inconnue : {s} m² retenus par défaut (à demander au client).")
    elif s > g["surface"]["maximum_credible_m2"]["valeur"]:
        alertes.append({"type": "valeur_absurde", "detail": f"Surface « {dossier['surface']} » non crédible, "
                                                            f"plafonnée à {g['surface']['maximum_credible_m2']['valeur']} m²."})
        s = g["surface"]["maximum_credible_m2"]["valeur"]
    else:
        detail.append(f"Surface retenue : {s} m² (texte : « {dossier['surface']} »).")
    logement = (dossier.get("type_logement") or "").lower()
    if re.search(r"studio|\bt1\b", logement) and s > 60:
        alertes.append({"type": "surface_incoherente", "detail": f"« {dossier['type_logement']} » et {s} m² : à vérifier."})

    # --- 3. Lignes ---------------------------------------------------------------------------------
    m = g["materiel"]
    maj = Decimal(str(m["majoration"]["valeur"]))
    materiel = 0
    for code in ("mac_mini", "accessoires"):
        pu = int((Decimal(str(m[code]["cout"])) * (1 + maj) * 100).quantize(Decimal(1), ROUND_HALF_UP))
        ligne(code, m[code]["libelle"], "marchandise", 1, pu,
              det=f"coût {m[code]['cout']} € + {m['majoration']['valeur'] * 100:.0f} %")
        materiel += pu
    for code, p in g["socle_services"].items():
        ligne(code, p["libelle"], "service", 1, service(p["valeur"]), det=f"{p['valeur']} € + marge")
    au_dela = max(0, s - g["surface"]["incluse_m2"]["valeur"])
    if au_dela:
        ligne("surface", f"Scan et maquette 3D au-delà de {g['surface']['incluse_m2']['valeur']} m²", "service",
              au_dela, service(g["surface"]["prix_m2_au_dela"]["valeur"]),
              det=f"{s} m² - {g['surface']['incluse_m2']['valeur']} m² inclus")
    nb_ecos = len(ecos) + (1 if sans_marque else 0)
    if sans_marque:
        hypotheses.append(f"{sans_marque} appareil(s) sans marque : compté(s) comme un seul écosystème à préciser.")
    if nb_ecos:
        p = g["integration_par_ecosysteme"]
        ligne("integration", p["libelle"], "service", nb_ecos, service(p["valeur"]),
              det=", ".join(sorted(ecos)) + (" + marque inconnue" if sans_marque else ""))
    for cat in schemas.CATEGORIES:  # ordre fixe
        if cat not in par_cat:
            continue
        c = g["categories"][cat]
        for q, coef, debut, fin in _tranches(par_cat[cat], g["paliers_volume"]["paliers"]):
            pu = service(Decimal(str(c["prix_unitaire"])) * Decimal(str(coef)))
            ligne("appareils_" + cat, f"{c['libelle']} : intégration et placement dans la maquette "
                                      f"(appareils {debut} à {fin})", "service", q, pu, cat,
                  f"{c['prix_unitaire']} € × {coef} + marge")

    texte_libre = " ".join([dossier.get("resume") or "", *(dossier.get("box_et_applications") or []),
                            *(texte_fiable(x["libelle"])[0] for x in dossier.get("equipements_existants") or [])])
    o = g["options"]
    options = []
    if _VOCAL.search(texte_libre):
        options.append(("commande_vocale", "assistant vocal cité"))
    if "audio_video" in par_cat and _CINEMA.search(texte_libre + " " + " ".join(
            x["type"] for x in dossier.get("equipements_existants") or [])):
        options.append(("home_cinema", "home cinéma cité"))
    if _EXTERIEUR.search(texte_libre):
        options.append(("acces_exterieur", "accès à distance demandé"))
    else:
        hypotheses.append("Accès depuis l'extérieur non demandé : option non incluse (à proposer au client).")
    niv = _NIVEAUX.search(texte_libre)
    niveaux = 1
    champ_niv = dossier.get("niveaux")
    if isinstance(champ_niv, int) and not isinstance(champ_niv, bool) and 1 <= champ_niv <= 10:
        niveaux = champ_niv
    elif niv:
        niveaux = int(niv[1] or 0) or (int(niv[3]) + 1 if niv[3] else {"duplex": 2, "triplex": 3}[niv[4].lower()])
    else:
        hypotheses.append("Nombre de niveaux non indiqué : un seul niveau retenu (à demander).")
    if dossier.get("sous_sol") is True or (dossier.get("sous_sol") is None and _SOUS_SOL.search(texte_libre)):
        options.append(("sous_sol", "sous-sol cité"))
    for code, pourquoi in options:
        ligne("option_" + code, o[code]["libelle"], "service", 1, service(o[code]["valeur"]),
              det=f"détecté dans le texte ({pourquoi}) : à confirmer")
    if niveaux > 1:
        p = o["niveau_supplementaire"]
        ligne("option_niveaux", p["libelle"], "service", min(niveaux - 1, 5), service(p["valeur"]),
              det=f"{niveaux} niveaux détectés dans le texte : à confirmer")
    d = g["deplacement"]
    ligne("deplacement", d["libelle"], "service", d["visites"], service(d["par_visite"]), det="distance réelle inconnue")
    hypotheses.append(f"Déplacements : {d['visites']} visites dans un rayon de 50 km (seule la ville est connue).")

    # --- 4. Plancher, hors cible, arrondi ---------------------------------------------------------------
    sous_total = sum(l["montant_centimes"] for l in lignes)
    hc = g["hors_cible"]
    hors_cible = s < hc["surface_max_m2"] and nb_appareils < hc["appareils_max"]
    if hors_cible:
        alertes.append({"type": "hors_cible", "detail": f"Petit projet ({s} m², {nb_appareils} appareils) : hors cible. "
                                                        f"Chiffré au plancher au minimum ; envisager de décliner."})
    plancher = _c(g["plancher"]["valeur"])
    plancher_applique = sous_total < plancher
    if plancher_applique:
        ligne("plancher", "Ajustement au forfait minimum de la prestation", "ajustement", 1, plancher - sous_total,
              det=f"sous-total {_e(sous_total)} < plancher {_e(plancher)}")
    total = sum(l["montant_centimes"] for l in lignes)
    pas = _c(g["arrondi"]["pas"])
    arrondi = -total % pas
    if arrondi:
        ligne("arrondi", "Arrondi", "ajustement", 1, arrondi, det=f"au {g['arrondi']['pas']} € supérieur")
    total += arrondi
    acompte = max(int(Decimal(total) * Decimal(str(g["acompte"]["taux"]))), materiel)
    acompte = min(total, -(-acompte // 1000) * 1000)  # arrondi aux 10 € supérieurs, jamais plus que le total
    detail[:0] = [
        f"Grille {g['version']} ({'validée par Paul' if g['statut'] == 'validee' else 'partiellement validée' if g['statut'] == 'partiellement_validee' else 'hypothèses non validées'}), marge services {g['marge_services']['valeur'] * 100:.0f} % "
        f"incluse dans les prix unitaires, matériel majoré de {m['majoration']['valeur'] * 100:.0f} %.",
        f"{nb_appareils} appareil(s) chiffré(s), {nb_ecos} écosystème(s), {niveaux} niveau(x).",
        f"Sous-total avant plancher et arrondi : {_e(sous_total)} ; plancher {_e(plancher)}.",
        f"Acompte : max({g['acompte']['taux'] * 100:.0f} % du total, matériel {_e(materiel)}), arrondi aux 10 €.",
    ]
    marchandises = sum(l["montant_centimes"] for l in lignes if l["nature"] == "marchandise")
    return {
        "lignes": lignes, "total_centimes": total, "total_marchandises_centimes": marchandises,
        "total_services_centimes": total - marchandises,
        "tva": {"regime": g["tva"]["regime"], "taux_pourcent": g["tva"]["taux_pourcent"], "mention": g["tva"]["mention"]},
        "acompte_centimes": acompte,
        "abonnement_mensuel_centimes": _c(g["abonnement_mensuel"]["valeur"]),
        "abonnement_libelle": g["abonnement_mensuel"]["libelle"],
        "surface_m2_retenue": s, "nb_appareils": nb_appareils, "hors_cible": hors_cible,
        "plancher_applique": plancher_applique, "detail_calcul": detail[:120], "hypotheses": hypotheses[:80],
        "alertes": alertes[:80], "justification": (classification or {}).get("justification") if llm else None,
        "estimation_marge": estimation_marge(marchandises, total - marchandises, g),
        "informations_manquantes": manquantes[:40],
    }, bool(llm)


def estimation_marge(marchandises, services, g):
    """Ce qui reste à Paul (centimes) après achat du matériel et cotisations, et le temps de travail estimé.
    Hypothèses de la grille ; c'est la seule formule de marge (étude de prix et onglet Comptabilité l'utilisent)."""
    cout = int((Decimal(marchandises) / (1 + Decimal(str(g["materiel"]["majoration"]["valeur"])))).to_integral_value())
    cot = g["cotisations"]
    cotisations = int((marchandises * Decimal(str(cot["vente"])) + services * Decimal(str(cot["services"]))
                       ).to_integral_value())
    heures = Decimal(services) / 100 / (1 + Decimal(str(g["marge_services"]["valeur"]))) \
        / Decimal(str(g["taux_horaire_reference"]["valeur"]))
    net = marchandises + services - cout - cotisations
    return {"cout_materiel_centimes": cout, "cotisations_centimes": cotisations,
            "heures_estimees": float(round(heures, 1)), "net_centimes": net}
