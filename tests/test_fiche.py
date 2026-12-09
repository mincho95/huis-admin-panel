"""Fiche finale : toujours conforme à son schéma, quelle que soit l'issue de l'analyse ; saisie manuelle."""
import copy
import json
import unittest
from unittest import mock

from bench.mails import MAILS, en_octets
from huisadmin import analyse, fiche, schema
from huisadmin.texte import lire_mail

SORTIES = {n["id"]: n["sortie"] for n in json.load(open("bench/resultats/gemma4-26b.json"))["notes"]}


def demande(i, m, sortie_llm):
    brut = lire_mail(en_octets(m, i))[0]
    with mock.patch.object(analyse, "appeler_llm", return_value=sortie_llm):
        a = analyse.analyser(brut, "inutilise:1")
    return {"id": f"{i:016x}", "message_id": brut["message_id"], "recu_le": brut["recu_le"], "brut": brut,
            "analyse": a}


def brute_llm(sortie):  # ne garde que ce que le LLM produit lui-même
    return json.dumps({k: sortie[k] for k in schema.SCHEMA["properties"]})


def un(d, decision=None):
    """Dossier d'un client qui n'a écrit qu'une fois."""
    return fiche.dossier({"id": d["id"], "email": None, "demandes": [d["id"]]}, [d], decision)


class Fiche(unittest.TestCase):
    def test_41_fiches_conformes(self):
        for i, m in enumerate(MAILS):
            with self.subTest(m["id"]):
                f = un(demande(i, m, brute_llm(SORTIES[m["id"]])))
                self.assertEqual(fiche.valider(f), [])
                self.assertEqual(f["statut"], "nouveau")
                if m["a"]["alerte"]:
                    self.assertTrue(f["a_verifier"])
                    self.assertTrue(f["alertes_securite"])

    def test_sortie_invalide_et_non_analysee(self):
        for sortie in ["pas du json", "[1, 2]", '{"alertes_securite": [{"type": "autre", "extrait": "x"}], "pirate": 1}']:
            f = un(demande(23, MAILS[23], sortie))
            self.assertEqual(fiche.valider(f), [])
            self.assertTrue(f["a_verifier"])
            self.assertIsNone(f["origine_des_donnees"])
            self.assertIsNone(f["resume"])
        d = demande(0, MAILS[0], brute_llm(SORTIES["F01"]))
        d["analyse"] = None
        f = un(d)
        self.assertEqual((fiche.valider(f), f["a_verifier"], f["doutes"]), ([], True, ["pas encore analysée"]))

    def test_saisie_manuelle(self):
        d = demande(23, MAILS[23], brute_llm(SORTIES["J02"]))  # injection : à vérifier
        champs = copy.deepcopy({k: d["analyse"]["structure"][k] for k in schema.SCHEMA["properties"]})
        champs["equipements_existants"][0]["marque_modele"] = "Verisure"
        champs["adresse"] = "Lyon"
        structure, err = fiche.saisie_manuelle(champs)
        self.assertEqual(err, [])
        f = un(d, {"statut": "pret_pour_devis", "saisie_manuelle": structure})
        self.assertEqual(fiche.valider(f), [])
        self.assertEqual((f["origine_des_donnees"], f["a_verifier"], f["statut"]), ("saisie_manuelle", False, "pret_pour_devis"))
        self.assertFalse({"adresse", "marques_modeles"} & set(f["informations_manquantes"]))
        self.assertTrue(f["alertes_securite"], "les alertes d'origine restent visibles")
        # Saisie invalide : refusée, rien n'est corrigé en silence.
        for casse in (lambda c: c.update(pirate=1), lambda c: c.update(niveau_de_completude="complet"),
                      lambda c: c["equipements_existants"][0].update(type="interdit")):
            c = copy.deepcopy(champs)
            casse(c)
            structure, err = fiche.saisie_manuelle(c)
            self.assertIsNone(structure)
            self.assertTrue(err)


    def test_reponse_du_client_complete_le_dossier(self):
        d1 = demande(1, MAILS[1], brute_llm(SORTIES["F02"]))  # volets et lumières, sans marque ni ville
        d1["releve_le"] = "2026-11-16T10:00:00+01:00"
        f1 = un(d1)
        sans_marque = [x for x in f1["equipements_existants"] if not x["marque_modele"]]
        self.assertTrue(sans_marque and "marques_modeles" in f1["informations_manquantes"])
        # Le client répond : marques de tous les appareils cités, ville, box.
        rep = copy.deepcopy(d1)
        rep.update(id="00000000000000aa", releve_le="2026-11-17T09:00:00+01:00")
        s = rep["analyse"]["structure"] = copy.deepcopy(d1["analyse"]["structure"])
        s.update(resume="Réponse aux questions.", adresse="Lyon", box_et_applications=["Google Home"],
                 expediteur={"nom": None, "email": None, "telephone": None},
                 equipements_existants=[{**x, "libelle": "x", "marque_modele": "Marque " + x["type"]}
                                        for x in sans_marque])
        c = {"id": d1["id"], "email": "julien.p@example.org", "demandes": [d1["id"], rep["id"]]}
        f = fiche.dossier(c, [d1, rep])
        self.assertEqual(fiche.valider(f), [])
        self.assertEqual(len(f["equipements_existants"]), len(f1["equipements_existants"]))  # pas de doublon
        self.assertTrue(all(x["marque_modele"] for x in f["equipements_existants"]))
        self.assertFalse({"marques_modeles", "adresse", "box_et_applications"} & set(f["informations_manquantes"]))
        self.assertEqual(f["expediteur"]["nom"], f1["expediteur"]["nom"])  # pas effacé par la réponse
        self.assertEqual(f["resume"], f1["resume"])  # le résumé reste celui de la demande
        self.assertEqual([m["id"] for m in f["messages"]], [d1["id"], rep["id"]])
        # Saisie manuelle entre les deux : elle remplace le premier message, la réponse la complète.
        champs = {k: copy.deepcopy(f1.get(k)) for k in schema.SCHEMA["properties"]}
        champs.update(alertes_securite=[], confiance="elevee", budget_indicatif="6000 €")
        structure, err = fiche.saisie_manuelle(champs)
        self.assertEqual(err, [])
        structure["saisi_le"] = "2026-11-16T12:00:00+01:00"
        f = fiche.dossier(c, [d1, rep], {"saisie_manuelle": structure})
        self.assertEqual((f["budget_indicatif"], f["adresse"], f["origine_des_donnees"]), ("6000 €", "Lyon", "saisie_manuelle"))


