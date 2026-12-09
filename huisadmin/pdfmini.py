"""pdfmini : générateur PDF minimal pour devis (A4, texte, traits, rectangles, tracés).

Bibliothèque standard uniquement. Polices Helvetica / Helvetica-Bold standard
PDF (non embarquées, WinAnsiEncoding). Sortie déterministe.
"""
import datetime
import unicodedata
import zlib

A4 = (595.28, 841.89)
# Largeurs (1/1000 em) issues de n019003l.afm / n019004l.afm (Nimbus Sans L = métriques Helvetica),
# converties glyphe AFM -> code cp1252. Codes non définis en cp1252 : largeur de la puce.
_LARG_REG = (  # codes 32 à 255, d'après l'AFM
    278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556,
    556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556, 1015, 667, 667, 722, 722, 667,
    611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667,
    667, 611, 278, 278, 278, 469, 556, 333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500,
    222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584,
    350, 556, 350, 222, 556, 333, 1000, 556, 556, 333, 1000, 667, 333, 1000, 350, 611, 350, 350,
    222, 221, 333, 333, 350, 556, 1000, 333, 1000, 500, 333, 944, 350, 500, 667, 278, 333, 556, 556,
    556, 556, 260, 556, 333, 737, 370, 556, 584, 333, 737, 333, 606, 584, 351, 351, 333, 556, 537,
    278, 333, 351, 365, 556, 869, 869, 869, 611, 667, 667, 667, 667, 667, 667, 1000, 722, 667, 667,
    667, 667, 278, 278, 278, 278, 722, 722, 778, 778, 778, 778, 778, 584, 778, 722, 722, 722, 722,
    666, 666, 611, 556, 556, 556, 556, 556, 556, 889, 500, 556, 556, 556, 556, 278, 278, 278, 278,
    556, 556, 556, 556, 556, 556, 556, 584, 611, 556, 556, 556, 556, 500, 555, 500,
)
_LARG_GRAS = (  # codes 32 à 255, d'après l'AFM
    278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278, 556, 556, 556,
    556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611, 975, 722, 722, 722, 722, 667,
    611, 778, 722, 278, 556, 722, 611, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667,
    667, 611, 333, 278, 333, 584, 556, 333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556,
    278, 889, 611, 611, 611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584,
    350, 556, 350, 278, 556, 500, 1000, 556, 556, 333, 1000, 667, 333, 1000, 350, 611, 350, 350,
    278, 278, 500, 500, 350, 556, 1000, 333, 1000, 556, 333, 944, 350, 500, 667, 278, 333, 556, 556,
    556, 556, 280, 556, 333, 737, 370, 556, 584, 333, 737, 333, 606, 584, 351, 351, 333, 611, 556,
    278, 333, 351, 365, 556, 869, 869, 869, 611, 722, 722, 722, 722, 722, 722, 1000, 722, 667, 667,
    667, 667, 278, 278, 278, 278, 722, 722, 778, 778, 778, 778, 778, 584, 778, 722, 722, 722, 722,
    667, 667, 611, 556, 556, 556, 556, 556, 556, 889, 556, 556, 556, 556, 556, 278, 278, 278, 278,
    611, 611, 611, 611, 611, 611, 611, 584, 611, 611, 611, 611, 611, 556, 611, 556,
)
_LARG = (_LARG_REG, _LARG_GRAS)


def _norm(s, nl=False):
    """Texte normalisé : uniquement des caractères encodables en cp1252 (nl=True garde les \\n)."""
    out = []
    for c in str(s):
        if c in "\u202f\u2009":
            c = "\xa0"
        elif c == "\n" and nl:
            out.append(c)
            continue
        elif unicodedata.category(c) == "Cc":
            continue
        try:
            c.encode("cp1252")
            out.append(c)
        except UnicodeEncodeError:
            if unicodedata.combining(c):  # diacritique isolé : supprimé
                continue
            d = "".join(x for x in unicodedata.normalize("NFKD", c) if not unicodedata.combining(x))
            try:
                d.encode("cp1252")
            except UnicodeEncodeError:
                d = "?"
            out.append(d or "?")
    return "".join(out)


def _lc(c, gras):
    return _LARG[gras][c.encode("cp1252")[0] - 32]


def largeur(s, taille, gras=False):
    """Largeur du texte en points (après normalisation d'encodage)."""
    return sum(_lc(c, gras) for c in _norm(s)) * taille / 1000


