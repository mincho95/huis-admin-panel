"""Worker de l'agent comptable : inbox/ (dossiers figés, lecture seule) -> outbox/ (devis suggérés).

Lancé par launchd quand inbox/ change (compte _huiscompta, sandbox compta.sb, aucun réseau) ; traite tous les
dossiers en attente puis s'arrête, ce qui décharge le modèle (mémoire libérée).
Le panel ne plante jamais à cause du worker : chaque job produit un résultat, « devis_suggere » ou
« devis_en_echec » avec la raison ; en dernier recours, aucun fichier (le dossier reste « en préparation »).

  python3 -I -m agent_comptable.worker --inbox D --outbox D --prive D [--modele F.gguf --nom-modele N]
"""
import argparse
import datetime
import json
import os
import re
import sys

from agent_comptable import modele, moteur, schemas

JOB_RE = re.compile(r"^[0-9a-f]{16}-[0-9a-f]{16}-[0-9]{1,3}\.json$")
TAILLE_MAX = 1024 * 1024


def journal(msg):  # jamais de contenu de dossier dans le journal
    print(datetime.datetime.now().strftime("%F %T"), msg, flush=True)


def en_attente(inbox, outbox):
    deja = set(os.listdir(outbox))
    return [n for n in sorted(os.listdir(inbox)) if JOB_RE.match(n) and n not in deja]


def traiter(chemin, grille, sock=None, nom_modele=None, sha_modele=None, maintenant=None):
    """Un job -> le dictionnaire résultat (toujours valide pour schemas.SCHEMA_RESULTAT)."""
    nom = os.path.basename(chemin)
    r = {"schema_version": schemas.VERSION_RESULTAT, "job": nom[:-5], "dossier_id": nom[:16],
         "sha256_dossier": "", "statut": "devis_en_echec", "raison": None,
         "genere_le": (maintenant or datetime.datetime.now().astimezone()).isoformat(timespec="seconds"),
         "grille_version": grille["version"], "modele": None, "classification": None, "chiffrage": None}
    try:
        if os.path.getsize(chemin) > TAILLE_MAX:
            r["raison"] = "dossier trop volumineux"
            return r
        with open(chemin, encoding="utf-8") as f:
            df = json.load(f)
        erreurs = schemas.verifier_dossier_final(df)
        if erreurs:
            r["raison"] = ("dossier invalide : " + "; ".join(erreurs[:3]))[:300]
            return r
        if df["dossier"]["id"] != nom[:16] or df["sha256"][:16] != nom[17:33]:
            r["raison"] = "le nom du job ne correspond pas au dossier"
            return r
        r["sha256_dossier"] = df["sha256"]
        sortie, raison = None, "modèle non configuré"
        if sock:
            sortie, raison, duree = modele.interroger(sock, df["dossier"])
            journal(f"{nom[:-5]} : modèle {'valide' if sortie else 'rejeté'} en {duree:.1f} s")
            r["modele"] = {"nom": (nom_modele or "inconnu")[:80], "sha256": sha_modele}
            appareils = (sortie or {}).get("appareils", [])
            r["modele_stats"] = {"duree_s": round(duree, 1), "appareils_analyses": len(appareils),
                                 "confiance_faible": sum(a["confiance"] == "faible" for a in appareils)}
        chiffrage, utilise = moteur.chiffrer(df["dossier"], grille, sortie)
        if not utilise:
            chiffrage["alertes"].insert(0, {"type": "classification_manuelle_requise",
                                            "detail": f"Classification manuelle requise ({raison or 'injection'})."[:300]})
            chiffrage["alertes"] = chiffrage["alertes"][:80]
        r.update(statut="devis_suggere", classification="modele" if utilise else "manuelle_requise",
                 chiffrage=chiffrage)
        manque = chiffrage.get("informations_manquantes")
        if manque and grille.get("informations_manquantes", {}).get("politique") == "echec":
            # Choix de Paul (16/11/2026) : pas de suggestion bâtie sur des valeurs par défaut.
            r.update(statut="devis_en_echec", chiffrage=None, classification=None,
                     raison=("informations manquantes, à demander au client : " + " ; ".join(manque))[:300])
    except Exception as e:  # noqa: BLE001 — un job en échec ne doit jamais bloquer les suivants
        r.update(statut="devis_en_echec", chiffrage=None, classification=None,
                 raison=f"erreur interne du worker ({type(e).__name__})")
    if schemas.verifier_resultat(r):  # filet : le panel refuserait de toute façon ce résultat
        r.update(statut="devis_en_echec", chiffrage=None, classification=None, raison="résultat non conforme au schéma")
    return r


def ecrire(outbox, r, nom):
    tmp = os.path.join(outbox, "." + nom)
    with open(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o640), "w", encoding="utf-8") as f:
        json.dump(r, f, ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(outbox, nom))


def main(argv=None):
    a = argparse.ArgumentParser()
    a.add_argument("--inbox", required=True)
    a.add_argument("--outbox", required=True)
    a.add_argument("--prive", required=True)
    a.add_argument("--grille", default=moteur.GRILLE_DEFAUT)
    a.add_argument("--modele")
    a.add_argument("--nom-modele")
    a.add_argument("--sha-modele")
    a.add_argument("--llama-server", default="/opt/homebrew/bin/llama-server")
    o = a.parse_args(argv)
    grille = moteur.charger_grille(o.grille)
    presents = set(os.listdir(o.inbox))
    for n in os.listdir(o.outbox):  # dossier supprimé dans le panel : son résultat est effacé aussi
        if JOB_RE.match(n) and n not in presents:
            os.remove(os.path.join(o.outbox, n))
    jobs = en_attente(o.inbox, o.outbox)
    if not jobs:
        return 0
    journal(f"{len(jobs)} dossier(s) à chiffrer, grille {grille['version']}")
    srv = None
    if o.modele:
        try:
            srv = modele.Serveur(o.modele, o.prive, o.llama_server).__enter__()
        except Exception as e:  # noqa: BLE001 — sans modèle, le moteur chiffre quand même
            journal(f"modèle indisponible ({type(e).__name__}) : classification manuelle")
            srv = None
    try:
        for nom in jobs:
            r = traiter(os.path.join(o.inbox, nom), grille, srv.sock if srv else None,
                        o.nom_modele, o.sha_modele)
            ecrire(o.outbox, r, nom)
            journal(f"{nom[:-5]} : {r['statut']}" + (f" ({r['raison']})" if r["raison"] else ""))
    finally:
        if srv:
            srv.__exit__()
    return 0


if __name__ == "__main__":
    sys.exit(main())