if __name__ == "__main__":
    unittest.main()


class Schema6(unittest.TestCase):
    """Fiche v8 / extraction v6 : quantité par appareil, surface en m², niveaux, sous-sol."""

    def test_anciennes_analyses_schema5_restent_lisibles(self):
        anciennes = {n["id"]: n["sortie"] for n in json.load(open("bench/resultats/gemma4-26b-schema5.json"))["notes"]}
        for i, m in enumerate(MAILS[:22]):
            with self.subTest(m["id"]):
                d = demande(i, m, "{}")
                d["analyse"]["structure"] = copy.deepcopy(anciennes[m["id"]])  # analyse stockée avant la mise à jour
                f = un(d)
                self.assertEqual(fiche.valider(f), [])
                self.assertTrue(all(x["quantite"] is None for x in f["equipements_existants"]))
                self.assertIsNone(f["surface_m2"])

    def test_saisie_manuelle_nouveaux_champs(self):
        from huisadmin import panel
        form = {"e_libelle": ["volets Somfy", "portail"], "e_quantite": ["8", ""], "e_type": ["volets", "portail"],
                "e_marque_modele": ["Somfy", ""], "surface_m2": ["135"], "niveaux": ["2"], "sous_sol": ["oui"],
                "nom": ["Test"], "adresse": ["Lyon"], "nature": ["demande_de_prestation"]}
        champs, err = panel.lire_saisie(form)
        self.assertEqual(err, [])
        structure, err = fiche.saisie_manuelle(champs)
        self.assertEqual(err, [])
        self.assertEqual([x["quantite"] for x in structure["equipements_existants"]], [8, None])
        self.assertEqual((structure["surface_m2"], structure["niveaux"], structure["sous_sol"]), (135, 2, True))
        self.assertNotIn("quantites", structure["informations_manquantes"])  # portail : unique par nature
        form["e_quantite"] = ["huit", ""]
        form["niveaux"] = ["99"]
        self.assertEqual(len(panel.lire_saisie(form)[1]), 2)

    def test_question_quantite_et_fusion(self):
        r = {**schema.VIDE_MESSAGE, "expediteur": {"nom": "A", "email": "a@example.com", "telephone": None},
             "equipements_existants": [{"libelle": "des volets", "quantite": None, "type": "volets", "marque_modele": "Somfy"}]}
        c = schema.completer(r)
        self.assertIn("quantites", c["informations_manquantes"])
        self.assertIn("Combien en avez-vous, pour vos volets ?", c["questions_a_poser_au_client"])
        # Le client répond « 8 volets » dans un 2ᵉ message : la quantité rejoint l'appareil déjà connu.
        d1 = demande(0, MAILS[0], json.dumps({k: r[k] for k in schema.SCHEMA["properties"]}))
        r2 = {**r, "equipements_existants": [{"libelle": "8 volets", "quantite": 8, "type": "volets", "marque_modele": None}]}
        d2 = demande(1, MAILS[0], json.dumps({k: r2[k] for k in schema.SCHEMA["properties"]}))
        d2["id"] = "1" * 16
        f = fiche.dossier({"id": d1["id"], "email": None, "demandes": [d1["id"], d2["id"]]}, [d1, d2])
        volets = [x for x in f["equipements_existants"] if x["type"] == "volets"]
        self.assertEqual([(x["quantite"], x["marque_modele"]) for x in volets], [(8, "Somfy")])
