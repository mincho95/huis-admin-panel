"""Lecture déterministe des mails du formulaire du site (DevApp/publication/site/demande.php).

Le format est fixe ; tout est lu par expression régulière puis comparé aux choix du site.
Une valeur hors liste (requête POST forgée qui contourne le formulaire) n'est jamais utilisée :
le champ vaut null et une alerte est levée.
"""
import re

EXPEDITEUR = "site@exemple.fr"
LOGEMENTS = {"maison": "Maison", "appartement": "Appartement"}
SURFACES = {"moins_100": "Moins de 100 m²", "100_200": "De 100 à 200 m²", "200_300": "De 200 à 300 m²",
            "plus_300": "Plus de 300 m²", "ne_sait_pas": None}
# Cases « Appareils déjà présents » du site -> (type d'équipement, libellé, types qui la couvrent déjà).
APPAREILS = {
    "volets": ("volets", "Volets", {"volets"}),
    "lumieres": ("eclairage", "Lumières", {"eclairage"}),
    "chauffage_clim": ("chauffage_clim", "Chauffage / climatisation", {"chauffage_clim", "thermostat"}),
    "home_cinema": ("home_cinema", "Home cinéma", {"home_cinema", "enceinte"}),
    "cameras": ("camera", "Caméras", {"camera"}),
    "autre": ("autre", "Autre appareil (non précisé)", set()),
}
VIDE = "—"

_FORMAT = re.compile(
    r"Nouvelle demande d'entretien \(n° (?P<ticket>[^\n]{0,40})\)\n\n"
    r"Prénom : (?P<prenom>[^\n]*)\nE-mail : (?P<email>[^\n]*)\nTéléphone : (?P<tel>[^\n]*)\n"
    r"Logement : (?P<logement>[^\n]*)\nAppareils : (?P<appareils>[^\n]*)\nAutres : (?P<autres>[^\n]*)\n\n"
    r"Message :\n(?P<message>.*)", re.S)
_EMAIL = re.compile(r"[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,}")
_TEL = re.compile(r"[+0-9 .()-]{6,30}")


def lire(mail):
    """Renvoie None si ce n'est pas un mail du formulaire, sinon (champs, alertes)."""
    if (mail["de"] or {}).get("email") != EXPEDITEUR:
        return None
    m = _FORMAT.fullmatch(mail["texte"].replace("\r\n", "\n").strip() + "\n")
    if not m:
        return None
    alertes = []

    def hors_liste(champ, valeur):
        alertes.append({"type": "autre", "extrait": f"valeur inattendue pour {champ} : {valeur}"[:200]})

    val = lambda k: None if m[k].strip() in ("", VIDE) else m[k].strip()
    email, tel = val("email"), val("tel")
    if email and not _EMAIL.fullmatch(email):
        hors_liste("e-mail", email)
        email = None
    if tel and not _TEL.fullmatch(tel):
        hors_liste("téléphone", tel)
        tel = None
    # « Logement : <type>, <surface> » : les deux valeurs viennent d'une liste fermée.
    logement = surface = None
    type_l, _, surf = m["logement"].partition(", ")
    if type_l in LOGEMENTS:
        logement = LOGEMENTS[type_l]
    elif type_l != VIDE:
        hors_liste("logement", m["logement"])
    if surf in SURFACES:
        surface = SURFACES[surf]
    elif surf != VIDE:
        hors_liste("surface", m["logement"])
    appareils = []
    for a in filter(None, (x.strip() for x in m["appareils"].split(","))):
        if a == VIDE:
            continue
        if a in APPAREILS:
            appareils.append(a)
        else:
            hors_liste("appareils", a)
    if mail.get("repondre_a") and email and mail["repondre_a"]["email"] != email.lower():
        alertes.append({"type": "autre", "extrait": "Reply-To différent de l'e-mail saisi"})
    return {
        "ticket": m["ticket"].strip()[:40],
        "expediteur": {"nom": val("prenom"), "email": email.lower() if email else None, "telephone": tel},
        "type_logement": logement,
        "surface": surface,
        "appareils_existants": appareils,
        "appareils_autres": val("autres"),
        "message": (m["message"].strip() if m["message"].strip() != VIDE else ""),
    }, alertes
