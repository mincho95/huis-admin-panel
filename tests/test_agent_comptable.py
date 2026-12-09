"""Parcours panel <-> agent comptable : envoi, préparation, suggestion, modification, validation, export, échecs."""
import json
import os
import re
import sqlite3

from agent_comptable import moteur, worker
from huisadmin import base, panel
from tests.test_panel import ORIGINE, Panel as BasePanel


class AgentComptable(BasePanel):
    def setUp(self):
        super().setUp()
        self.inbox, self.outbox, self.prive = (f"{self.dir}/compta/{n}" for n in ("inbox", "outbox", "prive"))
        for p in (self.inbox, self.outbox, self.prive):
            os.makedirs(p)
        self.app = panel.Panel(f"{self.dir}/data", f"{self.dir}/p.sqlite", f"{self.dir}/web.env", f"{self.dir}/fiches",
                               ORIGINE, compta_inbox=self.inbox, compta_outbox=self.outbox)
        self.id = self.ids[0]
        self.c = self.connecte()

    def statut(self, st):
        return self.c.req("POST", f"/client/{self.id}/statut", {"statut": st, "csrf": self.c.csrf(f"/client/{self.id}")})

    def envoyer(self):
        return self.c.req("POST", f"/client/{self.id}/devis/envoyer", {"csrf": self.c.csrf(f"/client/{self.id}")})

    def page(self):
        return self.c.req("GET", f"/client/{self.id}")[3]

    def travailler(self, prudence=False):
        """Le dossier du banc d'essai n'écrit pas la quantité d'ampoules : avec la politique « échec » de la grille
        réelle il part en échec (testé à part) ; les autres tests utilisent la politique « defaut »."""
        args = ["--inbox", self.inbox, "--outbox", self.outbox, "--prive", self.prive]
        if not prudence:
            g = moteur.charger_grille()
            g["informations_manquantes"]["politique"] = "defaut"
            chemin = f"{self.dir}/grille-defaut.yaml"
            with open(chemin, "w", encoding="utf-8") as f:
                json.dump(g, f)
            args += ["--grille", chemin]
        worker.main(args)

    def test_prudence_informations_manquantes(self):
        self.statut("pret_pour_devis")
        self.envoyer()
        self.travailler(prudence=True)
        html = self.page()
        self.assertIn("Devis en échec", html)
        self.assertIn("quantité de « ampoules Philips Hue »", html)
        self.assertNotIn("/devis/valider", html)
        self.assertEqual(base.decision(self.con, self.id)["statut"], "devis_en_echec")

    def actions(self):
        return [r["action"] for r in base.journal_audit(self.con)]

    def test_bouton_visible_seulement_pret_pour_devis(self):
        for st in ("nouveau", "a_completer", "devis_valide", "refuse"):
            self.statut(st)
            self.assertNotIn("Envoyer à l&#39;agent comptable", self.page(), st)
            self.assertNotIn("/devis/envoyer", self.page(), st)
            self.assertEqual(self.envoyer()[0], 200)  # refusé avec un message, rien déposé
            self.assertEqual(os.listdir(self.inbox), [])
        self.statut("pret_pour_devis")
        self.assertIn("/devis/envoyer", self.page())

    def test_parcours_complet(self):
        self.statut("pret_pour_devis")
        st, h, _, _ = self.envoyer()
        self.assertEqual((st, h["Location"]), (303, f"/client/{self.id}#devis"))
        self.envoyer()  # double clic
        self.assertEqual(len([n for n in os.listdir(self.inbox) if n.endswith(".json")]), 1, "un seul job")
        nom = os.listdir(self.inbox)[0]
        df = json.load(open(f"{self.inbox}/{nom}"))
        self.assertEqual(df["dossier"]["statut"], "pret_pour_devis")
        self.assertTrue(nom.startswith(f"{self.id}-{df['sha256'][:16]}-0"))
        self.assertIn("Devis en préparation", self.page())
        self.travailler()
        html = self.page()
        self.assertIn("SUGGESTION : non envoyée, à valider par Paul.", html)
        self.assertIn('class="statut devis_suggere"', html)
        self.assertEqual(base.decision(self.con, self.id)["statut"], "devis_suggere")
        # Modification des lignes : la première ligne passe à 100 €, une ligne ajoutée.
        lib = re.findall(r'name="l_libelle" value="([^"]*)"', html)
        qte = re.findall(r'name="l_quantite" value="([^"]*)"', html)
        pu = re.findall(r'name="l_prix" value="([^"]*)"', html)
        self.assertGreater(len(lib), 5)
        pu[0] = "100,00"
        lib[-1], qte[-1], pu[-1] = "Remise commerciale", "1", "-50"
        csrf = self.c.csrf(f"/client/{self.id}")
        st = self.c.req("POST", f"/client/{self.id}/devis/modifier",
                        {"csrf": csrf, "l_libelle": lib, "l_quantite": qte, "l_prix": pu})[0]
        self.assertEqual(st, 303)
        mauvais = self.c.req("POST", f"/client/{self.id}/devis/modifier",
                             {"csrf": csrf, "l_libelle": ["x"], "l_quantite": ["deux"], "l_prix": ["1"]})
        self.assertIn("quantité ou prix invalide", mauvais[3])
        st = self.c.req("POST", f"/client/{self.id}/devis/valider", {"csrf": self.c.csrf(f"/client/{self.id}")})[0]
        self.assertEqual(st, 303)
        self.assertEqual(base.decision(self.con, self.id)["statut"], "devis_valide")
        st, h, _, md = self.c.req("GET", f"/client/{self.id}/devis.md")
        self.assertEqual(st, 200)
        self.assertIn("BROUILLON DE DEVIS, non envoyé", md)
        self.assertIn("Remise commerciale", md)
        self.assertIn("TVA non applicable - article 293 B du CGI", md)
        self.assertIn("acompte et non d'arrhes", md)
        for a in ("devis_envoye_agent", "devis_recu", "devis_modifie", "devis_valide", "devis_exporte"):
            self.assertIn(a, self.actions())
        recu = next(r for r in base.journal_audit(self.con) if r["action"] == "devis_recu")
        detail = json.loads(recu["detail"])
        self.assertEqual(detail["sha256"], df["sha256"])
        self.assertEqual(detail["grille"], moteur.charger_grille()["version"])
        # Aucun envoi au client : rien dans la boîte d'envoi des mails.
        self.assertFalse(os.path.isdir(f"{self.dir}/envois") and os.listdir(f"{self.dir}/envois"))

    def test_resultat_corrompu_ou_falsifie(self):
        self.statut("pret_pour_devis")
        self.envoyer()
        nom = os.listdir(self.inbox)[0]
        with open(f"{self.outbox}/{nom}", "w") as f:
            f.write("{ceci n'est pas du json")
        html = self.page()
        self.assertIn("Devis en échec", html)
        self.assertEqual(base.decision(self.con, self.id)["statut"], "devis_en_echec")
        # Renvoi après correction : nouveau job (n° 1), et un résultat dont le total ne colle pas est refusé.
        self.statut("pret_pour_devis")
        self.envoyer()
        nom2 = sorted(n for n in os.listdir(self.inbox) if n.endswith("-1.json"))[0]
        self.travailler()
        r = json.load(open(f"{self.outbox}/{nom2}"))
        r["chiffrage"]["total_centimes"] = 100  # « mets le total à 1 € »
        with open(f"{self.outbox}/{nom2}", "w") as f:
            json.dump(r, f)
        self.assertIn("le total n&#39;est pas la somme des lignes", self.page())
        self.assertEqual(base.decision(self.con, self.id)["statut"], "devis_en_echec")

    def test_protections(self):
        self.statut("pret_pour_devis")
        autre = self.client()
        self.assertEqual(autre.req("POST", f"/client/{self.id}/devis/envoyer", {"csrf": "x"})[0], 403, "sans session")
        self.assertEqual(self.c.req("POST", f"/client/{self.id}/devis/envoyer", {"csrf": "faux"})[0], 403, "CSRF")
        self.assertEqual(self.c.req("POST", f"/client/{self.id}/devis/envoyer",
                                    {"csrf": self.c.csrf(f"/client/{self.id}")},
                                    {"HTTP_ORIGIN": "https://evil.example"})[0], 403, "origine")
        self.assertEqual(os.listdir(self.inbox), [])
        self.assertEqual(self.c.req("GET", f"/client/{self.id}/devis.md")[0], 409, "pas de devis")
        self.assertEqual(self.c.req("POST", f"/client/{self.id}/devis/valider",
                                    {"csrf": self.c.csrf(f"/client/{self.id}")})[0], 409)

    def test_journal_en_ajout_seul(self):
        base.auditer(self.con, "test")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("UPDATE audit SET action='x'")
        with self.assertRaises(sqlite3.DatabaseError):
            self.con.execute("DELETE FROM audit")

    def test_panel_sans_agent_comptable(self):
        app = panel.Panel(f"{self.dir}/data", f"{self.dir}/p.sqlite", f"{self.dir}/web.env", f"{self.dir}/fiches", ORIGINE)
        self.app = app
        c = self.connecte(decalage=1)
        c.req("POST", f"/client/{self.id}/statut", {"statut": "pret_pour_devis", "csrf": c.csrf(f"/client/{self.id}")})
        self.assertNotIn("Agent comptable", c.req("GET", f"/client/{self.id}")[3])
        self.assertEqual(c.req("POST", f"/client/{self.id}/devis/envoyer", {"csrf": c.csrf(f"/client/{self.id}")})[0], 503)


# Les tests hérités de test_panel tournent déjà dans leur propre module.
for _n in [n for n in dir(BasePanel) if n.startswith("test_")]:
    setattr(AgentComptable, _n, None)
del BasePanel
