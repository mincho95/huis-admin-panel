"""Schémas et validation stricte de l'agent comptable (bibliothèque standard seulement).

Trois frontières de confiance, chacune validée ici :
  1. dossier_final.json : déposé par le panel dans inbox/ (dossier figé + empreinte SHA-256) ;
  2. sortie du modèle de langage : texte de tiers, potentiellement manipulé -> rejet de tout écart ;
  3. résultat (outbox/) : relu par le panel avant affichage.

Le validateur couvre exactement le sous-ensemble de JSON Schema utilisé ici (même principe que
huisadmin/schema.py, mais ce paquet ne dépend pas du panel : il tourne isolé, sous un autre compte).
"""
import datetime
import hashlib
import json
import os

ICI = os.path.dirname(os.path.abspath(__file__))
VERSION_DOSSIER_FINAL = "dossier_final/1"
VERSION_RESULTAT = "devis_suggere/1"
CATEGORIES = ["lumieres", "volets_stores", "clim_chauffage", "serrures_portes", "audio_video", "capteurs",
              "prises", "cameras", "electromenager", "autre"]
INCOHERENCES = ["surface_incoherente", "type_logement_incoherent", "quantite_ambigue", "appareil_hors_perimetre",
                "doublon_probable", "contradiction_messages", "autre"]
CONFIANCES = ["faible", "moyenne", "elevee"]

_TYPES = {"string": str, "integer": int, "number": (int, float), "object": dict, "array": list,
          "null": type(None), "boolean": bool}


def valider(v, s, chemin="$"):
    """Liste des erreurs (vide = valide). Aucune correction : on signale."""
    if "enum" in s:
        return [] if v in s["enum"] else [f"{chemin} : valeur hors énumération"]
    types = s["type"] if isinstance(s["type"], list) else [s["type"]]
    if isinstance(v, bool) and "boolean" not in types or not any(isinstance(v, _TYPES[t]) for t in types):
        return [f"{chemin} : type attendu {types}"]
    if v is None:
        return []
    e = []
    if isinstance(v, str) and not s.get("minLength", 0) <= len(v) <= s.get("maxLength", 10**9):
        e.append(f"{chemin} : longueur hors bornes")
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        if not s.get("minimum", -10**12) <= v <= s.get("maximum", 10**12):
            e.append(f"{chemin} : hors bornes")
    if isinstance(v, list):
        if len(v) > s.get("maxItems", 10**9):
            e.append(f"{chemin} : trop d'éléments")
        for i, x in enumerate(v):
            e += valider(x, s["items"], f"{chemin}[{i}]")
    if isinstance(v, dict):
        props = s["properties"]
        e += [f"{chemin} : champ inattendu {k!r}" for k in v if k not in props]
        for k in s["required"]:
            e += valider(v[k], props[k], f"{chemin}.{k}") if k in v else [f"{chemin} : champ manquant {k!r}"]
    return e


def _obj(props, requis=None):
    return {"type": "object", "properties": props, "required": list(requis if requis is not None else props),
            "additionalProperties": False}


def _txt(n, null=False):
    return {"type": ["string", "null"] if null else "string", "maxLength": n}


_ENT = {"type": "integer", "minimum": 0, "maximum": 10**9}

# --- 1. Dossier final ---------------------------------------------------------------------------
# Le schéma de la fiche (v6) est une copie de huisadmin.fiche.SCHEMA_FICHE, régénérée par
# scripts/exporter_schema.py ; tests/test_schemas.py vérifie qu'elle n'a pas divergé.
with open(os.path.join(ICI, "docs", "dossier.schema.json"), encoding="utf-8") as _f:
    SCHEMA_DOSSIER_FINAL = json.load(_f)
SCHEMA_FICHE = SCHEMA_DOSSIER_FINAL["properties"]["dossier"]


