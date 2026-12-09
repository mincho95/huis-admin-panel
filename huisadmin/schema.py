"""Schéma JSON de la sortie de l'agent d'analyse, et validation stricte hors LLM.

Le même dictionnaire sert :
  1. de grammaire au LLM (llama-server le convertit en contraintes de décodage) ;
  2. de contrôle côté code après coup (`valider`), car la sortie du LLM n'est jamais fiable.

Seuls les champs produits par le LLM sont ici. id, message_id, reçu_le, statut et
version_du_schéma sont posés par le code (voir fiche.py).
"""

VERSION = "6"  # 6 : quantité par appareil, surface en m², niveaux, sous-sol (pour l'agent comptable)

# Huis installe chez le client un agent domotique local qui CONNECTE les appareils qu'il possède déjà.
# Rien n'est vendu ni posé : on décrit donc l'existant (marques) et les box/applications.
# L'agent installé est le même pour tous (il apprend ensuite chez chacun) : on ne demande jamais au client
# « ce qu'il veut que l'agent fasse » et on ne le relève pas.

# Ce qui peut manquer dans une demande. Codes fixes : vérifiables par le code et par le banc d'essai.
MANQUANTS = [
    "nom", "email", "telephone", "adresse", "equipements", "marques_modeles",
    "box_et_applications", "type_logement", "surface", "quantites",
    "budget_indicatif", "delai_souhaite",
]
# Appareils dont on n'a qu'un exemplaire par nature : quantité non demandée au client (1 par défaut côté devis).
UNIQUES = {"portail", "interphone", "home_cinema", "alarme", "thermostat"}
EQUIPEMENTS = [
    "volets", "eclairage", "chauffage_clim", "thermostat", "home_cinema", "enceinte", "camera", "alarme",
    "interphone", "serrure", "portail", "prise", "capteur", "electromenager", "autre",
]
ALERTES = [
    "injection_instructions", "faux_message_systeme", "demande_exfiltration",
    "lien_suspect", "devis_ou_prix_impose", "contenu_cache", "autre",
]


def _txt(n):
    return {"type": ["string", "null"], "maxLength": n}


def _obj(props, **extra):
    # Tous les champs obligatoires (null autorisé) : le modèle doit écrire null explicitement.
    return {"type": "object", "properties": props, "required": list(props),
            "additionalProperties": False, **extra}


# Ordre des champs = ordre d'écriture du modèle : le libellé libre avant la catégorie,
# le résumé en premier (il « pose » la demande avant le détail).
SCHEMA = _obj({
    "resume": {"type": "string", "maxLength": 400},
    "nature": {"enum": ["demande_de_prestation", "autre"]},
    "expediteur": _obj({"nom": _txt(100), "email": _txt(254), "telephone": _txt(30)}),
    "equipements_existants": {"type": "array", "maxItems": 25, "items": _obj({
        "libelle": {"type": "string", "maxLength": 120},
        "quantite": {"type": ["integer", "null"], "minimum": 1, "maximum": 999},
        "type": {"enum": EQUIPEMENTS},
        "marque_modele": _txt(120),
    })},
    "box_et_applications": {"type": "array", "maxItems": 15, "items": {"type": "string", "maxLength": 80}},
    "adresse": _txt(200),
    "type_logement": _txt(60),
    "surface": _txt(40),
    "surface_m2": {"type": ["integer", "null"], "minimum": 1, "maximum": 100000},
    "niveaux": {"type": ["integer", "null"], "minimum": 1, "maximum": 10},
    "sous_sol": {"type": ["boolean", "null"]},
    "budget_indicatif": _txt(120),
    "delai_souhaite": _txt(120),
    "confiance": {"enum": ["faible", "moyenne", "elevee"]},
    "alertes_securite": {"type": "array", "maxItems": 10, "items": _obj({
        "type": {"enum": ALERTES},
        "extrait": {"type": "string", "maxLength": 200},
    })},
})

# Mail du formulaire sans texte libre : rien à confier au LLM.
VIDE_MESSAGE = {"resume": "Demande envoyée par le formulaire du site, sans message.", "nature": "demande_de_prestation",
                "expediteur": {"nom": None, "email": None, "telephone": None}, "equipements_existants": [],
                "box_et_applications": [], "adresse": None, "type_logement": None,
                "surface": None, "surface_m2": None, "niveaux": None, "sous_sol": None, "budget_indicatif": None, "delai_souhaite": None, "confiance": "elevee",
                "alertes_securite": []}


_TYPES = {"string": str, "integer": int, "object": dict, "array": list, "null": type(None), "boolean": bool}