def couper(s, largeur_max, taille, gras=False):
    """Coupe s en lignes de largeur <= largeur_max : aux espaces, \\n respectés, mot trop long coupé au caractère.
    Les lignes vides explicites (\\n\\n) sont conservées sauf en début/fin ; chaîne vide -> []."""
    lignes = []
    for para in _norm(s, True).split("\n"):
        cur = ""
        for mot in para.split(" "):
            if not mot:
                continue
            while True:
                essai = cur + " " + mot if cur else mot
                if largeur(essai, taille, gras) <= largeur_max:
                    cur = essai
                    break
                if cur:  # on ferme la ligne et on retente le mot sur la suivante
                    lignes.append(cur)
                    cur = ""
                    continue
                n = 1  # mot seul trop long : coupe au caractère (au moins 1 caractère par ligne)
                while n < len(mot) and largeur(mot[:n + 1], taille, gras) <= largeur_max:
                    n += 1
                lignes.append(mot[:n])
                mot = mot[n:]
                if not mot:
                    break
        lignes.append(cur)
    while lignes and not lignes[0]:
        lignes.pop(0)
    while lignes and not lignes[-1]:
        lignes.pop()
    return lignes


def _n(x):
    """Nombre compact : 2 décimales max, sans zéros inutiles."""
    t = ("%.2f" % x).rstrip("0").rstrip(".")
    return "0" if t in ("-0", "") else t


def _col(v, trait=False):
    """Opérateur de couleur : gris (0 noir..1 blanc) ou tuple RGB."""
    if isinstance(v, (tuple, list)):
        return " ".join(_n(x) for x in v) + (" RG" if trait else " rg")
    return _n(v) + (" G" if trait else " g")


class Page:
    def __init__(self):
        self.ops = []

    def texte(self, x, y, s, taille=9, gras=False, gris=0.0, align="g", couleur=None):
        """Texte à (x, y) (ligne de base). align : g gauche, d droite (x = bord droit), c centré."""
        s = _norm(s)
        if not s:
            return
        w = largeur(s, taille, gras)
        x -= w if align == "d" else w / 2 if align == "c" else 0
        t = s.encode("cp1252").decode("latin-1")
        t = t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        self.ops.append("q BT /F%d %s Tf %s 1 0 0 1 %s %s Tm (%s) Tj ET Q"
                        % (2 if gras else 1, _n(taille), _col(gris if couleur is None else couleur),
                           _n(x), _n(y), t))

    def ligne(self, x1, y1, x2, y2, epaisseur=0.5, gris=0.0):
        self.ops.append("q %s w %s %s %s m %s %s l S Q"
                        % (_n(epaisseur), _col(gris, True), _n(x1), _n(y1), _n(x2), _n(y2)))

    def _peindre(self, chemin, fond, contour, epaisseur, ferme):
        """Peint un chemin. Ni fond ni contour : contour noir par défaut."""
        if fond is None and contour is None:
            contour = 0.0
        op = {(1, 1): "B", (1, 0): "f", (0, 1): "S"}[(fond is not None, contour is not None)]
        if ferme and contour is not None:
            chemin += " h"
        self.ops.append("q %s w %s %s %s %s Q" % (_n(epaisseur),
                        _col(fond) if fond is not None else "", _col(contour, True) if contour is not None else "",
                        chemin, op))

    def rect(self, x, y, l, h, fond=None, contour=None, epaisseur=0.5):
        self._peindre("%s %s %s %s re" % (_n(x), _n(y), _n(l), _n(h)), fond, contour, epaisseur, False)

    def trace(self, points, ferme=True, fond=None, contour=None, epaisseur=1):
        """Polygone (ferme=True) ou polyligne. Un fond impose la fermeture implicite (opérateur f/B)."""
        if len(points) < 2:
            return
        ch = " ".join("%s %s %s" % (_n(x), _n(y), "m" if i == 0 else "l") for i, (x, y) in enumerate(points))
        self._peindre(ch, fond, contour, epaisseur, ferme)

    def filigrane(self, s, taille=48, gris=0.85, angle=35):
        """Texte gras en diagonale, centré sur la page (à appeler avant le reste)."""
        import math
        a = math.radians(angle)
        c, sn = math.cos(a), math.sin(a)
        self.ops.append("q %s %s %s %s %s %s cm" % (_n(c), _n(sn), _n(-sn), _n(c), _n(A4[0] / 2), _n(A4[1] / 2)))
        self.texte(0, -taille * 0.36, s, taille, True, gris, "c")
        self.ops.append("Q")


