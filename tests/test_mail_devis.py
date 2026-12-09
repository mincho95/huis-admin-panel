"""Mail d'envoi du devis : message MIME, contrôle avant envoi, ingestion (faux SMTP LOCAL en TLS), panel de bout en bout.
Données synthétiques (example.com / example.org), dossiers temporaires, AUCUN mail réel, AUCUN réseau extérieur :
seul un faux serveur SMTP sur 127.0.0.1 est contacté ; l'IMAP (copier_dans_envoyes) est toujours mocké."""
import datetime
import email
import email.policy
import glob
import hashlib
import json
import os
import re
import shutil
import smtplib
import socket
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from email.message import EmailMessage
from unittest import mock

from huisadmin import base, comptes, cycle, mail_devis, reponse
from huisadmin.mail_devis import ErreurMail, construire, verifier
from tests import test_devis_pdf as tdp

DEST = "client@example.com"
EXP = "contact@exemple.fr"
PDF = b"%PDF-1.4\n" + b"synthetique \xe9\xe8\n" * 50 + b"%%EOF\n"
OBJET = "Devis DEV-2026-0001 : domotique é à ü, 1 200,50 €"
TEXTE = "Bonjour Zoé,\n\nTotal : 1 200,50 € TTC.\n\n- Acompte : 360 €\n- Solde : 840,50 €\n\nÀ bientôt, Hélène"


def mail(**kw):
    a = dict(objet=OBJET, texte=TEXTE, pdf=PDF, nom_pdf="Devis-DEV-2026-0001-Zoe.pdf", destinataire=DEST,
             expediteur=EXP, nom_expediteur="Huis", reponse_a=None)
    a.update(kw)
    return construire(a["objet"], a["texte"], a["pdf"], a["nom_pdf"], a["destinataire"], a["expediteur"],
                      a["nom_expediteur"], a["reponse_a"])


def fabriquer(pdfs=(PDF,), to=DEST, de=EXP, msgid="<test@exemple.fr>", extra=()):
    """Mail construit à la main (pour fabriquer des mails non conformes)."""
    m = EmailMessage(policy=email.policy.SMTP)
    m["From"], m["To"], m["Subject"], m["Message-ID"] = de, to, "Sujet", msgid
    for k, v in extra:
        m[k] = v
    m.set_content("texte")
    m.add_alternative("<p>texte</p>", subtype="html")
    for p in pdfs:
        m.add_attachment(p, maintype="application", subtype="pdf", filename="d.pdf")
    return m.as_bytes()


def parse(octets):
    return email.message_from_bytes(octets, policy=email.policy.default)


