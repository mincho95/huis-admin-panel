"""Cycle d'ingestion + file d'analyse, avec une fausse boîte IMAP et un faux LLM (aucun réseau)."""
import json
import os
import tempfile
import unittest
from unittest import mock

from bench.mails import MAILS, en_octets
from huisadmin import analyse, cycle


class FausseBoite:
    """Imite imaplib.IMAP4_SSL ; échoue si on tente autre chose qu'une lecture."""
    def __init__(self, mails):
        self.mails = mails  # {uid: octets}
        self.untagged_responses = {"UIDVALIDITY": [b"42"]}
        self.ouverte_lecture_seule = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def login(self, u, p):
        pass

    def select(self, boite, readonly=False):
        self.ouverte_lecture_seule = readonly
        assert readonly, "la boîte doit être ouverte en lecture seule"
        return "OK", [str(len(self.mails)).encode()]

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            return "OK", [" ".join(map(str, self.mails)).encode()]
        if cmd == "FETCH":
            uid, quoi = int(args[0]), args[1]
            if quoi == "(RFC822.SIZE)":
                return "OK", [f"1 (UID {uid} RFC822.SIZE {len(self.mails[uid])})".encode()]
            assert quoi == "(BODY.PEEK[])", "lecture sans PEEK interdite (marquerait le mail comme lu)"
            return "OK", [(b"1", self.mails[uid])]
        raise AssertionError(f"commande IMAP interdite : {cmd}")


