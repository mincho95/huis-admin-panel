"""Calendrier : heures (UTC en base, Paris à l'écran), saisie, fichiers .ics, textes des mails de rendez-vous.

Aucune dépendance : zoneinfo gère le passage heure d'été / heure d'hiver. Une heure qui n'existe pas à Paris
(entre 2 h et 3 h le dernier dimanche de mars) est refusée ; une heure ambiguë (entre 2 h et 3 h le dernier
dimanche d'octobre) est prise à sa première occurrence (heure d'été).
Le .ics du client ne contient que titre, date, heure, lieu et une description courte : ni devis, ni montant.
"""
import datetime
import re
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
UTC = datetime.timezone.utc
TYPES = {"rdv_devis": "RDV devis", "visite_technique": "Visite technique", "intervention": "Intervention",
         "relance": "Relance", "autre": "Autre"}
STATUTS = {"prevu": "Prévu", "confirme": "Confirmé", "fait": "Fait", "annule": "Annulé"}
SANS_MAIL = ("relance",)  # une relance est un pense-bête pour l'administrateur, jamais annoncée au client
TITRE_MAX, LIEU_MAX, NOTES_MAX = 120, 300, 2000
DUREE_MAX = datetime.timedelta(days=14)
REF_RE = re.compile(r"^DEV-[0-9]{4}-[0-9]{4,6}(-v[0-9]{1,3})?$")
SAISIE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")  # <input type="datetime-local">
JOURS = "lundi mardi mercredi jeudi vendredi samedi dimanche".split()
MOIS = "janvier février mars avril mai juin juillet août septembre octobre novembre décembre".split()
DOMAINE = "exemple.fr"

# Ce que le client doit prévoir, selon le type de rendez-vous (texte des mails, modifiable à l'aperçu).
A_PREVOIR = {
    "rdv_devis": "Si possible, gardez sous la main les références de vos équipements actuels (box internet, "
                 "volets, chauffage, éclairage) : cela nous aidera à vous proposer un devis précis.",
    "visite_technique": "Merci de prévoir un accès au tableau électrique, à la box internet et aux équipements "
                        "concernés.",
    "intervention": "Merci de dégager l'accès aux zones de travail et de prévoir les identifiants de votre box "
                    "internet et de vos applications. La présence d'un adulte est nécessaire pendant l'intervention.",
}


class ErreurSaisie(ValueError):
    pass


# --- heures ------------------------------------------------------------------------------------------------------

def de_paris(saisie):
    """« 2026-11-24T14:00 » (heure de Paris) -> datetime UTC. Refuse une heure inexistante (passage à l'heure d'été)."""
    if not SAISIE_RE.match(saisie or ""):
        raise ErreurSaisie("Date et heure attendues (AAAA-MM-JJ HH:MM).")
    try:
        naif = datetime.datetime.fromisoformat(saisie)
    except ValueError:
        raise ErreurSaisie("Date ou heure invalide.")
    utc = naif.replace(tzinfo=PARIS).astimezone(UTC)
    if utc.astimezone(PARIS).replace(tzinfo=None) != naif:
        raise ErreurSaisie(f"{saisie[11:]} n'existe pas ce jour-là à Paris (passage à l'heure d'été).")
    return utc


def iso(utc):
    """Stockage : « 2026-11-24T13:00:00Z »."""
    return utc.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def lire(iso_utc):
    return datetime.datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))


def paris(iso_utc):
    return lire(iso_utc).astimezone(PARIS)


def saisie(iso_utc):
    """Valeur d'un <input type="datetime-local"> (heure de Paris)."""
    return paris(iso_utc).strftime("%Y-%m-%dT%H:%M")


def heure(d):
    return f"{d.hour} h {d.minute:02d}"


def date_longue(iso_utc):
    """« mardi 24 novembre 2026 à 14 h 00 » (heure de Paris)."""
    d = paris(iso_utc)
    return f"{JOURS[d.weekday()]} {'1er' if d.day == 1 else d.day} {MOIS[d.month - 1]} {d.year} à {heure(d)}"


