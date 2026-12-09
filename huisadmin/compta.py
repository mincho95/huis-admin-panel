"""Onglet « Comptabilité » : indicateurs de l'activité de devis, calculés côté serveur, en LECTURE SEULE.

Vocabulaire : « suggéré » et « validé » désignent des DEVIS, jamais de l'argent. « Encaissé » = somme des paiements
saisis à la main par Paul dans le dossier (table `paiements`) : suivi indicatif, pas le livre des recettes.
Sources (aucune écriture) : dossiers (data/clients + data/demandes, assemblés par fiche.dossier), tables `devis`
et `paiements`
(résultat de l'agent comptable déjà relu et contrôlé par le panel, lignes modifiées, date de validation) et journal
d'audit (date du passage à « prêt pour devis »). La marge vient du moteur de l'agent (`estimation_marge`), jamais
d'un calcul refait ici. Formules : agent_comptable/docs/ONGLET_COMPTABILITE.md.
"""
import collections
import csv
import datetime
import io
import json
import os
import statistics
from zoneinfo import ZoneInfo

from huisadmin import base, devis, fiche

PARIS = ZoneInfo("Europe/Paris")
PERIODES = {"7j": 7, "30j": 30, "90j": 90, "tout": None}
PERIODE_DEFAUT = "90j"
# Statuts qui supposent les informations complètes (le dossier est passé par « prêt pour devis »).
APRES_COMPLET = {"pret_pour_devis", "devis_en_preparation", "devis_suggere", "devis_en_echec", "devis_en_cours",
                 *fiche.APRES_VALIDATION}
TRANCHES_SURFACE = [(0, 60, "< 60 m²"), (60, 100, "60–99 m²"), (100, 150, "100–149 m²"), (150, 200, "150–199 m²"),
                    (200, 300, "200–299 m²"), (300, None, "≥ 300 m²")]
TRANCHES_APPAREILS = [(0, 10, "0–9"), (10, 20, "10–19"), (20, 40, "20–39"), (40, 80, "40–79"), (80, None, "≥ 80")]
# Franchise de TVA, prestations de services, 2026 : vérifiée sur service-public.fr (F21746) le 16/11/2026.
SEUIL_TVA_SERVICES = 37_500_00
SEMAINES_MAX = 104


def _date(v):
    """ISO 8601 ou horodatage -> datetime à l'heure de Paris ; None si illisible. Une date ISO sans fuseau est
    lue comme heure de Paris."""
    try:
        d = datetime.datetime.fromtimestamp(v, PARIS) if isinstance(v, (int, float)) \
            else datetime.datetime.fromisoformat(v)
    except (TypeError, ValueError, OverflowError, OSError):
        return None
    return d.replace(tzinfo=PARIS) if d.tzinfo is None else d.astimezone(PARIS)


# --- 1. Un dossier -> un enregistrement plat (fonction pure) ------------------------------------------------

