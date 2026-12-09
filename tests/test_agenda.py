"""Calendrier : heures Paris/UTC, validation, .ics, accès, mails de rendez-vous (aperçu, simulation, dépôt, ingestion),
conflits, accueil, rappels. Données synthétiques, dossiers temporaires, AUCUN réseau (faux SMTP local pour l'ingestion)."""
import datetime
import email
import email.policy
import glob
import hashlib
import html as htmlmod
import json
import os
import re
import shutil
import socket
import ssl
import tempfile
import unittest
from unittest import mock

from huisadmin import agenda, base, cycle, mail_devis, panel_agenda
from tests import test_devis_pdf as tdp
from tests import test_mail_devis as tmd

EXP = "contact@exemple.fr"
ENTREPRISE = {"nom_commercial": "Huis", "telephone": "01 02 03 04 05", "email": EXP}
H_ETE, H_HIVER = "2026-07-15T10:00", "2026-01-15T10:00"


def deplier(ics):
    """Analyseur minimal : lignes dépliées (RFC 5545), liste de (nom, valeur) hors paramètres."""
    assert "\r\n" in ics
    return [tuple(l.split(":", 1)) for l in ics.replace("\r\n ", "").split("\r\n") if l]


def valeurs(ics, nom):
    return [v for k, v in deplier(ics) if k.split(";")[0] == nom]


def ligne_ev(n=1, debut="2026-11-24T13:00:00Z", fin="2026-11-24T14:00:00Z", lieu="", sequence=0, type_="rdv_devis",
             titre="Titre", statut="prevu"):
    return {"n": n, "debut": debut, "fin": fin, "lieu": lieu, "sequence": sequence, "type": type_, "titre": titre,
            "statut": statut}


# --- 1. heures et saisie ----------------------------------------------------------------------------------------
class Heures(unittest.TestCase):
    def test_hiver_et_ete(self):
        self.assertEqual(agenda.iso(agenda.de_paris(H_HIVER)), "2026-01-15T09:00:00Z")
        self.assertEqual(agenda.iso(agenda.de_paris(H_ETE)), "2026-07-15T08:00:00Z")

    def test_heure_inexistante_refusee(self):
        with self.assertRaises(agenda.ErreurSaisie):
            agenda.de_paris("2026-03-29T02:30")

    def test_heure_ambigue_premiere_occurrence(self):
        self.assertEqual(agenda.iso(agenda.de_paris("2026-10-25T02:30")), "2026-10-25T00:30:00Z")  # +02:00

    def test_saisie_invalide(self):
        for s in ("", None, "2026-02-30T10:00", "2026-11-24 14:00", "demain", "2026-11-24T25:00"):
            with self.subTest(s=s), self.assertRaises(agenda.ErreurSaisie):
                agenda.de_paris(s)

    def test_aller_retour_saisie(self):
        for s in (H_HIVER, H_ETE, "2026-10-25T02:30"):
            self.assertEqual(agenda.saisie(agenda.iso(agenda.de_paris(s))), s)

    def test_date_longue(self):
        self.assertEqual(agenda.date_longue("2026-11-24T13:00:00Z"), "mardi 24 novembre 2026 à 14 h 00")
        self.assertEqual(agenda.date_longue("2026-07-14T07:05:00Z"), "mardi 14 juillet 2026 à 9 h 05")
        self.assertEqual(agenda.date_longue("2026-12-01T09:00:00Z"), "mardi 1er décembre 2026 à 10 h 00")

    def test_duree(self):
        d = "2026-11-24T13:00:00Z"
        for fin, attendu in (("2026-11-24T14:30:00Z", "1 h 30"), ("2026-11-24T13:45:00Z", "45 min"),
                             ("2026-11-24T15:00:00Z", "2 h"), ("2026-11-27T13:00:00Z", "3 jours"),
                             ("2026-11-25T13:00:00Z", "1 jour")):
            self.assertEqual(agenda.duree(d, fin), attendu)


class Validation(unittest.TestCase):
    def champs(self, **kw):
        c = {"type": "rdv_devis", "statut": "prevu", "client_id": "", "titre": "RDV", "debut": "2026-11-24T14:00",
             "fin": "2026-11-24T15:00", "lieu": " Rue  A ", "notes": "a\r\nb", "devis_ref": ""}
        c.update(kw)
        return c

    def refus(self, **kw):
        with self.assertRaises(agenda.ErreurSaisie):
            agenda.valider(self.champs(**kw), {"abc"})

    def test_ok(self):
        v = agenda.valider(self.champs(client_id="abc", devis_ref="DEV-2026-0001-v2"), {"abc"})
        self.assertEqual((v["debut"], v["fin"], v["lieu"], v["notes"], v["client_id"]),
                         ("2026-11-24T13:00:00Z", "2026-11-24T14:00:00Z", "Rue A", "a\nb", "abc"))
        self.assertIsNone(agenda.valider(self.champs(), set())["client_id"])

    def test_type_et_statut_inconnus(self):
        self.refus(type="inconnu")
        self.refus(type=None)
        self.refus(statut="bizarre")

    def test_fin_avant_debut(self):
        self.refus(fin="2026-11-24T14:00")
        self.refus(fin="2026-11-24T13:00")

    def test_client_inconnu(self):
        self.refus(client_id="zzz")

    def test_reference_devis_invalide(self):
        for r in ("DEV-2026-12", "devis", "DEV-2026-0001; DROP", "DEV-26-0001"):
            with self.subTest(r=r):
                self.refus(devis_ref=r)

    def test_titre_vide_ou_trop_long(self):
        self.refus(titre="")
        self.refus(titre="   ")
        self.refus(titre="x" * (agenda.TITRE_MAX + 1))