# --- 1 à 4 : mail_devis (pur) -----------------------------------------------------------------------------------
class Construction(unittest.TestCase):
    def test_structure_et_en_tetes(self):
        o = mail(reponse_a="reponse@example.org")
        m = parse(o)
        self.assertEqual(m.get_content_type(), "multipart/mixed")
        alt, pj = list(m.iter_parts())
        self.assertEqual(alt.get_content_type(), "multipart/alternative")
        self.assertEqual([p.get_content_type() for p in alt.iter_parts()], ["text/plain", "text/html"])
        self.assertEqual(pj.get_content_type(), "application/pdf")
        self.assertEqual(pj.get_filename(), "Devis-DEV-2026-0001-Zoe.pdf")
        self.assertEqual(pj.get_content(), PDF)
        self.assertEqual(len([p for p in m.walk() if p.get_content_type() == "application/pdf"]), 1)
        self.assertEqual(m["To"], DEST)
        self.assertEqual(m["Reply-To"], "reponse@example.org")
        self.assertIn(EXP, m["From"])
        self.assertRegex(m["Message-ID"], r"^<[^<>@\s]+@huishome\.fr>$")
        self.assertIsNone(m["Cc"])
        self.assertIsNone(m["Bcc"])
        self.assertLess(len(o), mail_devis.TAILLE_MAX)

    def test_reply_to_par_defaut_et_crlf(self):
        o = mail()
        self.assertEqual(parse(o)["Reply-To"], EXP)
        self.assertIsNone(re.search(rb"(?<!\r)\n", o), "fin de ligne autre que CRLF")

    def test_accents_euro_relus_a_l_identique(self):
        m = parse(mail())
        self.assertEqual(m["Subject"], OBJET)
        self.assertEqual(m.get_body(("plain",)).get_content().replace("\r\n", "\n"), TEXTE + "\n")
        self.assertIn("1 200,50 €", m.get_body(("html",)).get_content())

    def test_trop_lourd(self):
        with self.assertRaises(ErreurMail):
            mail(pdf=b"%PDF-1.4\n" + os.urandom(mail_devis.TAILLE_MAX))

    def test_injection_objet(self):
        for o in ("a\rBcc: x@example.org", "a\nBcc: x@example.org", "a\x00b", "a b", "a b", "a\x85b",
                  "a\x7fb", "a\tb", "", "   ", "x" * (mail_devis.OBJET_MAX + 1)):
            with self.subTest(objet=repr(o)), self.assertRaises(ErreurMail):
                mail(objet=o)

    def test_destinataires_refuses(self):
        for d in ("", None, "   ", "a@example.com, b@example.org", "a@example.com,b@example.org",
                  "a@example.com b@example.org", "a@exemple.fr", "A@HUISHOME.FR", "pas-une-adresse",
                  "<a@example.com>", "a@example.com\r\nBcc: b@example.org"):
            with self.subTest(dest=d), self.assertRaises(ErreurMail):
                mail(destinataire=d)
            self.assertFalse(mail_devis.adresse_valide(d))
        self.assertTrue(mail_devis.adresse_valide("a.b+c@example.org"))

    def test_expediteur_invalide(self):
        for e in ("", None, "x y@example.com"):
            with self.subTest(e=e), self.assertRaises(ErreurMail):
                mail(expediteur=e)

    def test_texte_vide_ou_trop_long(self):
        for t in ("", "  \n ", "x" * (mail_devis.TEXTE_MAX + 1)):
            with self.assertRaises(ErreurMail):
                mail(texte=t)

    def test_nettoyage(self):
        self.assertEqual(mail_devis.nettoyer_objet("  a   b  "), "a b")
        self.assertEqual(mail_devis.nettoyer_texte("a\r\nb\rc\x00\x07d"), "a\nb\ncd")

    def test_defauts(self):
        d = {"reference": "DEV-2026-0001", "projet": {"objet": "Domotique", "surface_m2": 80},
             "entreprise": {"nom": "Camille Exemple EI", "nom_commercial": "Huis", "email": EXP, "telephone": "", "site": ""},
             "client": {"nom": "Zoé", "email": DEST}, "total_centimes": 120050, "acompte_centimes": 36000,
             "solde_centimes": 84050, "valable_jusqu_au": "2026-12-31"}
        self.assertEqual(mail_devis.objet_defaut(d), "Devis DEV-2026-0001 : Domotique")
        t = mail_devis.texte_defaut(d)
        self.assertIn("Bonjour Zoé,", t)
        self.assertIn("31/12/2026", t)
        self.assertIn("Camille Exemple\n", t)
        mail(objet=mail_devis.objet_defaut(d), texte=t)


class Html(unittest.TestCase):
    def test_echappe_et_sans_ressource_distante(self):
        t = ('Bonjour <script>alert(1)</script>\n\n<img src=http://evil.example.com/p.gif> '
             'a & b "c" http://example.org/x\n\n- <b>x</b>\n- y')
        h = parse(mail(texte=t)).get_body(("html",)).get_content()
        bas = h.lower()
        # aucune vraie balise dangereuse (le texte « http://… » reste du texte inerte, non cliquable)
        self.assertIsNone(re.search(r"<(script|img|a|b|iframe|link|object|embed|style)\b|href=|<[^>]*src=", bas), bas)
        for attendu in ("&lt;script&gt;", "&amp;", "&quot;c&quot;", "&lt;img", "<li>&lt;b&gt;x&lt;/b&gt;</li>"):
            self.assertIn(attendu, h)
        self.assertEqual(len(re.findall(r"<li>", h)), 2)


