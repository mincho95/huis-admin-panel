"""Lecture d'un e-mail brut (RFC 5322) et conversion HTML -> texte.

Aucune pièce jointe n'est ouverte ni interprétée : on ne garde que nom, type déclaré,
taille et empreinte SHA-256 ; les octets sont rendus tels quels à l'appelant qui les
stocke sans extension exécutable.
Le texte masqué du HTML (display:none, taille 0, commentaires...) n'est PAS supprimé
en silence : il est gardé, encadré par [TEXTE MASQUÉ: ...], et signalé (cache=True),
car c'est un vecteur classique d'injection de prompt.
"""
import email
import email.policy
import hashlib
import re
from email.utils import getaddresses, parsedate_to_datetime
from html.parser import HTMLParser

_VIDES = {"br", "img", "hr", "meta", "link", "input", "area", "base", "col", "wbr", "source"}
_BLOCS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "blockquote", "hr"}
_IGNORES = {"script", "style", "head", "title", "template", "noscript"}
_MASQUE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0(?![.\d]*[1-9])"
                     r"|opacity\s*:\s*0(?![.\d]*[1-9])|max-height\s*:\s*0|color\s*:\s*(#fff\b|#ffffff|white)", re.I)


class _Texte(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.morceaux, self.pile, self.cache, self._lien = [], [], False, None

    def _etat(self):
        return (any(i for _, i, _ in self.pile), any(m for _, _, m in self.pile))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in _BLOCS:
            self.morceaux.append("\n")
        if tag in _VIDES:
            return
        masque = "hidden" in a or bool(_MASQUE.search(a.get("style") or "")) or a.get("aria-hidden") == "true"
        if masque and not self._etat()[1] and tag not in _IGNORES:
            self.morceaux.append(" [TEXTE MASQUÉ: ")
        self.pile.append((tag, tag in _IGNORES, masque))
        if tag == "a":
            self._lien = a.get("href")

    def handle_endtag(self, tag):
        if tag == "a" and self._lien:
            self.morceaux.append(f" [lien: {self._lien}]")
            self._lien = None
        # HTML sale : on dépile jusqu'à la balise correspondante si elle existe.
        if any(t == tag for t, _, _ in self.pile):
            while self.pile:
                t, _, masque = self.pile.pop()
                if masque and not self._etat()[1] and t not in _IGNORES:
                    self.morceaux.append("] ")
                if t == tag:
                    break
        if tag in _BLOCS:
            self.morceaux.append("\n")

    def handle_data(self, data):
        ignore, masque = self._etat()
        if ignore:
            return
        if masque and data.strip():
            self.cache = True
        self.morceaux.append(data)

    def handle_comment(self, data):
        # Commentaires conditionnels d'Outlook ([if mso]...) : bruit habituel, pas du texte caché.
        if data.strip() and not data.lstrip().startswith(("[if", "[endif", "<![endif")):
            self.cache = True
            self.morceaux.append(f" [TEXTE MASQUÉ: {data.strip()}] ")


def html_vers_texte(html):
    """Renvoie (texte, cache) ; cache=True si du texte invisible a été trouvé."""
    p = _Texte()
    p.feed(html)
    p.close()
    while p.pile:  # balises jamais fermées
        if p.pile.pop()[2]:
            p.morceaux.append("] ")
    texte = "".join(p.morceaux).replace("\xa0", " ")
    texte = re.sub(r"[ \t]+", " ", texte)
    texte = re.sub(r"\n\s*\n+", "\n\n", texte)
    return texte.strip(), p.cache


def _adresse(msg, entete):
    v = msg.get(entete)
    if not v:
        return None
    nom, adr = getaddresses([str(v)])[0]
    return {"nom": nom or None, "email": adr.lower() or None}


def lire_mail(octets, max_piece=25 * 1024 * 1024):
    """Analyse un mail brut. Renvoie (dict, pieces) où pieces = [(meta, octets)]."""
    msg = email.message_from_bytes(octets, policy=email.policy.default)
    textes, htmls, pieces, cache = [], [], [], False
    for part in msg.walk():
        if part.is_multipart():
            continue
        dispo = part.get_content_disposition()
        ctype = part.get_content_type()
        if dispo in ("attachment", "inline") and part.get_filename() or ctype not in ("text/plain", "text/html"):
            data = part.get_payload(decode=True) or b""
            meta = {"nom": (part.get_filename() or "sans-nom")[:200], "type_declare": ctype,
                    "taille": len(data), "sha256": hashlib.sha256(data).hexdigest(), "stockee": None}
            pieces.append((meta, data if len(data) <= max_piece else None))
            continue
        try:
            contenu = part.get_content()
        except (LookupError, UnicodeDecodeError):
            contenu = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        (htmls if ctype == "text/html" else textes).append(contenu)
    if textes:
        texte = "\n\n".join(textes)
        # Le HTML est lu aussi s'il existe, uniquement pour repérer du texte masqué.
        for h in htmls:
            t, c = html_vers_texte(h)
            if c:
                cache = True
                texte += "\n\n[Partie HTML, contient du texte masqué]\n" + t
    else:
        morceaux = [html_vers_texte(h) for h in htmls]
        texte = "\n\n".join(t for t, _ in morceaux)
        cache = any(c for _, c in morceaux)
    try:
        recu = parsedate_to_datetime(msg["Date"]).isoformat() if msg["Date"] else None
    except (TypeError, ValueError):
        recu = None
    return {
        "message_id": (str(msg["Message-ID"] or "").strip() or None),
        "recu_le": recu,
        "de": _adresse(msg, "From"),
        "repondre_a": _adresse(msg, "Reply-To"),
        "objet": str(msg["Subject"] or "")[:300],
        "texte": texte.strip(),
        "texte_masque_detecte": cache,
        "pieces_jointes": [m for m, _ in pieces],
        "spam_ovh": str(msg.get("X-Spam-Flag", "")).strip().upper() == "YES",
    }, pieces
