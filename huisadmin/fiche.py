"""Dossier client : le format unique lu par le panel et par le futur agent comptable.

Une adresse e-mail = un client (data/clients/<adresse>.json, tenu par l'ingestion). Sources, jamais mélangées
en silence :
  - data/demandes/<id>.json : chaque mail reçu + analyse de l'agent (écrit par l'ingestion, jamais modifié) ;
  - la décision de l'administrateur (statut, saisie manuelle validée), tenue par le panel ;
  - le dossier = fusion de tout cela, dans l'ordre chronologique : pour chaque champ, la dernière information
    connue l'emporte (une réponse du client complète sa première demande). Une saisie manuelle remplace tout
    ce qui précède ; les messages arrivés après la complètent.

`python3 -m huisadmin.fiche --schema` écrit le JSON Schema du dossier (pour l'agent comptable).
"""
import copy
import json
import sys

from huisadmin import schema
from huisadmin.schema import _obj, _txt

VERSION = "8"  # 7 : statuts de l'agent comptable ; 8 : quantite par appareil, surface_m2, niveaux, sous_sol
# (statuts du devis PDF ajoutés sans changer la version : l'agent comptable n'accepte que la version 8 et ne reçoit
# que des dossiers « prêt pour devis » ; ajouter des valeurs à l'énumération reste compatible pour lui.)
STATUTS = ["nouveau", "a_completer", "pret_pour_devis", "devis_en_preparation", "devis_suggere", "devis_en_echec",
           "devis_en_cours", "devis_valide", "devis_genere", "mail_prepare", "devis_envoye", "echec_envoi",
           "refuse", "archive"]
# Statuts où le devis validé existe (et reste figé) : génération, mail, paiements.
APRES_VALIDATION = ("devis_valide", "devis_genere", "mail_prepare", "devis_envoye", "echec_envoi")

_P = schema.SCHEMA["properties"]
_PJ = _obj({"nom": {"type": "string", "maxLength": 200}, "type_declare": {"type": "string", "maxLength": 200},
            "taille": {"type": "integer", "minimum": 0, "maximum": 10**9},
            "sha256": {"type": "string", "maxLength": 64}, "stockee": {"type": ["boolean", "null"]}})
_MESSAGE = _obj({
    "id": {"type": "string", "maxLength": 16},
    "message_id": _txt(998),
    "recu_le": _txt(40),
    "objet": {"type": "string", "maxLength": 300},
    "source": {"enum": ["formulaire", "hors_formulaire", None]},
    "ticket": _txt(40),
    "resume": _txt(400),
    "pieces_jointes": {"type": "array", "maxItems": 50, "items": _PJ},
})
SCHEMA_FICHE = _obj({
    "version_du_schema": {"enum": [VERSION]},
    "id": {"type": "string", "maxLength": 16},
    "email": _txt(254),
    "statut": {"enum": STATUTS},
    "origine_des_donnees": {"enum": ["agent", "saisie_manuelle", None]},
    "a_verifier": {"type": "boolean"},
    "doutes": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 100}},
    "expediteur": _P["expediteur"],
    "resume": _txt(400),
    "nature": {"enum": ["demande_de_prestation", "autre", None]},
    "equipements_existants": _P["equipements_existants"],
    "box_et_applications": _P["box_et_applications"],
    "adresse": _P["adresse"],
    "type_logement": _P["type_logement"],
    "surface": _P["surface"],
    "surface_m2": _P["surface_m2"],
    "niveaux": _P["niveaux"],
    "sous_sol": _P["sous_sol"],
    "budget_indicatif": _P["budget_indicatif"],
    "delai_souhaite": _P["delai_souhaite"],
    "informations_manquantes": {"type": "array", "maxItems": len(schema.MANQUANTS), "items": {"enum": schema.MANQUANTS}},
    "questions_a_poser_au_client": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 300}},
    "niveau_de_completude": {"enum": ["complet", "incomplet", "inexploitable", None]},
    "alertes_securite": {"type": "array", "maxItems": 30, "items": _obj({
        "message": {"type": "string", "maxLength": 16},
        "origine": {"enum": ["agent", "code"]}, "type": {"enum": schema.ALERTES},
        "extrait": {"type": "string", "maxLength": 200}})},
    "messages": {"type": "array", "maxItems": 500, "items": _MESSAGE},
})
_SIMPLES = ["adresse", "type_logement", "surface", "budget_indicatif", "delai_souhaite", "surface_m2", "niveaux"]
_LISTES = {"box_et_applications": 15}


def saisie_manuelle(champs):
    """Formulaire de vérification du panel -> structure, par le MÊME validateur que la sortie du LLM.
    `champs` a la forme de schema.SCHEMA (pré-rempli avec le dossier actuel). Renvoie (structure, erreurs)."""
    erreurs = schema.valider(champs)
    if erreurs:
        return None, erreurs
    return schema.completer({**champs, "alertes_securite": []}), []


def extraction(demande):
    """Ce que l'on sait d'UN message : sortie validée de l'agent, sinon les champs du formulaire lus par le code."""
    a = demande.get("analyse") or {}
    if a.get("structure"):
        return a["structure"]
    return {**schema.VIDE_MESSAGE, "resume": None, **a["formulaire"]} if a.get("formulaire") else None