class Verification(unittest.TestCase):
    def v(self, o, d=DEST, e=EXP):
        return verifier(o, d, e)

    def test_ok(self):
        self.assertEqual(self.v(mail()), [])
        self.assertEqual(self.v(mail(), d=DEST.upper()), [])
        self.assertEqual(self.v(fabriquer()), [])

    def test_destinataire_expediteur(self):
        o = mail()
        self.assertTrue(self.v(o, d="autre@example.org"))
        self.assertTrue(self.v(o, d=None))
        self.assertTrue(self.v(o, d=""))
        self.assertTrue(self.v(o, e="autre@exemple.fr"))
        self.assertTrue(self.v(fabriquer(to="a@example.com, b@example.org"), d="a@example.com"))

    def test_en_tetes(self):
        o = mail()
        for h in (b"Bcc: x@example.org\r\n", b"Cc: x@example.org\r\n", b"Subject: doublon\r\n", b"To: x@example.org\r\n",
                  b"X-Divers: 1\r\n"):
            with self.subTest(h=h):
                self.assertTrue(self.v(h + o))
        self.assertTrue(self.v(fabriquer(extra=[("Bcc", "x@example.org")])))
        self.assertTrue(self.v(fabriquer(extra=[("Cc", "x@example.org")])))

    def test_pieces(self):
        self.assertTrue(self.v(fabriquer(pdfs=(PDF, PDF))))
        self.assertTrue(self.v(fabriquer(pdfs=())))
        self.assertTrue(self.v(fabriquer(pdfs=(b"GIF89a....",))))

    def test_message_id_etranger(self):
        self.assertTrue(self.v(fabriquer(msgid="<x@example.com>")))
        self.assertTrue(self.v(fabriquer(msgid="<x@exemple.fr.example.com>")))

    def test_illisible_et_lourd(self):
        for o in (b"", b"\xff\xfe\x00garbage", b"pas un mail"):
            self.assertTrue(self.v(o), o)
        self.assertEqual(self.v(b"x" * (mail_devis.TAILLE_MAX + 1)), ["mail trop lourd"])


# --- 5 à 9 : ingestion (cycle.envoyer_devis) --------------------------------------------------------------------
class FauxSmtp:
    """Serveur SMTP LOCAL minimal en TLS implicite (127.0.0.1, port éphémère). mode : « ok », « data554 »."""

    def __init__(self, cert, cle, mode="ok"):
        self.mode, self.envois, self.connexions, self.logins = mode, [], 0, []
        self.ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.ctx.load_cert_chain(cert, cle)
        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.sock.settimeout(0.2)
        self.port = self.sock.getsockname()[1]
        self.fin = False
        self.t = threading.Thread(target=self.boucle, daemon=True)
        self.t.start()

    def arreter(self):
        self.fin = True
        self.t.join(5)
        self.sock.close()

    def boucle(self):
        while not self.fin:
            try:
                brut, _ = self.sock.accept()
            except OSError:
                continue
            self.connexions += 1
            try:
                brut.settimeout(10)
                with self.ctx.wrap_socket(brut, server_side=True) as s:
                    self.dialogue(s)
            except (OSError, ssl.SSLError):
                pass

    def dialogue(self, s):
        f = s.makefile("rb")
        ecrire = lambda t: s.sendall(t.encode() + b"\r\n")
        env = {"de": None, "a": [], "data": None}
        ecrire("220 localhost faux serveur de test")
        while True:
            l = f.readline()
            if not l:
                return
            cmd = l.decode(errors="replace").rstrip("\r\n")
            u = cmd.upper()
            if u.startswith("EHLO") or u.startswith("HELO"):
                ecrire("250-localhost\r\n250 AUTH PLAIN LOGIN")
            elif u.startswith("AUTH PLAIN"):
                self.logins.append("plain")
                ecrire("235 ok")
            elif u.startswith("AUTH LOGIN"):
                ecrire("334 VXNlcm5hbWU6")
                f.readline()
                ecrire("334 UGFzc3dvcmQ6")
                f.readline()
                self.logins.append("login")
                ecrire("235 ok")
            elif u.startswith("MAIL FROM:"):
                env["de"] = re.search(r"<([^>]*)>", cmd)[1]
                ecrire("250 ok")
            elif u.startswith("RCPT TO:"):
                env["a"].append(re.search(r"<([^>]*)>", cmd)[1])
                ecrire("250 ok")
            elif u == "DATA":
                if self.mode == "data554":
                    ecrire("554 refuse-par-le-faux-serveur-detail-secret")
                    continue
                ecrire("354 go")
                lignes = []
                while True:
                    l = f.readline()
                    if l == b".\r\n" or not l:
                        break
                    lignes.append(l[1:] if l.startswith(b"..") else l)
                env["data"] = b"".join(lignes)
                self.envois.append(dict(env))
                env = {"de": None, "a": [], "data": None}
                ecrire("250 queued")
            elif u == "RSET":
                env = {"de": None, "a": [], "data": None}
                ecrire("250 ok")
            elif u == "QUIT":
                ecrire("221 bye")
                return
            else:
                ecrire("250 ok")