def enregistrement(f, jobs, complet_le=None, paiements=()):
    """f = fiche (fiche.dossier) ; jobs = lignes de la table devis de ce client, du plus récent au plus ancien ;
    complet_le = 1er passage à « prêt pour devis » dans le journal d'audit (horodatage) ou None ;
    paiements = lignes de la table paiements de ce client (nature, montant_centimes, recu_le AAAA-MM-JJ)."""
    lus = []
    for j in jobs:
        try:
            r = json.loads(j["resultat"]) if j["resultat"] else None
        except ValueError:
            r = None
        lus.append((j, r))
    tentatives = []
    for j, r in lus:
        if not r:
            continue  # job encore chez l'agent (ou résultat pas encore relu par le panel)
        c, st = r.get("chiffrage") or {}, r.get("modele_stats") or {}
        fin = _date(r.get("genere_le"))
        tentatives.append({
            "ok": r.get("statut") == "devis_suggere" and bool(c),
            "latence_s": (fin.timestamp() - j["depose"]) if fin else None,
            "duree_modele_s": st.get("duree_s"), "appareils": st.get("appareils_analyses", 0),
            "faible": st.get("confiance_faible", 0),
            "alertes": [a.get("type") for a in c.get("alertes", [])],
            "modele": (r.get("modele") or {}).get("nom"), "grille": r.get("grille_version"),
            "manuelle": r.get("classification") == "manuelle_requise", "genere": fin, "depose": j["depose"]})
    courant = lus[0] if lus else (None, None)
    j, r = courant
    c = (r or {}).get("chiffrage") or None
    suggere = None
    if c:
        suggere = sum(l["montant_centimes"] for l in c["lignes"])
    valide = None
    if c and j["valide"]:
        valide = sum(l["montant_centimes"] for l in devis.lignes_finales(j, r))
    premiers_ok = [t["genere"] for t in tentatives if t["ok"] and t["genere"]]
    debuts = [_date(complet_le)] + [_date(x["depose"]) for x, _ in lus]
    debuts = [d for d in debuts if d]
    recu = _date((f.get("messages") or [{}])[0].get("recu_le"))
    return {
        "id": f["id"], "nom": (f.get("expediteur") or {}).get("nom") or f.get("email") or "",
        "statut": f["statut"], "recu": recu,
        "complet": min(debuts) if debuts else None,
        "suggere_le": min(premiers_ok) if premiers_ok else None,
        "valide_le": _date(j["valide"]) if j and j["valide"] else None,
        "a_complet": f["statut"] in APRES_COMPLET or bool(debuts),
        "a_suggere": bool(premiers_ok), "a_valide": f["statut"] in fiche.APRES_VALIDATION,
        # Statut courant : « généré » = PDF officiel produit ; « envoyé » = mail parti (ou marqué envoyé).
        "a_genere": f["statut"] in ("devis_genere", "mail_prepare", "devis_envoye", "echec_envoi"),
        "a_envoye": f["statut"] == "devis_envoye",
        "en_echec": f["statut"] == "devis_en_echec",
        "total_suggere": suggere, "total_valide": valide,
        "services_suggeres": c["total_services_centimes"] if c else None,
        "hors_cible": bool(c and c["hors_cible"]),
        "surface_m2": c["surface_m2_retenue"] if c else None, "nb_appareils": c["nb_appareils"] if c else None,
        "marge": (c or {}).get("estimation_marge"),
        "types": [e.get("type") or "autre" for e in f.get("equipements_existants") or []],
        "tentatives": tentatives,
        # Part « prestations » du devis selon le moteur : sert à répartir chaque paiement pour la jauge de TVA.
        "part_services": (c["total_services_centimes"] / suggere) if c and suggere else None,
        "paiements": [{"nature": p["nature"], "montant": p["montant_centimes"],
                       "jour": datetime.date.fromisoformat(p["recu_le"])} for p in paiements],
        "encaisse": sum(p["montant_centimes"] for p in paiements),
    }


# --- 2. Lecture des données du panel (aucune écriture) --------------------------------------------------------

def collecter(panel):
    """Tous les dossiers -> enregistrements. N'appelle PAS panel.tous() : la liste synchronise les devis et fait
    du ménage dans la boîte d'envoi, alors que cet onglet ne doit rien modifier."""
    # ponytail: relit tous les fichiers à chaque affichage, comme la liste ; ~1 s pour quelques milliers de
    # dossiers. Au-delà : index SQLite tenu par l'ingestion.
    con = panel.con
    decs = base.decisions(con)
    jobs = collections.defaultdict(list)
    for row in con.execute("SELECT * FROM devis ORDER BY depose DESC"):
        jobs[row["id"]].append(row)
    complet = {}
    for row in con.execute("SELECT cible, MIN(quand) AS q FROM audit WHERE action='statut' "
                           "AND detail LIKE '%-> pret_pour_devis' GROUP BY cible"):
        complet[row["cible"]] = row["q"]
    pai = collections.defaultdict(list)
    for row in base.paiements(con):
        pai[row["id"]].append(row)
    boite = os.listdir(panel.envois) if panel.envois and os.path.isdir(panel.envois) else []
    en_suppression = {n[:16] for n in boite if n.endswith("-suppression.json")}
    out = []
    for c in panel._clients():
        if c["id"] in en_suppression:
            continue
        ds = panel._messages(c)
        if ds:
            out.append(enregistrement(fiche.dossier(c, ds, decs.get(c["id"])), jobs.get(c["id"], []),
                                      complet.get(c["id"]), pai.get(c["id"], ())))
    return out


