"""Gabarit PDF du devis (A4) : met en page les données figées, sans aucun calcul de montant.

Les montants sont des centimes déjà calculés ailleurs : ici on ne fait que les formater.
Tous les textes sont du texte brut (jamais interprétés). Donnée facultative absente : la ligne disparaît.
"""
from .pdfmini import A4, Document, couper, largeur

M = 42.0                      # marge
DROITE = A4[0] - M            # bord droit du contenu
W = DROITE - M                # largeur utile
HAUT = A4[1] - M              # haut du contenu
BAS = 64.0                    # bas du contenu (le pied de page occupe en dessous)
AC = (0.13, 0.22, 0.20)       # couleur d'accent sombre (filets, nom)
GRIS = 0.42                   # gris des libellés
T, LH = 8.5, 11.5             # texte courant, interligne

RETRACTATION = (
    "Contrat conclu à distance ou hors établissement : vous disposez de 14 jours pour vous rétracter sans motif "
    "(art. L. 221-18 du Code de la consommation), à compter du lendemain de la signature pour la prestation et du "
    "lendemain de la réception pour le matériel. En cas de signature à votre domicile, aucun paiement, même un "
    "acompte, ne peut être reçu avant l'expiration d'un délai de 7 jours (art. L. 221-10). Si vous demandez expressément que la prestation commence avant la fin "
    "du délai (case « Démarrage immédiat » ci-dessous), la part déjà exécutée reste due en cas de rétractation "
    "(art. L. 221-25). Formulaire de rétractation ci-dessous.")
# Demande expresse d'exécution avant la fin du délai : art. L. 221-25 (part exécutée due) et L. 221-28 1° (perte du
# droit une fois la prestation entièrement exécutée). Facultative ; ne touche pas au droit sur le matériel.
DEMARRAGE = (
    "Je demande expressément que la prestation commence avant la fin du délai de rétractation. Je reconnais que, "
    "si je me rétracte ensuite, je devrai payer la part de la prestation déjà exécutée (art. L. 221-25 du Code de la "
    "consommation), et que je perdrai mon droit de rétractation sur la prestation une fois celle-ci entièrement "
    "exécutée (art. L. 221-28). Ce choix est facultatif. Il ne concerne pas le matériel (Mac mini), que je peux "
    "renvoyer dans les 14 jours suivant sa réception.")
# Modèle officiel (annexe à l'art. R. 221-1) : (texte, champ à remplir ?)
MODELE = (
    ("Je/nous (*) vous notifie/notifions (*) par la présente ma/notre (*) rétractation du contrat portant sur la "
     "vente du bien (*)/pour la prestation de services (*) ci-dessous :", True),
    ("Commandé le (*)/reçu le (*) :", True),
    ("Nom du (des) consommateur(s) :", True),
    ("Adresse du (des) consommateur(s) :", True),
    ("Signature du (des) consommateur(s) (uniquement en cas de notification du présent formulaire sur papier) :", True),
    ("Date :", True),
    ("(*) Rayez la mention inutile.", False))


def g(v):
    """Texte propre ('' si absent) : ne renvoie jamais « None »."""
    return "" if v is None else str(v).strip()


def liste(v):
    return [t for t in (g(i) for i in (v or [])) if t]


def eur(c):
    """Centimes -> « 1 234,56 € » (espaces insécables ; moins typographique non encodable en cp1252 : tiret demi-cadratin)."""
    if c is None:
        return ""
    e, r = divmod(abs(int(c)), 100)
    return "%s%s,%02d €" % ("–" if c < 0 else "", f"{e:,}".replace(",", " "), r)


def date_fr(s):
    """AAAA-MM-JJ -> JJ/MM/AAAA (inchangé si le format est autre)."""
    p = g(s)[:10].split("-")
    return "/".join(reversed(p)) if len(p) == 3 else g(s)