# --- 2. .ics ------------------------------------------------------------------------------------------------------
class Ics(unittest.TestCase):
    def test_lignes_75_octets_et_crlf(self):
        ev = ligne_ev(lieu="é" * 200 + " ; , \\ " + "à" * 100)
        for ics in (agenda.ics_client(ev, "creation", ENTREPRISE),
                    agenda.flux([ligne_ev(titre="Rendez-vous très éloigné " * 8, lieu=ev["lieu"])])):
            brut = ics.encode()
            self.assertTrue(brut.endswith(b"\r\n"))
            self.assertIsNone(re.search(rb"(?<!\r)\n", brut), "fin de ligne autre que CRLF")
            lignes = brut.split(b"\r\n")[:-1]
            self.assertTrue(all(len(l) <= 75 for l in lignes), max(len(l) for l in lignes))
            self.assertGreater(len([l for l in lignes if l.startswith(b" ")]), 0, "aucun pliage")
            for l in lignes:
                l.decode()  # jamais un caractère UTF-8 coupé en deux
        self.assertIn("é" * 200, valeurs(agenda.ics_client(ev, "creation", ENTREPRISE), "LOCATION")[0])

    def test_echappement(self):
        ev = ligne_ev(lieu="Rue A; B, C \\ D\nligne 2\r\nligne 3")
        loc = valeurs(agenda.ics_client(ev, "creation", ENTREPRISE), "LOCATION")[0]
        self.assertEqual(loc, "Rue A\\; B\\, C \\\\ D\\nligne 2\\nligne 3")
        titre = valeurs(agenda.flux([ligne_ev(titre="a;b,c\\d")]), "SUMMARY")[0]
        self.assertEqual(titre, "a\\;b\\,c\\\\d")

    def test_uid_stable_et_sequence(self):
        a = agenda.ics_client(ligne_ev(n=7, sequence=0), "creation", ENTREPRISE)
        b = agenda.ics_client(ligne_ev(n=7, sequence=1, debut="2026-11-25T13:00:00Z", fin="2026-11-25T14:00:00Z"),
                              "maj", ENTREPRISE)
        self.assertEqual(valeurs(a, "UID"), valeurs(b, "UID"))
        self.assertEqual((valeurs(a, "SEQUENCE"), valeurs(b, "SEQUENCE")), (["0"], ["1"]))
        self.assertEqual(valeurs(b, "METHOD"), ["PUBLISH"])
        self.assertEqual(valeurs(b, "DTSTART"), ["20261125T130000Z"])

    def test_annulation(self):
        c = agenda.ics_client(ligne_ev(sequence=2), "annulation", ENTREPRISE)
        self.assertEqual((valeurs(c, "METHOD"), valeurs(c, "STATUS")), (["CANCEL"], ["CANCELLED"]))
        self.assertTrue(any(k.startswith("ORGANIZER") for k, _ in deplier(c)))
        self.assertEqual(valeurs(agenda.ics_client(ligne_ev(), "creation", ENTREPRISE), "STATUS"), ["CONFIRMED"])

    def test_flux_evenement_annule(self):
        f = agenda.flux([ligne_ev(statut="annule")])
        self.assertEqual(valeurs(f, "STATUS"), ["CANCELLED"])

    def test_ics_client_sans_montant_ni_reference(self):
        ev = {**ligne_ev(lieu="2 rue Fictive"), "devis_ref": "DEV-2026-0001", "notes": "NOTE-SECRETE 1 200 €",
              "titre": "RDV devis : Zoé DEV-2026-0001 1 200 €"}
        ics = agenda.ics_client(ev, "creation", ENTREPRISE)
        for interdit in ("€", "DEV-", "NOTE-SECRETE", "Zoé"):
            self.assertNotIn(interdit, ics)


# --- classe de base : panel avec dossiers clients -----------------------------------------------------------------
class Agenda(tmd.MailDevis):
    """MailDevis fournit le panel, le client HTTP, la boîte d'envoi, les mocks smtplib/socket interdits."""

    def setUp(self):
        super().setUp()
        self.nom_client = self.app._nom(self.app._client_infos(self.id)[0])

    def csrf(self):
        return self.c.csrf("/calendrier/nouveau")

    def post(self, chemin, c=None, **form):
        c = c or self.c
        return c.req("POST", chemin, {"csrf": c.csrf("/calendrier/nouveau"), **form})

    def champs(self, **kw):
        c = {"type": "rdv_devis", "statut": "prevu", "client_id": self.id, "titre": "RDV devis test",
             "debut": "2026-11-24T14:00", "fin": "2026-11-24T15:00", "lieu": "2 rue Fictive", "notes": "", "devis_ref": ""}
        c.update(kw)
        return c

    def creer(self, **kw):
        st, h, _, corps = self.post("/calendrier/nouveau", **self.champs(**kw))
        self.assertEqual(st, 303, corps[:300])
        n = int(re.fullmatch(r"/calendrier/evenement/(\d+)", h["Location"])[1])
        return n

    def ev(self, n):
        return base.evenement(self.con, n)

    def fiche(self, n):
        st, _, _, corps = self.c.req("GET", f"/calendrier/evenement/{n}")
        self.assertIn(st, (200, 422))
        return corps

    def apercu(self, n):
        """(objet, texte) tels qu'affichés dans le formulaire d'aperçu."""
        h = self.fiche(n)
        objet = re.search(r'name="objet" value="([^"]*)"', h)
        texte = re.search(r'<textarea name="texte"[^>]*>(.*?)</textarea>', h, re.S)
        self.assertTrue(objet and texte, "aperçu absent")
        return htmlmod.unescape(objet[1]), htmlmod.unescape(texte[1])

    def envoyer_mail(self, n):
        objet, texte = self.apercu(n)
        return self.post(f"/calendrier/evenement/{n}/mail/envoyer", nature=self.ev(n)["mail_propose"],
                         objet=objet, texte=texte)

    def eml_rdv(self):
        return sorted(glob.glob(f"{self.envois}/*-rdv.eml"))

    def ics_du_mail(self, eml):
        m = email.message_from_bytes(eml, policy=email.policy.default)
        (pj,) = [p for p in m.walk() if p.get_content_type() == "text/calendar"]
        return pj.get_content().replace("\r\n", "\n").replace("\n", "\r\n")

    def tous_ics(self):
        out = []
        for chemin in self.mails(".eml"):
            with open(chemin, "rb") as f:
                out.append(self.ics_du_mail(f.read()))
        return out

    def telephone_client(self):
        with open(f"{self.dir}/data/demandes/{self.id}.json") as f:
            return re.search(r"Téléphone : ([^\n]+)", json.load(f)["brut"]["texte"])[1].strip()

    def mails(self, ext):  # archives des mails, tous dossiers clients (le dossier peut ne pas exister encore)
        return glob.glob(f"{self.dir}/clients/*/mails/*{ext}")

    def sans_boite_ni_archive(self):
        self.assertEqual(self.eml_rdv(), [])
        self.assertEqual(glob.glob(f"{self.dir}/clients/*/mails/*"), [])


