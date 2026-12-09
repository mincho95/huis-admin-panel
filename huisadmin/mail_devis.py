"""Mail d'envoi d'un devis : brouillon (objet, texte), message MIME (texte + HTML + PDF joint), contrôle avant envoi.

Le panel construit le message ; l'ingestion (seul compte qui a le réseau et le mot de passe du mail) le CONTRÔLE
avec `verifier()` puis l'envoie octet pour octet : destinataire = adresse du mail d'origine du client (recalculée
par l'ingestion), expéditeur = la boîte contact@, aucune copie (Cc/Bcc), une seule pièce jointe PDF, < 1 Mo.
Aucune image distante, aucun pixel de suivi, aucun lien raccourci : le HTML est dérivé du texte, échappé.
"""
import email
import email.policy
import email.utils
import html
import re
from email.message import EmailMessage

from huisadmin import devis as devis_mod
from huisadmin.reponse import DOMAINE, EMAIL_RE

TAILLE_MAX = 1024 * 1024  # mail complet (corps + PDF encodé en base64)
OBJET_MAX = 200
TEXTE_MAX = 10_000
EN_TETES_PERMIS = {"from", "to", "reply-to", "subject", "date", "message-id", "mime-version", "content-type",
                   "content-transfer-encoding", "content-disposition"}


class ErreurMail(Exception):
    pass


def jour(iso):
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}"


def signataire(entreprise):
    """« Camille Exemple EI » -> « Camille Exemple »."""
    return re.sub(r"\s*(,\s*)?\b(EI|entrepreneur individuel)\b\.?\s*$", "", entreprise["nom"], flags=re.I).strip()


def objet_defaut(d):
    return f"Devis {d['reference']} : {d['projet']['objet']}"


def texte_defaut(d):
    """Corps du mail, écrit par le code d'après les données figées du devis (jamais par le modèle de langage)."""
    e, c, eu = d["entreprise"], d["client"], devis_mod.euros
    nom = c["nom"] if c["nom"] != c.get("email") else ""
    p = d["projet"]
    l = [f"Bonjour {nom}," if nom else "Bonjour,", "",
         "Merci pour votre demande et pour l'intérêt que vous portez à Huis.", "",
         f"Vous trouverez ci-joint notre devis n° {d['reference']}. En résumé :", "",
         f"- Objet : {p['objet']}" + (f", logement de {p['surface_m2']} m²" if p.get("surface_m2") else ""),
         f"- Total de la prestation : {eu(d['total_centimes'])} (TVA non applicable, voir le devis)",
         f"- Acompte à la commande : {eu(d['acompte_centimes'])} ; solde à la mise en service : "
         f"{eu(d['solde_centimes'])}"]
    if d.get("abonnement"):
        l.append(f"- Option : abonnement de {eu(d['abonnement']['mensuel_centimes'])} par mois, non compris dans le total")
    l += [f"- Devis valable jusqu'au {jour(d['valable_jusqu_au'])}", "",
          "Pour l'accepter, il vous suffit de nous retourner le devis signé avec la mention « Bon pour accord », "
          "ou de répondre simplement « bon pour accord » à ce message. Si vous souhaitez que nous commencions sans "
          "attendre la fin du délai de rétractation de 14 jours, cochez et signez la case « Démarrage immédiat » du "
          "devis.", "",
          "Nous serions ravis d'en parler avec vous : indiquez-nous vos disponibilités pour un appel ou une visite, "
          "et nous répondrons à toutes vos questions.", "",
          "Bien cordialement,", "", signataire(e), f"{e['nom_commercial']} : {e['nom']}",
          " · ".join(x for x in (e.get("email"), e.get("telephone"), e.get("site")) if x)]
    return "\n".join(l)


def nettoyer_objet(objet):
    """Une seule ligne : retours à la ligne et caractères de contrôle refusés (aucune injection d'en-tête)."""
    o = str(objet or "")
    if re.search(r"[\x00-\x1f\x7f  \x85]", o):
        raise ErreurMail("L'objet ne doit tenir que sur une ligne.")
    o = " ".join(o.split())
    if not 1 <= len(o) <= OBJET_MAX:
        raise ErreurMail(f"L'objet doit faire entre 1 et {OBJET_MAX} caractères.")
    return o


def nettoyer_texte(texte):
    t = str(texte or "").replace("\r\n", "\n").replace("\r", "\n")
    t = "".join(ch for ch in t if ch in "\n\t" or ord(ch) >= 32).strip()
    if not 1 <= len(t) <= TEXTE_MAX:
        raise ErreurMail(f"Le texte doit faire entre 1 et {TEXTE_MAX} caractères.")
    return t