def certificat(dossier):
    if not shutil.which("openssl"):
        raise unittest.SkipTest("openssl absent")
    cert, cle = f"{dossier}/c.pem", f"{dossier}/k.pem"
    base_cmd = ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost", "-days", "1",
                "-keyout", cle, "-out", cert]
    try:
        subprocess.run(base_cmd + ["-addext", "subjectAltName=DNS:localhost"], check=True, capture_output=True)
    except subprocess.CalledProcessError:
        subprocess.run(base_cmd, check=True, capture_output=True)
    return cert, cle


class Ingestion(unittest.TestCase):
    ID = "00000000000000a1"
    CLIENT = "reponse@example.org"  # Reply-To de la demande : prioritaire sur « de » pour le destinataire

    @classmethod
    def setUpClass(cls):
        cls.certdir = tempfile.mkdtemp(prefix="huis-cert-")
        cls.addClassCleanup(shutil.rmtree, cls.certdir, True)
        cls.cert, cls.cle = certificat(cls.certdir)

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="huis-cycle-")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.data, self.envois = f"{self.dossier}/data", f"{self.dossier}/envois"
        os.makedirs(f"{self.data}/demandes")
        os.makedirs(self.envois)
        with open(f"{self.data}/demandes/{self.ID}.json", "w") as f:
            json.dump({"id": self.ID, "brut": {"de": {"email": "expediteur@example.com"},
                                                "repondre_a": {"email": self.CLIENT}, "sujet": "x", "texte": "x"}}, f)
        self.env = f"{self.dossier}/env"
        self.ecrire_env()
        for p in (mock.patch.object(cycle, "DATA", self.data), mock.patch.object(cycle, "ENV", self.env),
                  mock.patch.object(cycle, "ENVOIS", self.envois)):
            p.start()
            self.addCleanup(p.stop)
        self.copie = mock.patch.object(cycle, "copier_dans_envoyes", return_value=True).start()
        self.imap = mock.patch("imaplib.IMAP4_SSL", side_effect=AssertionError("IMAP interdit")).start()
        self.addCleanup(mock.patch.stopall)
        self.smtp_ssl = mock.patch("smtplib.SMTP_SSL", side_effect=AssertionError("SMTP interdit")).start()
        self.reseau = mock.patch("socket.create_connection", side_effect=AssertionError("réseau interdit")).start()
        self.nom = f"{self.ID}-1700000000-devis.eml"
        self.eml = mail(destinataire=self.CLIENT)
        self.deposer(self.eml)

    def ecrire_env(self, **plus):
        e = {"IMAP_HOST": "localhost", "IMAP_USER": EXP, "IMAP_PASSWORD": "mdp-de-test", **plus}
        with open(self.env, "w") as f:
            f.write("".join(f"{k}={v}\n" for k, v in e.items()))

    def deposer(self, octets):
        with open(f"{self.envois}/{self.nom}", "wb") as f:
            f.write(octets)

    def resultat(self):
        with open(f"{self.data}/envois/{self.nom}.json") as f:
            return json.load(f)

    def aucune_connexion(self):
        self.smtp_ssl.assert_not_called()
        self.reseau.assert_not_called()
        self.imap.assert_not_called()
        self.copie.assert_not_called()

    # 5. envoi désactivé
    def test_envoi_desactive(self):
        for plus in ({}, {"ENVOI_MAIL_ACTIF": "false"}, {"ENVOI_MAIL_ACTIF": ""}):
            with self.subTest(plus=plus):
                self.ecrire_env(**plus)
                shutil.rmtree(f"{self.data}/envois", True)
                cycle.envoyer_devis()
                r = self.resultat()
                self.assertEqual(r["statut"], "echec")
                self.assertIn("ENVOI_MAIL_ACTIF", r["erreur"])
                self.aucune_connexion()

    # 8. quota
    def test_quota(self):
        self.ecrire_env(ENVOI_MAIL_ACTIF="true")
        r = cycle._envoyer_devis_un(self.nom, cycle.lire_env(self.env), cycle.MAX_ENVOIS_24H)
        self.assertEqual(r["statut"], "echec")
        self.assertIn("limite", r["erreur"])
        os.makedirs(f"{self.data}/envois")
        for i in range(cycle.MAX_ENVOIS_24H):
            open(f"{self.data}/envois/autre{i}.json", "w").close()
        cycle.envoyer_devis()
        self.assertIn("limite", self.resultat()["erreur"])
        self.aucune_connexion()

    # 9. .eml falsifié
    def test_eml_falsifie(self):
        self.ecrire_env(ENVOI_MAIL_ACTIF="true")
        faux = {"destinataire": self.eml.replace(self.CLIENT.encode(), b"pirate@example.net"),
                "bcc": b"Bcc: pirate@example.net\r\n" + self.eml,
                "to_de": self.eml.replace(self.CLIENT.encode(), b"expediteur@example.com"),
                "tronque": self.eml[:100], "sans_pdf": fabriquer(pdfs=(), to=self.CLIENT)}
        for nom, octets in faux.items():
            with self.subTest(nom):
                shutil.rmtree(f"{self.data}/envois", True)
                self.deposer(octets)
                cycle.envoyer_devis()
                r = self.resultat()
                self.assertEqual(r["statut"], "echec")
                self.assertTrue(r["erreur"].startswith("mail refusé"), r["erreur"])
                self.assertEqual(r["eml_sha256"], hashlib.sha256(octets).hexdigest())
                self.aucune_connexion()

    def test_demande_ou_devis_illisible(self):
        self.ecrire_env(ENVOI_MAIL_ACTIF="true")
        os.remove(f"{self.data}/demandes/{self.ID}.json")
        cycle.envoyer_devis()
        self.assertEqual(self.resultat()["statut"], "echec")
        self.aucune_connexion()

    # 6 et 7. faux serveur SMTP local
    def serveur(self, mode="ok"):
        s = FauxSmtp(self.cert, self.cle, mode)
        self.addCleanup(s.arreter)
        ctx = ssl.create_default_context(cafile=self.cert)  # nom d'hôte vérifié, confiance = certificat de test
        ctx.verify_flags &= ~ssl.VERIFY_X509_STRICT
        mock.patch.object(cycle, "_ssl", return_value=ctx).start()
        mock.patch("socket.create_connection", socket.create_connection.__wrapped__
                   if hasattr(socket.create_connection, "__wrapped__") else self._vraie_connexion).start()
        mock.patch("smtplib.SMTP_SSL", self._vrai_smtp).start()
        self.ecrire_env(ENVOI_MAIL_ACTIF="true", SMTP_HOST="localhost", SMTP_PORT=str(s.port))
        return s

    _vraie_connexion = staticmethod(socket.create_connection)
    _vrai_smtp = smtplib.SMTP_SSL

    def test_envoi_ok(self):
        # Les références aux vraies fonctions ont été prises à l'import, avant les patchs de setUp.
        s = self.serveur()
        cycle.envoyer_devis()
        r = self.resultat()
        self.assertEqual((r["statut"], r["destinataire"], r["erreur"]), ("envoye", self.CLIENT, None))
        self.assertEqual(r["eml_sha256"], hashlib.sha256(self.eml).hexdigest())
        self.assertTrue(r["copie_envoyes"])
        self.assertEqual(len(s.envois), 1)
        e = s.envois[0]
        self.assertEqual((e["de"], e["a"]), (EXP, [self.CLIENT]))
        attendu = self.eml if self.eml.endswith(b"\r\n") else self.eml + b"\r\n"
        self.assertEqual(e["data"], attendu)
        self.assertEqual(len(s.logins), 1)
        self.copie.assert_called_once()
        self.assertEqual(self.copie.call_args[0][1], self.eml)

    def test_echec_serveur_sans_nouvelle_tentative(self):
        s = self.serveur("data554")
        cycle.envoyer_devis()
        r = self.resultat()
        self.assertEqual(r["statut"], "echec")
        self.assertEqual(r["erreur"], "envoi impossible (SMTPDataError)")
        for secret in ("554", "faux-serveur", "detail-secret"):
            self.assertNotIn(secret, json.dumps(r))
        self.assertEqual(s.envois, [])
        self.copie.assert_not_called()
        n, brut = s.connexions, open(f"{self.data}/envois/{self.nom}.json").read()
        cycle.envoyer_devis()
        self.assertEqual((s.connexions, open(f"{self.data}/envois/{self.nom}.json").read()), (n, brut))

    def test_connexion_refusee(self):
        with socket.socket() as t:  # port libre puis fermé : connexion refusée sur 127.0.0.1
            t.bind(("127.0.0.1", 0))
            port = t.getsockname()[1]
        mock.patch("socket.create_connection", self._vraie_connexion).start()
        mock.patch("smtplib.SMTP_SSL", self._vrai_smtp).start()
        self.ecrire_env(ENVOI_MAIL_ACTIF="true", SMTP_HOST="127.0.0.1", SMTP_PORT=str(port))
        cycle.envoyer_devis()
        r = self.resultat()
        self.assertEqual((r["statut"], r["erreur"]), ("echec", "envoi impossible (ConnectionRefusedError)"))
        self.copie.assert_not_called()
        before = open(f"{self.data}/envois/{self.nom}.json").read()
        cycle.envoyer_devis()
        self.assertEqual(open(f"{self.data}/envois/{self.nom}.json").read(), before)