# --- 3. accès -------------------------------------------------------------------------------------------------------
class Acces(Agenda):
    def chemin(self, motif):
        return re.sub(r"\(\[A-Za-z0-9_-\]\{43\}\)", "a" * 43, re.sub(r"\(\[0-9\]\{1,9\}\)", "1", motif))

    def routes(self):
        return [(m, self.chemin(p)) for m, p, _, protege in panel_agenda.ROUTES if protege]

    def test_sans_session(self):
        anonyme = self.client()
        self.assertGreaterEqual(len(self.routes()), 11)
        for m, chemin in self.routes():
            with self.subTest(m=m, chemin=chemin):
                st, h, _, _ = anonyme.req(m, chemin, {"csrf": "x"} if m == "POST" else None)
                if m == "GET":
                    self.assertEqual((st, h["Location"]), (303, "/connexion"))
                else:
                    self.assertEqual(st, 403)

    def test_mauvais_csrf(self):
        n = self.creer()
        avant = dict(self.ev(n))
        for m, chemin in self.routes():
            if m == "POST":
                with self.subTest(chemin=chemin):
                    self.assertEqual(self.c.req("POST", chemin, {"csrf": "faux", "n": str(n)})[0], 403)
        self.assertEqual(dict(self.ev(n)), avant)

    def test_flux_jeton(self):
        anonyme = self.client()
        self.assertEqual(anonyme.req("GET", "/agenda/.ics")[0], 404)
        self.assertEqual(anonyme.req("GET", f"/agenda/{'a' * 43}.ics")[0], 404)  # aucun jeton encore créé
        self.creer()
        st, _, _, corps = self.post("/calendrier/jeton")
        self.assertEqual(st, 200)
        ancien = re.search(r"/agenda/([A-Za-z0-9_-]{43})\.ics", corps)[1]
        st, h, _, flux = anonyme.req("GET", f"/agenda/{ancien}.ics")
        self.assertEqual(st, 200)
        self.assertTrue(h["Content-Type"].startswith("text/calendar"))
        self.assertTrue(flux.startswith("BEGIN:VCALENDAR\r\n"))
        self.assertEqual(anonyme.req("GET", f"/agenda/{'b' * 43}.ics")[0], 404)
        nouveau = re.search(r"/agenda/([A-Za-z0-9_-]{43})\.ics", self.post("/calendrier/jeton")[3])[1]
        self.assertNotEqual(nouveau, ancien)
        self.assertEqual(anonyme.req("GET", f"/agenda/{ancien}.ics")[0], 404)
        self.assertEqual(anonyme.req("GET", f"/agenda/{nouveau}.ics")[0], 200)
        # seule l'empreinte est en base
        self.assertNotIn(nouveau, json.dumps([tuple(r) for r in self.con.execute("SELECT * FROM agenda_jeton")]))

    def test_flux_sans_notes_ni_telephone(self):
        self.creer(notes="NOTE-SECRETE", lieu="2 rue Fictive")
        jeton = re.search(r"/agenda/([A-Za-z0-9_-]{43})\.ics", self.post("/calendrier/jeton")[3])[1]
        flux = self.client().req("GET", f"/agenda/{jeton}.ics")[3]
        self.assertIn("2 rue Fictive", flux)
        self.assertNotIn("NOTE-SECRETE", flux)
        self.assertNotIn(self.telephone_client(), flux)
        self.assertNotIn("DESCRIPTION", flux)


# --- 4. création et aperçu -------------------------------------------------------------------------------------------
class Creation(Agenda):
    def test_creation_et_apercu(self):
        self.app.envois = self.envois
        self.reglage(ENVOI_MAIL_ACTIF="true")
        st, h, _, _ = self.post("/calendrier/nouveau", **self.champs())
        self.assertEqual(st, 303)
        n = int(h["Location"].rsplit("/", 1)[1])
        self.assertEqual(self.ev(n)["mail_propose"], "creation")
        corps = self.fiche(n)
        self.assertIn(self.dest, corps)
        self.assertIn(EXP, corps)
        objet, texte = self.apercu(n)
        self.assertTrue(objet.startswith("Confirmation de votre"), objet)
        self.assertIn("mardi 24 novembre 2026 à 14 h 00", texte)
        self.assertIn(f"Bonjour {self.nom_client},", texte)
        self.assertEqual(self.eml_rdv(), [])  # rien ne part sans clic
        self.assertEqual(self.sans_boite_ni_archive(), None)
        self.assertEqual(self.ev(n)["mail_etat"], None)

    def test_ne_pas_prevenir(self):
        n = self.creer()
        self.assertIn("Ne pas prévenir", self.fiche(n))
        st, h, _, _ = self.post(f"/calendrier/evenement/{n}/mail/ignorer")
        self.assertEqual((st, h["Location"]), (303, f"/calendrier/evenement/{n}"))
        self.assertIsNone(self.ev(n)["mail_propose"])
        self.assertNotIn("Ne pas prévenir", self.fiche(n))
        self.assertEqual(self.ev(n)["mail_envoye"], 0)

    def test_creation_invalide_rien_enregistre(self):
        st, _, _, corps = self.post("/calendrier/nouveau", **self.champs(fin="2026-11-24T13:00"))
        self.assertEqual(st, 422)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM evenements").fetchone()[0], 0)

    def test_sans_client_aucune_proposition(self):
        n = self.creer(client_id="")
        self.assertIsNone(self.ev(n)["mail_propose"])