# --- 3. Indicateurs (une fonction pure par indicateur) ---------------------------------------------------------

def debut_periode(periode, maintenant):
    """Minuit (heure de Paris) du premier jour de la période ; None pour « tout »."""
    n = PERIODES[periode]
    if n is None:
        return None
    jour = maintenant.astimezone(PARIS).date() - datetime.timedelta(days=n - 1)
    return datetime.datetime.combine(jour, datetime.time(), PARIS)


def filtrer(recs, periode, maintenant, statut=None):
    """Dossiers REÇUS pendant la période (cohorte), éventuellement d'un seul statut."""
    debut = debut_periode(periode, maintenant)
    return [r for r in recs
            if (debut is None or (r["recu"] is not None and r["recu"] >= debut))
            and (statut is None or r["statut"] == statut)]


def _taux(n, sur):
    return round(100 * n / sur, 1) if sur else None


def _stats(valeurs):
    v = [x for x in valeurs if x is not None]
    if not v:
        return {"n": 0, "moyenne": None, "mediane": None, "max": None}
    return {"n": len(v), "moyenne": statistics.fmean(v), "mediane": statistics.median(v), "max": max(v)}


def par_statut(recs):
    c = collections.Counter(r["statut"] for r in recs)
    return [(s, c.get(s, 0)) for s in fiche.STATUTS]


def entonnoir(recs):
    """Étapes cumulées : chaque dossier compte dans toutes les étapes qu'il a atteintes."""
    etapes = [("Demandes reçues", len(recs)),
              ("Informations complètes", sum(r["a_complet"] for r in recs)),
              ("Devis suggéré", sum(r["a_suggere"] for r in recs)),
              ("Devis validé", sum(r["a_valide"] for r in recs))]
    return [{"etape": e, "n": n, "taux_etape": _taux(n, etapes[i - 1][1]) if i else None,
             "taux_global": _taux(n, etapes[0][1])} for i, (e, n) in enumerate(etapes)]


def delais(recs):
    """Délais en jours entre étapes (seulement les dossiers dont les deux dates sont connues et dans l'ordre)."""
    paires = [("Réception → informations complètes", "recu", "complet"),
              ("Informations complètes → devis suggéré", "complet", "suggere_le"),
              ("Devis suggéré → devis validé", "suggere_le", "valide_le"),
              ("Réception → devis validé", "recu", "valide_le")]
    out = []
    for libelle, a, b in paires:
        d = [(r[b] - r[a]).total_seconds() / 86400 for r in recs if r[a] and r[b] and r[b] >= r[a]]
        out.append({"libelle": libelle, **_stats(d)})
    return out


def compteurs_devis(recs):
    n = len(recs)
    complets = sum(r["a_complet"] for r in recs)
    sugg = sum(r["a_suggere"] for r in recs)
    val = sum(r["a_valide"] for r in recs)
    return {"demandes": n, "complets": complets, "taux_complets": _taux(complets, n),
            "suggeres": sugg, "valides": val, "generes": sum(r.get("a_genere", False) for r in recs),
            "envoyes": sum(r.get("a_envoye", False) for r in recs), "hors_cible": sum(r["hors_cible"] for r in recs),
            "en_echec": sum(r["en_echec"] for r in recs),
            "taux_suggere": _taux(sugg, complets), "taux_valide": _taux(val, sugg)}


def montants(recs):
    """Montants en centimes. Écart = validé − suggéré, sur les seuls dossiers qui ont les deux."""
    s = [r["total_suggere"] for r in recs if r["total_suggere"] is not None]
    v = [r["total_valide"] for r in recs if r["total_valide"] is not None]
    paires = [(r["total_suggere"], r["total_valide"]) for r in recs
              if r["total_suggere"] and r["total_valide"] is not None]
    ecarts = [b - a for a, b in paires]
    return {"total_suggere": sum(s), "total_valide": sum(v), "nb_suggeres": len(s), "nb_valides": len(v),
            "moyen": round(statistics.fmean(s)) if s else None, "median": round(statistics.median(s)) if s else None,
            "ecart_moyen": round(statistics.fmean(ecarts)) if ecarts else None,
            "ecart_moyen_abs_pct": round(statistics.fmean(abs(b - a) / a * 100 for a, b in paires), 1)
            if paires else None, "nb_compares": len(paires)}