class Document:
    def __init__(self, titre, auteur, date=None):
        self.titre, self.auteur, self.date, self.pages = titre, auteur, date, []

    def page(self):
        p = Page()
        self.pages.append(p)
        return p

    def octets(self):
        """PDF complet en bytes (déterministe : pas de /ID, pas de Producer)."""
        def u16(s):
            return "<" + ("feff" + str(s).encode("utf-16-be").hex()).upper() + ">"
        info = "<< /Title %s /Author %s" % (u16(self.titre), u16(self.auteur))
        if self.date is not None:
            d = self.date
            off = d.utcoffset() or datetime.timedelta(0)
            m = int(off.total_seconds() // 60)
            z = "Z" if m == 0 else "%s%02d'%02d'" % ("+" if m > 0 else "-", abs(m) // 60, abs(m) % 60)
            info += " /CreationDate (D:%s%s)" % (d.strftime("%Y%m%d%H%M%S"), z)
        info += " >>"
        n = len(self.pages)
        kids = " ".join("%d 0 R" % (8 + 2 * i) for i in range(n))
        police = lambda nom, t: ("<< /Type /Font /Subtype /Type1 /BaseFont /%s /Encoding /WinAnsiEncoding "
                                 "/FirstChar 32 /LastChar 255 /Widths [%s] >>" % (nom, " ".join(map(str, t))))
        objs = [  # numéros 1..6 : Catalog, Pages, F1, F2, Resources, Info
            "<< /Type /Catalog /Pages 2 0 R >>",
            "<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, n),
            police("Helvetica", _LARG_REG), police("Helvetica-Bold", _LARG_GRAS),
            "<< /Font << /F1 3 0 R /F2 4 0 R >> >>", info]
        objs = [o.encode("latin-1") for o in objs]
        for i, p in enumerate(self.pages):
            flux = zlib.compress("\n".join(p.ops).encode("latin-1"), 9)
            objs.append(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(flux) + flux + b"\nendstream")
            objs.append(("<< /Type /Page /Parent 2 0 R /MediaBox [0 0 %s %s] /Resources 5 0 R /Contents %d 0 R >>"
                         % (_n(A4[0]), _n(A4[1]), 7 + 2 * i)).encode())
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offs = []
        for i, o in enumerate(objs, 1):
            offs.append(len(out))
            out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
        x = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
        out += b"".join(b"%010d 00000 n \n" % o for o in offs)
        out += b"trailer\n<< /Size %d /Root 1 0 R /Info 6 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, x)
        return bytes(out)


if __name__ == "__main__":
    import re
    import subprocess
    # largeur : H 722 + u 556 + i 222 + s 500 = 2000 -> 20 pt à 10 pt (cf. AFM)
    assert abs(largeur("Huis", 10) - 20.0) < 1e-9
    assert abs(largeur("Huis", 10, True) - 21.67) < 1e-9
    # couper : mot très long coupé au caractère, jamais de ligne vide, \n respecté
    L = couper("A" * 100, 50, 10)
    assert len(L) > 1 and "".join(L) == "A" * 100 and all(largeur(x, 10) <= 50 for x in L)
    assert couper("", 100, 10) == [] and couper("\n \n", 100, 10) == []
    assert couper("un deux\ntrois", 1000, 10) == ["un deux", "trois"]
    assert couper("aa bb cc dd", largeur("aa bb", 10), 10) == ["aa bb", "cc dd"]
    # encodage
    assert _norm("éèàçœ€ « »\u202f\u2009").encode("cp1252") == b"\xe9\xe8\xe0\xe7\x9c\x80 \xab \xbb\xa0\xa0"
    assert _norm("ā\u0301\u4e2d\x00\x07") == "a?" and _norm("ﬁ") == "fi"
    # document de 2 pages
    d = Document("Devis (test)", "Huis", datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc))
    p1 = d.page()
    p1.filigrane("BROUILLON")
    p1.texte(50, 800, "Œuvre (a\\b)", 12, True)
    p1.texte(545, 700, "Total : 1\u202f234,56\u202f€", 10, align="d")
    p1.texte(300, 650, "centré", 9, align="c", couleur=(0.8, 0, 0))
    p1.ligne(50, 780, 545, 780)
    p1.rect(50, 500, 100, 50, fond=0.9, contour=0.2)
    p1.trace([(200, 500), (250, 550), (300, 500)], fond=0.5)
    d.page().texte(50, 800, "Page 2")
    b = d.octets()
    assert b == d.octets() and b.startswith(b"%PDF-1.4\n") and b"Producer" not in b
    sp = "/private/tmp/claude-501/-Users-macminim5pro64go-Documents/48d7cdbf-1778-414d-9e73-5e5fa42f0941/scratchpad/test.pdf"
    open(sp, "wb").write(b)
    # xref : offsets exacts, entrées de 20 octets
    x = int(re.search(rb"startxref\n(\d+)\n%%EOF\n$", b).group(1))
    assert b[x:x + 5] == b"xref\n"
    nb = int(re.match(rb"xref\n0 (\d+)\n", b[x:]).group(1))
    tab = b[x + len(b"xref\n0 %d\n" % nb):]
    for i in range(1, nb):
        e = tab[20 * i:20 * i + 20]
        assert len(e) == 20 and e.endswith(b" \n") and b[int(e[:10]):].startswith(b"%d 0 obj" % i)
    txt = subprocess.run(["/opt/homebrew/bin/pdftotext", sp, "-"], capture_output=True, text=True, check=True).stdout
    txt = txt.replace("\xa0", " ")
    assert "Total : 1 234,56 €" in txt and "Œuvre" in txt and "Page 2" in txt, txt
    print("OK", len(b), "octets")
