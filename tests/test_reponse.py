"""Réponse au client : brouillon, destinataire recalculé par l'ingestion, envoi SMTP simulé (aucun réseau)."""
import json
import os
import tempfile
import unittest
from unittest import mock

from bench.mails import MAILS
from huisadmin import cycle, fiche, reponse, schema
from tests.test_fiche import SORTIES, brute_llm, demande, un


def dem(i):
    return demande(i, MAILS[i], brute_llm(SORTIES[MAILS[i]["id"]]))


FORMULAIRE = next(i for i, m in enumerate(MAILS) if m["id"] == "F04")
HORS = next(i for i, m in enumerate(MAILS) if m["id"] == "H01")  # écrit directement, hors formulaire


class FauxSMTP:
    envoyes = []

    def __init__(self, hote, port, context=None, timeout=None):
        assert port == 465 and context is not None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def login(self, u, p):
        pass

    def send_message(self, msg):
        FauxSMTP.envoyes.append(msg)


class Brouillon(unittest.TestCase):
    def test_pas_de_question_sur_les_usages(self):
        self.assertNotIn("usages_souhaites", schema.SCHEMA["properties"])
        for i, m in enumerate(MAILS):
            f = un(dem(i))
            self.assertNotIn("agent fasse", " ".join(f["questions_a_poser_au_client"]), m["id"])
            self.assertEqual(fiche.valider(f), [], m["id"])

    def test_brouillon(self):
        f = un(dem(FORMULAIRE))
        b = reponse.brouillon(f)
        self.assertTrue(b.startswith("Bonjour "))
        for q in f["questions_a_poser_au_client"]:
            self.assertIn(f"- {q}", b)
        self.assertIn("L'équipe Huis", b)
        complet = {**f, "questions_a_poser_au_client": [], "niveau_de_completude": "complet"}
        self.assertIn("nous préparons votre devis", reponse.brouillon(complet))
        suite = reponse.brouillon(f, suite=True)
        self.assertIn("Merci pour votre réponse.", suite)
        self.assertNotIn("Nous avons bien noté", suite)
        rien = {**f, "niveau_de_completude": "inexploitable", "expediteur": {**f["expediteur"], "nom": None}}
        self.assertTrue(reponse.brouillon(rien).startswith("Bonjour,\n"))

    def test_destinataire_et_objet(self):
        d = dem(FORMULAIRE)
        self.assertEqual(d["brut"]["de"]["email"].split("@")[1], "exemple.fr")  # mail envoyé par le site
        self.assertEqual(reponse.destinataire(d), d["analyse"]["formulaire"]["expediteur"]["email"])
        self.assertTrue(reponse.objet(d).startswith("Votre demande de devis Huis"))
        h = dem(HORS)
        self.assertEqual(reponse.destinataire(h), h["brut"]["de"]["email"])
        self.assertTrue(reponse.objet(h).startswith("Re: "))
        # Jamais l'adresse extraite par le LLM (un mail piégé pourrait la choisir), jamais exemple.fr
        h["analyse"]["structure"]["expediteur"]["email"] = "victime@exemple.fr"
        h["brut"]["de"]["email"] = "contact@exemple.fr"
        h["brut"]["repondre_a"] = {"nom": None, "email": "pas une adresse\r\nBcc: x@y.fr"}
        self.assertIsNone(reponse.destinataire(h))

    def test_message_sans_injection_d_en_tete(self):
        d = dem(HORS)
        d["brut"]["objet"] = "Devis\r\nBcc: espion@exemple.fr"
        m, dest = reponse.message(d, "Bonjour\r\n\x00test", "contact@exemple.fr")
        en_tetes = m.as_string().split("\n\n")[0].splitlines()
        self.assertFalse([l for l in en_tetes if l.lower().startswith("bcc")])
        self.assertEqual(m["To"], dest)
        self.assertEqual(m.get_content(), "Bonjour\ntest\n")


class Envoi(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="huis-envoi-")
        os.makedirs(f"{self.dir}/data/demandes")
        os.makedirs(f"{self.dir}/envois")
        env = f"{self.dir}/env"
        open(env, "w").write("IMAP_HOST=h\nIMAP_USER=contact@exemple.fr\nIMAP_PASSWORD=p\n")
        self.d = dem(HORS)
        json.dump(self.d, open(f"{self.dir}/data/demandes/{self.d['id']}.json", "w"))
        self.patchs = [mock.patch.object(cycle, "DATA", f"{self.dir}/data"), mock.patch.object(cycle, "ENV", env),
                       mock.patch.object(cycle, "ENVOIS", f"{self.dir}/envois"),
                       mock.patch("smtplib.SMTP_SSL", FauxSMTP),
                       mock.patch.object(cycle, "copier_dans_envoyes", return_value=True)]
        for p in self.patchs:
            p.start()
        cycle.preparer()
        FauxSMTP.envoyes = []

    def tearDown(self):
        for p in self.patchs:
            p.stop()

    def deposer(self, n, contenu):
        nom = f"{self.d['id']}-{1700000000 + n}.json"
        json.dump(contenu, open(f"{self.dir}/envois/{nom}", "w"))
        return nom

    def resultat(self, nom):
        return json.load(open(f"{self.dir}/data/envois/{nom}"))

    def test_envoi_au_destinataire_recalcule(self):
        # Le panel ne choisit pas le destinataire : un champ ajouté dans le fichier est ignoré.
        nom = self.deposer(0, {"corps": "Bonjour,\nmerci.", "par": "minoche", "destinataire": "pirate@exemple.fr",
                               "objet": "Gagnant !"})
        cycle.envoyer()
        self.assertEqual(len(FauxSMTP.envoyes), 1)
        m = FauxSMTP.envoyes[0]
        self.assertEqual((m["To"], m["From"]), (self.d["brut"]["de"]["email"], "Huis <contact@exemple.fr>"))
        self.assertNotIn("Gagnant", m["Subject"])
        r = self.resultat(nom)
        self.assertEqual((r["statut"], r["destinataire"], r["copie_envoyes"]), ("envoye", m["To"], True))
        cycle.envoyer()  # déjà traité : pas de second envoi
        self.assertEqual(len(FauxSMTP.envoyes), 1)

    def test_refus(self):
        vide = self.deposer(0, {"corps": "  "})
        casse = f"{self.d['id']}-1700000001.json"
        open(f"{self.dir}/envois/{casse}", "w").write("{pas du json")
        ignore = f"{self.dir}/envois/.{self.d['id']}-1700000002.json"  # fichier en cours d'écriture
        open(ignore, "w").write("{}")
        cycle.envoyer()
        self.assertEqual(FauxSMTP.envoyes, [])
        self.assertEqual(self.resultat(vide)["erreur"], "texte vide")
        self.assertEqual(self.resultat(casse)["erreur"], "demande d'envoi illisible")
        self.assertFalse(os.path.exists(f"{self.dir}/data/envois/.{self.d['id']}-1700000002.json"))

    def test_limite_par_24h(self):
        noms = [self.deposer(n, {"corps": f"mail {n}"}) for n in range(cycle.MAX_ENVOIS_24H + 2)]
        cycle.envoyer()
        self.assertEqual(len(FauxSMTP.envoyes), cycle.MAX_ENVOIS_24H)
        self.assertIn("limite", self.resultat(noms[-1])["erreur"])