def empreinte(dossier):
    """SHA-256 de la forme canonique (clés triées, sans espaces, UTF-8)."""
    canon = json.dumps(dossier, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def figer(dossier, maintenant=None):
    """Export immuable envoyé à l'agent comptable. Appelé par le panel au clic sur « Envoyer »."""
    t = maintenant or datetime.datetime.now().astimezone()
    return {"schema_version": VERSION_DOSSIER_FINAL, "fige_le": t.isoformat(timespec="seconds"),
            "sha256": empreinte(dossier), "dossier": dossier}


def verifier_dossier_final(df):
    """Erreurs de structure + contrôle de l'empreinte (un dossier modifié après coup est refusé)."""
    e = valider(df, SCHEMA_DOSSIER_FINAL)
    if not e and empreinte(df["dossier"]) != df["sha256"]:
        e.append("$.sha256 : l'empreinte ne correspond pas au dossier")
    return e


# --- 2. Sortie du modèle de langage -----------------------------------------------------------------
# Le modèle ne produit AUCUN montant ni aucune quantité utilisée pour le prix (voir moteur.py).
SCHEMA_SORTIE_MODELE = _obj({
    "appareils": {"type": "array", "maxItems": 25, "items": _obj({
        "index": {"type": "integer", "minimum": 0, "maximum": 24},
        "categorie": {"enum": CATEGORIES},
        "confiance": {"enum": CONFIANCES},
        "quantite_lue": {"type": ["integer", "null"], "minimum": 0, "maximum": 100000},
        "libelle_devis": _txt(120),
    })},
    "incoherences": {"type": "array", "maxItems": 10, "items": _obj({
        "code": {"enum": INCOHERENCES}, "detail": _txt(200)})},
    "injection_detectee": {"type": "boolean"},
    "justification": _txt(600),
})


def verifier_sortie_modele(sortie, nb_appareils):
    """Schéma strict + cohérence : exactement un élément par appareil du dossier, aucun inventé."""
    e = valider(sortie, SCHEMA_SORTIE_MODELE)
    if not e:
        idx = [a["index"] for a in sortie["appareils"]]
        if sorted(idx) != list(range(nb_appareils)):
            e.append("$.appareils : indices inventés, manquants ou en double")
    return e


# --- 3. Résultat (outbox) -------------------------------------------------------------------------
_LIGNE = _obj({
    "code": _txt(60), "libelle": _txt(200), "nature": {"enum": ["marchandise", "service", "ajustement"]},
    "categorie": {"enum": CATEGORIES + [None]},
    "quantite": {"type": "integer", "minimum": 0, "maximum": 100000},
    "prix_unitaire_centimes": {"type": "integer", "minimum": -10**9, "maximum": 10**9},
    "montant_centimes": {"type": "integer", "minimum": -10**9, "maximum": 10**9},
    "detail": _txt(300),
})
SCHEMA_RESULTAT = _obj({
    "schema_version": {"enum": [VERSION_RESULTAT]},
    "job": _txt(80), "dossier_id": _txt(16), "sha256_dossier": _txt(64),
    "statut": {"enum": ["devis_suggere", "devis_en_echec"]},
    "raison": _txt(300, null=True),
    "genere_le": _txt(40),
    "grille_version": _txt(40, null=True),
    "modele": {"type": ["object", "null"], "properties": {"nom": _txt(80), "sha256": _txt(64, null=True)},
               "required": ["nom", "sha256"], "additionalProperties": False},
    "classification": {"enum": ["modele", "manuelle_requise", None]},
    "chiffrage": {"type": ["object", "null"], "properties": {
        "lignes": {"type": "array", "maxItems": 80, "items": _LIGNE},
        "total_centimes": _ENT, "total_marchandises_centimes": _ENT, "total_services_centimes": _ENT,
        "tva": _obj({"regime": _txt(40), "taux_pourcent": {"type": "number", "minimum": 0, "maximum": 100},
                     "mention": _txt(120)}),
        "acompte_centimes": _ENT,
        "abonnement_mensuel_centimes": _ENT, "abonnement_libelle": _txt(200),
        "surface_m2_retenue": {"type": ["integer", "null"], "minimum": 0, "maximum": 100000},
        "nb_appareils": _ENT,
        "hors_cible": {"type": "boolean"}, "plancher_applique": {"type": "boolean"},
        "detail_calcul": {"type": "array", "maxItems": 120, "items": _txt(300)},
        "hypotheses": {"type": "array", "maxItems": 80, "items": _txt(300)},
        "alertes": {"type": "array", "maxItems": 80, "items": _obj({
            "type": _txt(40), "detail": _txt(300)})},
        "justification": _txt(600, null=True),
        "informations_manquantes": {"type": "array", "maxItems": 40, "items": _txt(80)},
        "estimation_marge": _obj({"cout_materiel_centimes": _ENT, "cotisations_centimes": _ENT,
                                  "heures_estimees": {"type": "number", "minimum": 0, "maximum": 100000},
                                  "net_centimes": {"type": "integer", "minimum": -10**9, "maximum": 10**9}}),
    }, "required": ["lignes", "total_centimes", "total_marchandises_centimes", "total_services_centimes", "tva",
                    "acompte_centimes", "abonnement_mensuel_centimes", "abonnement_libelle", "surface_m2_retenue",
                    "nb_appareils", "hors_cible", "plancher_applique", "detail_calcul", "hypotheses", "alertes",
                    "justification"], "additionalProperties": False},
})

# Facultatif (absent des résultats sans modèle) : santé du modèle, lue par l'onglet Comptabilité du panel.
SCHEMA_RESULTAT["properties"]["modele_stats"] = _obj({
    "duree_s": {"type": "number", "minimum": 0, "maximum": 100000},
    "appareils_analyses": _ENT, "confiance_faible": _ENT})


def verifier_resultat(r):
    """Relu par le panel : schéma + total = somme des lignes (aucun montant « parachuté »)."""
    e = valider(r, SCHEMA_RESULTAT)
    if e or not r["chiffrage"]:
        return e if e or r["statut"] == "devis_en_echec" else ["$.chiffrage : absent"]
    c = r["chiffrage"]
    if sum(l["montant_centimes"] for l in c["lignes"]) != c["total_centimes"]:
        e.append("$.chiffrage : le total n'est pas la somme des lignes")
    if any(l["montant_centimes"] != l["quantite"] * l["prix_unitaire_centimes"] for l in c["lignes"]):
        e.append("$.chiffrage : une ligne n'est pas quantité × prix unitaire")
    return e
