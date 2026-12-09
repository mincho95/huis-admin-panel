"""Dossiers clients : nettoyage des noms, écriture/lecture/inventaire, concurrence, migration, panel."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.parse

from bench.mails import MAILS
from huisadmin import base, cycle, dossiers, panel
from tests.test_fiche import SORTIES, brute_llm, demande
from tests.test_panel import ORIGINE, Panel as BasePanel

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def charger(nom):
    spec = importlib.util.spec_from_file_location(nom, f"{RACINE}/agent_comptable/scripts/{nom}.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def empreintes(racine):
    out = {}
    for r, _, fs in os.walk(racine):
        for f in fs:
            p = os.path.join(r, f)
            with open(p, "rb") as fd:
                out[os.path.relpath(p, racine)] = hashlib.sha256(fd.read()).hexdigest()
    return out


def lancer(module, *args):
    """(code, sortie) ; sys.exit(message) est rendu en code « message »."""
    sortie = io.StringIO()
    with contextlib.redirect_stdout(sortie):
        try:
            code = module.main(list(args))
        except SystemExit as e:
            code = e.code if e.code is not None else 0
    return code, sortie.getvalue()


class Tmp(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="huis-dossiers-")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)


class Nettoyer(unittest.TestCase):
    def test_cas(self):
        n = dossiers.nettoyer
        self.assertEqual(n("Éloïse Müller été.pdf"), "Eloise-Muller-ete.pdf")
        self.assertEqual(n("a b  c.txt"), "a-b-c.txt")
        for c in '/\\:*?"<>|':
            self.assertNotIn(c, n(f"a{c}b.txt"))
        for t in ("../../etc/passwd", "..", "../", "/etc/passwd", "..\\..\\x"):
            r = n(t)
            self.assertNotIn("/", r)
            self.assertNotIn("\\", r)
            self.assertFalse(r.startswith("."), r)
            self.assertNotEqual(r, "..")
        self.assertEqual(n(""), "sans-nom")
        self.assertEqual(n(None), "sans-nom")
        self.assertEqual(n("///"), "sans-nom")

    def test_long_et_controle(self):
        r = dossiers.nettoyer("a" * 500 + ".pdf")
        self.assertLessEqual(len(r), 120)
        self.assertTrue(r.endswith(".pdf"))
        self.assertLessEqual(len(dossiers.nettoyer("b" * 500)), 120)
        r = dossiers.nettoyer("a\x00b\x1f\n\t\x7fc.txt")
        self.assertTrue(all(32 < ord(c) < 127 for c in r), repr(r))
        self.assertEqual(dossiers.nettoyer("\x00\x01"), "sans-nom")


class Dossier(Tmp):
    ID = "0123456789abcdef"

    def setUp(self):
        super().setUp()
        self.d = dossiers.Dossiers(f"{self.dir}/clients")

    def disque(self):
        rep = self.d.chemin(self.ID)
        return {f"{c}/{n}" for c in dossiers.CATEGORIES for n in os.listdir(os.path.join(rep, c))}

    def test_ajouter_relire(self):
        e = self.d.ajouter(self.ID, "devis", "d.json", b"contenu", nom_client="Éloïse", devis="X1")
        self.assertEqual((e["chemin"], e["sha256"], e["taille"], e["devis"]),
                         ("devis/d.json", hashlib.sha256(b"contenu").hexdigest(), 7, "X1"))
        e2, octets = self.d.lire(self.ID, "devis/d.json")
        self.assertEqual((octets, e2["sha256"]), (b"contenu", e["sha256"]))
        self.assertEqual({x["chemin"] for x in self.d.index(self.ID)["fichiers"]}, self.disque())
        with open(os.path.join(self.d.chemin(self.ID), "index.json")) as f:
            self.assertEqual(json.load(f)["fichiers"], self.d.index(self.ID)["fichiers"])
        self.assertEqual(self.d.clients(), [self.ID])

    def test_idempotent_et_versions(self):
        self.d.ajouter(self.ID, "pieces", "p.txt", b"un")
        self.d.ajouter(self.ID, "pieces", "p.txt", b"un")
        self.assertEqual(len(self.d.index(self.ID)["fichiers"]), 1)
        with self.assertRaises(FileExistsError):
            self.d.ajouter(self.ID, "pieces", "p.txt", b"deux")
        e = self.d.ajouter(self.ID, "pieces", "p.txt", b"deux", versionner=True)
        self.assertNotEqual(e["chemin"], "pieces/p.txt")
        self.assertTrue(e["chemin"].startswith("pieces/p-") and e["chemin"].endswith(".txt"))
        self.assertEqual(self.d.lire(self.ID, "pieces/p.txt")[1], b"un")
        self.assertEqual(self.d.lire(self.ID, e["chemin"])[1], b"deux")
        self.d.ajouter(self.ID, "pieces", "p.txt", b"deux", versionner=True)  # rejoué : pas de 3e entrée
        self.assertEqual(len(self.d.index(self.ID)["fichiers"]), 2)

    def test_noms_hostiles_et_entrees_invalides(self):
        e = self.d.ajouter(self.ID, "pieces", "../../evil.sh", b"x")
        rep = os.path.realpath(self.d.chemin(self.ID))
        self.assertTrue(os.path.realpath(os.path.join(rep, e["chemin"])).startswith(rep + os.sep))
        self.assertEqual(set(os.listdir(self.dir)), {"clients"})
        for mauvais in ("abc", "../x", "", None, "0123456789ABCDEF"):
            with self.assertRaises(ValueError):
                self.d.ajouter(mauvais, "pieces", "a", b"x")
        with self.assertRaises(ValueError):
            self.d.ajouter(self.ID, "inconnue", "a", b"x")

    def test_aucun_tmp(self):
        for i in range(3):
            self.d.ajouter(self.ID, "mails", f"m{i}.eml", b"x%d" % i)
        self.d.ecrire_client(self.ID, {"id": self.ID})
        self.d.reindexer(self.ID)
        tmps = [n for _, _, fs in os.walk(self.d.racine) for n in fs if n.endswith(".tmp")]
        self.assertEqual(tmps, [])

    def test_client_json_inchange(self):
        self.assertTrue(self.d.ecrire_client(self.ID, {"id": self.ID, "nom": "A"}))
        self.assertFalse(self.d.ecrire_client(self.ID, {"id": self.ID, "nom": "A"}))
        self.assertTrue(self.d.ecrire_client(self.ID, {"id": self.ID, "nom": "B"}))

    def test_lire_refus(self):
        self.d.ajouter(self.ID, "pieces", "p.txt", b"un")
        for rel in ("pieces/inconnu.txt", "../index.json", "index.json", "pieces/../index.json"):
            with self.assertRaises(KeyError, msg=rel):
                self.d.lire(self.ID, rel)
        with self.assertRaises(KeyError):
            self.d.lire("fedcba9876543210", "pieces/p.txt")
        with open(os.path.join(self.d.chemin(self.ID), "pieces", "p.txt"), "wb") as f:
            f.write(b"altere")
        with self.assertRaises(ValueError):
            self.d.lire(self.ID, "pieces/p.txt")

    def test_reindexer(self):
        rep = self.d.chemin(self.ID, "x", creer=True)
        self.d.ajouter(self.ID, "pieces", "a.txt", b"a", demande="D1")
        self.d.ajouter(self.ID, "pieces", "b.txt", b"b")
        self.d.ajouter(self.ID, "pieces", "c.txt", b"c")
        with open(os.path.join(rep, "pieces", "main.txt"), "wb") as f:
            f.write(b"main")
        os.unlink(os.path.join(rep, "pieces", "b.txt"))
        with open(os.path.join(rep, "pieces", "c.txt"), "wb") as f:
            f.write(b"C!")
        r = self.d.reindexer(self.ID)
        self.assertEqual(r, {"nouveaux": ["pieces/main.txt"], "disparus": ["pieces/b.txt"],
                             "modifies": ["pieces/c.txt"]})
        par = {e["chemin"]: e for e in self.d.index(self.ID)["fichiers"]}
        self.assertEqual(set(par), {"pieces/a.txt", "pieces/c.txt", "pieces/main.txt"})
        self.assertIn("alerte", par["pieces/c.txt"])
        self.assertEqual(par["pieces/a.txt"]["demande"], "D1")  # métadonnées gardées
        self.assertIsNone(self.d.reindexer("fedcba9876543210"))

    def test_concurrence(self):
        erreurs = []

        def go(i):
            try:
                self.d.ajouter(self.ID, "pieces", f"f{i}.txt", b"contenu %d" % i)
            except Exception as e:  # noqa: BLE001
                erreurs.append(e)

        fils = [threading.Thread(target=go, args=(i,)) for i in range(8)]
        [t.start() for t in fils]
        [t.join() for t in fils]
        self.assertEqual(erreurs, [])
        self.assertEqual({e["chemin"] for e in self.d.index(self.ID)["fichiers"]},
                         {f"pieces/f{i}.txt" for i in range(8)})
        self.assertEqual(self.disque(), {f"pieces/f{i}.txt" for i in range(8)})

    def test_reindexer_script(self):
        script = charger("reindexer_clients")
        self.d.ajouter(self.ID, "pieces", "a.txt", b"a")
        self.assertEqual(lancer(script, "--clients", self.d.racine)[0], 0)
        with open(os.path.join(self.d.chemin(self.ID), "pieces", "a.txt"), "wb") as f:
            f.write(b"autre")
        code, sortie = lancer(script, "--clients", self.d.racine)
        self.assertEqual(code, 1)
        self.assertIn("MODIFIES", sortie)
        self.assertIn("pas de dossier", lancer(script, "--clients", self.d.racine, "--id", "fedcba9876543210")[1])


class Migration(Tmp):
    NOM = 'Éloïse  Dür/\\:*?"<>|'

    def setUp(self):
        super().setUp()
        self.migrer = charger("migrer_vers_dossiers_clients")
        self.data, self.clients, self.sauve = (f"{self.dir}/{n}" for n in ("data", "clients", "sauvegardes"))
        os.makedirs(f"{self.data}/demandes")
        self.ds = []
        for i in (0, 5):
            self.ds.append(demande(i, MAILS[i], brute_llm(SORTIES[MAILS[i]["id"]])))
        d2 = json.loads(json.dumps(self.ds[0]))  # 2ᵉ message de la même adresse = même client
        d2["id"] = "00000000000000a1"
        d2["message_id"] = d2["brut"]["message_id"] = "<second@test.huishome.invalid>"
        d2["releve_le"] = "2999-01-01T00:00:00+00:00"
        self.ds.append(d2)
        self.ds[1]["analyse"]["structure"]["expediteur"]["nom"] = self.NOM  # nom hostile
        octets = b"piece jointe synthetique"
        h = hashlib.sha256(octets).hexdigest()
        self.ds[1]["brut"]["pieces_jointes"] = [{"nom": "../../evil.sh", "type_declare": "text/x-sh",
                                                 "taille": len(octets), "sha256": h, "stockee": True}]
        os.makedirs(f"{self.data}/pieces/{self.ds[1]['id']}")
        with open(f"{self.data}/pieces/{self.ds[1]['id']}/{h}", "wb") as f:
            f.write(octets)
        for d in self.ds:
            with open(f"{self.data}/demandes/{d['id']}.json", "w") as f:
                json.dump(d, f)
        cycle.rattacher_tous(self.data)
        self.id2 = self.ds[1]["id"]
        self.id1 = self.ds[0]["id"]
        self.args = ["--data", self.data, "--clients", self.clients]

    def migrer_ok(self):
        code, sortie = lancer(self.migrer, *self.args, "--appliquer", "--sauvegarde", self.sauve)
        self.assertEqual(code, 0, sortie)
        return sortie

    def test_simulation(self):
        avant = empreintes(self.dir)
        code, sortie = lancer(self.migrer, *self.args)
        self.assertEqual(code, 0)
        self.assertIn("SIMULATION", sortie)
        self.assertIn("2 client(s)", sortie)
        self.assertFalse(os.path.exists(self.clients))
        self.assertEqual(empreintes(self.dir), avant)

    def test_appliquer_sans_sauvegarde(self):
        code, _ = lancer(self.migrer, *self.args, "--appliquer")
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(self.clients))

    def test_sauvegarde_dans_data(self):
        code, _ = lancer(self.migrer, *self.args, "--appliquer", "--sauvegarde", f"{self.data}/sauve")
        self.assertNotEqual(code, 0)
        self.assertFalse(os.path.exists(f"{self.data}/sauve"))
        self.assertFalse(os.path.exists(self.clients))

    def test_clients_dans_data(self):
        code, _ = lancer(self.migrer, "--data", self.data, "--clients", f"{self.data}/clients2")
        self.assertNotEqual(code, 0)

    def test_appliquer(self):
        avant = empreintes(self.data)
        self.migrer_ok()
        self.assertEqual(empreintes(self.data), avant, "originaux intacts")
        (sauv,) = os.listdir(self.sauve)
        self.assertEqual(empreintes(f"{self.sauve}/{sauv}/data"), avant)
        d = dossiers.Dossiers(self.clients)
        self.assertEqual(d.clients(), sorted([self.id1, self.id2]))
        for id_, attendu in ((self.id1, {"conversations/%s.json" % self.id1, "conversations/00000000000000a1.json"}),
                             (self.id2, {"conversations/%s.json" % self.id2})):
            idx = d.index(id_)["fichiers"]
            self.assertTrue(attendu <= {e["chemin"] for e in idx}, idx)
            for e in idx:
                e2, octets = d.lire(id_, e["chemin"])  # empreinte revérifiée
                self.assertEqual(hashlib.sha256(octets).hexdigest(), e["sha256"])
        # conversation copiée = octets de la source
        with open(f"{self.data}/demandes/{self.id1}.json", "rb") as f:
            self.assertEqual(d.lire(self.id1, f"conversations/{self.id1}.json")[1], f.read())
        # pièce hostile : reste dans le dossier du client, contenu identique
        pieces = [e for e in d.index(self.id2)["fichiers"] if e["categorie"] == "pieces"]
        self.assertEqual(len(pieces), 1)
        self.assertEqual(d.lire(self.id2, pieces[0]["chemin"])[1], b"piece jointe synthetique")
        self.assertNotIn("..", pieces[0]["chemin"])
        # nom de dossier du client sain
        noms = [n for n in os.listdir(self.clients) if n.startswith(self.id2)]
        self.assertEqual(len(noms), 1)
        self.assertRegex(noms[0], r"^[0-9a-f]{16}-[A-Za-z0-9._-]+$")
        self.assertEqual(set(os.listdir(self.dir)), {"data", "clients", "sauvegardes"})
        self.assertTrue(os.path.isfile(f"{self.clients}/{noms[0]}/client.json"))

    def test_idempotence(self):
        self.migrer_ok()
        idx = empreintes(self.clients)
        code, sortie = lancer(self.migrer, *self.args)
        self.assertIn("0 fichier(s) à copier", sortie)
        self.assertEqual(lancer(self.migrer, *self.args, "--appliquer", "--sauvegarde", self.sauve)[0], 0)
        a = {k: v for k, v in empreintes(self.clients).items() if ".migrations" not in k}
        self.assertEqual(a, {k: v for k, v in idx.items() if ".migrations" not in k})
        self.assertEqual(len(os.listdir(self.sauve)), 1, "rien à migrer : pas de seconde sauvegarde")

    def test_annuler(self):
        self.migrer_ok()
        (m,) = os.listdir(f"{self.clients}/.migrations")
        code, sortie = lancer(self.migrer, "--data", self.data, "--clients", self.clients, "--annuler",
                              f"{self.clients}/.migrations/{m}")
        self.assertIn(code, (None, 0), sortie)
        self.assertEqual(dossiers.Dossiers(self.clients).clients(), [])
        restes = [os.path.join(r, f) for r, _, fs in os.walk(self.clients) for f in fs if ".migrations" not in r and f != ".verrou"]
        self.assertEqual(restes, [], "seul le verrou de création de la racine peut rester")

    def test_annuler_garde_fichier_modifie(self):
        self.migrer_ok()
        d = dossiers.Dossiers(self.clients)
        e = d.index(self.id2)["fichiers"][0]
        with open(os.path.join(d.chemin(self.id2), e["chemin"]), "wb") as f:
            f.write(b"modifie")
        (m,) = os.listdir(f"{self.clients}/.migrations")
        lancer(self.migrer, *self.args, "--annuler", f"{self.clients}/.migrations/{m}")
        self.assertTrue(os.path.exists(os.path.join(d.chemin(self.id2), e["chemin"])))


class PanelDossiers(unittest.TestCase):
    client, connecte = BasePanel.client, BasePanel.connecte

    def setUp(self):
        BasePanel.setUp(self)
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.clients = f"{self.dir}/clients"
        self.app = panel.Panel(f"{self.dir}/data", f"{self.dir}/p.sqlite", f"{self.dir}/web.env",
                               f"{self.dir}/fiches", ORIGINE, clients=self.clients)
        self.id = self.ids[0]
        self.c = self.connecte()
        self.page = self.c.req("GET", f"/client/{self.id}")  # range les fichiers
        self.d = dossiers.Dossiers(self.clients)

    def test_section_fichiers(self):
        st, _, _, html = self.page
        self.assertEqual(st, 200)
        self.assertIn("<h2>Fichiers</h2>", html)
        self.assertIn(f"{self.id}.json", html)
        self.assertIn(f"/client/{self.id}/fichier?chemin=conversations/{self.id}.json", html)

    def test_recherche(self):
        html = self.c.req("GET", f"/client/{self.id}?q={self.id[-6:]}")[3]
        self.assertIn(f"{self.id}.json", html)
        html = self.c.req("GET", f"/client/{self.id}?q=zzzintrouvable")[3]
        self.assertNotIn(f"chemin=conversations/{self.id}.json", html)
        self.assertIn("Aucun fichier ne correspond", html)

    def url(self, chemin):
        return f"/client/{self.id}/fichier?chemin=" + urllib.parse.quote(chemin, safe="")

    def test_telechargement(self):
        st, h, _, corps = self.c.req("GET", self.url(f"conversations/{self.id}.json"))
        self.assertEqual(st, 200)
        self.assertTrue(h["Content-Disposition"].startswith("attachment"))
        with open(f"{self.dir}/data/demandes/{self.id}.json", encoding="utf-8") as f:
            self.assertEqual(json.loads(corps), json.load(f))
        actions = [(r["action"], r["cible"]) for r in base.journal_audit(self.panel_con())]
        self.assertIn(("fichier_telecharge", self.id), actions)

    def panel_con(self):
        return self.con

    def test_refus(self):
        self.assertEqual(self.c.req("GET", self.url("../index.json"))[0], 404)
        self.assertEqual(self.c.req("GET", self.url("conversations/inconnu.json"))[0], 404)
        self.assertEqual(self.c.req("GET", f"/client/{self.id}/fichier")[0], 404)
        p = os.path.join(self.d.chemin(self.id), "conversations", f"{self.id}.json")
        with open(p, "ab") as f:
            f.write(b" ")
        self.assertEqual(self.c.req("GET", self.url(f"conversations/{self.id}.json"))[0], 409)
        self.assertIn("fichier_altere", [r["action"] for r in base.journal_audit(self.con)])

    def test_sans_session(self):
        st, h, _, _ = self.client().req("GET", self.url(f"conversations/{self.id}.json"))
        self.assertEqual((st, h["Location"]), (303, "/connexion"))

    def test_repli_copie(self):
        os.unlink(f"{self.dir}/data/demandes/{self.id}.json")
        st, _, _, html = self.c.req("GET", f"/client/{self.id}")
        self.assertEqual(st, 200)
        self.assertIn("<h2>Fichiers</h2>", html)

    def test_sans_dossiers_clients(self):
        self.c.app = panel.Panel(f"{self.dir}/data", f"{self.dir}/p.sqlite", f"{self.dir}/web.env",
                                 f"{self.dir}/fiches", ORIGINE)  # même base de sessions, sans dossiers clients
        self.assertEqual(self.c.req("GET", self.url(f"conversations/{self.id}.json"))[0], 404)


if __name__ == "__main__":
    unittest.main()