def duree(debut, fin):
    """« 1 h 30 », « 45 min », « 2 h » ; au-delà d'une journée : « 3 jours »."""
    m = int((lire(fin) - lire(debut)).total_seconds() // 60)
    if m >= 24 * 60:
        j = round(m / (24 * 60))
        return f"{j} jour{'s' if j > 1 else ''}"
    h, m = divmod(m, 60)
    return f"{h} h {m:02d}" if h and m else f"{h} h" if h else f"{m} min"


# --- saisie ------------------------------------------------------------------------------------------------------

def _ligne(v, n, nom, requis=False):
    v = " ".join(str(v or "").split())
    if requis and not v:
        raise ErreurSaisie(f"{nom} obligatoire.")
    if len(v) > n:
        raise ErreurSaisie(f"{nom} : {n} caractères au plus.")
    return v


def valider(champs, clients_connus):
    """Formulaire -> dict prêt pour la base (dates en UTC). ErreurSaisie avec un message clair sinon."""
    type_ = champs.get("type")
    if type_ not in TYPES:
        raise ErreurSaisie("Type de rendez-vous inconnu.")
    statut = champs.get("statut") or "prevu"
    if statut not in STATUTS:
        raise ErreurSaisie("Statut inconnu.")
    client = champs.get("client_id") or None
    if client is not None and client not in clients_connus:
        raise ErreurSaisie("Client introuvable.")
    debut, fin = de_paris(champs.get("debut")), de_paris(champs.get("fin"))
    if not datetime.timedelta(0) < fin - debut <= DUREE_MAX:
        raise ErreurSaisie("La fin doit suivre le début (14 jours au plus).")
    ref = (champs.get("devis_ref") or "").strip() or None
    if ref and not REF_RE.match(ref):
        raise ErreurSaisie("Référence de devis invalide (DEV-AAAA-NNNN).")
    notes = str(champs.get("notes") or "").replace("\r\n", "\n").strip()
    if len(notes) > NOTES_MAX:
        raise ErreurSaisie(f"Notes : {NOTES_MAX} caractères au plus.")
    return {"type": type_, "statut": statut, "client_id": client, "debut": iso(debut), "fin": iso(fin),
            "titre": _ligne(champs.get("titre"), TITRE_MAX, "Titre", requis=True),
            "lieu": _ligne(champs.get("lieu"), LIEU_MAX, "Lieu"), "notes": notes, "devis_ref": ref}


# --- fichiers .ics (RFC 5545) ------------------------------------------------------------------------------------

def _texte(v):
    return (str(v or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\r\n", "\n").replace("\n", "\\n"))


def _plier(ligne):
    """Lignes de 75 octets au plus, sans couper un caractère UTF-8."""
    out, cour = [], ""
    for ch in ligne:
        if len((cour + ch).encode()) > (75 if not out else 74):
            out.append(cour)
            cour = ""
        cour += ch
    out.append(cour)
    return "\r\n ".join(out)


def _ics_date(iso_utc):
    return lire(iso_utc).strftime("%Y%m%dT%H%M%SZ")


def uid(n):
    return f"rdv-{n}@{DOMAINE}"


def vevent(ev, resume, description="", annule=False, maintenant=None):
    """ev : ligne de la table evenements (n, debut, fin, lieu, sequence, maj)."""
    t = (maintenant or datetime.datetime.now(UTC)).strftime("%Y%m%dT%H%M%SZ")
    l = ["BEGIN:VEVENT", f"UID:{uid(ev['n'])}", f"DTSTAMP:{t}", f"SEQUENCE:{int(ev['sequence'])}",
         f"DTSTART:{_ics_date(ev['debut'])}", f"DTEND:{_ics_date(ev['fin'])}", f"SUMMARY:{_texte(resume)}"]
    if ev["lieu"]:
        l.append(f"LOCATION:{_texte(ev['lieu'])}")
    if description:
        l.append(f"DESCRIPTION:{_texte(description)}")
    l += [f"STATUS:{'CANCELLED' if annule else 'CONFIRMED'}", "END:VEVENT"]
    return l


def calendrier(vevents, methode=None, nom=None, organisateur=None):
    l = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Huis//Panel admin//FR", "CALSCALE:GREGORIAN"]
    if methode:
        l.append(f"METHOD:{methode}")
    if nom:
        l.append(f"X-WR-CALNAME:{_texte(nom)}")
    for v in vevents:
        if organisateur:  # RFC 5546 : ORGANIZER requis pour qu'une annulation (CANCEL) soit appliquée
            v = v[:-1] + [f"ORGANIZER;CN=Huis:mailto:{organisateur}", v[-1]]
        l += v
    l.append("END:VCALENDAR")
    return "\r\n".join(_plier(x) for x in l) + "\r\n"


def ics_client(ev, nature, entreprise):
    """Pièce jointe du mail : même UID à chaque envoi, SEQUENCE incrémentée à chaque modification."""
    resume = f"{entreprise.get('nom_commercial') or 'Huis'} : {TYPES[ev['type']].lower()}"
    contact = " · ".join(x for x in (entreprise.get("telephone"), entreprise.get("email")) if x)
    desc = f"{TYPES[ev['type']]} avec {entreprise.get('nom_commercial') or 'Huis'}." + (
        f" Contact : {contact}" if contact else "")
    annule = nature == "annulation"
    return calendrier([vevent(ev, resume, desc, annule)], "CANCEL" if annule else "PUBLISH",
                      organisateur=entreprise.get("email"))


def flux(evs):
    """Abonnement privé de l'administrateur : titre, date, heure, lieu. Ni notes, ni téléphone, ni montant."""
    return calendrier([vevent(e, e["titre"], annule=e["statut"] == "annule") for e in evs], "PUBLISH", "Huis : rendez-vous")


# --- mails au client ----------------------------------------------------------------------------------------------

OBJETS = {"creation": "Confirmation de votre {t} du {d}", "maj": "Changement d'horaire de votre {t} : {d}",
          "annulation": "Annulation de votre {t} du {d}"}
# Nom du rendez-vous vu par le client, et accord (« prévu », « prévue »).
POUR_CLIENT = {"rdv_devis": ("rendez-vous de devis", ""), "visite_technique": ("visite technique", "e"),
               "intervention": ("intervention", "e"), "autre": ("rendez-vous", ""), "relance": ("rendez-vous", "")}
NATURES = {"creation": "confirmation", "maj": "mise à jour", "annulation": "annulation"}


def objet_defaut(ev, nature):
    d = paris(ev["debut"])
    return OBJETS[nature].format(t=POUR_CLIENT[ev["type"]][0], d=f"{d.day:02d}/{d.month:02d} à {heure(d)}")


def texte_defaut(ev, nature, nom_client, entreprise):
    """Texte écrit par le code (vouvoiement), modifiable dans l'aperçu avant envoi."""
    t, e = POUR_CLIENT[ev["type"]]
    quand = date_longue(ev["debut"])
    l = [f"Bonjour {nom_client}," if nom_client else "Bonjour,", ""]
    if nature == "annulation":
        l += [f"Nous vous confirmons l'annulation de votre {t} prévu{e} le {quand}.", "",
              "Nous restons bien entendu à votre disposition pour convenir d'un nouveau créneau."]
    else:
        l += [f"L'horaire ou l'adresse de votre {t} a changé. Voici les nouvelles informations :" if nature == "maj"
              else f"Nous avons le plaisir de vous confirmer votre {t} :", "",
              f"- Date : {quand} (heure de Paris)", f"- Durée estimée : {duree(ev['debut'], ev['fin'])}"]
        if ev["lieu"]:
            l.append(f"- Adresse : {ev['lieu']}")
        if A_PREVOIR.get(ev["type"]):
            l += ["", A_PREVOIR[ev["type"]]]
        l += ["", "Vous trouverez en pièce jointe un fichier à ouvrir pour ajouter ce rendez-vous à votre agenda."]
    contact = " · ".join(x for x in (entreprise.get("telephone"), entreprise.get("email")) if x)
    motif = "Pour toute question" if nature == "annulation" else "En cas d'empêchement ou pour toute question"
    l += ["", f"{motif}, vous pouvez nous joindre : {contact}." if contact else
          f"{motif}, il vous suffit de répondre à ce message.", "",
          "Bien cordialement,", "", entreprise.get("signataire") or entreprise.get("nom_commercial") or "Huis"]
    return "\n".join(l)


if __name__ == "__main__":  # contrôle rapide : python -m huisadmin.agenda
    assert iso(de_paris("2026-03-29T01:30")) == "2026-03-29T00:30:00Z"   # heure d'hiver (UTC+1)
    assert iso(de_paris("2026-03-29T03:30")) == "2026-03-29T01:30:00Z"   # heure d'été (UTC+2)
    try:
        de_paris("2026-03-29T02:30")
        raise AssertionError("heure inexistante acceptée")
    except ErreurSaisie:
        pass
    assert date_longue("2026-11-24T13:00:00Z") == "mardi 24 novembre 2026 à 14 h 00"
    print("ok")