# --- 10. panel de bout en bout ----------------------------------------------------------------------------------
class Capte(tdp.Capte):
    """Comme Capte (PDF mis de côté) ; garde aussi les octets bruts de la dernière réponse (.eml)."""

    def __call__(self, environ, sr):
        res = {}
        corps = b"".join(self.app(environ, lambda s, h, *a: (res.update(h=dict(h)), sr(s, h, *a))[1]))
        self.brut = corps
        if res["h"].get("Content-Type") == "application/pdf":
            self.pdf = corps
            return []
        return [corps]


class MailDevis(tdp.DevisPdf):
    def setUp(self):
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("ENVOI_MAIL_ACTIF", "ENVOI_MAIL_SIMULATION"):
            os.environ.pop(k, None)
        super().setUp()
        self.capte = self.c.app = Capte(self.app)
        self.envois = f"{self.dir}/envois"
        os.makedirs(self.envois)
        self.ref = f"DEV-{tdp.ANNEE}-0001"
        with open(f"{self.dir}/data/demandes/{self.id}.json") as f:
            self.dest = reponse.destinataire(json.load(f))
        self.assertTrue(mail_devis.adresse_valide(self.dest))
        mock.patch("smtplib.SMTP_SSL", side_effect=AssertionError("SMTP interdit")).start()
        mock.patch("socket.create_connection", side_effect=AssertionError("réseau interdit")).start()
        self.addCleanup(mock.patch.stopall)

    # aides
    def reglage(self, **kw):
        for k, v in kw.items():
            comptes.ecrire_env(f"{self.dir}/web.env", k, v)

    def poster(self, action, c=None, **form):
        c = c or self.c
        return c.req("POST", f"/client/{self.id}/devis/{self.ref}/{action}",
                     {"csrf": c.csrf(f"/client/{self.id}"), **form})

    def prepare(self):
        self.valider()
        self.assertEqual(self.generer()[0], 303)
        self.assertEqual(self.poster("mail")[0], 303)

    def statut_dossier(self):
        return base.decision(self.con, self.id)["statut"]

    def lignes_mail(self):
        return self.con.execute("SELECT * FROM mails_devis ORDER BY n").fetchall()

    def depots(self):
        return sorted(n for n in os.listdir(self.envois) if n.endswith("-devis.eml"))

    def mails(self, ext):
        return glob.glob(f"{self.dossier()}/mails/*{ext}")

    def aucun_depot(self):
        self.assertEqual(os.listdir(self.envois), [])
        self.assertEqual(self.mails(".eml") + self.mails(".json"), [])

    def test_01_preparer_modifier_eml(self):
        self.prepare()
        self.assertEqual(self.statut_dossier(), "mail_prepare")
        (l,) = self.lignes_mail()
        self.assertEqual((l["etat"], l["reference"]), ("brouillon", self.ref))
        self.assertIn(self.ref, l["objet"])
        self.assertIn("Bonjour", l["texte"])
        # brouillon modifié
        st, h, _, _ = self.poster("mail", objet="Votre devis é € modifié", texte="Bonjour,\n\nVoici le devis : 99 €.")
        self.assertEqual((st, h["Location"]), (303, f"/client/{self.id}#devis-pdf"))
        (l,) = self.lignes_mail()
        self.assertEqual((l["objet"], l["etat"]), ("Votre devis é € modifié", "brouillon"))
        # objet invalide : refusé, brouillon inchangé
        self.assertIn("Mail non enregistré", self.poster("mail", objet="a\r\nBcc: x@example.org")[3])
        self.assertEqual(self.lignes_mail()[0]["objet"], "Votre devis é € modifié")
        # .eml
        st, h, _, _ = self.c.req("GET", f"/client/{self.id}/devis/{self.ref}/mail.eml")
        self.assertEqual(st, 200)
        eml = self.capte.brut
        self.assertEqual(verifier(eml, self.dest, "contact@exemple.fr"), [])
        m = parse(eml)
        self.assertEqual(m["Subject"], "Votre devis é € modifié")
        self.assertIn("99 €", m.get_body(("plain",)).get_content())
        self.assertEqual(m["To"], self.dest)
        pj = next(m.iter_attachments())
        self.assertEqual(pj.get_content(), self.pdf_courant(self.ref))
        self.assertIn("mail_eml_telecharge", self.actions())

    def test_02_envoi_desactive(self):
        self.prepare()
        st, _, _, corps = self.poster("envoyer")
        self.assertEqual(st, 200)
        self.assertIn("Envoi direct désactiv", corps)
        self.aucun_depot()
        self.assertEqual(self.statut_dossier(), "mail_prepare")
        self.assertEqual(self.lignes_mail()[0]["etat"], "brouillon")
        # ENVOI_MAIL_ACTIF seul sans boîte d'envoi configurée : toujours désactivé
        self.reglage(ENVOI_MAIL_ACTIF="true")
        self.app.envois = None
        self.assertEqual(self.poster("envoyer")[0], 200)
        self.aucun_depot()

    def test_03_simulation(self):
        self.prepare()
        self.reglage(ENVOI_MAIL_SIMULATION="true", ENVOI_MAIL_ACTIF="true")  # la simulation l'emporte
        self.app.envois = self.envois
        st, h, _, _ = self.poster("envoyer")
        self.assertEqual(st, 303)
        self.assertEqual(self.statut_dossier(), "devis_envoye")
        self.assertEqual(os.listdir(self.envois), [])
        (eml,), (js,) = self.mails(".eml"), self.mails(".json")
        meta = json.load(open(js))
        self.assertEqual((meta["mode"], meta["destinataire"]), ("simulation", self.dest))
        octets = open(eml, "rb").read()
        self.assertEqual(meta["eml_sha256"], hashlib.sha256(octets).hexdigest())
        self.assertEqual(verifier(octets, self.dest, "contact@exemple.fr"), [])
        (l,) = self.lignes_mail()
        self.assertEqual((l["etat"], l["mode"]), ("envoye", "simulation"))
        # second envoi : refusé, rien de plus
        st, _, _, corps = self.poster("envoyer")
        self.assertEqual(st, 200)
        self.assertEqual((len(self.mails(".eml")), len(self.lignes_mail())), (1, 1))
        # plus de modification du mail une fois envoyé
        self.assertIn("plus modifiable", self.poster("mail", objet="autre")[3])
        self.assertEqual(self.lignes_mail()[0]["objet"], l["objet"])

    def deposer_actif(self):
        self.reglage(ENVOI_MAIL_ACTIF="true")
        self.app.envois = self.envois
        self.assertEqual(self.poster("envoyer")[0], 303)

    def test_04_actif_succes(self):
        self.prepare()
        self.deposer_actif()
        (nom,) = self.depots()
        self.assertRegex(nom, rf"^{self.id}-\d{{10}}-devis\.eml$")
        (l,) = self.lignes_mail()
        self.assertEqual((l["etat"], l["mode"], l["fichier"]), ("en_cours", "smtp", nom))
        eml = open(f"{self.envois}/{nom}", "rb").read()
        self.assertEqual(l["eml_sha256"], hashlib.sha256(eml).hexdigest())
        self.assertEqual(verifier(eml, self.dest, "contact@exemple.fr"), [])
        self.assertEqual(self.statut_dossier(), "mail_prepare")
        # double clic : aucun second dépôt
        self.assertEqual(self.poster("envoyer")[0], 200)
        self.assertEqual(self.depots(), [nom])
        self.assertEqual(len(self.lignes_mail()), 1)
        self.assertEqual(self.mails(".eml"), [])
        # résultat de l'ingestion
        os.makedirs(f"{self.dir}/data/envois", exist_ok=True)
        tdp.ecrire_json(f"{self.dir}/data/envois/{nom}.json", {
            "statut": "envoye", "eml_sha256": l["eml_sha256"], "destinataire": self.dest,
            "envoye_le": "2026-01-02T03:04:05+01:00", "copie_envoyes": True})
        self.assertIn(self.ref, self.page())
        (l,) = self.lignes_mail()
        self.assertEqual((l["etat"], l["envoye_le"]), ("envoye", "2026-01-02T03:04:05+01:00"))
        self.assertEqual(self.statut_dossier(), "devis_envoye")
        (archive,), (js,) = self.mails(".eml"), self.mails(".json")
        self.assertEqual(open(archive, "rb").read(), eml)
        self.assertEqual(json.load(open(js))["mode"], "smtp")
        self.assertEqual(self.poster("envoyer")[0], 200)  # déjà envoyé : rien de plus
        self.assertEqual(self.depots(), [nom])

    def test_05_actif_resultat_echec_puis_nouveau_clic(self):
        self.prepare()
        self.deposer_actif()
        (nom,) = self.depots()
        os.makedirs(f"{self.dir}/data/envois", exist_ok=True)
        tdp.ecrire_json(f"{self.dir}/data/envois/{nom}.json", {
            "statut": "echec", "erreur": "envoi impossible (SMTPDataError)", "eml_sha256": self.lignes_mail()[0]["eml_sha256"]})
        self.page()
        (l,) = self.lignes_mail()
        self.assertEqual((l["etat"], l["erreur"]), ("echec", "envoi impossible (SMTPDataError)"))
        self.assertEqual(self.statut_dossier(), "echec_envoi")
        self.page()  # rechargement : toujours aucune nouvelle tentative
        self.assertEqual(self.depots(), [nom])
        self.assertEqual(self.mails(".eml"), [])
        # un nouveau clic redépose (nom horodaté à la seconde : on attend la seconde suivante)
        time.sleep(1.1)
        self.assertEqual(self.poster("envoyer")[0], 303)
        self.assertEqual(len(self.depots()), 2)
        (l,) = self.lignes_mail()
        self.assertEqual(l["etat"], "en_cours")
        self.assertNotEqual(l["fichier"], nom)

    def test_06_resultat_avec_empreinte_differente_est_un_echec(self):
        self.prepare()
        self.deposer_actif()
        (nom,) = self.depots()
        os.makedirs(f"{self.dir}/data/envois", exist_ok=True)
        tdp.ecrire_json(f"{self.dir}/data/envois/{nom}.json", {"statut": "envoye", "eml_sha256": "0" * 64})
        self.page()
        self.assertEqual(self.lignes_mail()[0]["etat"], "echec")
        self.assertEqual(self.statut_dossier(), "echec_envoi")
        self.assertEqual(self.mails(".eml"), [])

    def test_07_marquer_envoye(self):
        self.prepare()
        futur = (tdp.AUJOURDHUI + datetime.timedelta(days=2)).isoformat()
        for mauvais in ("", "pas-une-date", futur, "2019-12-31"):
            self.assertEqual(self.poster("marquer-envoye", envoye_le=mauvais)[0], 200, mauvais)
        self.assertEqual(self.lignes_mail()[0]["etat"], "brouillon")
        self.assertEqual(self.statut_dossier(), "mail_prepare")
        jour = tdp.AUJOURDHUI.isoformat()
        self.assertEqual(self.poster("marquer-envoye", envoye_le=jour)[0], 303)
        (l,) = self.lignes_mail()
        self.assertEqual((l["etat"], l["mode"], l["envoye_le"]), ("envoye", "manuel", jour))
        self.assertEqual(self.statut_dossier(), "devis_envoye")
        self.assertEqual(json.load(open(self.mails(".json")[0]))["mode"], "manuel")
        self.assertEqual(self.mails(".eml"), [])
        self.assertEqual(self.poster("marquer-envoye", envoye_le=jour)[0], 200)  # déjà marqué
        self.assertEqual(len(self.lignes_mail()), 1)
        self.assertEqual(os.listdir(self.envois), [])

    def test_08_acces_anonyme_et_csrf(self):
        self.prepare()
        self.reglage(ENVOI_MAIL_ACTIF="true")
        self.app.envois = self.envois
        anonyme = self.client()
        anonyme.app = self.capte
        base_url = f"/client/{self.id}/devis/{self.ref}"
        for action in ("mail", "envoyer", "marquer-envoye"):
            self.assertEqual(anonyme.req("POST", f"{base_url}/{action}", {"csrf": "x", "envoye_le": "2026-01-01"})[0], 403)
            self.assertEqual(self.c.req("POST", f"{base_url}/{action}", {"csrf": "faux", "envoye_le": "2026-01-01"})[0], 403)
        st, h, _, _ = anonyme.req("GET", f"{base_url}/mail.eml")
        self.assertEqual((st, h["Location"]), (303, "/connexion"))
        self.aucun_depot()
        (l,) = self.lignes_mail()
        self.assertEqual(l["etat"], "brouillon")
        self.assertEqual(self.statut_dossier(), "mail_prepare")


# Les tests hérités (AgentComptable, DevisPdf) tournent dans leur propre module.
for _n in [n for n in dir(MailDevis) if n.startswith("test_") and n not in MailDevis.__dict__]:
    setattr(MailDevis, _n, None)

if __name__ == "__main__":
    unittest.main()
