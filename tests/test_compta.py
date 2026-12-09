"""Onglet Comptabilité : chaque indicateur, cas limites, fuseau Europe/Paris, accès, lecture seule, CSV, mode démo."""
import datetime
import hashlib
import json
import os
import re
import time
import unittest

from huisadmin import base, compta, compta_demo, panel
from tests import test_agent_comptable as tac

P = compta.PARIS
MAINTENANT = datetime.datetime(2026, 11, 16, 12, 0, tzinfo=P)


def res_ok(total, genere, services=None, hors_cible=False, surface=120, nb=10, alertes=(), stats=None, net=100000):
    lignes = [{"code": "x", "libelle": "x", "nature": "service", "quantite": 1, "prix_unitaire_centimes": total,
               "montant_centimes": total}]
    r = {"statut": "devis_suggere", "genere_le": genere.isoformat(), "grille_version": "g1",
         "modele": {"nom": "m", "sha256": None}, "classification": "modele",
         "chiffrage": {"lignes": lignes, "total_centimes": total, "total_services_centimes": services or total,
                       "total_marchandises_centimes": 0, "hors_cible": hors_cible, "surface_m2_retenue": surface,
                       "nb_appareils": nb, "alertes": [{"type": a, "detail": ""} for a in alertes],
                       "estimation_marge": {"cout_materiel_centimes": 0, "cotisations_centimes": 0,
                                            "heures_estimees": 10.0, "net_centimes": net}}}
    if stats:
        r["modele_stats"] = stats
    return r


def rec(recu, statut="nouveau", jobs=(), complet=None, types=("volets",), id_="0" * 16, nom="Client", paiements=()):
    """Passe par compta.enregistrement, comme les vraies données. jobs = [(déposé, résultat, validé, lignes)]."""
    f = {"id": id_, "expediteur": {"nom": nom}, "statut": statut, "messages": [{"recu_le": recu.isoformat()}],
         "equipements_existants": [{"type": t} for t in types]}
    rows = [{"job": f"{id_}-{n}", "depose": d.timestamp(), "resultat": json.dumps(r) if r else None,
             "valide": v.timestamp() if v else None, "lignes_modifiees": json.dumps(l) if l else None}
            for n, (d, r, v, l) in enumerate(jobs)]
    pai = [{"nature": n, "montant_centimes": m, "recu_le": d.date().isoformat()} for n, m, d in paiements]
    return compta.enregistrement(f, rows[::-1], complet.timestamp() if complet else None, pai)


def jour(n, h=12):
    return MAINTENANT - datetime.timedelta(days=n, hours=12 - h)


