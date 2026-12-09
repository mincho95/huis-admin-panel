"""Devis PDF : identité de l'entreprise, données figées du devis validé, rendu (huisadmin/devis_gabarit.py).

Le générateur ne calcule AUCUN montant : il reçoit les lignes du devis validé (centimes) et les montants déjà
arrêtés par le panel ; il vérifie seulement que le total est bien la somme des lignes, sinon il refuse.
Les mentions légales viennent de config/entreprise.yaml (hors dépôt) : une mention obligatoire absente fait
échouer la génération (ErreurDevis) plutôt que d'imprimer un champ vide.
"""
import copy
import datetime
import hashlib
import json
import os
import re

from huisadmin import devis as devis_mod

MODELE_PDF = "2026-11-16.2"  # version du modèle de mise en page, enregistrée avec chaque PDF
ICI = os.path.dirname(os.path.abspath(__file__))
ENTREPRISE_DEFAUT = os.path.join(os.path.dirname(ICI), "config", "entreprise.yaml")
OBLIGATOIRES = {"nom": "nom de l'entrepreneur suivi de « EI »", "adresse": "adresse professionnelle",
                "siret": "SIRET", "email": "e-mail professionnel", "mention_tva": "mention de TVA",
                "mediateur.nom": "nom du médiateur de la consommation",
                "mediateur.coordonnees": "coordonnées du médiateur de la consommation"}

# Textes par défaut (hypothèses non validées, voir DECISIONS.md) ; config/entreprise.yaml « conditions » les remplace.
DEFAUTS = {
    "perimetre": [
        "Visite et étude du logement, maquette 3D du logement à l'échelle 1:1",
        "Fourniture et préparation du serveur Mac mini inclus (agent domotique 100 % local, sans cloud)",
        "Installation et raccordement des appareils listés ci-dessous",
        "Configuration : pièces, scénarios, automatismes et, si prévue au devis, commande vocale",
        "Formation à l'utilisation et documentation remise à la mise en service",
    ],
    "calendrier": "Réalisation estimée sous 4 à 6 semaines après réception de l'acompte et la fin du délai de "
                  "rétractation (ou dès réception de l'acompte si vous demandez un démarrage immédiat), selon la "
                  "disponibilité du matériel ; dates d'intervention fixées d'un commun accord.",
    "paiement": "Acompte à la commande, versé à titre d'acompte et non d'arrhes (au plus tôt 7 jours après la "
                "signature si le devis est signé à votre domicile) ; solde à la mise en service. Paiement par virement "
                "bancaire ; une facture est remise pour chaque versement.",
    "exclusions": [
        "Appareils non compatibles ou défectueux : signalés avant l'intervention, non couverts par le devis.",
        "Travaux d'électricité, de réseau ou de maçonnerie non listés au devis.",
        "Accès à distance depuis l'extérieur du logement : seulement s'il figure dans les lignes du devis.",
        "Serrures et ouvrants : commandables uniquement depuis le réseau local du logement, par sécurité.",
        "Abonnements et services en ligne des fabricants des appareils.",
    ],
    "limites": "Le fonctionnement de chaque appareil dépend de sa compatibilité et des mises à jour de son "
               "fabricant, sur lesquelles Huis n'a pas la main.",
    "garanties": [
        "Mac mini : garantie légale de conformité de 2 ans (art. L. 217-3 et suivants du Code de la consommation) "
        "et garantie des vices cachés (art. 1641 et suivants du Code civil).",
    ],
    "abonnement_couvre": "Mises à jour de l'application et du modèle local, sauvegardes, assistance à distance. "
                         "Facultatif, non compris dans le total de la prestation.",
}
OBJET = "Installation d'un agent domotique local Huis"
_INTERNE = re.compile(r"\s*\((?:à demander|à confirmer|à proposer au client)\)", re.I)


class ErreurDevis(Exception):
    """Génération impossible ; le message est destiné à l'administrateur (aucun détail technique)."""


def charger_entreprise(chemin=None):
    """config/entreprise.yaml (JSON + commentaires « # ») -> dict. ErreurDevis si absent, illisible ou incomplet."""
    chemin = chemin or os.environ.get("HUIS_ENTREPRISE") or ENTREPRISE_DEFAUT
    try:
        with open(chemin, encoding="utf-8") as f:
            e = json.loads("".join(l for l in f if not l.lstrip().startswith("#")))
    except FileNotFoundError:
        raise ErreurDevis("Identité de l'entreprise absente : créez config/entreprise.yaml d'après "
                          "config/entreprise.exemple.yaml.")
    except (OSError, ValueError):
        raise ErreurDevis("config/entreprise.yaml illisible (format JSON attendu).")
    manque = []
    for cle, libelle in OBLIGATOIRES.items():
        v = e
        for k in cle.split("."):
            v = v.get(k) if isinstance(v, dict) else None
        if isinstance(v, list):
            v = " ".join(str(x) for x in v)
        if not str(v or "").strip():
            manque.append(libelle)
    siret = re.sub(r"\s", "", str(e.get("siret") or ""))
    if siret and not re.fullmatch(r"\d{14}", siret):
        manque.append("SIRET valide (14 chiffres)")
    if manque:
        raise ErreurDevis("Mentions obligatoires manquantes dans config/entreprise.yaml : " + ", ".join(manque) + ".")
    v = e.get("validite_jours", 30)
    if not isinstance(v, int) or isinstance(v, bool) or not 1 <= v <= 365:
        raise ErreurDevis("validite_jours doit être un nombre de jours entre 1 et 365.")
    e["conditions"] = {**copy.deepcopy(DEFAUTS), **{k: v for k, v in (e.get("conditions") or {}).items()
                                                    if k in DEFAUTS and v}}
    return e