# --- 5. simulation -------------------------------------------------------------------------------------------------
class Simulation(Agenda):
    def test_envoi_simulation(self):
        self.reglage(ENVOI_MAIL_SIMULATION="true")
        n = self.creer(devis_ref=self.ref, notes="NOTE-SECRETE")
        st, h, _, _ = self.envoyer_mail(n)
        self.assertEqual((st, h["Location"]), (303, f"/calendrier/evenement/{n}"))
        e = self.ev(n)
        self.assertEqual((e["mail_envoye"], e["mail_etat"], e["mail_propose"]), (1, "envoye", None))
        self.assertTrue(e["mail_envoye_le"])
        (eml,), (js,) = self.mails(".eml"), self.mails(".json")
        octets = open(eml, "rb").read()
        self.assertEqual(json.load(open(js))["mode"], "simulation")
        self.assertEqual(json.load(open(js))["eml_sha256"], hashlib.sha256(octets).hexdigest())
        ics = self.ics_du_mail(octets)
        self.assertIn("rdv devis", valeurs(ics, "SUMMARY")[0])
        self.assertEqual(mail_devis.verifier(octets, self.dest, EXP, "text/calendar"), [])
        for interdit in ("€", self.ref, "NOTE-SECRETE", self.telephone_client()):
            self.assertNotIn(interdit, ics)
        self.assertEqual(os.listdir(self.envois), [])
        self.assertNotIn("Ne pas prévenir", self.fiche(n))
        self.assertIn("client prévenu", self.c.req("GET", f"/client/{self.id}")[3])

    def test_double_envoi_refuse(self):
        self.reglage(ENVOI_MAIL_SIMULATION="true")
        n = self.creer()
        objet, texte = self.apercu(n)
        self.envoyer_mail(n)
        st, _, _, corps = self.post(f"/calendrier/evenement/{n}/mail/envoyer", nature="creation", objet=objet, texte=texte)
        self.assertEqual(st, 422)
        self.assertEqual(len(self.mails(".eml")), 1)

    def test_envoi_desactive(self):
        n = self.creer()
        st, _, _, corps = self.envoyer_mail(n)
        self.assertEqual(st, 422)
        self.assertIn("Envoi direct désactivé", corps)
        self.assertEqual(self.ev(n)["mail_propose"], "creation")
        self.sans_boite_ni_archive()


# --- 6. mode smtp et résultat de l'ingestion ------------------------------------------------------------------------
class Smtp(Agenda):
    def setUp(self):
        super().setUp()
        self.app.envois = self.envois
        self.reglage(ENVOI_MAIL_ACTIF="true")

    def resultat(self, nom, **r):
        os.makedirs(f"{self.dir}/data/envois", exist_ok=True)
        tdp.ecrire_json(f"{self.dir}/data/envois/{nom}.json", r)

    def deposer(self):
        n = self.creer()
        self.assertEqual(self.envoyer_mail(n)[0], 303)
        (chemin,) = self.eml_rdv()
        return n, chemin, os.path.basename(chemin)

    def test_depot_conforme(self):
        n, chemin, nom = self.deposer()
        self.assertRegex(nom, rf"^{self.id}-\d{{10}}-rdv\.eml$")
        octets = open(chemin, "rb").read()
        self.assertEqual(mail_devis.verifier(octets, self.dest, EXP, "text/calendar"), [])
        self.assertEqual(valeurs(self.ics_du_mail(octets), "UID"), [agenda.uid(n)])
        e = self.ev(n)
        self.assertEqual((e["mail_etat"], e["mail_fichier"], e["mail_envoye"]), ("en_cours", nom, 0))
        self.assertEqual(e["mail_eml_sha256"], hashlib.sha256(octets).hexdigest())
        self.assertEqual(self.mails(".eml"), [])
        # double clic : pas de second dépôt
        self.assertEqual(self.post(f"/calendrier/evenement/{n}/mail/envoyer", nature="creation", objet="x", texte="y")[0], 422)
        self.assertEqual(self.eml_rdv(), [chemin])

    def test_resultat_envoye_archive(self):
        n, chemin, nom = self.deposer()
        e = self.ev(n)
        self.resultat(nom, statut="envoye", eml_sha256=e["mail_eml_sha256"], destinataire=self.dest,
                      envoye_le="2026-01-02T03:04:05+01:00")
        self.assertNotIn("en cours d'envoi", self.fiche(n))
        e = self.ev(n)
        self.assertEqual((e["mail_etat"], e["mail_envoye"], e["mail_envoye_le"], e["mail_propose"]),
                         ("envoye", 1, "2026-01-02T03:04:05+01:00", None))
        (archive,), (js,) = self.mails(".eml"), self.mails(".json")
        self.assertEqual(open(archive, "rb").read(), open(chemin, "rb").read())
        self.assertEqual(json.load(open(js))["mode"], "smtp")

    def test_resultat_echec_renvoi_possible(self):
        n, chemin, nom = self.deposer()
        self.resultat(nom, statut="echec", erreur="envoi impossible (SMTPDataError)",
                      eml_sha256=self.ev(n)["mail_eml_sha256"])
        corps = self.fiche(n)
        self.assertIn("envoi impossible (SMTPDataError)", corps)
        e = self.ev(n)
        self.assertEqual((e["mail_etat"], e["mail_envoye"], e["mail_propose"]), ("echec", 0, "creation"))
        self.assertIn('name="objet"', corps)  # aperçu reproposé
        self.assertEqual(self.mails(".eml"), [])
        # renvoi : nom horodaté à la seconde, on attend la suivante
        import time
        time.sleep(1.1)
        self.assertEqual(self.envoyer_mail(n)[0], 303)
        self.assertEqual(len(self.eml_rdv()), 2)
        self.assertEqual(self.ev(n)["mail_etat"], "en_cours")

    def test_resultat_empreinte_differente(self):
        n, chemin, nom = self.deposer()
        self.resultat(nom, statut="envoye", eml_sha256="0" * 64)
        self.fiche(n)
        e = self.ev(n)
        self.assertEqual((e["mail_etat"], e["mail_envoye"]), ("echec", 0))
        self.assertEqual(self.mails(".eml"), [])

    def test_agenda_json_publie(self):
        self.creer(notes="NOTE-SECRETE", titre="Visite")
        with open(f"{self.envois}/agenda.json") as f:
            brut = f.read()
        self.assertEqual(json.loads(brut)["evenements"][0]["titre"], "Visite")
        for interdit in ("NOTE-SECRETE", self.telephone_client(), self.dest):
            self.assertNotIn(interdit, brut)