class Indicateurs(unittest.TestCase):
    def test_periode_vide(self):
        i = compta.tout([], "30j", MAINTENANT)
        self.assertEqual(i["compteurs"]["demandes"], 0)
        self.assertIsNone(i["compteurs"]["taux_complets"])
        self.assertEqual(i["montants"]["total_suggere"], 0)
        self.assertIsNone(i["montants"]["moyen"])
        self.assertIsNone(i["montants"]["ecart_moyen"])
        self.assertEqual(i["marge"]["suggeres"]["net_par_heure"], None)
        self.assertEqual([d["n"] for d in i["delais"]], [0, 0, 0, 0])
        self.assertEqual(i["agent"]["envois"], 0)
        self.assertIsNone(i["agent"]["part_confiance_faible"])
        self.assertEqual(len(i["semaines"]), 6)  # du lundi 12/10 au lundi 16/11, toutes à zéro
        self.assertEqual(compta.tout([], "tout", MAINTENANT)["semaines"], [])

    def test_un_seul_dossier_complet_jusqu_a_validation(self):
        valide = [{"libelle": "x", "quantite": 1, "prix_unitaire_centimes": 520000, "montant_centimes": 520000}]
        r = rec(jour(10), "devis_valide", complet=jour(8),
                jobs=[(jour(7), res_ok(500000, jour(7) + datetime.timedelta(seconds=30),
                                       stats={"duree_s": 9.0, "appareils_analyses": 4, "confiance_faible": 1}),
                       jour(5), valide)])
        i = compta.tout([r], "30j", MAINTENANT)
        self.assertEqual([e["n"] for e in i["entonnoir"]], [1, 1, 1, 1])
        self.assertEqual(i["compteurs"]["taux_valide"], 100.0)
        m = i["montants"]
        self.assertEqual((m["total_suggere"], m["total_valide"], m["ecart_moyen"]), (500000, 520000, 20000))
        self.assertEqual(m["ecart_moyen_abs_pct"], 4.0)
        d = {x["libelle"]: x for x in i["delais"]}
        self.assertAlmostEqual(d["Réception → informations complètes"]["moyenne"], 2.0)
        self.assertAlmostEqual(d["Devis suggéré → devis validé"]["moyenne"], 2.0, places=2)
        self.assertAlmostEqual(d["Réception → devis validé"]["moyenne"], 5.0)
        a = i["agent"]
        self.assertEqual((a["envois"], a["succes"], a["echecs"]), (1, 1, 0))
        self.assertAlmostEqual(a["latence"]["mediane"], 30.0)
        self.assertEqual(a["part_confiance_faible"], 25.0)
        self.assertEqual(i["points"], [("0" * 16, 500000, 520000)])
        self.assertEqual(i["marge"]["valides"]["net"], 100000)

    def test_dossiers_en_echec_et_sans_devis(self):
        echec = {"statut": "devis_en_echec", "genere_le": jour(3).isoformat(), "chiffrage": None, "modele": None,
                 "grille_version": "g1", "classification": None}
        recs = [rec(jour(5), "devis_en_echec", jobs=[(jour(4), echec, None, None)], id_="a" * 16),
                rec(jour(5), "nouveau", id_="b" * 16),
                rec(jour(5), "devis_en_preparation", jobs=[(jour(1), None, None, None)], id_="c" * 16)]
        i = compta.tout(recs, "30j", MAINTENANT)
        self.assertEqual(i["compteurs"]["en_echec"], 1)
        self.assertEqual(i["compteurs"]["suggeres"], 0)
        self.assertEqual(i["compteurs"]["complets"], 2)  # échec + en préparation (passés par « prêt »)
        self.assertEqual((i["agent"]["envois"], i["agent"]["echecs"]), (1, 1))  # le job sans résultat n'est pas compté
        self.assertEqual(i["montants"]["nb_suggeres"], 0)
        self.assertEqual(i["surfaces"], [(lib, 0) for _, _, lib in compta.TRANCHES_SURFACE])

    def test_ancien_echec_puis_suggestion_et_hors_cible(self):
        echec = {"statut": "devis_en_echec", "genere_le": jour(6).isoformat(), "chiffrage": None}
        r = rec(jour(9), "devis_suggere", jobs=[(jour(7), echec, None, None),
                                                (jour(5), res_ok(499000, jour(5), hors_cible=True, surface=40, nb=3,
                                                                 alertes=["hors_cible", "vie_privee"]), None, None)])
        i = compta.tout([r], "30j", MAINTENANT)
        self.assertEqual(i["compteurs"]["hors_cible"], 1)
        self.assertEqual(i["agent"]["taux_succes"], 50.0)
        self.assertEqual(dict(i["surfaces"])["< 60 m²"], 1)
        self.assertEqual(dict(i["appareils"])["0–9"], 1)
        self.assertEqual(dict(i["agent"]["alertes"]), {"hors_cible": 1, "vie_privee": 1})

    def test_valeurs_extremes(self):
        gros = rec(jour(2), "devis_suggere", jobs=[(jour(1), res_ok(10**9, jour(1), surface=100000, nb=10**6), None,
                                                    None)])
        rien = rec(jour(2), "devis_valide", jobs=[(jour(1), res_ok(0, jour(1)), jour(0), None)], id_="1" * 16)
        i = compta.tout([gros, rien], "7j", MAINTENANT)
        self.assertEqual(i["montants"]["total_suggere"], 10**9)
        self.assertEqual(i["montants"]["nb_compares"], 0)  # suggestion à 0 € : pas d'écart en % (division par 0)
        self.assertEqual(dict(i["surfaces"])["≥ 300 m²"], 1)
        self.assertEqual(dict(i["appareils"])["≥ 80"], 1)
        # date illisible : ignorée par la période, gardée dans « tout »
        f = {"id": "2" * 16, "statut": "nouveau", "messages": [{"recu_le": "pas une date"}]}
        r = compta.enregistrement(f, [])
        self.assertIsNone(r["recu"])
        self.assertEqual(compta.filtrer([r], "7j", MAINTENANT), [])
        self.assertEqual(compta.filtrer([r], "tout", MAINTENANT), [r])

    def test_fuseau_europe_paris(self):
        # Minuit à Paris : le 10/11 à 00:30 (Paris) = le 09/11 à 23:30 UTC, il est bien dans les 7 derniers jours.
        dans = rec(datetime.datetime(2026, 11, 9, 23, 30, tzinfo=datetime.timezone.utc), id_="a" * 16)
        hors = rec(datetime.datetime(2026, 11, 9, 22, 30, tzinfo=datetime.timezone.utc), id_="b" * 16)
        self.assertEqual(compta.debut_periode("7j", MAINTENANT).isoformat(), "2026-11-10T00:00:00+01:00")
        self.assertEqual([r["id"] for r in compta.filtrer([dans, hors], "7j", MAINTENANT)], ["a" * 16])
        # Changement d'heure (29/03/2026) : une semaine de 167 h reste une seule semaine, du lundi au dimanche.
        m = datetime.datetime(2026, 4, 1, 12, tzinfo=P)
        lundi = rec(datetime.datetime(2026, 3, 23, 0, 30, tzinfo=P), id_="c" * 16)
        dimanche = rec(datetime.datetime(2026, 3, 29, 23, 30, tzinfo=P), id_="d" * 16)
        semaines = compta.par_semaine([lundi, dimanche], "tout", m)
        self.assertEqual([(s.isoformat(), n) for s, n, _ in semaines], [("2026-03-23", 2), ("2026-03-30", 0)])
        # Une date ISO sans fuseau est lue comme heure de Paris.
        self.assertEqual(compta._date("2026-07-01T10:00:00").utcoffset(), datetime.timedelta(hours=2))

    def test_tri_et_csv(self):
        a = rec(jour(3), "devis_valide", nom="=HYPERLINK(\"http://x\")", id_="a" * 16,
                jobs=[(jour(2), res_ok(600000, jour(2)), jour(1),
                       [{"libelle": "x", "quantite": 1, "prix_unitaire_centimes": 550000, "montant_centimes": 550000}])])
        b = rec(jour(4), "nouveau", nom="Bob", id_="b" * 16)
        self.assertEqual([r["id"] for r in compta.tableau([a, b], "recu", "asc")], ["b" * 16, "a" * 16])
        self.assertEqual([r["id"] for r in compta.tableau([a, b], "ecart", "desc")], ["a" * 16, "b" * 16])
        sans = compta.csv_dossiers([a, b])
        self.assertNotIn("Bob", sans)
        self.assertNotIn("HYPERLINK", sans)
        avec = compta.csv_dossiers([a, b], avec_noms=True)
        self.assertIn("'=HYPERLINK", avec)  # formule neutralisée
        self.assertIn(";6000.00;5500.00;-500.00;", avec)
        ind = compta.csv_indicateurs(compta.tout([a, b], "30j", MAINTENANT), "30j")
        self.assertIn("devis_valides_total;5500.00;EUR", ind)
        self.assertNotIn("Bob", ind)

    def test_jauge_tva_seulement_annee_civile(self):
        # Devis de 5 000 € dont 3 000 € de prestations (60 %) : acompte de 2 000 € payé cette année.
        r1 = rec(jour(30), "devis_valide", jobs=[(jour(29), res_ok(500000, jour(29), services=300000), jour(28), None)],
                 paiements=[("acompte", 200000, jour(20))])
        # Dossier de l'an dernier : son solde payé en 2025 ne compte pas, son acompte de 2026 compte.
        r2 = rec(jour(400), "devis_valide", id_="1" * 16,
                 jobs=[(jour(399), res_ok(500000, jour(399), services=300000), jour(398), None)],
                 paiements=[("solde", 300000, jour(380)), ("acompte", 100000, jour(300))])
        # Paiement sans devis chiffré : compté entièrement en prestations (prudence).
        r3 = rec(jour(10), "devis_en_cours", id_="2" * 16, paiements=[("acompte", 50000, jour(5))])
        j = compta.jauge_tva([r1, r2, r3], MAINTENANT)
        self.assertEqual(j["annee"], 2026)
        self.assertEqual(j["encaisse"], 200000 + 100000 + 50000)
        self.assertEqual(j["services"], 120000 + 60000 + 50000)
        self.assertEqual(j["pct"], round(100 * 230000 / compta.SEUIL_TVA_SERVICES, 1))
        self.assertEqual(j["projection"], 300000)  # devis validés cette année (r1 seulement)

    def test_encaissements(self):
        v = lambda id_, total, pai: rec(jour(40), "devis_valide", id_=id_, paiements=pai,
                                        jobs=[(jour(39), res_ok(total, jour(39)), jour(38), None)])
        recs = [v("a" * 16, 500000, [("acompte", 200000, jour(30))]),
                v("b" * 16, 400000, [("acompte", 200000, jour(30)), ("solde", 250000, jour(5))]),  # payé en trop
                v("c" * 16, 300000, []), rec(jour(3), "nouveau", id_="d" * 16)]
        e = compta.encaissements(recs)
        self.assertEqual((e["encaisse"], e["acomptes"], e["soldes"], e["nb"]), (650000, 400000, 250000, 3))
        self.assertEqual(e["reste"], 300000 + 0 + 300000)  # jamais négatif
        self.assertEqual(e["valides_sans_paiement"], 1)
        self.assertEqual(e["taux_encaisse"], round(100 * (200000 + 400000) / 1200000, 1))
        self.assertEqual(compta.encaissements([])["taux_encaisse"], None)
        self.assertIn("encaisse_eur", compta.csv_dossiers(recs).splitlines()[0])
        self.assertIn("reste_a_encaisser_devis_valides;6000.00;EUR", compta.csv_indicateurs(
            compta.tout(recs, "tout", MAINTENANT), "tout"))

    def test_lire_paiement(self):
        auj = datetime.date(2026, 11, 16)
        ok = lambda m, d="2026-11-16", n="acompte": panel.lire_paiement({"nature": n, "montant": m, "recu_le": d}, auj)
        self.assertEqual(ok("1 234,56"), ("acompte", 123456, "2026-11-16"))
        self.assertEqual(ok("2659 €")[1], 265900)
        self.assertEqual(ok("0.5")[1], 50)
        for m in ("0", "-5", "12.345", "1e3", "abc", "", "10000001", "1,2,3"):
            self.assertIsNone(ok(m)[1], m)
        self.assertEqual(ok("1000000")[1], 100_000_000)  # 1 000 000 € : plafond inclus
        self.assertIsNone(ok("1000000,01")[1])
        for d in ("2026-11-17", "2019-12-31", "16/11/2026", ""):
            self.assertIsNone(ok("10", d)[2], d)
        self.assertIsNone(ok("10", n="cadeau")[0])

    def test_performance_quelques_milliers(self):
        recs = []
        for k in range(30):
            recs += compta_demo.enregistrements(MAINTENANT - datetime.timedelta(days=k * 3))
        self.assertGreaterEqual(len(recs), 3000)
        t = time.perf_counter()
        for p in compta.PERIODES:
            compta.tout(compta.filtrer(recs, p, MAINTENANT), p, MAINTENANT)
        compta.csv_dossiers(recs)
        self.assertLess(time.perf_counter() - t, 2.0)

    def test_demo(self):
        recs = compta_demo.enregistrements(MAINTENANT)
        self.assertGreaterEqual(len(recs), 100)
        self.assertTrue(all(r["id"].startswith("de") and r["nom"].startswith("Client démo") for r in recs))
        dates = [r["recu"] for r in recs]
        self.assertGreater(max(dates) - min(dates), datetime.timedelta(days=120))  # plusieurs mois
        self.assertTrue(all(d <= MAINTENANT for r in recs for d in (r["recu"], r["complet"], r["suggere_le"],
                                                                   r["valide_le"]) if d))