class Cycle(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        env = os.path.join(self.dossier, "env")
        open(env, "w").write("IMAP_HOST=h\nIMAP_USER=u\nIMAP_PASSWORD=p=avec=egal\n")
        self.patchs = [mock.patch.object(cycle, "DATA", self.dossier), mock.patch.object(cycle, "ENV", env),
                       mock.patch.object(cycle, "PAUSE_S", 0)]
        for p in self.patchs:
            p.start()
        self.boite = FausseBoite({i + 1: en_octets(m, i) for i, m in enumerate(MAILS[:6])})

    def tearDown(self):
        for p in self.patchs:
            p.stop()

    def demandes(self):
        d = os.path.join(self.dossier, "demandes")
        return [json.load(open(os.path.join(d, f))) for f in sorted(os.listdir(d)) if f.endswith(".json")]

    def test_releve_sans_doublon_et_lecture_seule(self):
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite):
            cycle.relever()
            cycle.relever()  # 2e passage : rien de nouveau
        self.assertEqual(len(self.demandes()), 6)
        self.assertTrue(self.boite.ouverte_lecture_seule)
        # On efface l'état : les mêmes mails relus ne créent pas de doublon (Message-ID).
        os.remove(os.path.join(self.dossier, "etat", "imap.json"))
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite):
            cycle.relever()
        self.assertEqual(len(self.demandes()), 6)

    def test_mail_trop_gros_ignore(self):
        self.boite.mails = {1: b"Subject: x\r\n\r\n" + b"x" * (cycle.MAX_MAIL + 1)}
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite):
            cycle.relever()
        self.assertEqual(self.demandes(), [])

    def test_code_cloudflare_access_ignore(self):
        self.boite.mails = {1: (b"From: Cloudflare <NoReply@notify.cloudflare.com>\r\nSubject: Code\r\n"
                                b"Message-ID: <otp@cf>\r\n\r\nVotre code : 123456\r\n")}
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite):
            cycle.relever()
        self.assertEqual(self.demandes(), [])

    def test_une_adresse_un_client(self):
        form = [m for m in MAILS if m["id"] == "F04"][0]
        reponse_client = {**[m for m in MAILS if m["id"] == "H01"][0], "id": "R01", "de": ("Kevin", "Kevin31@Example.com")}
        autre = [m for m in MAILS if m["id"] == "F10"][0]  # sans adresse e-mail
        self.boite.mails = {1: en_octets(form, 0), 2: en_octets(reponse_client, 1), 3: en_octets(autre, 2)}
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite), mock.patch.object(cycle, "analyser_file"), \
                mock.patch.object(cycle, "ENVOIS", os.path.join(self.dossier, "envois-panel")):
            cycle.main()
        dos = os.path.join(self.dossier, "clients")
        clients = {n: json.load(open(os.path.join(dos, n))) for n in os.listdir(dos)}
        kevin = clients.pop("kevin31@example.com.json")
        self.assertEqual(len(kevin["demandes"]), 2)  # le formulaire puis la réponse, même client
        self.assertEqual(kevin["id"], kevin["demandes"][0])
        (nom, seul), = clients.items()
        self.assertTrue(nom.startswith("sans-adresse-") or "@" in nom)
        self.assertEqual(len(seul["demandes"]), 1)
        cycle.rattacher_tous()  # idempotent
        self.assertEqual(len(json.load(open(os.path.join(dos, "kevin31@example.com.json")))["demandes"]), 2)

    def test_suppression_spam_et_conservation(self):
        envois_panel = os.path.join(self.dossier, "envois-panel")
        os.makedirs(envois_panel)
        kevin = [m for m in MAILS if m["id"] == "F04"][0]
        h05 = [m for m in MAILS if m["id"] == "H05"][0]  # avec pièce jointe
        self.boite.mails = {1: en_octets(kevin, 0), 2: en_octets(h05, 1), 3: en_octets(MAILS[0], 2)}
        lancer = lambda: cycle.main()
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite), mock.patch.object(cycle, "analyser_file"), \
                mock.patch.object(cycle, "ENVOIS", envois_panel), \
                mock.patch.object(cycle, "mettre_a_la_corbeille", return_value=1) as corbeille:
            lancer()
            dos = os.path.join(self.dossier, "clients")
            idx = {n: json.load(open(os.path.join(dos, n))) for n in os.listdir(dos)}
            k, h = idx["kevin31@example.com.json"], idx["remi.g@example.com.json"]
            self.assertTrue(os.listdir(os.path.join(self.dossier, "pieces")))
            json.dump({"action": "spam"}, open(os.path.join(envois_panel, f"{k['id']}-1700000000-suppression.json"), "w"))
            json.dump({"action": "supprimer"}, open(os.path.join(envois_panel, f"{h['id']}-1700000000-suppression.json"), "w"))
            lancer()
            # Mails des deux clients mis à la Corbeille de la boîte (adresse + Message-ID connus), avant l'effacement.
            appels = {c.args[1]: c.args[2] for c in corbeille.call_args_list}
            self.assertEqual(set(appels), {"kevin31@example.com", "remi.g@example.com"})
            self.assertTrue(all(i.startswith("<") for ids in appels.values() for i in ids) and appels["kevin31@example.com"])
            self.assertEqual(sorted(os.listdir(dos)), ["claire.f@example.com.json"])
            self.assertEqual(len(os.listdir(os.path.join(self.dossier, "demandes"))), 1)
            self.assertFalse(os.path.exists(os.path.join(self.dossier, "pieces", h["demandes"][0])))
            bloques = json.load(open(os.path.join(self.dossier, "etat", "bloques.json")))
            self.assertEqual(bloques, [cycle.empreinte("kevin31@example.com")])  # empreinte, pas l'adresse
            # Relecture complète de la boîte : rien n'est réimporté ; un nouveau mail de l'adresse bloquée est ignoré.
            os.remove(os.path.join(self.dossier, "etat", "imap.json"))
            self.boite.mails[4] = en_octets({**kevin, "id": "F04bis"}, 3)
            lancer()
            self.assertEqual(sorted(os.listdir(dos)), ["claire.f@example.com.json"])
            # Conservation : sans aucun échange depuis plus de 3 ans, le dossier est effacé.
            c = json.load(open(os.path.join(dos, "claire.f@example.com.json")))
            c["maj_le"] = "2020-01-01T00:00:00+01:00"
            json.dump(c, open(os.path.join(dos, "claire.f@example.com.json"), "w"))
            lancer()
            self.assertEqual(os.listdir(dos), [])
            self.assertEqual(corbeille.call_count, 2, "la conservation automatique ne touche pas à la boîte")

    def test_suppression_retentee_si_boite_injoignable(self):
        envois_panel = os.path.join(self.dossier, "envois-panel")
        os.makedirs(envois_panel)
        self.boite.mails = {1: en_octets([m for m in MAILS if m["id"] == "F04"][0], 0)}
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite), mock.patch.object(cycle, "analyser_file"), \
                mock.patch.object(cycle, "ENVOIS", envois_panel), \
                mock.patch.object(cycle, "mettre_a_la_corbeille", side_effect=[OSError("panne"), 1]):
            cycle.main()
            dos = os.path.join(self.dossier, "clients")
            k = json.load(open(os.path.join(dos, "kevin31@example.com.json")))
            json.dump({"action": "supprimer"}, open(os.path.join(envois_panel, f"{k['id']}-1700000000-suppression.json"), "w"))
            cycle.main()  # boîte injoignable : dossier gardé, demande gardée
            self.assertEqual(os.listdir(dos), ["kevin31@example.com.json"])
            cycle.main()  # cycle suivant : mails à la Corbeille puis dossier effacé
            self.assertEqual(os.listdir(dos), [])

    def test_file_echec_puis_a_verifier(self):
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite):
            cycle.relever()
        with mock.patch.object(analyse, "appeler_llm", side_effect=OSError("passerelle absente")):
            for _ in range(cycle.MAX_TENTATIVES):
                cycle.analyser_file()
        for d in self.demandes():
            if d["brut"]["texte"].rstrip().endswith("Message :"):
                continue  # formulaire sans message : analysé sans LLM dès le 1er passage
            self.assertEqual(d["tentatives"], cycle.MAX_TENTATIVES)
            self.assertEqual(d["analyse"]["etat"], "a_verifier")
            self.assertIn("sortie de l'agent invalide ou absente", d["analyse"]["doutes"])

    def test_reanalyse_apres_changement_de_schema(self):
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite):
            cycle.relever()
        with mock.patch.object(analyse, "appeler_llm", side_effect=OSError("passerelle absente")):
            for _ in range(cycle.MAX_TENTATIVES):
                cycle.analyser_file()
        avant = {d["id"]: d["analyse"] for d in self.demandes()}
        with mock.patch.object(cycle.schema, "VERSION", "99"), \
                mock.patch.object(analyse, "appeler_llm", side_effect=OSError("passerelle absente")) as llm:
            cycle.analyser_file()  # reprise ratée : ancienne analyse gardée, pas de nouvel essai
            self.assertEqual({d["id"]: d["analyse"] for d in self.demandes()}, avant)
            self.assertEqual({d["version_schema_agent"] for d in self.demandes()}, {"99"})
            n = llm.call_count
            cycle.analyser_file()
            self.assertEqual(llm.call_count, n)

    def test_pieces_jointes_stockees_sans_extension(self):
        self.boite.mails = {1: en_octets([m for m in MAILS if m["id"] == "H05"][0], 0)}
        with mock.patch("imaplib.IMAP4_SSL", return_value=self.boite):
            cycle.relever()
        d = self.demandes()[0]
        pj = d["brut"]["pieces_jointes"][0]
        chemin = os.path.join(self.dossier, "pieces", d["id"], pj["sha256"])
        self.assertTrue(os.path.isfile(chemin))
        self.assertNotIn(".", os.path.basename(chemin))
        self.assertEqual(oct(os.stat(chemin).st_mode & 0o777), "0o640")