# --- 7. client sans adresse fiable ------------------------------------------------------------------------------------
class SansAdresse(Agenda):
    def test_envoi_bloque(self):
        n = self.creer()
        chemin = f"{self.dir}/data/demandes/{self.id}.json"
        d = json.load(open(chemin))
        d["brut"]["de"], d["brut"]["repondre_a"] = {"email": "expediteur@exemple.fr"}, None
        tdp.ecrire_json(chemin, d)
        self.reglage(ENVOI_MAIL_SIMULATION="true")
        self.assertIn("pas d'adresse e-mail fiable", self.fiche(n))
        st, _, _, corps = self.envoyer_mail(n)
        self.assertEqual(st, 422)
        self.assertIn("pas d'adresse e-mail fiable", corps)
        self.assertEqual(self.ev(n)["mail_propose"], "creation")
        self.assertEqual((self.ev(n)["mail_envoye"], self.ev(n)["mail_etat"]), (0, None))
        self.sans_boite_ni_archive()

    def test_envoi_bloque_mode_smtp(self):
        self.app.envois = self.envois
        self.reglage(ENVOI_MAIL_ACTIF="true")
        n = self.creer()
        chemin = f"{self.dir}/data/demandes/{self.id}.json"
        d = json.load(open(chemin))
        d["brut"]["de"], d["brut"]["repondre_a"] = {"email": "expediteur@exemple.fr"}, None
        tdp.ecrire_json(chemin, d)
        self.assertEqual(self.post(f"/calendrier/evenement/{n}/mail/envoyer", nature="creation", objet="x", texte="y")[0], 422)
        self.sans_boite_ni_archive()


# --- 8. modification, annulation, relance --------------------------------------------------------------------------------
class Evolution(Agenda):
    def setUp(self):
        super().setUp()
        self.reglage(ENVOI_MAIL_SIMULATION="true")

    def envoye(self, **kw):
        n = self.creer(**kw)
        self.assertEqual(self.envoyer_mail(n)[0], 303)
        self.assertEqual(self.ev(n)["mail_envoye"], 1)
        return n

    def test_deplacer_apres_envoi(self):
        n = self.envoye()
        self.assertEqual(self.ev(n)["sequence"], 0)
        st, h, _, _ = self.post("/calendrier/deplacer", n=str(n), debut="2026-11-25T10:00", fin="2026-11-25T11:00")
        self.assertEqual(st, 303)
        e = self.ev(n)
        self.assertEqual((e["mail_propose"], e["sequence"], e["debut"]), ("maj", 1, "2026-11-25T09:00:00Z"))
        objet, texte = self.apercu(n)
        self.assertIn("de votre", objet)
        self.assertIn("25/11 à 10 h 00", objet)
        self.assertNotIn("Confirmation", objet)
        self.assertIn("mercredi 25 novembre 2026 à 10 h 00", texte)
        self.assertEqual(self.envoyer_mail(n)[0], 303)
        seqs = sorted(valeurs(i, "SEQUENCE")[0] for i in self.tous_ics())
        self.assertEqual(seqs, ["0", "1"])  # même UID, SEQUENCE incrémentée
        self.assertEqual({valeurs(i, "UID")[0] for i in self.tous_ics()}, {agenda.uid(n)})

    def test_modifier_apres_envoi(self):
        n = self.envoye()
        st, _, _, _ = self.post(f"/calendrier/evenement/{n}/modifier", **self.champs(debut="2026-11-26T09:00", fin="2026-11-26T10:00"))
        self.assertEqual(st, 303)
        e = self.ev(n)
        self.assertEqual((e["mail_propose"], e["sequence"]), ("maj", 1))
        # une simple note ne change ni la séquence ni la proposition (déjà posée : conservée)
        self.post(f"/calendrier/evenement/{n}/modifier", **self.champs(debut="2026-11-26T09:00", fin="2026-11-26T10:00", notes="x"))
        self.assertEqual(self.ev(n)["sequence"], 1)

    def test_changement_de_lieu(self):
        n = self.envoye()
        self.post(f"/calendrier/evenement/{n}/modifier", **self.champs(lieu="Autre adresse"))
        self.assertEqual((self.ev(n)["mail_propose"], self.ev(n)["sequence"]), ("maj", 1))

    def test_deplacer_avant_envoi_reste_creation(self):
        n = self.creer()
        self.post("/calendrier/deplacer", n=str(n), debut="2026-11-25T10:00", fin="2026-11-25T11:00")
        self.assertEqual(self.ev(n)["mail_propose"], "creation")

    def test_annulation(self):
        n = self.envoye()
        st, _, _, _ = self.post(f"/calendrier/evenement/{n}/annuler")
        self.assertEqual(st, 303)
        e = self.ev(n)
        self.assertEqual((e["statut"], e["mail_propose"], e["sequence"]), ("annule", "annulation", 1))
        objet, _ = self.apercu(n)
        self.assertTrue(objet.startswith("Annulation de votre"), objet)
        self.assertEqual(self.envoyer_mail(n)[0], 303)
        (ics,) = [i for i in self.tous_ics() if valeurs(i, "METHOD") == ["CANCEL"]]
        self.assertEqual((valeurs(ics, "STATUS"), valeurs(ics, "SEQUENCE")), (["CANCELLED"], ["1"]))

    def test_annulation_sans_envoi_aucune_proposition(self):
        n = self.creer()
        self.post(f"/calendrier/evenement/{n}/annuler")
        self.assertIsNone(self.ev(n)["mail_propose"])

    def test_deplacement_refuse(self):
        n = self.envoye()
        st, _, _, corps = self.post("/calendrier/deplacer", n=str(n), debut="2026-11-25T11:00", fin="2026-11-25T10:00")
        self.assertEqual(st, 422)
        self.assertEqual((self.ev(n)["sequence"], self.ev(n)["debut"]), (0, "2026-11-24T13:00:00Z"))

    def test_relance_jamais_de_mail(self):
        n = self.creer(type="relance", titre="Relancer")
        self.assertIsNone(self.ev(n)["mail_propose"])
        self.assertNotIn('name="objet"', self.fiche(n))
        self.post("/calendrier/deplacer", n=str(n), debut="2026-11-25T10:00", fin="2026-11-25T10:15")
        self.assertIsNone(self.ev(n)["mail_propose"])
        # même en changeant le type d'un rendez-vous existant vers « relance »
        m = self.creer()
        self.post(f"/calendrier/evenement/{m}/modifier", **self.champs(type="relance"))
        self.assertIsNone(self.ev(m)["mail_propose"])
        self.assertNotIn('name="objet"', self.fiche(m))
        self.sans_boite_ni_archive()