class Onglet(unittest.TestCase):
    """Dans le vrai panel : accès, lecture seule, export, parcours réel avec l'agent comptable."""

    def setUp(self):
        self.h = tac.AgentComptable("test_parcours_complet")
        self.h.setUp()

    def tearDown(self):
        self.h.tearDown()

    def empreinte(self):
        """Tout ce que l'onglet ne doit pas modifier : fichiers des dossiers, fiches, boîtes, base (hors sessions,
        limites de connexion et journal d'audit)."""
        h, morceaux = self.h, []
        for racine in (f"{h.dir}/data", f"{h.dir}/fiches", h.inbox, h.outbox):
            for d, _, noms in sorted(os.walk(racine)):
                for n in sorted(noms):
                    with open(os.path.join(d, n), "rb") as f:
                        morceaux.append(n.encode() + hashlib.sha256(f.read()).digest())
        con = base.ouvrir(f"{h.dir}/p.sqlite")
        for t in ("decisions", "notes", "devis", "comptes", "paiements"):
            morceaux.append(repr([tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY 1")]).encode())
        con.close()
        return hashlib.sha256(b"".join(morceaux)).hexdigest()

    def test_acces_refuse_sans_session(self):
        c = self.h.client()
        for chemin in ("/comptabilite", "/comptabilite?periode=tout", "/comptabilite.csv?quoi=dossiers&noms=1"):
            st, hd, _, corps = c.req("GET", chemin)
            self.assertEqual((st, hd.get("Location")), (303, "/connexion"), chemin)
            self.assertNotIn("Client", corps)
        self.assertEqual(c.req("POST", "/comptabilite")[0], 405)

    def test_parcours_reel_et_lecture_seule(self):
        h = self.h
        h.statut("pret_pour_devis")
        h.envoyer()
        h.travailler()
        h.page()  # le panel relit le résultat (synchronisation, en dehors de l'onglet)
        st = h.c.req("POST", f"/client/{h.id}/devis/valider", {"csrf": h.c.csrf(f"/client/{h.id}")})[0]
        self.assertEqual(st, 303)
        avant, audit_avant = self.empreinte(), len(base.journal_audit(h.con, 10**6))
        st, hd, _, html = h.c.req("GET", "/comptabilite?periode=tout")
        self.assertEqual(st, 200)
        self.assertNotIn("MODE DÉMO", html)
        self.assertIn('class="statut devis_valide"', html)
        self.assertIn(f'href="/client/{h.id}"', html)
        self.assertIn("default-src 'none'", hd["Content-Security-Policy"])
        self.assertNotRegex(html, r"\sstyle=|<script>|<script [^s]|https?://(?!www\.w3)")  # CSP : rien d'inline ni d'externe
        for k in ("Devis suggérés", "Devis validés", "Entonnoir", "Santé de l'agent comptable", "Seuil de franchise"):
            self.assertIn(k, html)
        r = compta.collecter(h.app)
        self.assertEqual(len(r), len(list(h.app._clients())))
        moi = next(x for x in r if x["id"] == h.id)
        self.assertTrue(moi["a_suggere"] and moi["a_valide"] and moi["complet"] and moi["marge"])
        self.assertEqual(moi["total_valide"], moi["total_suggere"])
        for chemin in ("/comptabilite?periode=7j&statut=devis_valide&tri=ecart&ordre=asc",
                       "/comptabilite?periode=nimporte&statut=<x>&tri=;drop&ordre=x"):
            self.assertEqual(h.c.req("GET", chemin)[0], 200)
        st, hd, _, csv_ = h.c.req("GET", "/comptabilite.csv?periode=tout&quoi=dossiers")
        self.assertEqual(st, 200)
        self.assertIn("attachment", hd["Content-Disposition"])
        self.assertIn(h.id, csv_)
        self.assertNotIn(";nom;", csv_)
        self.assertIn(";nom;", h.c.req("GET", "/comptabilite.csv?periode=tout&quoi=dossiers&noms=1")[3])
        self.assertEqual(h.c.req("GET", "/comptabilite.csv?quoi=autre")[0], 400)
        self.assertEqual(self.empreinte(), avant, "l'onglet ne doit rien modifier")
        exports = [x for x in base.journal_audit(h.con, 10**6)[:-audit_avant or None]]
        self.assertEqual([x["action"] for x in exports], ["export_comptabilite"] * 2)  # seuls les exports sont tracés

    def test_paiements_saisie_suppression_et_onglet(self):
        h = self.h
        url = f"/client/{h.id}"
        h.statut("devis_en_cours")
        csrf = h.c.csrf(url)
        self.assertIn('id="paiements"', h.c.req("GET", url)[3])
        st = h.c.req("POST", url + "/paiement", {"csrf": csrf, "nature": "acompte", "montant": "2 000,50",
                                                 "recu_le": "2026-11-10"})[0]
        self.assertEqual(st, 303)
        html = h.c.req("GET", url)[3]
        self.assertIn("2 000,50", html.replace("\u202f", " ").replace("\xa0", " "))
        # Saisie invalide : refusée, rien n'est écrit, la saisie est renvoyée à l'écran.
        st, _, _, html = h.c.req("POST", url + "/paiement", {"csrf": csrf, "nature": "acompte", "montant": "-3",
                                                              "recu_le": "2026-11-10"})
        self.assertEqual(st, 200)
        self.assertIn("Paiement non enregistré", html)
        # Sans jeton CSRF : refusé.
        self.assertEqual(h.c.req("POST", url + "/paiement", {"nature": "solde", "montant": "10",
                                                             "recu_le": "2026-11-10"})[0], 403)
        rows = base.paiements(h.con, h.id)
        self.assertEqual([(r["nature"], r["montant_centimes"], r["recu_le"]) for r in rows],
                         [("acompte", 200050, "2026-11-10")])
        moi = next(x for x in compta.collecter(h.app) if x["id"] == h.id)
        self.assertEqual(moi["encaisse"], 200050)
        self.assertIn("Encaissé (saisi)", h.c.req("GET", "/comptabilite?periode=tout")[3])
        # Suppression d'une saisie erronée ; un autre numéro ou un autre dossier : 404.
        self.assertEqual(h.c.req("POST", f"{url}/paiement/999/supprimer", {"csrf": csrf})[0], 404)
        self.assertEqual(h.c.req("POST", f"{url}/paiement/{rows[0]['n']}/supprimer", {"csrf": csrf})[0], 303)
        self.assertEqual(base.paiements(h.con, h.id), [])
        actions = [(x["action"], x["cible"]) for x in base.journal_audit(h.con, 50)]
        self.assertIn(("paiement_ajoute", h.id), actions)
        self.assertIn(("paiement_supprime", h.id), actions)

    def test_dossier_en_preparation_pas_synchronise_par_l_onglet(self):
        h = self.h
        h.statut("pret_pour_devis")
        h.envoyer()
        h.travailler()  # résultat posé dans outbox/, pas encore relu par le panel
        h.c.req("GET", "/comptabilite?periode=tout")
        self.assertEqual(base.decision(h.con, h.id)["statut"], "devis_en_preparation")

    def test_periode_vide_affichee_proprement(self):
        html = self.h.c.req("GET", "/comptabilite?periode=7j")[3]
        # les demandes du banc d'essai datent de leur relève : la période peut être vide ou non, la page tient
        self.assertTrue("Aucune donnée sur la période." in html or "Demandes reçues" in html)

    def test_demo_seulement_en_local(self):
        h = self.h
        app = panel.Panel(f"{h.dir}/data", f"{h.dir}/p.sqlite", f"{h.dir}/web.env", f"{h.dir}/fiches", tac.ORIGINE,
                          demo_compta=True)
        h.app = app
        c = h.connecte(1)  # code TOTP suivant : l'anti-rejeu refuse deux connexions sur le même code
        html = c.req("GET", "/comptabilite?periode=tout")[3]
        self.assertIn("MODE DÉMO", html)
        self.assertIn("Client démo 001", html)
        self.assertNotIn('href="/client/de', html)  # pas de lien vers des dossiers qui n'existent pas
        self.assertIn("-demo.csv", c.req("GET", "/comptabilite.csv?quoi=dossiers")[1]["Content-Disposition"])
        # Depuis une autre adresse que la boucle locale : jamais de démo.
        c.ip = "192.168.1.20"
        self.assertNotIn("MODE DÉMO", c.req("GET", "/comptabilite?periode=tout")[3])
        # Derrière le tunnel (production) : l'option est ignorée même si elle est demandée.
        tunnel = panel.Panel(f"{h.dir}/data", f"{h.dir}/p.sqlite", f"{h.dir}/web.env", f"{h.dir}/fiches", tac.ORIGINE,
                             demo_compta=True, via_socket_tunnel=True)
        self.assertFalse(tunnel.demo_compta)


if __name__ == "__main__":
    unittest.main()