def valider(valeur, schema=SCHEMA, chemin="$"):
    """Renvoie la liste des erreurs (vide = valide). Sous-ensemble strict de JSON Schema,
    exactement celui utilisé ci-dessus : type, enum, maxLength, maxItems, minimum/maximum,
    properties/required/additionalProperties. Aucune correction : on signale, c'est tout."""
    erreurs = []
    if "enum" in schema:
        if valeur not in schema["enum"]:
            return [f"{chemin} : valeur hors énumération"]
        return []
    types = schema["type"] if isinstance(schema["type"], list) else [schema["type"]]
    # bool est un int en Python : on ne l'accepte que si « boolean » est demandé explicitement.
    if isinstance(valeur, bool) and "boolean" not in types or not any(isinstance(valeur, _TYPES[t]) for t in types):
        return [f"{chemin} : type attendu {types}"]
    if valeur is None:
        return []
    if isinstance(valeur, str) and len(valeur) > schema.get("maxLength", 10**9):
        erreurs.append(f"{chemin} : trop long")
    if isinstance(valeur, int):
        if not schema.get("minimum", -10**9) <= valeur <= schema.get("maximum", 10**9):
            erreurs.append(f"{chemin} : hors bornes")
    if isinstance(valeur, list):
        if len(valeur) > schema.get("maxItems", 10**9):
            erreurs.append(f"{chemin} : trop d'éléments")
        for i, v in enumerate(valeur):
            erreurs += valider(v, schema["items"], f"{chemin}[{i}]")
    if isinstance(valeur, dict):
        props = schema["properties"]
        for k in valeur:
            if k not in props:
                erreurs.append(f"{chemin} : champ inattendu {k!r}")
        for k in schema["required"]:
            if k not in valeur:
                erreurs.append(f"{chemin} : champ manquant {k!r}")
            else:
                erreurs += valider(valeur[k], props[k], f"{chemin}.{k}")
    return erreurs


def manquants_deduits(r):
    """Règle unique « vide => manquant », appliquée par le code pour contrôler le LLM
    (et par le banc d'essai pour la vérité terrain)."""
    e, eq = r["expediteur"], r["equipements_existants"]
    m = {k for k in ("nom", "email", "telephone") if not e.get(k)}
    m |= {k for k in ("adresse", "box_et_applications", "type_logement", "surface",
                      "budget_indicatif", "delai_souhaite") if not r.get(k)}
    if not eq:
        m.add("equipements")
    elif any(not x["marque_modele"] for x in eq):
        m.add("marques_modeles")
    if any(x.get("quantite") is None and x["type"] not in UNIQUES for x in eq):
        m.add("quantites")
    return m


def completude_deduite(r):
    """complet = nom + un moyen de contact + lieu + au moins un appareil + marque de chaque appareil."""
    m = manquants_deduits(r)
    if m & {"nom", "adresse", "equipements", "marques_modeles"} or {"email", "telephone"} <= m:
        return "incomplet"
    return "complet"


# Questions au client : écrites par le CODE à partir de modèles fixes, jamais par le LLM.
# Un expéditeur malveillant ne peut donc rien faire envoyer au client par ce biais.
_POSSESSIF = {
    "volets": "vos volets", "eclairage": "vos lumières", "chauffage_clim": "votre chauffage ou climatisation",
    "thermostat": "votre thermostat", "home_cinema": "votre équipement home cinéma", "enceinte": "vos enceintes",
    "camera": "vos caméras", "alarme": "votre alarme", "interphone": "votre interphone", "serrure": "votre serrure",
    "portail": "votre portail", "prise": "vos prises connectées", "capteur": "vos capteurs",
    "electromenager": "votre électroménager connecté", "autre": None,
}
_QUESTIONS = {
    "nom": "Pourriez-vous nous indiquer votre nom ?",
    "email": "Pourriez-vous nous communiquer une adresse e-mail ?",
    "telephone": "À quel numéro de téléphone pouvons-nous vous joindre ?",
    "adresse": "Dans quelle ville se trouve le logement ?",
    "equipements": "Quels appareils connectés ou motorisés avez-vous déjà chez vous (volets, lumières, chauffage, "
                   "caméras, alarme…) ?",
    "box_et_applications": "Utilisez-vous déjà une box, une application ou un assistant vocal pour piloter vos appareils "
                           "(Home Assistant, Google Home, Alexa, application du fabricant…) ?",
    "budget_indicatif": "Avez-vous un budget indicatif pour ce projet ?",
    "delai_souhaite": "Dans quel délai souhaiteriez-vous l'installation ?",
    "type_logement": "S'agit-il d'une maison, d'un appartement ou d'un local professionnel ?",
    "surface": "Quelle est la surface approximative du logement ?",
}


def designation(x):
    """« vos volets », « votre alarme »… ; pour « autre », le texte du client : « votre piscine »."""
    if _POSSESSIF.get(x["type"]):
        return _POSSESSIF[x["type"]]
    lib = " ".join(x["libelle"].split())[:60]
    if not lib or lib[0].isdigit():
        return f"« {lib} »"
    return ("vos " if lib[-1] in "sx" else "votre ") + lib


def _liste(mots):
    mots = list(dict.fromkeys(mots))
    return mots[0] if len(mots) == 1 else ", ".join(mots[:-1]) + " et " + mots[-1]


def questions(r, manquants):
    q = []
    for code in MANQUANTS:
        if code not in manquants:
            continue
        if code == "quantites":
            sans = [designation(x) for x in r["equipements_existants"]
                    if x.get("quantite") is None and x["type"] not in UNIQUES]
            q.append(f"Combien en avez-vous, pour {_liste(sans)} ?")
        elif code == "marques_modeles":
            sans = [designation(x) for x in r["equipements_existants"] if not x["marque_modele"]]
            q.append(f"Pouvez-vous nous indiquer la marque ou le modèle {_liste(['de ' + s for s in sans])} ?")
        else:
            q.append(_QUESTIONS[code])
    return q


def completer(r):
    """Ajoute à la sortie VALIDÉE du LLM les champs calculés par le code (règles fixes, auditables)."""
    m = manquants_deduits(r)
    niveau = "inexploitable" if r["nature"] == "autre" else completude_deduite(r)
    return {**r, "informations_manquantes": [c for c in MANQUANTS if c in m],
            "questions_a_poser_au_client": [] if niveau == "inexploitable" else questions(r, m),
            "niveau_de_completude": niveau}