def _alertes(demande):
    a = demande.get("analyse") or {}
    src = a.get("structure") or a.get("sortie_invalide")  # alertes de l'agent même si le reste est invalide
    liste = src.get("alertes_securite") if isinstance(src, dict) else None
    return ([{"message": demande["id"], "origine": "agent", **x} for x in (liste if isinstance(liste, list) else [])
             if not schema.valider(x, _P["alertes_securite"]["items"])]
            + [{"message": demande["id"], "origine": "code", **x} for x in a.get("alertes_code", [])])


def _cle(x):
    return x["type"] if x["type"] != "autre" else "autre:" + x["libelle"].lower()


def _fusionner(r, s):
    """Ajoute au dossier r ce qu'apporte s (un message plus récent)."""
    for k in ("nom", "email", "telephone"):
        if s["expediteur"].get(k):
            r["expediteur"][k] = s["expediteur"][k]
    for k in _SIMPLES:
        if s.get(k):
            r[k] = s[k]
    if s.get("sous_sol") is not None:
        r["sous_sol"] = s["sous_sol"]
    for k, n in _LISTES.items():
        vus = {x.lower() for x in r[k]}
        r[k] = (r[k] + [x for x in s.get(k) or [] if x.lower() not in vus])[:n]
    avant = list(r["equipements_existants"])  # fusion avec les messages PRÉCÉDENTS seulement
    for x in s.get("equipements_existants") or []:
        pareils = [y for y in avant if _cle(y) == _cle(x)]
        if not pareils:
            r["equipements_existants"].append(dict(x))
            continue
        if x.get("quantite") and all(y.get("quantite") is None for y in pareils):  # la réponse apporte le nombre
            pareils[0]["quantite"] = x["quantite"]
        if x["marque_modele"]:  # appareil déjà cité : la réponse du client apporte sa marque
            cible = next((y for y in pareils if not y["marque_modele"]), pareils[0])
            cible["marque_modele"] = x["marque_modele"]
            avant.remove(cible)
    r["equipements_existants"] = r["equipements_existants"][:25]
    if s.get("nature") == "demande_de_prestation":
        r["nature"] = "demande_de_prestation"
        r["resume"] = r["resume"] or s.get("resume")


def dossier(client, demandes, decision=None):
    """client = data/clients/<adresse>.json ; demandes = ses messages (data/demandes), dans l'ordre d'arrivée ;
    decision = {statut, saisie_manuelle?} tenue par le panel (la saisie porte sa date dans « saisi_le »)."""
    decision = decision or {}
    manuel = decision.get("saisie_manuelle")
    r = {**copy.deepcopy(schema.VIDE_MESSAGE), "resume": None, "nature": "autre"}
    origine, doutes = None, []
    for d in demandes:
        if manuel and origine != "saisie_manuelle" and manuel.get("saisi_le", "") < (d.get("releve_le") or ""):
            r, origine, doutes = copy.deepcopy(manuel), "saisie_manuelle", []
        s = extraction(d)
        if s:
            _fusionner(r, s)
        if (d.get("analyse") or {}).get("structure"):
            origine = origine or "agent"
        doutes += d["analyse"].get("doutes", []) if d.get("analyse") else ["pas encore analysée"]
    if manuel and origine != "saisie_manuelle":
        r, origine, doutes = copy.deepcopy(manuel), "saisie_manuelle", []
    if not r["resume"] and demandes:
        r["resume"] = (extraction(demandes[0]) or {}).get("resume")
    for x in r["equipements_existants"]:
        x.setdefault("quantite", None)  # analyses faites avant le schéma 6 : quantité inconnue
    c = schema.completer({k: r.get(k) for k in schema.SCHEMA["properties"]})
    return {
        "version_du_schema": VERSION, "id": client["id"], "email": client.get("email"),
        "statut": decision.get("statut", "nouveau"), "origine_des_donnees": origine,
        "a_verifier": bool(doutes), "doutes": list(dict.fromkeys(doutes))[:20],
        **{k: c[k] for k in SCHEMA_FICHE["properties"] if k in c and k != "alertes_securite"},
        "alertes_securite": [x for d in demandes for x in _alertes(d)][:30],
        "messages": [{
            "id": d["id"], "message_id": d.get("message_id"), "recu_le": d.get("recu_le"),
            "objet": (d["brut"].get("objet") or "")[:300], "source": (d.get("analyse") or {}).get("source"),
            "ticket": (d.get("analyse") or {}).get("ticket"), "resume": (extraction(d) or {}).get("resume"),
            "pieces_jointes": d["brut"].get("pieces_jointes", [])} for d in demandes][:500],
    }


def valider(fiche):
    return schema.valider(fiche, SCHEMA_FICHE)


if __name__ == "__main__" and "--schema" in sys.argv:
    json.dump({"$schema": "https://json-schema.org/draft/2020-12/schema",
               "title": f"Dossier client Huis, version {VERSION}", **SCHEMA_FICHE},
              sys.stdout, ensure_ascii=False, indent=1)
