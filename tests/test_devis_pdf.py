"""Devis PDF : parcours, montants, numérotation, garde-fous, poids, brouillon, métadonnées, hors-ligne, immutabilité.
Données synthétiques uniquement, dossiers temporaires, aucun réseau."""
import datetime
import glob
import hashlib
import html as htmlmod
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from huisadmin import base, compta, devis, devis_pdf, panel
from tests import test_agent_comptable as tac
from tests.test_panel import ORIGINE

PDFTOTEXT, PDFINFO = "/opt/homebrew/bin/pdftotext", "/opt/homebrew/bin/pdfinfo"
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXEMPLE = os.path.join(RACINE, "config", "entreprise.exemple.yaml")
ANNEE = datetime.datetime.now(compta.PARIS).year
AUJOURDHUI = datetime.datetime.now(compta.PARIS).date()


def entreprise_dict():
    with open(EXEMPLE, encoding="utf-8") as f:
        return json.loads("".join(l for l in f if not l.lstrip().startswith("#")))


def ecrire_json(chemin, d):
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(d, f)
    return chemin


def norm(t):
    """Espaces insécables et tiret demi-cadratin ramenés à l'ASCII, espaces collapsés."""
    t = t.replace(" ", " ").replace(" ", " ").replace(" ", " ").replace("–", "-")
    return re.sub(r"\s+", " ", t)


def texte_brut(octets):
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(octets)
        f.flush()
        return subprocess.run([PDFTOTEXT, "-layout", f.name, "-"], capture_output=True, check=True).stdout.decode()


def info_pdf(octets):
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(octets)
        f.flush()
        return subprocess.run([PDFINFO, f.name], capture_output=True, check=True).stdout.decode()


class Capte:
    """Enveloppe WSGI : met de côté les corps PDF (binaires) pour que Client.req ne les décode pas."""

    def __init__(self, app):
        self.app, self.pdf = app, None

    def __call__(self, environ, sr):
        res = {}
        corps = b"".join(self.app(environ, lambda s, h, *a: (res.update(h=dict(h)), sr(s, h, *a))[1]))
        if res["h"].get("Content-Type") == "application/pdf":
            self.pdf = corps
            return []
        return [corps]


def synth(n=3, libelle_len=0, nom="Client Fictif", telephone="06 00 00 00 00", abonnement=True, remise=0,
          entreprise=None):
    """(f, job, resultat, lignes) synthétiques pour donnees()."""
    lignes = []
    for i in range(1, n + 1):
        lib = f"Ligne {i} "
        mots = iter("alpha bravo charlie delta echo foxtrot".split() * 40)
        while len(lib) < libelle_len:
            lib += next(mots) + " "
        lib = lib.strip()[:max(libelle_len, 8)] if libelle_len else lib.strip()
        q, pu = (i % 3) + 1, 1000 + 37 * i
        lignes.append({"libelle": lib, "quantite": q, "prix_unitaire_centimes": pu, "montant_centimes": q * pu})
    if remise:
        lignes.append({"libelle": "Remise commerciale", "quantite": 1, "prix_unitaire_centimes": -remise,
                       "montant_centimes": -remise})
    chiffrage = {"acompte_centimes": 30000, "hypotheses": []}
    if abonnement:
        chiffrage.update(abonnement_mensuel_centimes=1990, abonnement_libelle="Abonnement Huis")
    f = {"id": "00000000000000aa", "email": "client@example.com", "adresse": "2 rue Fictive, 00000 Nulle-Part",
         "expediteur": {"nom": nom, "email": "client@example.com", "telephone": telephone},
         "equipements_existants": [], "surface_m2": 80, "niveaux": 1}
    ent = devis_pdf.charger_entreprise(entreprise or EXEMPLE)
    return f, {"job": "job-test"}, {"chiffrage": chiffrage, "grille_version": "test"}, lignes, ent


def rendre(**kw):
    f, job, r, lignes, ent = synth(**kw)
    d = devis_pdf.donnees(f, job, r, lignes, ent, AUJOURDHUI)
    d.update(numero=f"DEV-{ANNEE}-0001", version=1, reference=f"DEV-{ANNEE}-0001")
    return d, devis_pdf.pdf(d)