def marge(recs):
    """Somme des estimations du moteur (hypothèses de la grille), pour les devis suggérés puis pour les validés."""
    def somme(rs):
        m = [r["marge"] for r in rs if r["marge"]]
        h = sum(x["heures_estimees"] for x in m)
        net = sum(x["net_centimes"] for x in m)
        return {"n": len(m), "cout_materiel": sum(x["cout_materiel_centimes"] for x in m),
                "cotisations": sum(x["cotisations_centimes"] for x in m), "heures": round(h, 1), "net": net,
                "net_par_heure": round(net / h) if h else None}
    return {"suggeres": somme([r for r in recs if r["total_suggere"] is not None]),
            "valides": somme([r for r in recs if r["total_valide"] is not None])}


def _lundi(d):
    j = d.astimezone(PARIS).date()
    return j - datetime.timedelta(days=j.weekday())


def par_semaine(recs, periode, maintenant):
    """[(lundi, demandes reçues, montant suggéré)] ; une demande compte la semaine de sa réception, un montant la
    semaine de sa première suggestion. Semaines du lundi au dimanche, heure de Paris."""
    debut = debut_periode(periode, maintenant)
    dates = [r["recu"] for r in recs if r["recu"]]
    if debut is None:
        if not dates:
            return []
        debut = min(dates)
    premiere, derniere = _lundi(debut), _lundi(maintenant)
    premiere = max(premiere, derniere - datetime.timedelta(weeks=SEMAINES_MAX - 1))
    semaines = {}
    j = premiere
    while j <= derniere:
        semaines[j] = [0, 0]
        j += datetime.timedelta(weeks=1)
    for r in recs:
        if r["recu"] and _lundi(r["recu"]) in semaines:
            semaines[_lundi(r["recu"])][0] += 1
        if r["suggere_le"] and r["total_suggere"] and _lundi(r["suggere_le"]) in semaines:
            semaines[_lundi(r["suggere_le"])][1] += r["total_suggere"]
    return [(k, n, m) for k, (n, m) in semaines.items()]


def _tranche(v, tranches):
    for bas, haut, lib in tranches:
        if v >= bas and (haut is None or v < haut):
            return lib


def repartition(recs, cle, tranches):
    """Devis suggérés par tranche (surface retenue par le moteur ou nombre d'appareils chiffrés)."""
    c = collections.Counter(_tranche(r[cle], tranches) for r in recs if r["total_suggere"] is not None
                            and r[cle] is not None)
    return [(lib, c.get(lib, 0)) for _, _, lib in tranches]


def categories(recs):
    """Lignes d'appareils déclarées par les clients, par type (une ligne peut couvrir plusieurs appareils)."""
    return collections.Counter(t for r in recs for t in r["types"]).most_common()


def suggere_contre_valide(recs):
    return [(r["id"], r["total_suggere"], r["total_valide"]) for r in recs
            if r["total_suggere"] is not None and r["total_valide"] is not None]


def sante_agent(recs):
    t = [x for r in recs for x in r["tentatives"]]
    analyses = sum(x["appareils"] for x in t)
    return {"envois": len(t), "succes": sum(x["ok"] for x in t), "echecs": sum(not x["ok"] for x in t),
            "taux_succes": _taux(sum(x["ok"] for x in t), len(t)),
            "manuelle": sum(x["manuelle"] for x in t),
            "latence": _stats(x["latence_s"] for x in t if x["latence_s"] is None or x["latence_s"] >= 0),
            "duree_modele": _stats(x["duree_modele_s"] for x in t),
            "part_confiance_faible": _taux(sum(x["faible"] for x in t), analyses), "appareils_analyses": analyses,
            "alertes": collections.Counter(a for x in t for a in x["alertes"]).most_common(8),
            "modeles": collections.Counter(x["modele"] or "sans modèle" for x in t).most_common(),
            "grilles": collections.Counter(x["grille"] or "—" for x in t).most_common()}