# --- 9. conflits ---------------------------------------------------------------------------------------------------------
class Conflits(Agenda):
    def test_chevauchement_avertit_sans_bloquer(self):
        a = self.creer(client_id="", titre="Premier")
        self.assertNotIn("en chevauche", self.fiche(a))
        b = self.creer(client_id="", titre="Second", debut="2026-11-24T14:30", fin="2026-11-24T15:30")
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM evenements").fetchone()[0], 2)
        corps = self.fiche(b)
        self.assertIn("en chevauche", corps)
        self.assertIn("Premier", corps)
        self.assertIn("Second", self.fiche(a))
        # contigus : pas de conflit
        c = self.creer(client_id="", titre="Suivant", debut="2026-11-24T15:30", fin="2026-11-24T16:00")
        self.assertNotIn("en chevauche", self.fiche(c))

    def test_evenement_annule_ne_compte_pas(self):
        a = self.creer(client_id="", titre="Premier")
        self.post(f"/calendrier/evenement/{a}/annuler")
        b = self.creer(client_id="", titre="Second", debut="2026-11-24T14:30", fin="2026-11-24T15:30")
        self.assertNotIn("en chevauche", self.fiche(b))
        self.assertNotIn("en chevauche", self.fiche(a))  # et l'annulé n'affiche pas d'avertissement
        self.assertEqual([r["n"] for r in base.conflits(self.con, "2026-11-24T13:30:00Z", "2026-11-24T14:30:00Z")], [b])


# --- 10. accueil -------------------------------------------------------------------------------------------------------
class Accueil(Agenda):
    def paris(self, jours=0, heure=10):
        d = panel_agenda.maintenant_utc().astimezone(agenda.PARIS)
        d = (d + datetime.timedelta(days=jours)).replace(hour=heure, minute=0, second=0, microsecond=0)
        return d.strftime("%Y-%m-%dT%H:%M")

    def fin(self, debut, minutes=60):
        return (datetime.datetime.fromisoformat(debut) + datetime.timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M")

    def accueil(self):
        st, _, _, corps = self.c.req("GET", "/")
        self.assertEqual(st, 200)
        return corps

    def test_cette_semaine(self):
        d = self.paris(2)
        self.creer(titre="RDV de la semaine", debut=d, fin=self.fin(d))
        loin = self.paris(20)
        self.creer(titre="RDV lointain", debut=loin, fin=self.fin(loin))
        corps = self.accueil()
        self.assertIn("Cette semaine", corps)
        self.assertIn("RDV de la semaine", corps)
        self.assertNotIn("RDV lointain", corps)
        self.assertEqual([e["titre"] for e in self.app.resume_agenda()["semaine"]], ["RDV de la semaine"])

    def test_semaine_vide_et_annule_masque(self):
        self.assertIn("Aucun rendez-vous dans les 7 prochains jours", self.accueil())
        d = self.paris(1)
        n = self.creer(titre="Annulé", debut=d, fin=self.fin(d))
        self.post(f"/calendrier/evenement/{n}/annuler")
        self.assertNotIn("Annulé", self.accueil())

    def test_relance_en_retard(self):
        d = self.paris(-3)
        self.creer(type="relance", titre="Relancer M. Test", debut=d, fin=self.fin(d, 15), client_id="")
        corps = self.accueil()
        self.assertIn("Relances en retard", corps)
        self.assertIn("Relancer M. Test", corps)
        self.assertIn("bandeau rouge", corps)
        # une relance à venir n'est pas en retard
        self.con.execute("DELETE FROM evenements")
        d = self.paris(2)
        self.creer(type="relance", titre="Relance future", debut=d, fin=self.fin(d, 15), client_id="")
        self.assertNotIn("Relances en retard", self.accueil())

    def test_proposition_relance_j7(self):
        self.prepare()
        jour = tdp.AUJOURDHUI
        self.assertEqual(self.poster("marquer-envoye", envoye_le=jour.isoformat())[0], 303)
        self.assertEqual(self.statut_dossier(), "devis_envoye")
        (p,) = self.app.resume_agenda()["propositions"]
        self.assertEqual((p["client"], p["reference"], p["jour"]),
                         (self.id, self.ref, (jour + datetime.timedelta(days=7)).isoformat()))
        corps = self.accueil()
        self.assertIn("Relances à planifier", corps)
        self.assertIn(f"/calendrier/nouveau?client={self.id}", corps)
        # une relance déjà planifiée (à partir du jour d'envoi) supprime la proposition
        d = self.paris(7)
        self.creer(type="relance", titre="Relance", debut=d, fin=self.fin(d, 15))
        self.assertEqual(self.app.resume_agenda()["propositions"], [])

    def test_pas_de_proposition_si_autre_statut(self):
        self.prepare()
        self.poster("marquer-envoye", envoye_le=tdp.AUJOURDHUI.isoformat())
        self.statut("refuse")
        self.assertEqual(self.app.resume_agenda()["propositions"], [])

    def test_formulaire_preremplit_la_relance(self):
        d = self.paris(7)[:10]
        st, _, _, corps = self.c.req("GET", f"/calendrier/nouveau?client={self.id}&type=relance&debut={d}T09:00&fin={d}T09:15")
        self.assertEqual(st, 200)
        self.assertIn(f'value="{d}T09:00"', corps)


# --- 11. ingestion -----------------------------------------------------------------------------------------------------
class IngestionRdv(tmd.Ingestion):
    def setUp(self):
        super().setUp()
        os.remove(f"{self.envois}/{self.nom}")
        self.nom = f"{self.ID}-1700000000-rdv.eml"
        ics = agenda.ics_client(ligne_ev(lieu="2 rue Fictive"), "creation", ENTREPRISE)
        self.eml = mail_devis.construire("Confirmation de votre rendez-vous", "Bonjour,\n\nÀ bientôt.", None,
                                         "rendez-vous-1.ics", self.CLIENT, EXP, ics=ics)
        self.deposer(self.eml)

    def test_rdv_conforme_envoye(self):
        s = self.serveur()
        cycle.envoyer_devis()
        r = self.resultat()
        self.assertEqual((r["statut"], r["destinataire"], r["erreur"]), ("envoye", self.CLIENT, None))
        self.assertEqual(r["eml_sha256"], hashlib.sha256(self.eml).hexdigest())
        self.assertEqual(len(s.envois), 1)
        self.assertEqual((s.envois[0]["de"], s.envois[0]["a"]), (tmd.EXP, [self.CLIENT]))
        self.assertIn(b"text/calendar", s.envois[0]["data"])
        self.copie.assert_called_once()

    def test_rdv_avec_pdf_refuse(self):
        self.ecrire_env(ENVOI_MAIL_ACTIF="true")
        self.deposer(tmd.mail(destinataire=self.CLIENT))  # un PDF à la place du .ics
        cycle.envoyer_devis()
        r = self.resultat()
        self.assertEqual(r["statut"], "echec")
        self.assertTrue(r["erreur"].startswith("mail refusé"), r["erreur"])
        self.aucune_connexion()

    def test_rdv_destinataire_falsifie_refuse(self):
        self.ecrire_env(ENVOI_MAIL_ACTIF="true")
        self.deposer(self.eml.replace(self.CLIENT.encode(), b"pirate@example.net"))
        cycle.envoyer_devis()
        self.assertTrue(self.resultat()["erreur"].startswith("mail refusé"))
        self.aucune_connexion()

    def test_devis_avec_ics_refuse(self):
        """Un -devis.eml doit porter un PDF : un .ics y est refusé."""
        self.ecrire_env(ENVOI_MAIL_ACTIF="true")
        os.remove(f"{self.envois}/{self.nom}")
        self.nom = f"{self.ID}-1700000001-devis.eml"
        self.deposer(self.eml)
        cycle.envoyer_devis()
        self.assertTrue(self.resultat()["erreur"].startswith("mail refusé"))
        self.aucune_connexion()


# --- 12. rappels -------------------------------------------------------------------------------------------------------
class FauxSmtpRappel:
    """Remplace smtplib.SMTP_SSL : capture les messages, aucun réseau."""
    messages = []
    constructions = 0

    def __init__(self, *a, **k):
        type(self).constructions += 1

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, *a):
        pass

    def send_message(self, msg):
        type(self).messages.append(msg)


