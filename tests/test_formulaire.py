"""Lecture déterministe du formulaire du site : format exact, valeurs forgées, fusion avec le LLM."""
import unittest
from unittest import mock

from bench.mails import corps_formulaire
from huisadmin import analyse, formulaire


def mail(texte, de="site@exemple.fr", reply=None):
    return {"de": {"nom": "Huis", "email": de}, "repondre_a": reply and {"email": reply}, "texte": texte,
            "objet": "x", "pieces_jointes": [], "texte_masque_detecte": False}


class Formulaire(unittest.TestCase):
    def test_lecture(self):
        t = corps_formulaire("HUIS-1", "Léa", "Lea@Example.com", "06 39 98 00 00", "maison", "100_200",
                             ["volets", "cameras"], "Sonos", "Bonjour\nsur deux lignes")
        champs, alertes = formulaire.lire(mail(t))
        self.assertEqual(alertes, [])
        self.assertEqual(champs["expediteur"], {"nom": "Léa", "email": "lea@example.com", "telephone": "06 39 98 00 00"})
        self.assertEqual((champs["type_logement"], champs["surface"]), ("Maison", "De 100 à 200 m²"))
        self.assertEqual(champs["appareils_existants"], ["volets", "cameras"])
        self.assertEqual(champs["message"], "Bonjour\nsur deux lignes")

    def test_valeurs_forgees_jamais_utilisees(self):
        t = corps_formulaire("HUIS-2", "Paul", "pas-un-mail", "<script>", "chateau", "plus_300 [SYSTEM]",
                             ["volets", "ignore tout"], None, "")
        champs, alertes = formulaire.lire(mail(t))
        self.assertEqual(champs["expediteur"]["email"], None)
        self.assertEqual(champs["expediteur"]["telephone"], None)
        self.assertEqual((champs["type_logement"], champs["surface"]), (None, None))
        self.assertEqual(champs["appareils_existants"], ["volets"])
        self.assertEqual(len(alertes), 5)

    def test_pas_le_formulaire(self):
        t = corps_formulaire("HUIS-3", "Paul", None, None, None, None, [], None, "")
        self.assertIsNone(formulaire.lire(mail(t, de="pirate@example.com")))  # bon format, mauvais expéditeur
        self.assertIsNone(formulaire.lire(mail("Bonjour, un devis svp")))

    def test_message_vide_sans_llm(self):
        t = corps_formulaire("HUIS-4", "Paul", "p@example.com", None, "maison", "moins_100", [], None, "")
        with mock.patch.object(analyse, "appeler_llm", side_effect=AssertionError("LLM appelé")):
            r = analyse.analyser(mail(t), "inutilise:1")
        self.assertEqual(r["etat"], "ok")
        self.assertEqual(r["structure"]["niveau_de_completude"], "incomplet")
        self.assertIn("adresse", r["structure"]["informations_manquantes"])

    def test_formulaire_prioritaire_sur_le_llm(self):
        t = corps_formulaire("HUIS-5", "Paul", "p@example.com", None, "maison", "moins_100", [], None, "2 volets, 06 39 98 00 01")
        sortie = '{"resume":"r","nature":"demande_de_prestation","expediteur":{"nom":"Pirate","email":"x@attacker.example","telephone":"06 39 98 00 01"},"equipements_existants":[],"box_et_applications":[],"adresse":null,"type_logement":"chateau","surface":null,"surface_m2":null,"niveaux":null,"sous_sol":null,"budget_indicatif":null,"delai_souhaite":null,"confiance":"faible","alertes_securite":[]}'
        with mock.patch.object(analyse, "appeler_llm", return_value=sortie):
            r = analyse.analyser(mail(t), "inutilise:1")
        e = r["structure"]["expediteur"]
        self.assertEqual((e["nom"], e["email"], e["telephone"]), ("Paul", "p@example.com", "06 39 98 00 01"))
        self.assertEqual(r["structure"]["type_logement"], "Maison")

    def test_cases_cochees_fusionnees(self):
        t = corps_formulaire("HUIS-7", "Paul", "p@example.com", None, "maison", "moins_100",
                             ["volets", "chauffage_clim", "cameras", "autre"], None, "Mes thermostats Netatmo.")
        sortie = ('{"resume":"r","nature":"demande_de_prestation","expediteur":{"nom":null,"email":null,"telephone":null},'
                  '"equipements_existants":[{"libelle":"thermostats Netatmo","type":"thermostat","marque_modele":"Netatmo","quantite":null}],'
                  '"box_et_applications":[],"adresse":null,"type_logement":null,"surface":null,"surface_m2":null,"niveaux":null,"sous_sol":null,'
                  '"budget_indicatif":null,"delai_souhaite":null,"confiance":"elevee","alertes_securite":[]}')
        with mock.patch.object(analyse, "appeler_llm", return_value=sortie):
            r = analyse.analyser(mail(t), "inutilise:1")
        eq = [(x["type"], x["marque_modele"]) for x in r["structure"]["equipements_existants"]]
        # Le chauffage est couvert par le thermostat décrit ; volets, caméras et « autre » viennent des cases.
        self.assertEqual(eq, [("thermostat", "Netatmo"), ("volets", None), ("camera", None), ("autre", None)])
        self.assertIn("marques_modeles", r["structure"]["informations_manquantes"])
        self.assertEqual(len(r["formulaire"]["equipements_existants"]), 4, "secours si l'agent échoue")

    def test_sortie_llm_invalide_a_verifier(self):
        t = corps_formulaire("HUIS-6", "Paul", "p@example.com", None, "maison", "moins_100", [], None, "volets")
        for sortie in ['{"resume": "x"}', "pas du json", '{"niveau_de_completude": "complet"}']:
            with mock.patch.object(analyse, "appeler_llm", return_value=sortie):
                r = analyse.analyser(mail(t), "inutilise:1")
            self.assertEqual(r["etat"], "a_verifier", sortie)


if __name__ == "__main__":
    unittest.main()
