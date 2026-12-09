"""Devis suggéré par l'agent comptable, côté panel : lignes modifiées par l'administrateur, brouillon Markdown.

Le panel n'envoie jamais de devis : il produit un brouillon que l'administrateur relit et envoie lui-même.
"""
import json
import re
from decimal import Decimal, InvalidOperation

LIGNES_MAX = 80
_MONTANT = re.compile(r"^-?\d{1,7}([.,]\d{1,2})?$")


def centimes(texte):
    t = (texte or "").replace(" ", "").replace(" ", "").replace("€", "")
    if not _MONTANT.match(t):
        raise ValueError(texte)
    return int(Decimal(t.replace(",", ".")) * 100)


def euros(c):
    return f"{c / 100:,.2f} €".replace(",", " ").replace(".", ",")


def lire_lignes(form):
    """Formulaire « Modifier les lignes » -> (lignes, erreurs). Ligne sans libellé = supprimée."""
    lib, qte, pu = (form.get(k, []) for k in ("l_libelle", "l_quantite", "l_prix"))
    lignes, erreurs = [], []
    for i in range(min(len(lib), LIGNES_MAX)):
        libelle = " ".join((lib[i] or "").split())[:200]
        if not libelle:
            continue
        try:
            q = int((qte[i] if i < len(qte) else "").strip())
            p = centimes(pu[i] if i < len(pu) else "")
            if not 0 <= q <= 100000:
                raise ValueError
        except (ValueError, InvalidOperation):
            erreurs.append(f"Ligne {i + 1} (« {libelle[:40]} ») : quantité ou prix invalide.")
            continue
        lignes.append({"libelle": libelle, "quantite": q, "prix_unitaire_centimes": p, "montant_centimes": q * p})
    if not lignes and not erreurs:
        erreurs.append("Le devis doit garder au moins une ligne.")
    return lignes, erreurs


def lignes_finales(job, resultat):
    return json.loads(job["lignes_modifiees"]) if job["lignes_modifiees"] else resultat["chiffrage"]["lignes"]


def markdown(f, job, resultat, lignes, valide):
    """Brouillon de devis. Les mentions entre crochets sont à compléter par l'administrateur (voir
    agent_comptable/docs/ETUDE_PRIX.md, section mentions légales : à faire valider)."""
    c = resultat["chiffrage"]
    total = sum(l["montant_centimes"] for l in lignes)
    acompte = min(total, c["acompte_centimes"])
    nom = (f.get("expediteur") or {}).get("nom") or "[nom du client]"
    out = [
        "# BROUILLON DE DEVIS, non envoyé" + (" (validé par l'administrateur)" if valide else " (suggestion à valider)"),
        "",
        "**Huis** : [Prénom Nom], entrepreneur individuel (EI), [adresse], SIRET [à compléter]",
        "",
        f"Client : {nom}, {f.get('adresse') or '[adresse du logement]'}",
        f"Date : [date] · Devis n° [numéro] · Validité : [30 jours] · Devis gratuit",
        f"Référence interne : dossier {f['id']}, empreinte {job['sha256'][:16]}, grille {resultat['grille_version']}",
        "",
        "| Désignation | Qté | Prix unitaire | Montant |",
        "|---|---:|---:|---:|",
    ]
    for l in lignes:
        lib = l["libelle"].replace("|", "/")
        out.append(f"| {lib} | {l['quantite']} | {euros(l['prix_unitaire_centimes'])} | {euros(l['montant_centimes'])} |")
    out += [
        f"| **Total** | | | **{euros(total)}** |",
        "",
        c["tva"]["mention"] + ".",
        "",
        f"Acompte à la signature : {euros(acompte)} (versé à titre d'acompte et non d'arrhes), "
        f"couvrant au moins le matériel. Solde à la mise en service.",
        "",
        f"Option séparée, sans engagement : {c['abonnement_libelle']} : {euros(c['abonnement_mensuel_centimes'])} "
        f"par mois. Non comprise dans le total ci-dessus.",
        "",
        "Contrat conclu hors établissement ou à distance : droit de rétractation de 14 jours ; formulaire de "
        "rétractation joint. [Aucun paiement avant 7 jours en cas de démarchage à domicile : à faire valider.]",
        "Médiateur de la consommation : [nom et coordonnées]. Assurance professionnelle : [à compléter si applicable].",
        "",
        "Bon pour accord, date et signature du client :",
    ]
    return "\n".join(out) + "\n"