def encaissements(recs):
    """Paiements saisis pour les dossiers de la cohorte. Reste = devis validés pas encore payés (jamais < 0)."""
    p = [x for r in recs for x in r["paiements"]]
    valides = [r for r in recs if r["total_valide"] is not None]
    return {"encaisse": sum(x["montant"] for x in p), "nb": len(p),
            "acomptes": sum(x["montant"] for x in p if x["nature"] == "acompte"),
            "soldes": sum(x["montant"] for x in p if x["nature"] == "solde"),
            "reste": sum(max(0, r["total_valide"] - r["encaisse"]) for r in valides),
            "valides_sans_paiement": sum(not r["paiements"] for r in valides),
            "taux_encaisse": _taux(sum(min(r["encaisse"], r["total_valide"]) for r in valides),
                                   sum(r["total_valide"] for r in valides))}


def jauge_tva(recs, maintenant):
    """Franchise de TVA des services : paiements REÇUS dans l'année civile (date saisie), part « prestations »
    seulement, répartie au prorata du devis du moteur (tout le paiement si le dossier n'a pas de devis chiffré,
    par prudence). Projection à côté : part prestations des devis validés dans l'année."""
    annee = maintenant.astimezone(PARIS).year
    services = encaisse = 0
    for r in recs:
        for x in r["paiements"]:
            if x["jour"].year == annee:
                encaisse += x["montant"]
                services += round(x["montant"] * (r["part_services"] if r["part_services"] is not None else 1))
    projection = sum(r["services_suggeres"] or 0 for r in recs if r["valide_le"] and r["valide_le"].year == annee
                     and r["total_valide"] is not None)
    return {"annee": annee, "services": services, "encaisse": encaisse, "projection": projection,
            "seuil": SEUIL_TVA_SERVICES, "pct": round(100 * services / SEUIL_TVA_SERVICES, 1),
            "pct_projection": round(100 * projection / SEUIL_TVA_SERVICES, 1)}


def tableau(recs, tri="recu", ordre="desc"):
    cles = {"recu": lambda r: r["recu"] or datetime.datetime.min.replace(tzinfo=PARIS),
            "statut": lambda r: fiche.STATUTS.index(r["statut"]) if r["statut"] in fiche.STATUTS else 99,
            "surface": lambda r: r["surface_m2"] or -1, "appareils": lambda r: r["nb_appareils"] or -1,
            "suggere": lambda r: r["total_suggere"] or -1, "valide": lambda r: r["total_valide"] or -1,
            "encaisse": lambda r: r["encaisse"],
            "ecart": lambda r: (r["total_valide"] - r["total_suggere"])
            if r["total_valide"] is not None and r["total_suggere"] is not None else -10**12}
    return sorted(recs, key=cles.get(tri, cles["recu"]), reverse=ordre != "asc")


def tout(recs, periode, maintenant):
    """Tous les indicateurs de la page, pour une période."""
    return {"compteurs": compteurs_devis(recs), "statuts": par_statut(recs), "entonnoir": entonnoir(recs),
            "delais": delais(recs), "montants": montants(recs), "marge": marge(recs),
            "encaissements": encaissements(recs),
            "semaines": par_semaine(recs, periode, maintenant),
            "surfaces": repartition(recs, "surface_m2", TRANCHES_SURFACE),
            "appareils": repartition(recs, "nb_appareils", TRANCHES_APPAREILS),
            "categories": categories(recs), "points": suggere_contre_valide(recs), "agent": sante_agent(recs)}


# --- 4. Export CSV ---------------------------------------------------------------------------------------------