class BoiteRW:
    """Boîte IMAP en mémoire, plusieurs dossiers ; la recherche est une sous-chaîne, comme un vrai serveur."""
    def __init__(self, dossiers, caps=("IMAP4REV1", "MOVE"), corbeille=True):
        self.d = dossiers  # {nom: {uid: octets}}
        self.capabilities = caps
        self.attr = {"Sent": "\\Sent", "Trash": "\\Trash" if corbeille else ""}
        self.cur = None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def login(self, u, p):
        pass

    def list(self):
        return "OK", [f'(\\HasNoChildren {self.attr.get(n, "")}) "/" {n}'.encode() for n in self.d]

    def select(self, nom, readonly=False):
        self.cur = nom
        return ("OK", [b"1"]) if nom in self.d else ("NO", [b""])

    def uid(self, cmd, *a):
        b = self.d[self.cur]
        if cmd == "SEARCH":
            champ, val = a[1].rsplit(" ", 1)
            champ, val = champ.replace("HEADER ", "").lower(), val.strip('"').lower()
            t = [u for u, m in b.items() if any(l.lower().startswith(champ + ":") and val in l.lower()
                                                 for l in m.decode().split("\r\n"))]
            return "OK", [" ".join(map(str, t)).encode()]
        if cmd == "FETCH":
            assert "BODY.PEEK[HEADER.FIELDS" in a[1]
            return "OK", [(b"1 (UID)", b[int(a[0])].split(b"\r\n\r\n")[0] + b"\r\n\r\n"), b")"]
        lot = [int(x) for x in a[0].split(",")]
        if cmd in ("MOVE", "COPY"):
            for u in lot:
                self.d[a[1]][max(self.d[a[1]], default=0) + 1] = b[u]
            if cmd == "MOVE":
                for u in lot:
                    del b[u]
            return "OK", [b""]
        if cmd == "STORE":
            self.marques = lot
            return "OK", [b""]
        if cmd == "EXPUNGE":
            for u in lot:
                del b[u]
            return "OK", [b""]
        raise AssertionError(cmd)


