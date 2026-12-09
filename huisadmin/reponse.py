"""Réponse au client : brouillon, destinataire, objet et message.

Le brouillon est écrit par le CODE à partir de la fiche (jamais par l'agent IA : un mail piégé ne peut pas
glisser de texte dans la réponse). L'administrateur le retouche dans le panel, puis l'envoie.

Le destinataire n'est JAMAIS choisi par le panel : l'envoi (compte _huisingest, cycle.envoyer) le recalcule
à partir du mail d'origine, par `destinataire()`. Un panel compromis ne peut donc écrire qu'aux personnes qui
ont elles-mêmes écrit à contact@exemple.fr.
"""
import email.message
import email.utils
import re

from huisadmin import formulaire, schema

CORPS_MAX = 10_000
EMAIL_RE = re.compile(r"^[^@\s<>,;:\"()\[\]\\]{1,64}@[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}$")
DOMAINE = "exemple.fr"


def _ligne(v, n):
    return " ".join(str(v or "").split())[:n]


def destinataire(demande):
    """Adresse de réponse, tirée du mail d'origine par le code : e-mail du formulaire du site (lu par le code),
    sinon Reply-To, sinon l'expéditeur. Jamais une adresse de exemple.fr, jamais l'extraction du LLM.
    C'est aussi l'identité du client : une adresse = un client (cycle.rattacher_tous)."""
    brut = demande["brut"]
    lu = formulaire.lire(brut)
    form = lu and lu[0]["expediteur"]["email"]
    for x in (form, (brut.get("repondre_a") or {}).get("email"), (brut.get("de") or {}).get("email")):
        x = (x or "").strip()
        if len(x) <= 254 and EMAIL_RE.match(x) and not x.lower().endswith("@" + DOMAINE):
            return x.lower()
    return None


def objet(demande):
    a = demande.get("analyse") or {}
    if a.get("source") == "formulaire":  # le client n'a pas vu l'objet du mail du site
        return "Votre demande de devis Huis" + (f" ({_ligne(a['ticket'], 40)})" if a.get("ticket") else "")
    o = _ligne(demande["brut"].get("objet"), 200) or "Votre demande"
    return o if o.lower().startswith("re:") else "Re: " + o


def brouillon(f, suite=False):
    """Mail prêt à retoucher, d'après le dossier client (fiche.dossier). suite = on lui a déjà écrit."""
    nom = _ligne(f["expediteur"]["nom"], 80)
    nom = nom.title() if nom.isupper() else nom  # « PAUL FERY » -> « Paul Fery »
    l = [f"Bonjour {nom}," if nom else "Bonjour,", "",
         "Merci pour votre réponse." if suite else "Merci pour votre message et pour l'intérêt que vous portez à Huis."]
    if f["niveau_de_completude"] == "inexploitable":
        l += ["", "Pourriez-vous nous en dire un peu plus sur votre projet : quels appareils connectés ou motorisés "
                  "avez-vous déjà chez vous, et dans quelle ville se trouve le logement ?"]
    else:
        eq = [schema.designation(x) for x in f["equipements_existants"]]
        if eq and not suite:
            l += ["", f"Nous avons bien noté les appareils à relier à votre agent domotique : {schema._liste(eq)}."]
        if f["questions_a_poser_au_client"]:
            l += ["", "Pour préparer votre devis, il nous manque quelques précisions :", ""]
            l += [f"- {q}" for q in f["questions_a_poser_au_client"]]
            l += ["", "Dès réception de vos réponses, nous vous ferons parvenir une proposition."]
        else:
            l += ["", "Nous avons tout ce qu'il nous faut : nous préparons votre devis et revenons vers vous très "
                      "rapidement."]
    l += ["", "Bien cordialement,", "", "L'équipe Huis", "https://exemple.fr"]
    return "\n".join(l)


def nettoyer_corps(texte):
    """Texte brut seulement : fins de ligne normalisées, caractères de contrôle retirés."""
    t = (texte or "").replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in t if c in "\n\t" or ord(c) >= 32).strip()


def message(demande, corps, expediteur):
    """Mail texte brut UTF-8 prêt pour SMTP. Renvoie (message, destinataire) ; destinataire None => pas d'envoi."""
    dest = destinataire(demande)
    if not dest:
        return None, None
    m = email.message.EmailMessage()
    m["From"] = email.utils.formataddr(("Huis", expediteur))
    m["To"] = dest
    m["Subject"] = objet(demande)
    m["Date"] = email.utils.formatdate(localtime=True)
    m["Message-ID"] = email.utils.make_msgid(domain=DOMAINE)
    mid = _ligne(demande.get("message_id"), 900)
    if (demande.get("analyse") or {}).get("source") != "formulaire" and mid.startswith("<") and mid.endswith(">"):
        m["In-Reply-To"] = m["References"] = mid
    m.set_content(nettoyer_corps(corps)[:CORPS_MAX] + "\n")
    return m, dest
