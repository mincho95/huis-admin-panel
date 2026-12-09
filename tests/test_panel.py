"""Panel : authentification, limitation, CSRF, en-têtes, XSS, IP Cloudflare, vérification manuelle, fiches."""
import io
import json
import os
import re
import secrets
import tempfile
import time
import unittest
import urllib.parse
from unittest import mock
from wsgiref.util import setup_testing_defaults

from bench.mails import MAILS
from huisadmin import base, comptes, cycle, panel
from tests.test_fiche import SORTIES, brute_llm, demande

ORIGINE = "https://admin.exemple.fr"
MDP = "mot-de-passe-de-test-123"


class Client:
    """Navigateur minimal : garde les cookies, appelle l'application WSGI directement."""

    def __init__(self, app, ip="127.0.0.1"):
        self.app, self.ip, self.cookies = app, ip, {}

    def req(self, methode, chemin, form=None, en_tetes=None, corps=None):
        e = {"REQUEST_METHOD": methode, "PATH_INFO": chemin.split("?")[0], "REMOTE_ADDR": self.ip,
             "QUERY_STRING": chemin.partition("?")[2]}
        setup_testing_defaults(e)
        if corps is None and form is not None:
            corps = urllib.parse.urlencode(form, doseq=True).encode()
        if corps is not None:
            e.update(CONTENT_TYPE="application/x-www-form-urlencoded", CONTENT_LENGTH=str(len(corps)))
            e["wsgi.input"] = io.BytesIO(corps)
        if self.cookies:
            e["HTTP_COOKIE"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        e.update(en_tetes or {})
        res = {}
        corps_rep = b"".join(self.app(e, lambda s, h: res.update(statut=s, h=h)))
        for k, v in res["h"]:
            if k == "Set-Cookie":
                nom, val = v.split(";")[0].split("=", 1)
                if "Max-Age=0" in v:
                    self.cookies.pop(nom, None)
                else:
                    self.cookies[nom] = val
        return int(res["statut"][:3]), dict(res["h"]), [v for k, v in res["h"] if k == "Set-Cookie"], corps_rep.decode()

    def csrf(self, chemin):
        return re.search(r'name="csrf" value="([^"]+)"', self.req("GET", chemin)[3]).group(1)

    def connexion(self, login="admin", mdp=MDP, code=None, **en_tetes):
        jeton = self.csrf("/connexion")
        return self.req("POST", "/connexion", {"csrf": jeton, "login": login, "mot_de_passe": mdp,
                                               "code": code or self.code()}, en_tetes)

    def code(self, decalage=0):
        return comptes.code_totp(self.secret, int(time.time() // 30) + decalage)


class Panel(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="huis-panel-")
        os.makedirs(f"{self.dir}/data/demandes")
        self.ids = []
        for i in (0, 5, 23):  # formulaire, formulaire, injection
            d = demande(i, MAILS[i], brute_llm(SORTIES[MAILS[i]["id"]]))
            self.ids.append(d["id"])
            with open(f"{self.dir}/data/demandes/{d['id']}.json", "w") as fd:
                json.dump(d, fd)
        # Demande piégée pour le test XSS
        d = demande(1, MAILS[1], brute_llm(SORTIES[MAILS[1]["id"]]))
        d["id"] = "00000000000000ff"
        d["brut"]["texte"] += '\n<script>alert("x")</script><img src=x onerror=alert(1)>'
        d["analyse"]["structure"]["resume"] = '<script>alert("resume")</script>'
        with open(f"{self.dir}/data/demandes/{d['id']}.json", "w") as fd:
            json.dump(d, fd)
        self.secret = comptes.base64.b32encode(secrets.token_bytes(20)).decode()
        env = f"{self.dir}/web.env"
        comptes.ecrire_env(env, "SESSION_KEY", secrets.token_urlsafe(48))
        comptes.ecrire_env(env, "TOTP_ADMIN", self.secret)
        con = base.ouvrir(f"{self.dir}/p.sqlite")
        base.creer_compte(con, "admin", comptes.HACHEUR.hash(MDP))
        self.con = con
        cycle.rattacher_tous(f"{self.dir}/data")  # index des clients, comme le fait l'ingestion
        self.app = panel.Panel(f"{self.dir}/data", f"{self.dir}/p.sqlite", env, f"{self.dir}/fiches", ORIGINE)

    def client(self, ip="127.0.0.1"):
        c = Client(self.app, ip)
        c.secret = self.secret
        return c

    def connecte(self, decalage=0):
        c = self.client()
        self.assertEqual(c.connexion(code=c.code(decalage))[0], 303)
        return c

    def test_acces_sans_session(self):
        c = self.client()
        st, h, _, _ = c.req("GET", "/")
        self.assertEqual((st, h["Location"]), (303, "/connexion"))
        self.assertEqual(c.req("GET", f"/client/{self.ids[0]}")[0], 303)
        self.assertEqual(c.req("GET", f"/client/{self.ids[0]}/export.json")[0], 303)
        self.assertEqual(c.req("POST", f"/client/{self.ids[0]}/statut", {"statut": "refuse"})[0], 403)

    def test_message_identique(self):
        reponses = []
        for login, mdp, code in [("admin", "mauvais-mot-de-passe", None), ("admin", MDP, "000000"),
                                 ("inconnu", MDP, None), ("admin", MDP, "abc")]:
            c = self.client()
            st, _, _, html = c.connexion(login, mdp, code)
            reponses.append((st, re.search(r'role="alert">([^<]*)<', html).group(1)))
        self.assertEqual(len(set(reponses)), 1, reponses)
        self.assertEqual(reponses[0][0], 401)

    def test_connexion_cookie_et_anti_rejeu(self):
        c = self.client()
        code = c.code()
        st, h, cookies, _ = c.connexion(code=code)
        self.assertEqual(st, 303)
        sess = [x for x in cookies if x.startswith(panel.COOKIE + "=")][0]
        for attr in ("HttpOnly", "Secure", "SameSite=Strict", "Path=/"):
            self.assertIn(attr, sess)
        self.assertEqual(c.req("GET", "/")[0], 200)
        jeton = c.cookies[panel.COOKIE]
        self.assertIsNone(self.con.execute("SELECT 1 FROM sessions WHERE jeton=?", (jeton,)).fetchone(),
                          "le jeton n'est jamais stocké en clair")
        self.assertEqual(self.client().connexion(code=code)[0], 401, "un code TOTP ne sert qu'une fois")
        audit = [r["action"] for r in base.journal_audit(self.con)]
        self.assertIn("connexion", audit)
        self.assertNotIn(MDP, json.dumps([dict(r) for r in base.journal_audit(self.con)]))

    def test_limitation_par_ip_et_par_compte(self):
        c = self.client()
        for _ in range(base.ESSAIS_LIBRES):
            self.assertEqual(c.connexion(mdp="faux")[0], 401)
        self.assertEqual(c.connexion()[0], 401, "bloqué même avec les bons identifiants")
        # Une autre IP est aussi bloquée sur ce compte (clé par compte)
        self.assertEqual(self.client("10.0.0.9").connexion()[0], 401)
        # Le blocage expire ; le délai double à chaque nouvel échec
        r = self.con.execute("SELECT nb, bloque_jusqua - dernier AS d FROM echecs WHERE cle='compte:admin'").fetchone()
        self.assertEqual(r["d"], base.BLOCAGE_BASE_S * 2 ** (r["nb"] - base.ESSAIS_LIBRES))
        self.con.execute("UPDATE echecs SET bloque_jusqua=0")
        self.assertEqual(self.client("10.0.0.9").connexion()[0], 303)

    def test_csrf_et_origine(self):
        c = self.connecte()
        url = f"/client/{self.ids[0]}/statut"
        jeton = c.csrf(f"/client/{self.ids[0]}")
        self.assertEqual(c.req("POST", url, {"statut": "refuse"})[0], 403)
        self.assertEqual(c.req("POST", url, {"statut": "refuse", "csrf": "faux"})[0], 403)
        self.assertEqual(c.req("POST", url, {"statut": "refuse", "csrf": jeton},
                               {"HTTP_ORIGIN": "https://pirate.example"})[0], 403)
        self.assertEqual(c.req("POST", url, {"statut": "inconnu", "csrf": jeton})[0], 400)
        self.assertEqual(base.decision(self.con, self.ids[0]), {})
        st, h, _, _ = c.req("POST", url, {"statut": "pret_pour_devis", "csrf": jeton}, {"HTTP_ORIGIN": ORIGINE})
        self.assertEqual(st, 303)
        self.assertEqual(base.decision(self.con, self.ids[0])["statut"], "pret_pour_devis")
        with open(f"{self.dir}/fiches/{self.ids[0]}.json") as fd:
            f = json.load(fd)
        self.assertEqual(f["statut"], "pret_pour_devis")
        self.assertEqual(oct(os.stat(f"{self.dir}/fiches/{self.ids[0]}.json").st_mode & 0o777), "0o640")
        # Connexion : jeton de pré-session obligatoire
        self.assertEqual(self.client().req("POST", "/connexion", {"login": "admin", "mot_de_passe": MDP,
                                                                  "code": c.code()})[0], 403)

    def test_en_tetes_de_securite(self):
        c = self.connecte()
        for chemin in ("/connexion", "/", f"/client/{self.ids[0]}", "/introuvable"):
            _, h, _, _ = c.req("GET", chemin)
            self.assertIn("default-src 'none'", h["Content-Security-Policy"])
            self.assertNotIn("unsafe", h["Content-Security-Policy"])
            self.assertIn("max-age=", h["Strict-Transport-Security"])
            self.assertEqual(h["X-Content-Type-Options"], "nosniff")
            self.assertEqual(h["Cache-Control"], "no-store")

    def test_xss_echappe(self):
        c = self.connecte()
        for chemin in ("/", "/client/00000000000000ff", "/client/00000000000000ff/verifier"):
            html = c.req("GET", chemin)[3]
            self.assertNotIn("<script>alert", html)
            self.assertNotIn("<img src=x", html)
        self.assertIn("&lt;script&gt;alert", c.req("GET", "/client/00000000000000ff")[3])

    def test_chemins_et_tailles(self):
        c = self.connecte()
        for chemin in ("/client/../../etc/passwd", "/client/ABCDEF0123456789", "/client/1111111111111111",
                       "/statique/../panel.py", "/statique/panel.py"):
            self.assertEqual(c.req("GET", chemin)[0], 404, chemin)
        jeton = c.csrf(f"/client/{self.ids[0]}")
        gros = urllib.parse.urlencode({"csrf": jeton, "texte": "x" * (panel.CORPS_MAX + 1)}).encode()
        self.assertEqual(c.req("POST", f"/client/{self.ids[0]}/note", corps=gros)[0], 413)
        self.assertEqual(c.req("DELETE", "/")[0], 405)

    def test_session_expiree(self):
        c = self.connecte()
        self.con.execute("UPDATE sessions SET vu=?", (time.time() - panel.INACTIVITE_S - 1,))
        self.assertEqual(c.req("GET", "/")[0], 303)
        c = self.connecte(decalage=1)  # code suivant : le précédent a déjà servi (anti-rejeu)
        jeton = c.csrf("/")
        self.assertEqual(c.req("POST", "/deconnexion", {"csrf": jeton})[0], 303)
        self.assertEqual(c.req("GET", "/")[0], 303)

    def test_verification_manuelle(self):
        c = self.connecte()
        id_ = self.ids[2]  # mail avec injection : à vérifier
        url = f"/client/{id_}/verifier"
        jeton = c.csrf(url)
        self.assertIn("À vérifier", c.req("GET", f"/client/{id_}")[3])
        base_form = {"csrf": jeton, "nom": "Paul", "email": "pas-un-mail", "telephone": "",
                     "nature": "demande_de_prestation", "resume": "Alarme à connecter.", "adresse": "Lyon",
                     "type_logement": "Maison", "surface": "", "budget_indicatif": "", "delai_souhaite": "",
                     "box_et_applications": "Google Home\n\n  Alexa ",
                     "e_libelle": ["alarme", ""], "e_type": ["alarme", "autre"], "e_marque_modele": ["Verisure", ""]}
        st, _, _, html = c.req("POST", url, base_form)
        self.assertEqual(st, 422)
        self.assertIn("Adresse e-mail invalide", html)
        self.assertIsNone(base.decision(self.con, id_).get("saisie_manuelle"))
        st, _, _, html = c.req("POST", url, {**base_form, "email": "paul@example.com", "e_type": ["pirate", "autre"]})
        self.assertEqual(st, 422, "type hors liste refusé par le validateur")
        st, _, _, _ = c.req("POST", url, {**base_form, "email": "paul@example.com"})
        self.assertEqual(st, 303)
        f = json.loads(c.req("GET", f"/client/{id_}/export.json")[3])
        self.assertEqual((f["origine_des_donnees"], f["a_verifier"], f["adresse"]), ("saisie_manuelle", False, "Lyon"))
        self.assertEqual(f["equipements_existants"], [{"libelle": "alarme", "quantite": None, "type": "alarme", "marque_modele": "Verisure"}])
        self.assertEqual(f["box_et_applications"], ["Google Home", "Alexa"])
        self.assertNotIn("usages_souhaites", f)
        self.assertIn("surface", f["informations_manquantes"], "vide = inconnu, jamais deviné")
        self.assertTrue(f["alertes_securite"], "les alertes d'origine restent visibles")
        self.assertTrue(os.path.exists(f"{self.dir}/fiches/{id_}.json"))
        actions = [r["action"] for r in base.journal_audit(self.con)]
        self.assertIn("saisie_manuelle", actions)
        self.assertIn("export", actions)

    def test_notes(self):
        c = self.connecte()
        id_ = self.ids[0]
        jeton = c.csrf(f"/client/{id_}")
        self.assertEqual(c.req("POST", f"/client/{id_}/note", {"csrf": jeton, "texte": "<b>rappeler</b>"})[0], 303)
        html = c.req("GET", f"/client/{id_}")[3]
        self.assertIn("&lt;b&gt;rappeler&lt;/b&gt;", html)


    def test_releve_manuelle(self):
        signal = f"{self.dir}/releve-demandee"
        self.app.releve = signal
        c = self.connecte()
        self.assertNotIn('action="/relever"', self.client().req("GET", "/")[3])  # non connecté : pas de bouton
        jeton = c.csrf("/")
        self.assertEqual(c.req("POST", "/relever", {"csrf": "faux"})[0], 403)
        self.assertFalse(os.path.exists(signal))
        st, h, _, _ = c.req("POST", "/relever", {"csrf": jeton})
        self.assertEqual((st, h["Location"]), (303, "/?releve=1"))
        avant = os.stat(signal).st_mtime_ns
        self.assertEqual(c.req("POST", "/relever", {"csrf": jeton})[0], 303)  # dans la minute : signal inchangé
        self.assertEqual(os.stat(signal).st_mtime_ns, avant)
        self.assertEqual([r["action"] for r in base.journal_audit(self.con)].count("releve_demandee"), 1)
        self.assertIn('http-equiv="refresh"', c.req("GET", "/?releve=1")[3])
        self.app.releve = None
        self.assertEqual(c.req("POST", "/relever", {"csrf": jeton})[0], 503)


    def test_reponse_deposee_pour_l_ingestion(self):
        os.makedirs(f"{self.dir}/envois")
        self.app.envois = f"{self.dir}/envois"
        c = self.connecte()
        id_ = self.ids[0]
        html = c.req("GET", f"/client/{id_}")[3]
        self.assertIn('action="/client/%s/repondre"' % id_, html)
        self.assertIn("Bonjour", html)  # brouillon pré-rempli
        jeton = c.csrf(f"/client/{id_}")
        self.assertEqual(c.req("POST", f"/client/{id_}/repondre", {"csrf": "faux", "corps": "x"})[0], 403)
        self.assertIn("entre 1 et", c.req("POST", f"/client/{id_}/repondre", {"csrf": jeton, "corps": " "})[3])
        st, h, _, _ = c.req("POST", f"/client/{id_}/repondre", {"csrf": jeton, "corps": "Bonjour\r\nMerci"})
        self.assertEqual(st, 303)
        fichiers = os.listdir(f"{self.dir}/envois")
        self.assertEqual(len(fichiers), 1)
        self.assertRegex(fichiers[0], r"^%s-\d{10}\.json$" % id_)
        depot = json.load(open(f"{self.dir}/envois/{fichiers[0]}"))
        self.assertEqual(set(depot), {"corps", "par", "depose_le"})  # ni destinataire ni objet : pas du ressort du panel
        self.assertEqual(depot["corps"], "Bonjour\nMerci")
        html = c.req("GET", f"/client/{id_}")[3]
        self.assertIn("Envoi en cours", html)
        self.assertIn('http-equiv="refresh"', html)
        self.assertIn("déjà en cours", c.req("POST", f"/client/{id_}/repondre", {"csrf": jeton, "corps": "encore"})[3])
        self.assertEqual(len(os.listdir(f"{self.dir}/envois")), 1)
        self.assertIn("reponse_deposee", [r["action"] for r in base.journal_audit(self.con)])


    def test_suppression(self):
        os.makedirs(f"{self.dir}/envois")
        self.app.envois = f"{self.dir}/envois"
        c = self.connecte()
        id_ = self.ids[0]
        jeton = c.csrf(f"/client/{id_}")
        c.req("POST", f"/client/{id_}/note", {"csrf": jeton, "texte": "à rappeler"})
        c.req("POST", f"/client/{id_}/repondre", {"csrf": jeton, "corps": "Bonjour"})
        self.assertEqual(c.req("POST", f"/client/{id_}/supprimer", {"csrf": jeton, "action": "pirate"})[0], 400)
        self.assertEqual(c.req("POST", f"/client/{id_}/supprimer", {"csrf": "faux", "action": "spam"})[0], 403)
        st, h, _, _ = c.req("POST", f"/client/{id_}/supprimer", {"csrf": jeton, "action": "spam"})
        self.assertEqual((st, h["Location"]), (303, "/?suppression=1"))
        (depot,) = os.listdir(f"{self.dir}/envois")  # la réponse non envoyée est effacée, reste la demande
        self.assertRegex(depot, r"^%s-\d{10}-suppression\.json$" % id_)
        self.assertEqual(json.load(open(f"{self.dir}/envois/{depot}"))["action"], "spam")
        self.assertEqual(base.notes(self.con, id_), [])
        self.assertNotIn(f'href="/client/{id_}"', c.req("GET", "/")[3])  # masqué tout de suite
        self.assertIn("spam", [r["action"] for r in base.journal_audit(self.con)])


class OrigineHttps(unittest.TestCase):
    setUp = Panel.setUp

    def test_http_refuse(self):
        for origine in ("http://127.0.0.1:8791", "http://admin.exemple.fr"):
            with self.assertRaises(SystemExit):
                panel.Panel(f"{self.dir}/data", f"{self.dir}/p.sqlite", f"{self.dir}/web.env", f"{self.dir}/f", origine)


class IPCloudflare(unittest.TestCase):
    def test_ip_client(self):
        ip = panel.ip_client
        cf = {"HTTP_CF_CONNECTING_IP": "203.0.113.7"}
        self.assertEqual(ip({"REMOTE_ADDR": "localhost", **cf}, True), "203.0.113.7", "socket du tunnel")
        self.assertEqual(ip({"REMOTE_ADDR": "162.158.10.1", **cf}, False), "203.0.113.7", "plage Cloudflare v4")
        self.assertEqual(ip({"REMOTE_ADDR": "2606:4700::1", **cf}, False), "203.0.113.7", "plage Cloudflare v6")
        self.assertEqual(ip({"REMOTE_ADDR": "127.0.0.1", **cf}, False), "127.0.0.1", "local en TCP : ignoré")
        self.assertEqual(ip({"REMOTE_ADDR": "8.8.8.8", **cf}, False), "8.8.8.8", "hors Cloudflare : ignoré")
        self.assertEqual(ip({"REMOTE_ADDR": "162.158.10.1", "HTTP_CF_CONNECTING_IP": "1.2.3.4, 5.6.7.8"}, False),
                         "162.158.10.1", "en-tête mal formé : ignoré")
        self.assertEqual(ip({"REMOTE_ADDR": "162.158.10.1"}, False), "162.158.10.1")


class LigneDeCommande(unittest.TestCase):
    def test_creer_compte(self):
        d = tempfile.mkdtemp(prefix="huis-cpt-")
        db, env = f"{d}/p.sqlite", f"{d}/web.env"
        sortie = io.StringIO()
        with mock.patch.object(comptes.getpass, "getpass", return_value=MDP), \
                mock.patch.object(comptes.subprocess, "run"), mock.patch("sys.stdout", sortie), \
                mock.patch("builtins.input", side_effect=lambda _: comptes.code_totp(
                    re.search(r"main : ([A-Z2-7 ]+)", sortie.getvalue()).group(1).replace(" ", ""),
                    int(time.time() // 30))):
            comptes.creer("paul", db, env)
        e = comptes.lire_env(env)
        self.assertEqual(oct(os.stat(env).st_mode & 0o777), "0o600")
        self.assertTrue(len(e["SESSION_KEY"]) >= 32 and len(e["TOTP_PAUL"]) == 32)
        h = base.compte(base.ouvrir(db), "paul")["hash"]
        self.assertTrue(h.startswith("$argon2id$") and comptes.verifier_mot_de_passe(h, MDP))
        self.assertNotIn(MDP, open(env).read() + sortie.getvalue())
        with mock.patch.object(comptes.getpass, "getpass", return_value=MDP), \
                mock.patch.object(comptes.subprocess, "run"), mock.patch("sys.stdout", io.StringIO()), \
                mock.patch("builtins.input", return_value="000000"), self.assertRaises(SystemExit):
            comptes.creer("jeanne", db, env)  # 3 codes faux : rien n'est enregistré
        self.assertIsNone(base.compte(base.ouvrir(db), "jeanne"))
        self.assertNotIn("TOTP_JEANNE", comptes.lire_env(env))


class Totp(unittest.TestCase):
    def test_vecteur_rfc6238(self):
        # RFC 6238, annexe B : secret ASCII « 12345678901234567890 », T = 59 s -> 94287082 (8 chiffres) -> 287082
        s = comptes.base64.b32encode(b"12345678901234567890").decode()
        self.assertEqual(comptes.code_totp(s, 59 // 30), "287082")
        self.assertEqual(comptes.verifier_totp(s, "287082", maintenant=59), 1)
        self.assertIsNone(comptes.verifier_totp(s, "287082", maintenant=59 + 90))
        self.assertIsNone(comptes.verifier_totp(s, "28708", maintenant=59))


if __name__ == "__main__":
    unittest.main()