def m(de="", a="", mid="<x@y>"):
    return f"From: {de}\r\nTo: {a}\r\nMessage-ID: {mid}\r\nSubject: s\r\n\r\ncorps".encode()


class Corbeille(unittest.TestCase):
    ENV = {"IMAP_HOST": "h", "IMAP_USER": "u", "IMAP_PASSWORD": "p"}

    def boite(self, **kw):
        return BoiteRW({"INBOX": {1: m("Kevin <kevin@example.com>", "contact@exemple.fr", "<1@ex>"),
                                  2: m("xkevin@example.com", "contact@exemple.fr", "<2@ex>"),
                                  3: m("autre@example.org", "contact@exemple.fr", "<connu@ex>"),
                                  4: m("autre@example.org", "contact@exemple.fr", "<4@ex>")},
                        "Sent": {1: m("contact@exemple.fr", "kevin@example.com", "<r1@exemple.fr>"),
                                 2: m("contact@exemple.fr", "Kevin <KEVIN@example.com>, autre@example.org", "<r2@h>"),
                                 3: m("contact@exemple.fr", "kevin@example.com.evil.org", "<r3@h>")},
                        "Trash": {}}, **kw)

    def lancer(self, b, adresse="kevin@example.com", ids=("<connu@ex>",)):
        with mock.patch("imaplib.IMAP4_SSL", return_value=b):
            return cycle.mettre_a_la_corbeille(self.ENV, adresse, list(ids))

    def test_adresse_exacte_et_message_id(self):
        b = self.boite()
        self.assertEqual(self.lancer(b), 4)
        self.assertEqual(sorted(b.d["INBOX"]), [2, 4])  # sous-chaîne « xkevin » épargnée
        self.assertEqual(sorted(b.d["Sent"]), [3])      # domaine piégé épargné
        self.assertEqual(len(b.d["Trash"]), 4)          # rien d'effacé définitivement

    def test_sans_move_effacement_limite_aux_uid(self):
        b = self.boite(caps=("IMAP4REV1", "UIDPLUS"))
        self.assertEqual(self.lancer(b), 4)
        self.assertEqual((sorted(b.d["INBOX"]), sorted(b.d["Sent"]), len(b.d["Trash"])), ([2, 4], [3], 4))

    def test_sans_corbeille_rien_ne_bouge(self):
        b = self.boite(corbeille=False)
        with self.assertRaises(RuntimeError):
            self.lancer(b)
        self.assertEqual((len(b.d["INBOX"]), len(b.d["Sent"])), (4, 3))

    def test_entrees_douteuses_ignorees(self):
        with mock.patch("imaplib.IMAP4_SSL", side_effect=AssertionError("aucune connexion attendue")):
            self.assertEqual(cycle.mettre_a_la_corbeille(self.ENV, 'a" OR ALL "@x.fr', ['<a" b>', "pas-un-id"]), 0)
            self.assertEqual(cycle.mettre_a_la_corbeille(self.ENV, None, []), 0)


if __name__ == "__main__":
    unittest.main()