def rendre(d, brouillon=False, filigrane=None):
    """filigrane : texte en diagonale sur chaque page (ex. « EXEMPLE ») ; brouillon l'impose."""
    filigrane = "BROUILLON : NON VALIDÉ" if brouillon else filigrane
    ent, cli, prj, cond = d.get("entreprise") or {}, d.get("client") or {}, d.get("projet") or {}, d.get("conditions") or {}
    nom_c, nom_l = g(ent.get("nom_commercial")), g(ent.get("nom"))
    ref = "BROUILLON" if brouillon else g(d.get("reference") or d.get("numero"))
    doc = Document("Devis brouillon" if brouillon else "Devis " + ref, "%s : %s" % (nom_c, nom_l), None)
    S = {"p": None, "y": 0.0, "tab": False}

    # ---------- utilitaires de page ----------
    def nouvelle():
        S["p"] = doc.page()
        if filigrane:
            S["p"].filigrane(filigrane, 38)   # appelé avant tout le reste : sous le contenu
        S["y"] = HAUT
        if S["tab"]:
            entete_tableau()

    def ensure(h):
        """Place restante pour h points ? Sinon nouvelle page (l'en-tête du tableau est répété)."""
        if S["y"] - h < BAS:
            nouvelle()

    def ligne_txt(x, s, taille=T, lh=LH, **kw):
        """Écrit une ligne à la position courante et descend d'un interligne."""
        S["p"].texte(x, S["y"] - lh + 3, s, taille, **kw)
        S["y"] -= lh

    def para(texte, x=M, w=W, taille=T, lh=LH, **kw):
        for l in couper(texte, w, taille, kw.get("gras", False)):
            ensure(lh)
            ligne_txt(x, l, taille, lh, **kw)

    def puces(items, taille=T):
        for it in items:
            ls = couper(it, W - 12, taille)
            ensure(len(ls) * LH)
            S["p"].texte(M + 2, S["y"] - LH + 3, "•", taille)
            for l in ls:
                ligne_txt(M + 12, l, taille)

    def titre(s):
        ensure(40)
        S["y"] -= 8
        ligne_txt(M, s.upper(), 9, 13, gras=True, couleur=AC)
        S["p"].ligne(M, S["y"] + 1, DROITE, S["y"] + 1, 0.6, AC)
        S["y"] -= 4

    def sec(titre_, texte=None, items=None):
        """Sous-section : intitulé en gras + paragraphe et/ou puces ; rien si vide."""
        texte, items = g(texte), liste(items)
        if not (texte or items):
            return
        ensure(LH * 2 + 8)
        S["y"] -= 4
        ligne_txt(M, titre_, gras=True)
        para(texte)
        puces(items)

    def kv(items, x, y0, wl, wv, taille=T, lh=LH, dessiner=True):
        """Paires libellé / valeur (valeur coupée) ; libellé sans valeur = ligne supprimée. Renvoie la hauteur."""
        h = 0
        for lib, val, gras in items:
            ls = couper(g(val), wv, taille, gras)
            if not ls:
                continue
            if dessiner:
                S["p"].texte(x, y0 - h - lh + 3, lib, taille, gris=GRIS)
                for k, l in enumerate(ls):
                    S["p"].texte(x + wl, y0 - h - (k + 1) * lh + 3, l, taille, gras)
            h += len(ls) * lh
        return h

    def cadre(h, fond=None, contour=0.7, trait=0.6):
        """Encadré qui ne se coupe pas : réserve h, dessine le rectangle, renvoie son haut."""
        ensure(h + 6)
        S["y"] -= 6
        top = S["y"]
        S["p"].rect(M, top - h, W, h, fond, contour, trait)
        S["y"] -= h
        return top

    # ---------- tableau ----------
    XQ, XP, XT = DROITE - 168, DROITE - 84, DROITE - 6
    WD = XQ - 40 - M - 6

    def entete_tableau():
        p = S["p"]
        p.rect(M, S["y"] - 16, W, 16, 0.93)
        p.texte(M + 6, S["y"] - 11, "Désignation", 8, True)
        for x, s in ((XQ, "Qté"), (XP, "Prix unitaire"), (XT, "Total")):
            p.texte(x, S["y"] - 11, s, 8, True, align="d")
        S["y"] -= 16

    # ================= 1. En-tête =================
    nouvelle()
    p, hx = S["p"], HAUT
    p.trace([(M, hx - 11), (M + 11, hx), (M + 22, hx - 11)], fond=AC)           # toit
    p.trace([(M + 4, hx - 12), (M + 4, hx - 22), (M + 18, hx - 22), (M + 18, hx - 12)], fond=AC)  # corps
    p.rect(M + 9, hx - 22, 4, 7, 1)                                              # porte
    p.texte(M + 30, hx - 19, nom_c, 20, True, couleur=AC)
    ident = [(nom_l, True)] + [(a, False) for a in liste(ent.get("adresse"))]
    ident += [(("SIRET " if k == "siret" else "") + g(ent.get(k)), False) for k in ("siret", "email", "telephone", "site") if g(ent.get(k))]
    for i, (s, gras) in enumerate(i for i in ident if i[0]):
        p.texte(DROITE, hx - 7 - i * 10.5, s, 8, gras, 0.25 if not gras else 0, "d")
    S["y"] = hx - max(26, len(ident) * 10.5 + 4) - 8
    p.ligne(M, S["y"], DROITE, S["y"], 1.0, AC)
    S["y"] -= 14
    p.texte(M, S["y"] - 22, "DEVIS", 28, True, couleur=AC)
    val = date_fr(d.get("valable_jusqu_au"))
    if val and d.get("validite_jours"):
        val += " (%s jours)" % d["validite_jours"]
    infos = [("N°", ref, True), ("Date d'émission", date_fr(d.get("emis_le")), False),
             ("Valable jusqu'au", val, False), ("Dossier", d.get("dossier"), False)]
    hi = kv(infos, DROITE - 235, S["y"], 95, 140, dessiner=True)
    S["y"] -= max(hi, 34) + 8

    # ================= 2. Client =================
    items = [("Client", cli.get("nom"), True), ("Chantier", cli.get("adresse_chantier"), False),
             ("E-mail", cli.get("email"), False), ("Téléphone", cli.get("telephone"), False)]
    h = kv(items, 0, 0, 62, W - 16 - 62, dessiner=False) + 12
    if h > 12:
        top = cadre(h)
        kv(items, M + 8, top - 6, 62, W - 16 - 62)
        S["y"] -= 4

    # ================= 3. Objet et projet =================
    if g(prj.get("objet")):
        titre("Objet")
        para(prj["objet"], taille=9.5, lh=13, gras=True)
        S["y"] -= 3
    app = [(g(a[0]), a[1]) for a in (prj.get("appareils") or []) if a and g(a[0]) and a[1] is not None]
    txt_app = " · ".join("%s %s" % a for a in app)
    if txt_app and prj.get("nb_appareils") is not None:
        txt_app += " (%s au total)" % prj["nb_appareils"]
    sm = prj.get("surface_m2")
    items = [("Surface", "%s m²" % g(sm).replace(".", ",") if g(sm) else "", False), ("Niveaux", prj.get("niveaux"), False),
             ("Logement", prj.get("type_logement"), False), ("Appareils", txt_app, False)]
    h = kv(items, 0, 0, 62, W - 62, dessiner=False)
    if h:
        ensure(h)
        kv(items, M, S["y"], 62, W - 62)
        S["y"] -= h
    sec("Prestation comprise", items=cond.get("perimetre"))

    # ================= 4. Tableau des lignes =================
    lignes = [l for l in (d.get("lignes") or []) if l]
    if lignes:
        titre("Détail")
        ensure(16 + 30)
        S["tab"] = True
        entete_tableau()
        for l in lignes:
            ls = couper(l.get("libelle"), WD, T) or [""]
            h = len(ls) * LH + 6
            ensure(h)
            y0, p = S["y"], S["p"]
            for k, s in enumerate(ls):
                p.texte(M + 6, y0 - 3 - (k + 1) * LH + 3, s, T)
            q = g(l.get("quantite")).replace(".", ",")
            for x, s in ((XQ, q), (XP, eur(l.get("prix_unitaire_centimes"))), (XT, eur(l.get("montant_centimes")))):
                p.texte(x, y0 - 3 - LH + 3, s, T, align="d")
            p.ligne(M, y0 - h, DROITE, y0 - h, 0.4, 0.8)
            S["y"] -= h
        S["tab"] = False
    # Totaux : un seul bloc, jamais coupé
    mention = g(ent.get("mention_tva"))
    ml = couper("Montants nets, " + mention, 330, 7.5) if mention else []
    tot = [("Sous-total", d.get("sous_total_centimes"), False)]
    if d.get("remises_centimes"):
        tot.append(("Remises", d.get("remises_centimes"), False))
    tot.append(("Total", d.get("total_centimes"), True))
    tot = [t for t in tot if t[1] is not None]
    if tot:
        ensure(sum(22 if t[2] else 14 for t in tot) + len(ml) * 9.5 + 14)
        S["y"] -= 6
        for lib, c, fort in tot:
            if fort:
                S["p"].ligne(DROITE - 200, S["y"] - 1, DROITE, S["y"] - 1, 0.8, AC)
                S["y"] -= 4
            lh = 18 if fort else 14
            S["p"].texte(DROITE - 200, S["y"] - lh + 4, lib, 12 if fort else T, fort, 0 if fort else GRIS)
            S["p"].texte(DROITE, S["y"] - lh + 4, eur(c), 12 if fort else T, fort, align="d")
            S["y"] -= lh
        for s in ml:
            S["p"].texte(DROITE, S["y"] - 8, s, 7.5, gris=GRIS, align="d")
            S["y"] -= 9.5
        S["y"] -= 6

    # ================= 5. Abonnement =================
    ab = d.get("abonnement")
    if ab and g(ab.get("libelle")):
        tt = "Option : abonnement mensuel, non compris dans le total ci-dessus"
        prix = eur(ab.get("mensuel_centimes"))
        lib = couper(ab["libelle"], W - 20, T, True)
        couv = couper(cond.get("abonnement_couvre"), W - 20, T)
        h = 10 + 13 + len(lib) * LH + (14 if prix else 0) + len(couv) * LH + 8
        top = cadre(h, 0.965, AC, 0.9)
        y0, p = top - 10, S["p"]
        p.texte(M + 10, y0 - 9, tt, T, True, couleur=AC)
        y0 -= 15
        for l in lib:
            p.texte(M + 10, y0 - 9, l, T, True)
            y0 -= LH
        if prix:
            p.texte(M + 10, y0 - 10, prix + " par mois", 10.5, True)
            y0 -= 14
        for l in couv:
            p.texte(M + 10, y0 - 9, l, T, gris=0.2)
            y0 -= LH
        S["y"] -= 4

    # ================= 6. Conditions =================
    titre("Conditions")
    pay = [("Acompte à la commande", d.get("acompte_centimes") if d.get("acompte_centimes") is not None else None, True),
           ("Solde à la mise en service", d.get("solde_centimes"), True)]
    pay = [(a, eur(c), b) for a, c, b in pay if c is not None]
    h = kv(pay, 0, 0, 150, 200, dessiner=False)
    if h:
        ensure(h)
        kv(pay, M, S["y"], 150, 200)
        S["y"] -= h
    sec("Paiement", cond.get("paiement"))
    sec("Calendrier", cond.get("calendrier"))
    sec("Hypothèses retenues", items=d.get("hypotheses"))
    sec("Exclusions", items=cond.get("exclusions"))
    sec("Limites", cond.get("limites"))
    sec("Garanties", items=cond.get("garanties"))
    sec("Droit de rétractation", RETRACTATION)
    med = ent.get("mediateur") or {}
    mt = ", ".join(t for t in (g(med.get("nom")), g(med.get("coordonnees"))) if t)
    if mt:
        sec("Médiation", "En cas de litige, vous pouvez recourir gratuitement au médiateur de la consommation : " + mt)
    sec("Assurance", ent.get("assurance"))

    # ================= 7. Bon pour accord =================
    phrase = couper("Retournez ce devis signé, ou répondez « bon pour accord » par e-mail.", W - 20, T)
    h = 10 + 15 + 22 + 56 + 8 + len(phrase) * LH + 10
    top = cadre(h, contour=AC, trait=0.9)
    p, y0 = S["p"], top - 10
    p.texte(M + 10, y0 - 10, "Bon pour accord", 10, True, couleur=AC)
    y0 -= 26
    p.texte(M + 10, y0 - 8, "Date :", T, gris=GRIS)
    p.ligne(M + 40, y0 - 10, M + 170, y0 - 10, 0.4, 0.5)
    p.texte(M + 190, y0 - 8, "Nom du signataire :", T, gris=GRIS)
    p.ligne(M + 270, y0 - 10, DROITE - 10, y0 - 10, 0.4, 0.5)
    y0 -= 22
    p.texte(M + 10, y0 - 12, "Signature :", T, gris=GRIS)
    p.rect(M + 70, y0 - 50, 240, 50, None, 0.6, 0.4)
    y0 -= 56
    for l in phrase:
        p.texte(M + 10, y0 - 9, l, T)
        y0 -= LH

    # ================= 7 bis. Démarrage immédiat (facultatif) =================
    texte_d = couper(DEMARRAGE, W - 38, T)
    h = 10 + 15 + len(texte_d) * LH + 8 + 22 + 8
    top = cadre(h, contour=0.55, trait=0.6)
    p, y0 = S["p"], top - 10
    p.texte(M + 10, y0 - 10, "Démarrage immédiat (facultatif)", 9, True)
    y0 -= 18
    p.rect(M + 10, y0 - 10, 9, 9, None, 0.2, 0.7)                                 # case à cocher
    for l in texte_d:
        p.texte(M + 28, y0 - 8, l, T)
        y0 -= LH
    y0 -= 12
    p.texte(M + 28, y0 - 8, "Date :", T, gris=GRIS)
    p.ligne(M + 58, y0 - 10, M + 170, y0 - 10, 0.4, 0.5)
    p.texte(M + 190, y0 - 8, "Signature :", T, gris=GRIS)
    p.ligne(M + 240, y0 - 10, DROITE - 10, y0 - 10, 0.4, 0.5)

    # ================= 8. Formulaire de rétractation =================
    dest = ", ".join(t for t in (nom_l, ", ".join(liste(ent.get("adresse"))), g(ent.get("email"))) if t)
    fs, fl = 7.5, 9.5
    blocs = [(couper("À l'attention de : " + dest, W - 16, fs), False)] + \
            [(couper(t, W - 16, fs), c) for t, c in MODELE]
    h = 8 + 13 + sum(len(ls) * fl + (10 if c else 3) for ls, c in blocs) + 6
    top = cadre(h, contour=0.55, trait=0.5)
    p, y0 = S["p"], top - 8
    p.texte(M + 8, y0 - 9, "Formulaire de rétractation", 8.5, True)
    y0 -= 13
    for ls, champ in blocs:
        for l in ls:
            p.texte(M + 8, y0 - 7, l, fs)
            y0 -= fl
        if champ:
            p.ligne(M + 8, y0 - 3, DROITE - 8, y0 - 3, 0.3, 0.6)
            y0 -= 10
        else:
            y0 -= 3

    # ================= 9. Pied de page de chaque page =================
    ident = " · ".join(t for t in (nom_c, nom_l, ", ".join(liste(ent.get("adresse"))),
                                    "SIRET " + g(ent.get("siret")) if g(ent.get("siret")) else "", mention) if t)
    n = len(doc.pages)
    for i, pg in enumerate(doc.pages, 1):
        droite = "Devis %s · page %d / %d" % (ref, i, n)
        pg.ligne(M, 52, DROITE, 52, 0.4, 0.7)
        pg.texte(DROITE, 42, droite, 7, True, 0.3, "d")
        for k, l in enumerate(couper(ident, W - largeur(droite, 7, True) - 14, 6.5)[:3]):
            pg.texte(M, 42 - k * 8, l, 6.5, gris=0.4)
    return doc.octets()