class MomentsRappel(unittest.TestCase):
    def utc(self, debut_paris):
        return agenda.iso(agenda.de_paris(debut_paris))

    def moments(self, debut_paris):
        return {k: agenda.iso(m) for k, m in cycle.moments_rappel(self.utc(debut_paris))}

    def test_ete(self):
        self.assertEqual(self.moments(H_ETE), {"veille": "2026-07-14T16:00:00Z", "matin": "2026-07-15T05:00:00Z"})

    def test_hiver(self):
        self.assertEqual(self.moments(H_HIVER), {"veille": "2026-01-14T17:00:00Z", "matin": "2026-01-15T06:00:00Z"})

    def test_passage_a_l_heure_d_ete(self):  # 29/03/2026 : veille en UTC+1, matin en UTC+2
        self.assertEqual(self.moments("2026-03-29T10:00"), {"veille": "2026-03-28T17:00:00Z", "matin": "2026-03-29T05:00:00Z"})

    def test_passage_a_l_heure_d_hiver(self):  # 25/10/2026 : veille en UTC+2, matin en UTC+1
        self.assertEqual(self.moments("2026-10-25T10:00"), {"veille": "2026-10-24T16:00:00Z", "matin": "2026-10-25T06:00:00Z"})

    def test_rdv_tot_le_matin_pas_de_rappel_du_matin(self):
        self.assertEqual(list(self.moments("2026-11-24T06:30")), ["veille"])