class DevisPdf(tac.AgentComptable):
    def setUp(self):
        super().setUp()
        self.ent = shutil.copy(EXEMPLE, f"{self.dir}/entreprise.yaml")
        p = mock.patch.dict(os.environ, {"HUIS_ENTREPRISE": self.ent})
        p.start()
        self.addCleanup(p.stop)
        self.app = panel.Panel(f"{self.dir}/data", f"{self.dir}/p.sqlite", f"{self.dir}/web.env", f"{self.dir}/fiches",
                               ORIGINE, compta_inbox=self.inbox, compta_outbox=self.outbox,
                               clients=f"{self.dir}/clients")
        self.c = self.connecte(decalage=1)  # le code courant a servi dans le setUp parent (anti-rejeu)
        self.capte = self.c.app = Capte(self.app)

    # --- aides -------------------------------------------------------------------------------------------------
    def valider(self, cid=None, lignes=None):
        cid = cid or self.id
        self.id, avant = cid, self.id
        try:
            self.statut("pret_pour_devis")
            self.envoyer()
            self.travailler()
            if lignes:
                lignes()
            return self.c.req("POST", f"/client/{cid}/devis/valider", {"csrf": self.c.csrf(f"/client/{cid}")})
        finally:
            self.id = avant

    def generer(self, cid=None, csrf=None):
        cid = cid or self.id
        return self.c.req("POST", f"/client/{cid}/devis/pdf",
                          {"csrf": csrf or self.c.csrf(f"/client/{cid}")})

    def pdf_get(self, chemin):
        self.capte.pdf = None
        st, h, _, corps = self.c.req("GET", chemin)
        return st, h, self.capte.pdf, corps

    def dossier(self, cid=None):
        (d,) = glob.glob(f"{self.dir}/clients/{cid or self.id}-*")
        return d

    def fichiers_devis(self, cid=None):
        d = glob.glob(f"{self.dir}/clients/{cid or self.id}-*/devis")
        return sorted(n for n in os.listdir(d[0]) if n.startswith("DEV-")) if d else []  # hors fichiers de jobs

    def nommer(self, nom):
        chemin = f"{self.dir}/data/demandes/{self.id}.json"
        d = json.load(open(chemin))
        d["analyse"]["structure"]["expediteur"]["nom"] = nom
        ecrire_json(chemin, d)

    def lignes_valides(self, cid=None):
        return self.app.devis_courant(cid or self.id)["lignes"]

    def refs(self):
        return [r["reference"] for r in self.con.execute("SELECT reference FROM devis_pdf ORDER BY reference")]

    def compteur(self):
        return [tuple(r) for r in self.con.execute("SELECT annee, dernier FROM compteurs")]

    def pdf_courant(self, ref=f"DEV-{ANNEE}-0001", cid=None):
        st, h, octets, _ = self.pdf_get(f"/client/{cid or self.id}/devis/{ref}.pdf")
        self.assertEqual(st, 200)
        return octets

    # --- 1. parcours -------------------------------------------------------------------------------------------
    def test_01_parcours(self):
        self.valider()
        st, h, _, _ = self.generer()
        self.assertEqual((st, h["Location"]), (303, f"/client/{self.id}#devis-pdf"))
        ref = f"DEV-{ANNEE}-0001"
        self.assertEqual(base.decision(self.con, self.id)["statut"], "devis_genere")
        self.assertEqual(self.fichiers_devis(), [ref + ".json", ref + ".pdf"])
        chemin_pdf = glob.glob(f"{self.dir}/clients/{self.id}-*/devis/{ref}.pdf")[0]
        octets = open(chemin_pdf, "rb").read()
        sha = hashlib.sha256(octets).hexdigest()
        ligne = self.con.execute("SELECT * FROM devis_pdf").fetchall()
        self.assertEqual(len(ligne), 1)
        l = ligne[0]
        self.assertEqual((l["reference"], l["numero"], l["version"], l["id"], l["sha256"], l["taille"]),
                         (ref, ref, 1, self.id, sha, len(octets)))
        donnees = json.load(open(chemin_pdf[:-4] + ".json"))
        self.assertEqual(l["contenu_sha256"], devis_pdf.empreinte_contenu(donnees))
        # index.json : le PDF y est inscrit avec la bonne empreinte
        index = open(f"{self.dossier()}/index.json").read()
        idx = json.loads(index)
        entrees = [e for e in idx["fichiers"] if e["chemin"].endswith(ref + ".pdf")]
        self.assertEqual(len(entrees), 1, index[:500])
        self.assertEqual(entrees[0]["sha256"], sha)
        self.assertIn("devis_pdf_genere", self.actions())
        # téléchargement
        st, h, recu, _ = self.pdf_get(f"/client/{self.id}/devis/{ref}.pdf")
        self.assertEqual((st, h["Content-Type"]), (200, "application/pdf"))
        self.assertEqual(recu, octets)
        self.assertRegex(h["Content-Disposition"], rf'^attachment; filename="Devis-{ref}-Claire\.pdf"$')
        st, h, _, _ = self.pdf_get(f"/client/{self.id}/devis/{ref}.pdf?apercu=1")
        self.assertEqual(st, 200)
        self.assertTrue(h["Content-Disposition"].startswith("inline;"), h["Content-Disposition"])
        self.assertIn("devis_pdf_telecharge", self.actions())
        self.assertIn('id="devis-pdf"', self.page())

    def test_01b_nom_dangereux_nettoye(self):
        self.nommer('Cl"aire/../é<x>\r\nX-Evil: 1;')
        self.valider()
        self.generer()
        ref = f"DEV-{ANNEE}-0001"
        st, h, _, _ = self.pdf_get(f"/client/{self.id}/devis/{ref}.pdf")
        self.assertEqual(st, 200)
        self.assertRegex(h["Content-Disposition"], r'^attachment; filename="Devis-DEV-\d{4}-0001-[A-Za-z0-9._-]+\.pdf"$')
        self.assertNotIn("X-Evil", h)

    # --- 2. montants -------------------------------------------------------------------------------------------
    @unittest.skipUnless(os.path.exists(PDFTOTEXT), "pdftotext absent")
    def test_02_montants_au_centime(self):
        self.valider()
        self.generer()
        lignes = self.lignes_valides()
        octets = self.pdf_courant()
        t = norm(texte_brut(octets))
        d = json.load(open(glob.glob(f"{self.dir}/clients/{self.id}-*/devis/DEV-*.json")[0]))
        attendus = {"total": d["total_centimes"], "acompte": d["acompte_centimes"], "solde": d["solde_centimes"]}
        for i, l in enumerate(lignes):
            attendus[f"ligne {i} pu"] = l["prix_unitaire_centimes"]
            attendus[f"ligne {i} montant"] = l["montant_centimes"]
        for nom, c in attendus.items():
            self.assertIn(norm(devis.euros(c)), t, nom)
        self.assertEqual(d["total_centimes"], sum(l["montant_centimes"] for l in lignes))
        e = AUJOURDHUI
        for mot in (f"DEV-{ANNEE}-0001", e.strftime("%d/%m/%Y"), "page 1 /", entreprise_dict()["mention_tva"],
                    "Bon pour accord", "Formulaire de rétractation", "14 jours",
                    "Démarrage immédiat (facultatif)", "art. L. 221-28"):
            self.assertIn(norm(mot), t, mot)
        self.assertIsNone(re.search(r"\b(None|undefined|null)\b", t))

    # --- 3. versions -------------------------------------------------------------------------------------------
    def test_03_regeneration_et_versions(self):
        self.valider()
        self.generer()
        ref1 = f"DEV-{ANNEE}-0001"
        v1 = self.pdf_courant(ref1)
        sha1 = self.con.execute("SELECT sha256, contenu_sha256 FROM devis_pdf").fetchone()
        st, _, _, corps = self.generer()
        self.assertEqual(st, 200)
        self.assertIn("déjà à jour", htmlmod.unescape(corps))
        self.assertEqual(self.refs(), [ref1])
        self.assertEqual(self.compteur(), [(ANNEE, 1)])
        # modification des lignes puis revalidation
        self.statut("devis_suggere")
        html = self.page()
        lib = re.findall(r'name="l_libelle" value="([^"]*)"', html)
        qte = re.findall(r'name="l_quantite" value="([^"]*)"', html)
        pu = re.findall(r'name="l_prix" value="([^"]*)"', html)
        pu[0] = "321,00"
        csrf = self.c.csrf(f"/client/{self.id}")
        self.assertEqual(self.c.req("POST", f"/client/{self.id}/devis/modifier",
                                    {"csrf": csrf, "l_libelle": lib, "l_quantite": qte, "l_prix": pu})[0], 303)
        self.assertEqual(self.c.req("POST", f"/client/{self.id}/devis/valider", {"csrf": csrf})[0], 303)
        self.assertEqual(self.generer()[0], 303)
        self.assertEqual(self.refs(), [ref1, ref1 + "-v2"])
        self.assertEqual(self.compteur(), [(ANNEE, 1)], "même numéro, nouvelle version")
        self.assertEqual(self.pdf_courant(ref1), v1, "l'ancienne version est inchangée")
        self.assertEqual(self.con.execute("SELECT sha256, contenu_sha256 FROM devis_pdf WHERE reference=?",
                                          (ref1,)).fetchone()[:], tuple(sha1))
        v2 = self.pdf_courant(ref1 + "-v2")
        self.assertNotEqual(v2, v1)
        self.assertEqual(self.fichiers_devis(), sorted([ref1 + ".json", ref1 + ".pdf", ref1 + "-v2.json",
                                                        ref1 + "-v2.pdf"]))

    # --- 4. numérotation ---------------------------------------------------------------------------------------
    def test_04_deux_clients(self):
        self.valider()
        self.generer()
        self.valider(self.ids[1])
        self.generer(self.ids[1])
        self.assertEqual(self.refs(), [f"DEV-{ANNEE}-0001", f"DEV-{ANNEE}-0002"])
        self.assertEqual(self.con.execute("SELECT id FROM devis_pdf WHERE reference LIKE '%0002'").fetchone()[0],
                         self.ids[1])

    def test_04b_numeros_concurrents(self):
        chemin, nums, erreurs = f"{self.dir}/p.sqlite", [], []
        barriere = threading.Barrier(2)

        def fil():
            try:
                con = base.ouvrir(chemin)
                barriere.wait(5)
                con.execute("BEGIN IMMEDIATE")
                n = base.nouveau_numero(con, 2031)
                time.sleep(0.2)
                con.execute("COMMIT")
                nums.append(n)
                con.close()
            except Exception as e:  # noqa: BLE001
                erreurs.append(repr(e))

        fils = [threading.Thread(target=fil) for _ in range(2)]
        [t.start() for t in fils]
        [t.join(15) for t in fils]
        self.assertEqual(erreurs, [])
        self.assertEqual(sorted(nums), ["DEV-2031-0001", "DEV-2031-0002"])

    def test_04c_echec_sans_numero_consomme(self):
        self.valider()
        e = entreprise_dict()
        e["siret"] = ""
        ecrire_json(self.ent, e)
        st, _, _, corps = self.generer()
        self.assertEqual(st, 200)
        self.assertIn("SIRET", htmlmod.unescape(corps))
        self.assertEqual(self.refs(), [])
        self.assertEqual(self.compteur(), [])
        self.assertEqual(self.fichiers_devis(), [])
        self.assertIn("devis_pdf_refuse", self.actions())
        # échec après attribution du numéro : transaction annulée, numéro rendu, rien d'écrit
        shutil.copy(EXEMPLE, self.ent)
        with mock.patch.object(devis_pdf, "pdf", side_effect=devis_pdf.ErreurDevis("panne de rendu")):
            self.assertIn("panne de rendu", htmlmod.unescape(self.generer()[3]))
        self.assertEqual((self.refs(), self.compteur(), self.fichiers_devis()), ([], [], []))
        self.assertEqual(self.generer()[0], 303)
        self.assertEqual(self.refs(), [f"DEV-{ANNEE}-0001"])
        self.assertEqual(self.fichiers_devis(), [f"DEV-{ANNEE}-0001.json", f"DEV-{ANNEE}-0001.pdf"])

    # --- 5. champs légaux --------------------------------------------------------------------------------------
    def test_05_champs_legaux(self):
        cas = [("nom", "", "nom de l'entrepreneur"), ("adresse", [], "adresse professionnelle"),
               ("siret", "123", "SIRET"), ("siret", "", "SIRET"), ("mention_tva", "", "mention de TVA"),
               ("mediateur", {"nom": "", "coordonnees": ""}, "médiateur"),
               ("mediateur", {"nom": "X", "coordonnees": ""}, "coordonnées du médiateur")]
        for cle, val, attendu in cas:
            with self.subTest(cle=cle, val=val):
                e = entreprise_dict()
                e[cle] = val
                with self.assertRaises(devis_pdf.ErreurDevis) as cm:
                    devis_pdf.charger_entreprise(ecrire_json(f"{self.dir}/e.json", e))
                self.assertIn(attendu, str(cm.exception))
        with self.assertRaises(devis_pdf.ErreurDevis) as cm:
            devis_pdf.charger_entreprise(f"{self.dir}/absent.yaml")
        self.assertIn("absente", str(cm.exception))
        self.assertIsInstance(devis_pdf.charger_entreprise(EXEMPLE)["conditions"], dict)

    # --- 6. donnees() ------------------------------------------------------------------------------------------
    def test_06_garde_fous_donnees(self):
        f, job, r, lignes, ent = synth()
        d = devis_pdf.donnees(f, job, r, lignes, ent, AUJOURDHUI)
        d["total_centimes"] += 1
        with self.assertRaises(devis_pdf.ErreurDevis):
            devis_pdf.verifier(d)
        lignes[0]["montant_centimes"] += 1
        with self.assertRaises(devis_pdf.ErreurDevis) as cm:
            devis_pdf.donnees(f, job, r, lignes, ent, AUJOURDHUI)
        self.assertIn("quantité", str(cm.exception))
        with self.assertRaises(devis_pdf.ErreurDevis):
            devis_pdf.donnees(f, job, r, [], ent, AUJOURDHUI)

    def test_06b_remise_negative(self):
        f, job, r, lignes, ent = synth(remise=5000)
        d = devis_pdf.donnees(f, job, r, lignes, ent, AUJOURDHUI)
        self.assertEqual(d["remises_centimes"], -5000)
        self.assertEqual(d["sous_total_centimes"] + d["remises_centimes"], d["total_centimes"])
        self.assertEqual(d["acompte_centimes"] + d["solde_centimes"], d["total_centimes"])
        if os.path.exists(PDFTOTEXT):
            t = norm(texte_brut(devis_pdf.pdf(d)))
            self.assertIn(norm(devis.euros(-5000)), t)

    @unittest.skipUnless(os.path.exists(PDFTOTEXT), "pdftotext absent")
    def test_06c_champs_facultatifs_absents(self):
        _, pdf_ab = rendre()
        t = norm(texte_brut(pdf_ab))
        self.assertIn("Option : abonnement", t)
        self.assertIn("Téléphone", t)
        _, pdf_sans = rendre(abonnement=False, telephone=None)
        t = norm(texte_brut(pdf_sans))
        self.assertNotIn("Option : abonnement", t)
        self.assertNotIn("1 990", t)
        self.assertNotIn("Téléphone", t)
        self.assertIsNone(re.search(r"\b(None|undefined|null)\b", t))

    @unittest.skipUnless(os.path.exists(PDFTOTEXT), "pdftotext absent")
    def test_06d_nom_tres_long(self):
        nom = ("Jean " * 30).strip()
        self.assertEqual(len(nom), 149)
        _, octets = rendre(nom=nom)
        t = norm(texte_brut(octets))
        self.assertIn("Jean Jean Jean Jean", t)
        self.assertLessEqual(len(texte_brut(octets).split("\f")) - 1, 3)

    @unittest.skipUnless(os.path.exists(PDFTOTEXT), "pdftotext absent")
    def test_06e_nom_hostile(self):
        nom = "<script>alert(1)</script> http://evil.example"
        _, octets = rendre(nom=nom)
        t = norm(texte_brut(octets))
        self.assertIn(nom, t)
        self.assertNotIn(b"/URI", octets)  # aucun lien actif
        # même nom dans le panel : la page l'échappe
        self.nommer(nom)
        self.valider()
        self.generer()
        html = self.page()
        self.assertNotIn("<script>alert(1)", html)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        st, h, _, _ = self.pdf_get(f"/client/{self.id}/devis/DEV-{ANNEE}-0001.pdf")
        self.assertRegex(h["Content-Disposition"], r'^attachment; filename="[A-Za-z0-9._ -]+"$|filename="Devis-[\w.-]+\.pdf"')

    # --- 7. poids ----------------------------------------------------------------------------------------------
    @unittest.skipUnless(os.path.exists(PDFTOTEXT), "pdftotext absent")
    def test_07_poids_et_60_lignes(self):
        _, p1 = rendre(n=1)
        d, p60 = rendre(n=60, libelle_len=190)
        print(f"\n[poids] 1 ligne = {len(p1)} o ; 60 lignes = {len(p60)} o")
        self.assertLess(len(p1), 100 * 1024)
        self.assertLess(len(p60), 250 * 1024)
        brut = texte_brut(p60)
        pages = [p for p in brut.split("\f") if p.strip()]
        t = norm(brut)
        for i in range(1, 61):
            self.assertEqual(len(re.findall(rf"\bLigne {i}\b", t)), 1, f"Ligne {i}")
        annonce = {int(x) for x in re.findall(r"page \d+ / (\d+)", t)}
        self.assertEqual(annonce, {len(pages)})
        self.assertEqual([int(x) for x in re.findall(r"page (\d+) /", t)], list(range(1, len(pages) + 1)))

    @unittest.skipUnless(os.path.exists(PDFTOTEXT), "pdftotext absent")
    def test_07b_plafond_panel_60_lignes(self):
        """Parcours complet avec le maximum de lignes du formulaire : le plafond du panel ne doit pas refuser."""
        def beaucoup():
            html = self.page()
            lib = re.findall(r'name="l_libelle" value="([^"]*)"', html)
            qte = re.findall(r'name="l_quantite" value="([^"]*)"', html)
            pu = re.findall(r'name="l_prix" value="([^"]*)"', html)
            while len(lib) < 60:
                lib.append(f"Ligne {len(lib)} " + "mot " * 40)
                qte.append("1")
                pu.append("10,00")
            self.c.req("POST", f"/client/{self.id}/devis/modifier",
                       {"csrf": self.c.csrf(f"/client/{self.id}"), "l_libelle": lib, "l_quantite": qte, "l_prix": pu})
        self.valider(lignes=beaucoup)
        st, _, _, corps = self.generer()
        self.assertEqual(st, 303, htmlmod.unescape(corps)[:300] if st == 200 else "")
        print(f"[poids] panel 60 lignes = {len(self.pdf_courant())} o")

    # --- 8. brouillon ------------------------------------------------------------------------------------------
    @unittest.skipUnless(os.path.exists(PDFTOTEXT), "pdftotext absent")
    def test_08_brouillon(self):
        self.statut("pret_pour_devis")
        self.envoyer()
        self.travailler()
        self.page()  # la page synchronise le résultat
        self.assertEqual(base.decision(self.con, self.id)["statut"], "devis_suggere")
        st, h, octets, _ = self.pdf_get(f"/client/{self.id}/devis/apercu.pdf")
        self.assertEqual(st, 200)
        self.assertTrue(h["Content-Disposition"].startswith("inline;"))
        self.assertIn("BROUILLON", texte_brut(octets))
        self.assertEqual(self.fichiers_devis(), [])
        self.assertEqual((self.refs(), self.compteur()), ([], []))

    # --- 9. métadonnées ----------------------------------------------------------------------------------------
    @unittest.skipUnless(os.path.exists(PDFINFO), "pdfinfo absent")
    def test_09_metadonnees(self):
        self.valider()
        self.generer()
        octets = self.pdf_courant()
        info = info_pdf(octets)
        self.assertRegex(info, rf"(?m)^Title:\s+Devis DEV-{ANNEE}-0001")
        self.assertRegex(info, r"(?m)^Author:\s+Huis")
        interdits = [self.dir, os.path.realpath(self.dir), "gemma", "llama"]
        h = socket.gethostname()
        interdits += [h, h.split(".")[0]] if len(h.split(".")[0]) >= 4 else []
        bas = octets.lower()
        for mot in interdits:
            self.assertNotIn(mot.lower().encode(), bas, mot)

    # --- 10. hors-ligne ----------------------------------------------------------------------------------------
    def test_10_aucun_reseau(self):
        self.valider()
        interdit = OSError("réseau interdit")
        with mock.patch.object(socket.socket, "connect", side_effect=interdit), \
                mock.patch.object(socket, "create_connection", side_effect=interdit), \
                mock.patch.object(socket, "getaddrinfo", side_effect=interdit):
            rendre(n=5)
            self.assertEqual(self.generer()[0], 303)
        self.assertEqual(self.refs(), [f"DEV-{ANNEE}-0001"])

    # --- 11. immutabilité --------------------------------------------------------------------------------------
    def test_11_immutabilite(self):
        self.valider()
        self.generer()
        ref = f"DEV-{ANNEE}-0001"
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE devis_pdf SET taille=1")
        chemin = glob.glob(f"{self.dir}/clients/{self.id}-*/devis/{ref}.pdf")[0]
        with open(chemin, "ab") as f:
            f.write(b"\n% falsifie")
        st, _, _, _ = self.pdf_get(f"/client/{self.id}/devis/{ref}.pdf")
        self.assertEqual(st, 409)

    # --- 12. accès ---------------------------------------------------------------------------------------------
    def test_12_acces(self):
        self.valider()
        anonyme = self.client()
        self.assertEqual(anonyme.req("POST", f"/client/{self.id}/devis/pdf", {"csrf": "x"})[0], 403)
        self.assertEqual(self.generer(csrf="faux")[0], 403)
        self.assertEqual((self.refs(), self.compteur(), self.fichiers_devis()), ([], [], []))
        self.generer()
        st, h, _, _ = anonyme.req("GET", f"/client/{self.id}/devis/DEV-{ANNEE}-0001.pdf")
        self.assertEqual((st, h["Location"]), (303, "/connexion"))

    # --- 14. suppression du dossier ------------------------------------------------------------------------------
    def test_14_suppression_efface_le_dossier_client(self):
        self.valider()
        self.generer()
        self.assertTrue(glob.glob(f"{self.dir}/clients/{self.id}-*"))
        self.app.envois = f"{self.dir}/envois"
        os.makedirs(self.app.envois, exist_ok=True)
        csrf = self.c.csrf(f"/client/{self.id}")
        self.assertEqual(self.c.req("POST", f"/client/{self.id}/supprimer", {"csrf": csrf, "action": "supprimer"})[0], 303)
        self.assertEqual(glob.glob(f"{self.dir}/clients/{self.id}-*"), [])
        self.assertEqual(self.refs(), [])
        self.assertEqual(self.compteur(), [(ANNEE, 1)], "numéro consommé, jamais réattribué")
        self.assertTrue(any(n.endswith("-suppression.json") for n in os.listdir(self.app.envois)))

    # --- 13. comptabilité --------------------------------------------------------------------------------------
    def test_13_comptabilite(self):
        self.valider()
        for _ in range(2):
            st, _, _, corps = self.c.req("GET", "/comptabilite")
            self.assertEqual(st, 200)
            self.assertIn("Devis PDF générés / envoyés", corps)
            self.generer()


# Les tests hérités de AgentComptable tournent dans leur propre module.
for _n in [n for n in dir(tac.AgentComptable) if n.startswith("test_") and n not in DevisPdf.__dict__]:
    setattr(DevisPdf, _n, None)

if __name__ == "__main__":
    unittest.main()