def adresse_valide(a):
    a = (a or "").strip()
    return bool(len(a) <= 254 and EMAIL_RE.match(a) and not a.lower().endswith("@" + DOMAINE))


def en_html(texte):
    """HTML simple dérivé du texte : paragraphes, listes « - », tout est échappé ; aucune ressource distante."""
    blocs, out = re.split(r"\n\s*\n", texte), []
    for b in blocs:
        lignes = b.split("\n")
        if all(x.startswith("- ") for x in lignes):
            out.append("<ul>" + "".join(f"<li>{html.escape(x[2:])}</li>" for x in lignes) + "</ul>")
        else:
            out.append("<p>" + "<br>\n".join(html.escape(x) for x in lignes) + "</p>")
    return ('<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8"></head>'
            '<body style="font-family:Helvetica,Arial,sans-serif;font-size:15px;line-height:1.5;color:#1f2a28">'
            + "\n".join(out) + "</body></html>")


def construire(objet, texte, pdf, nom_pdf, destinataire, expediteur, nom_expediteur="Huis", reponse_a=None, ics=None):
    """Message prêt à envoyer (octets, fins de ligne CRLF) ; ErreurMail si une donnée est invalide.
    ics (texte) : pièce jointe agenda (mail de rendez-vous) à la place du PDF ; nom_pdf est alors le nom du .ics."""
    if not adresse_valide(destinataire):
        raise ErreurMail("Adresse du client absente ou invalide : envoi impossible.")
    if not EMAIL_RE.match(expediteur or ""):
        raise ErreurMail("Adresse d'expédition invalide (config/entreprise.yaml).")
    objet, texte = nettoyer_objet(objet), nettoyer_texte(texte)
    m = EmailMessage(policy=email.policy.SMTP)
    m["From"] = email.utils.formataddr((" ".join(str(nom_expediteur).split())[:80] or "Huis", expediteur))
    m["To"] = destinataire
    m["Reply-To"] = reponse_a or expediteur
    m["Subject"] = objet
    m["Date"] = email.utils.formatdate(localtime=True)
    m["Message-ID"] = email.utils.make_msgid(domain=DOMAINE)
    m.set_content(texte + "\n")
    m.add_alternative(en_html(texte), subtype="html")
    if ics is not None:
        methode = "CANCEL" if "\r\nMETHOD:CANCEL\r\n" in ics else "PUBLISH"
        m.add_attachment(ics, subtype="calendar", filename=nom_pdf, params={"method": methode})
    else:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename=nom_pdf)
    octets = m.as_bytes()
    if len(octets) > TAILLE_MAX:
        raise ErreurMail(f"Mail trop lourd ({len(octets) // 1024} Ko > {TAILLE_MAX // 1024} Ko).")
    return octets


def verifier(octets, destinataire_attendu, expediteur_attendu, piece="application/pdf"):
    """Contrôle d'un .eml déposé par le panel, AVANT envoi par l'ingestion. Renvoie la liste des erreurs.
    piece : type de l'unique pièce jointe attendue (PDF du devis, ou text/calendar d'un rendez-vous)."""
    if len(octets) > TAILLE_MAX:
        return ["mail trop lourd"]
    try:
        m = email.message_from_bytes(octets, policy=email.policy.SMTP)
        err = []
        noms = [k.lower() for k in m.keys()]
        if set(noms) - EN_TETES_PERMIS or len(noms) != len(set(noms)):
            err.append("en-têtes inattendus ou en double")
        a = [x[1].lower() for x in email.utils.getaddresses([str(m["To"] or "")])]
        if a != [(destinataire_attendu or "").lower()] or not destinataire_attendu:
            err.append("destinataire différent de l'adresse du client")
        if email.utils.parseaddr(str(m["From"] or ""))[1].lower() != expediteur_attendu.lower():
            err.append("expéditeur inattendu")
        parties = [p.get_content_type() for p in m.walk() if not p.is_multipart()]
        if sorted(parties) != sorted([piece, "text/html", "text/plain"]):
            err.append(f"structure inattendue (texte + HTML + un {piece} attendus)")
        pj = next((p for p in m.walk() if p.get_content_type() == piece), None)
        debut = b"%PDF-" if piece == "application/pdf" else "BEGIN:VCALENDAR"
        if pj is not None and not pj.get_content().startswith(debut):
            err.append("pièce jointe d'un type inattendu")
        if not str(m["Message-ID"] or "").endswith("@" + DOMAINE + ">"):
            err.append("Message-ID inattendu")
        return err
    except Exception as e:  # message illisible : jamais envoyé
        return [f"mail illisible ({type(e).__name__})"]