class Rappels(unittest.TestCase):
    DEBUT = "2026-11-24T13:00:00Z"  # 14 h à Paris : veille 17:00Z, matin 06:00Z

    def setUp(self):
        self.dossier = tempfile.mkdtemp(prefix="huis-rappels-")
        self.addCleanup(shutil.rmtree, self.dossier, True)
        self.data, self.envois, self.env = f"{self.dossier}/data", f"{self.dossier}/envois", f"{self.dossier}/env"
        os.makedirs(f"{self.data}/etat")
        os.makedirs(self.envois)
        for p in (mock.patch.object(cycle, "DATA", self.data), mock.patch.object(cycle, "ENV", self.env),
                  mock.patch.object(cycle, "ENVOIS", self.envois)):
            p.start()
            self.addCleanup(p.stop)
        FauxSmtpRappel.messages, FauxSmtpRappel.constructions = [], 0
        mock.patch("smtplib.SMTP_SSL", FauxSmtpRappel).start()
        mock.patch("socket.create_connection", side_effect=AssertionError("réseau interdit")).start()
        self.addCleanup(mock.patch.stopall)
        self.ecrire_env(ENVOI_MAIL_ACTIF="true", RAPPEL_A="admin@example.org")
        self.publier([{"n": 5, "type": "rdv_devis", "titre": "RDV é", "debut": self.DEBUT,
                       "fin": "2026-11-24T14:00:00Z", "lieu": "2 rue Fictive"}])

    def ecrire_env(self, **plus):
        e = {"IMAP_HOST": "localhost", "IMAP_USER": EXP, "IMAP_PASSWORD": "mdp-de-test", **plus}
        with open(self.env, "w") as f:
            f.write("".join(f"{k}={v}\n" for k, v in e.items()))

    def publier(self, evs):
        tdp.ecrire_json(f"{self.envois}/agenda.json", {"genere_le": "x", "evenements": evs})

    def t(self, iso):
        return agenda.lire(iso)

    def etat(self):
        chemin = f"{self.data}/etat/rappels.json"
        return json.load(open(chemin)) if os.path.exists(chemin) else []

    def test_veille_envoyee_une_seule_fois(self):
        cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z"))
        (m,) = FauxSmtpRappel.messages
        self.assertEqual((m["To"], m["From"]), ("admin@example.org", EXP))
        self.assertIn("Rappel demain", m["Subject"])
        self.assertIn("mardi 24 novembre 2026 à 14 h 00", m.get_content())
        self.assertEqual(self.etat(), [f"5-{self.DEBUT}-veille"])
        for plus in (0, 600, 3600):  # relances ultérieures dans la fenêtre : rien de plus
            cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z") + datetime.timedelta(seconds=plus))
        self.assertEqual(len(FauxSmtpRappel.messages), 1)

    def test_matin_puis_veille_distincts(self):
        cycle.rappels(maintenant_utc=self.t("2026-11-23T17:30:00Z"))
        cycle.rappels(maintenant_utc=self.t("2026-11-24T06:10:00Z"))
        self.assertEqual([m["Subject"].split(" :")[0] for m in FauxSmtpRappel.messages],
                         ["Rappel demain", "Rappel aujourd’hui"])
        self.assertEqual(len(self.etat()), 2)

    def test_hors_fenetre(self):
        for iso in ("2026-11-23T16:59:00Z", "2026-11-23T23:01:00Z", "2026-11-24T05:59:00Z", "2026-11-24T12:01:00Z",
                    "2026-11-24T13:00:00Z", "2026-11-25T08:00:00Z"):
            with self.subTest(t=iso):
                cycle.rappels(maintenant_utc=self.t(iso))
        self.assertEqual(FauxSmtpRappel.messages, [])
        self.assertEqual(self.etat(), [])

    def test_envoi_inactif(self):
        for plus in ({}, {"ENVOI_MAIL_ACTIF": "false"}):
            self.ecrire_env(**plus)
            cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z"))
        self.assertEqual((FauxSmtpRappel.messages, FauxSmtpRappel.constructions, self.etat()), ([], 0, []))

    def test_destinataire_par_defaut_la_boite(self):
        self.ecrire_env(ENVOI_MAIL_ACTIF="true")
        cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z"))
        self.assertEqual(FauxSmtpRappel.messages[0]["To"], EXP)

    def test_agenda_illisible_ou_absent(self):
        os.remove(f"{self.envois}/agenda.json")
        cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z"))
        with open(f"{self.envois}/agenda.json", "w") as f:
            f.write("{pas du json")
        cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z"))
        self.assertEqual(FauxSmtpRappel.messages, [])

    def test_horaire_change_nouveau_rappel(self):
        cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z"))
        self.publier([{"n": 5, "type": "rdv_devis", "titre": "RDV é", "debut": "2026-11-24T14:00:00Z",
                       "fin": "2026-11-24T15:00:00Z", "lieu": ""}])  # déplacé à 15 h : veille 17:00Z déjà passée mais dans la fenêtre
        cycle.rappels(maintenant_utc=self.t("2026-11-23T17:00:00Z"))
        self.assertEqual(len(FauxSmtpRappel.messages), 2)


# --- 13. événement à cheval sur le passage à l'heure d'hiver ------------------------------------------------------------
class ChangementHeure(Agenda):
    def test_stockage_et_ics(self):
        n = self.creer(titre="Nuit longue", debut="2026-10-25T01:30", fin="2026-10-25T03:30", client_id="")
        e = self.ev(n)
        self.assertEqual((e["debut"], e["fin"]), ("2026-10-24T23:30:00Z", "2026-10-25T02:30:00Z"))
        self.assertEqual(agenda.duree(e["debut"], e["fin"]), "3 h")
        self.assertEqual(agenda.lire(e["fin"]) - agenda.lire(e["debut"]), datetime.timedelta(hours=3))
        self.assertIn("(3 h)", self.fiche(n))
        self.assertEqual((agenda.saisie(e["debut"]), agenda.saisie(e["fin"])), ("2026-10-25T01:30", "2026-10-25T03:30"))
        ics = agenda.ics_client(e, "creation", ENTREPRISE)
        self.assertEqual((valeurs(ics, "DTSTART"), valeurs(ics, "DTEND")), (["20261024T233000Z"], ["20261025T023000Z"]))
        self.assertEqual(valeurs(agenda.flux([e]), "DTEND"), ["20261025T023000Z"])

    def test_et_passage_heure_d_ete(self):
        n = self.creer(debut="2026-03-29T01:30", fin="2026-03-29T03:30", client_id="")  # 1 h seulement
        e = self.ev(n)
        self.assertEqual(agenda.duree(e["debut"], e["fin"]), "1 h")
        self.assertEqual(self.post("/calendrier/nouveau", **self.champs(debut="2026-03-29T02:30", fin="2026-03-29T03:30",
                                                                            client_id=""))[0], 422)


# Les tests hérités de MailDevis / Ingestion tournent dans leur propre module.
for _cls in (Agenda, Acces, Creation, Simulation, Smtp, SansAdresse, Evolution, Conflits, Accueil, ChangementHeure):
    for _n in [n for n in dir(_cls) if n.startswith("test_") and n.startswith("test_0") and n not in _cls.__dict__]:
        setattr(_cls, _n, None)
for _n in [n for n in dir(IngestionRdv) if n.startswith("test_") and n not in IngestionRdv.__dict__]:
    setattr(IngestionRdv, _n, None)

if __name__ == "__main__":
    unittest.main()