def _texte(v, n=300):
    return " ".join(str(v).split())[:n] if v not in (None, "") else None


def donnees(f, job, resultat, lignes, entreprise, emis_le, libelle=str):
    """Données figées du devis (JSON) : tout ce qu'imprime le PDF, rien d'autre. Montants repris tels quels du
    devis validé ; sous-total, remises et solde sont de simples regroupements des lignes, contrôlés ici."""
    c = (resultat or {}).get("chiffrage") or {}
    if not lignes:
        raise ErreurDevis("Le devis validé n'a aucune ligne.")
    e = f.get("expediteur") or {}
    nom = _texte(e.get("nom"), 120) or _texte(f.get("email"), 120)
    if not nom:
        raise ErreurDevis("Ni nom ni adresse e-mail pour ce client : complétez le dossier.")
    total = sum(l["montant_centimes"] for l in lignes)
    acompte = min(total, c.get("acompte_centimes") or 0)  # même règle que l'export Markdown existant
    types = {}
    for x in f.get("equipements_existants") or []:
        k = libelle(x.get("type") or "autre")  # libellé français fourni par le panel (« Volets »…)
        types[k] = types.get(k, 0) + (x.get("quantite") or 1)
    jours = entreprise["validite_jours"]
    d = {
        "emis_le": emis_le.isoformat(), "valable_jusqu_au": (emis_le + datetime.timedelta(days=jours)).isoformat(),
        "validite_jours": jours, "dossier": f["id"], "job": job["job"],
        "client": {"nom": nom, "email": _texte(f.get("email") or e.get("email"), 254),
                   "telephone": _texte(e.get("telephone"), 40), "adresse_chantier": _texte(f.get("adresse"), 200)},
        "projet": {"objet": OBJET, "surface_m2": f.get("surface_m2") or c.get("surface_m2_retenue"),
                   "niveaux": f.get("niveaux"), "nb_appareils": c.get("nb_appareils"),
                   "appareils": sorted(types.items()), "type_logement": _texte(f.get("type_logement"), 60)},
        "lignes": [{"libelle": _texte(l["libelle"], 200), "quantite": l["quantite"],
                    "prix_unitaire_centimes": l["prix_unitaire_centimes"], "montant_centimes": l["montant_centimes"]}
                   for l in lignes],
        "sous_total_centimes": sum(l["montant_centimes"] for l in lignes if l["montant_centimes"] >= 0),
        "remises_centimes": sum(l["montant_centimes"] for l in lignes if l["montant_centimes"] < 0),
        "total_centimes": total, "acompte_centimes": acompte, "solde_centimes": total - acompte,
        "abonnement": {"libelle": _texte(c.get("abonnement_libelle"), 120),
                       "mensuel_centimes": c["abonnement_mensuel_centimes"]}
        if c.get("abonnement_mensuel_centimes") else None,
        "hypotheses": [h for h in (_texte(_INTERNE.sub("", x), 300) for x in c.get("hypotheses") or []) if h][:12],
        "grille_version": (resultat or {}).get("grille_version"), "modele_pdf": MODELE_PDF,
        "entreprise": {k: entreprise.get(k) for k in ("nom_commercial", "nom", "adresse", "siret", "email",
                                                     "telephone", "site", "mention_tva", "mediateur", "assurance")},
        "conditions": entreprise["conditions"],
    }
    verifier(d)
    return d


def verifier(d):
    """Garde-fous avant rendu : montants entiers cohérents, aucun texte « None » / « undefined »."""
    for l in d["lignes"]:
        if not all(isinstance(l[k], int) and not isinstance(l[k], bool)
                   for k in ("quantite", "prix_unitaire_centimes", "montant_centimes")) or not l["libelle"]:
            raise ErreurDevis("Ligne de devis invalide.")
        if l["quantite"] * l["prix_unitaire_centimes"] != l["montant_centimes"]:
            raise ErreurDevis(f"Ligne « {l['libelle'][:40]} » : quantité × prix unitaire ≠ montant.")
    if d["total_centimes"] != sum(l["montant_centimes"] for l in d["lignes"]) or \
            d["sous_total_centimes"] + d["remises_centimes"] != d["total_centimes"] or \
            d["acompte_centimes"] + d["solde_centimes"] != d["total_centimes"]:
        raise ErreurDevis("Totaux incohérents avec les lignes : génération refusée.")
    texte = json.dumps(d, ensure_ascii=False)
    if re.search(r'"(None|undefined|null|NaN)"', texte):
        raise ErreurDevis("Donnée vide dans le devis : génération refusée.")


def empreinte_contenu(d):
    """Empreinte de ce que dit le devis, hors numéro et dates : même empreinte = pas de nouvelle version."""
    sans = {k: v for k, v in d.items() if k not in ("numero", "version", "reference", "emis_le", "valable_jusqu_au")}
    return hashlib.sha256(json.dumps(sans, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def reference(numero, version):
    return numero if version == 1 else f"{numero}-v{version}"


def pdf(d, brouillon=False):
    from huisadmin import devis_gabarit
    return devis_gabarit.rendre(d, brouillon=brouillon)


euros = devis_mod.euros