def _cellule(v):
    """Texte venu d'un mail : neutralise les formules (=, +, -, @) à l'ouverture dans un tableur."""
    if isinstance(v, str) and v[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + v
    return v


def _eur(c):
    return "" if c is None else f"{c / 100:.2f}"


def _jour(d):
    return d.strftime("%Y-%m-%d %H:%M") if d else ""


def csv_dossiers(recs, avec_noms=False):
    f = io.StringIO()
    w = csv.writer(f, delimiter=";")
    w.writerow(["id"] + (["nom"] if avec_noms else []) + [
        "statut", "recu_le", "informations_completes_le", "devis_suggere_le", "devis_valide_le", "surface_m2",
        "nb_appareils", "devis_suggere_eur", "devis_valide_eur", "ecart_eur", "hors_cible", "marge_estimee_eur",
        "encaisse_eur"])
    for r in recs:
        ecart = r["total_valide"] - r["total_suggere"] if r["total_valide"] is not None and r["total_suggere"] else None
        w.writerow([r["id"]] + ([_cellule(r["nom"])] if avec_noms else []) + [
            r["statut"], _jour(r["recu"]), _jour(r["complet"]), _jour(r["suggere_le"]), _jour(r["valide_le"]),
            r["surface_m2"] if r["surface_m2"] is not None else "", r["nb_appareils"] if r["nb_appareils"] is not None
            else "", _eur(r["total_suggere"]), _eur(r["total_valide"]), _eur(ecart), int(r["hors_cible"]),
            _eur((r["marge"] or {}).get("net_centimes")), _eur(r["encaisse"])])
    return f.getvalue()


def csv_indicateurs(i, periode):
    f = io.StringIO()
    w = csv.writer(f, delimiter=";")
    w.writerow(["indicateur", "valeur", "unite"])
    rows = [(f"periode", periode, "")]
    rows += [(k, v if v is not None else "", "%" if k.startswith("taux") else "dossiers")
             for k, v in i["compteurs"].items()]
    rows += [(f"statut_{s}", n, "dossiers") for s, n in i["statuts"]]
    m = i["montants"]
    rows += [("devis_suggeres_total", _eur(m["total_suggere"]), "EUR"), ("devis_valides_total", _eur(m["total_valide"]), "EUR"),
             ("devis_suggere_moyen", _eur(m["moyen"]), "EUR"), ("devis_suggere_median", _eur(m["median"]), "EUR"),
             ("ecart_moyen_valide_moins_suggere", _eur(m["ecart_moyen"]), "EUR"),
             ("ecart_moyen_absolu", m["ecart_moyen_abs_pct"] if m["ecart_moyen_abs_pct"] is not None else "", "%")]
    e = i["encaissements"]
    rows += [("encaisse_saisi_total", _eur(e["encaisse"]), "EUR"), ("encaisse_acomptes", _eur(e["acomptes"]), "EUR"),
             ("encaisse_soldes", _eur(e["soldes"]), "EUR"), ("reste_a_encaisser_devis_valides", _eur(e["reste"]), "EUR"),
             ("devis_valides_sans_paiement", e["valides_sans_paiement"], "dossiers")]
    for k in ("suggeres", "valides"):
        g = i["marge"][k]
        rows += [(f"marge_estimee_{k}_net", _eur(g["net"]), "EUR"), (f"marge_estimee_{k}_heures", g["heures"], "h"),
                 (f"marge_estimee_{k}_cotisations", _eur(g["cotisations"]), "EUR")]
    for d in i["delais"]:
        rows += [(f"delai_moyen {d['libelle']}", "" if d["moyenne"] is None else f"{d['moyenne']:.1f}", "jours")]
    a = i["agent"]
    rows += [("agent_envois", a["envois"], ""), ("agent_succes", a["succes"], ""), ("agent_echecs", a["echecs"], ""),
             ("agent_latence_mediane", "" if a["latence"]["mediane"] is None else f"{a['latence']['mediane']:.0f}", "s"),
             ("agent_part_confiance_faible", "" if a["part_confiance_faible"] is None else a["part_confiance_faible"], "%")]
    for semaine, n, mt in i["semaines"]:
        rows += [(f"semaine_{semaine.isoformat()}_demandes", n, "dossiers"),
                 (f"semaine_{semaine.isoformat()}_devis_suggeres", _eur(mt), "EUR")]
    for lib, n in i["surfaces"]:
        rows.append((f"devis_surface {lib}", n, "devis"))
    for lib, n in i["appareils"]:
        rows.append((f"devis_appareils {lib}", n, "devis"))
    for t, n in i["categories"]:
        rows.append((f"lignes_appareils {t}", n, "lignes"))
    w.writerows(rows)
    return f.getvalue()
