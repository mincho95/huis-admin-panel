"""Migration vers un dossier par client (voir agent_comptable/docs/DOSSIERS_CLIENTS.md).

SIMULATION PAR DÉFAUT : affiche ce qui serait copié, n'écrit rien.
  --appliquer --sauvegarde DIR : sauvegarde complète d'abord (data, dossiers clients, base), puis copie.
  --annuler MANIFESTE           : retire les fichiers créés par une migration (s'ils n'ont pas changé).
Les originaux sont COPIÉS, jamais déplacés ni supprimés. Idempotent : une 2ᵉ exécution ne copie rien.
Empreintes SHA-256 comparées avant/après ; résultat dans <clients>/.migrations/<horodatage>.json.

Production (compte du panel, qui lit data et écrit clients) :
  sudo -u _huisweb /Library/HuisAdmin/venv/bin/python3 /Library/HuisAdmin/app/agent_comptable/scripts/migrer_vers_dossiers_clients.py \
      --data /Library/HuisAdmin/data --clients /Library/HuisAdmin/clients --db /Library/HuisAdmin/web/panel.sqlite \
      --inbox /Library/HuisAdmin/compta/inbox
"""
import argparse
import collections
import datetime
import json
import os
import shutil
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from huisadmin import dossiers, fiche  # noqa: E402


def lire(chemin):
    try:
        with open(chemin, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def inventaire(data, con):
    """[(client, ses messages, fiche, jobs)] depuis l'ancienne structure (lecture seule)."""
    dos = os.path.join(data, "clients")
    out = []
    for n in sorted(os.listdir(dos)) if os.path.isdir(dos) else []:
        c = lire(os.path.join(dos, n)) if n.endswith(".json") else None
        if not c or not dossiers.ID_RE.match(c.get("id", "")):
            continue
        ds = [d for d in (lire(os.path.join(data, "demandes", i + ".json")) for i in c.get("demandes", [])
                          if dossiers.ID_RE.match(i)) if d]
        if not ds:
            continue
        dec, jobs = {}, []
        if con:
            r = con.execute("SELECT statut, saisie_manuelle FROM decisions WHERE id=?", (c["id"],)).fetchone()
            if r:
                dec = {"statut": r["statut"], "saisie_manuelle": json.loads(r["saisie_manuelle"]) if r["saisie_manuelle"] else None}
            jobs = con.execute("SELECT * FROM devis WHERE id=? ORDER BY depose DESC", (c["id"],)).fetchall()
        out.append((c, ds, fiche.dossier(c, ds, dec), jobs))
    return out


def doublons(items):
    """Clients distincts (adresses différentes) au même nom ou au même téléphone : signalés, jamais fusionnés."""
    groupes = collections.defaultdict(set)
    for _, _, f, _ in items:
        e = f.get("expediteur") or {}
        if e.get("nom"):
            groupes["nom : " + dossiers.nettoyer(e["nom"]).lower()].add(f["id"])
        tel = "".join(ch for ch in str(e.get("telephone") or "") if ch.isdigit())[-9:]
        if len(tel) == 9:
            groupes["téléphone : …" + tel[-4:]].add(f["id"])
    return {k: sorted(v) for k, v in groupes.items() if len(v) > 1}


def sauvegarder(dest, data, clients, db):
    os.makedirs(dest, mode=0o700)
    shutil.copytree(data, os.path.join(dest, "data"), symlinks=True)
    if os.path.isdir(clients):
        shutil.copytree(clients, os.path.join(dest, "clients"), symlinks=True)
    if db and os.path.exists(db):
        src, cible = sqlite3.connect(f"file:{db}?mode=ro", uri=True), sqlite3.connect(os.path.join(dest, "panel.sqlite"))
        src.backup(cible)
        src.close(), cible.close()


def annuler(manifeste, clients):
    m = lire(manifeste)
    if not m:
        sys.exit(f"Manifeste illisible : {manifeste}")
    d = dossiers.Dossiers(clients)
    retires, gardes = 0, []
    for e in m["crees"]:
        rep = d.chemin(e["client"])
        p = os.path.join(rep, e["chemin"]) if rep else None
        if not p or not os.path.realpath(p).startswith(os.path.realpath(rep) + os.sep):
            continue  # manifeste altéré : jamais rien hors du dossier du client
        try:
            with open(p, "rb") as f:
                same = dossiers.sha256(f.read()) == e["sha256"]
        except (OSError, TypeError):
            continue
        if same:
            os.unlink(p)
            retires += 1
        else:
            gardes.append(e["chemin"])
    for id_ in sorted({e["client"] for e in m["crees"]}):
        if d.reindexer(id_) is not None and not d.index(id_)["fichiers"]:
            rep = d.chemin(id_)
            for n in ("index.json", "client.json", ".verrou"):
                if os.path.exists(os.path.join(rep, n)):
                    os.unlink(os.path.join(rep, n))
            for c in dossiers.CATEGORIES:
                os.rmdir(os.path.join(rep, c))
            os.rmdir(rep)
    print(f"Retour arrière : {retires} fichier(s) retiré(s) ; {len(gardes)} gardé(s) car modifié(s) depuis : {gardes}")


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    a.add_argument("--data", required=True)
    a.add_argument("--clients", required=True)
    a.add_argument("--db")
    a.add_argument("--inbox")
    a.add_argument("--appliquer", action="store_true")
    a.add_argument("--sauvegarde")
    a.add_argument("--annuler")
    o = a.parse_args(argv)
    data, clients = os.path.realpath(o.data), os.path.realpath(o.clients)
    if clients == data or clients.startswith(data + os.sep):
        sys.exit("Le dossier des clients doit être hors du dossier de données.")
    if o.annuler:
        return annuler(o.annuler, clients)
    con = None
    if o.db and os.path.exists(o.db):
        con = sqlite3.connect(f"file:{o.db}?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
    items = inventaire(data, con)
    d = dossiers.Dossiers(clients)
    plan = [(f, c, ds, dossiers.a_faire(d, f["id"], dossiers.sources(data, c, ds, o.inbox, jobs))) for c, ds, f, jobs in items]
    nb = sum(len(p[3]) for p in plan)
    print(f"{len(items)} client(s), {nb} fichier(s) à copier"
          f"{'' if o.appliquer else ' (SIMULATION : rien n’est écrit ; --appliquer pour migrer)'}.")
    for f, _, _, todo in plan:
        for cat, n, octets, _ in todo:
            print(f"  {f['id']} {cat}/{dossiers.nettoyer(n)} ({len(octets)} o)")
    for k, ids in doublons(items).items():
        print(f"  DOUBLON POSSIBLE ({k}) : {', '.join(ids)} — non fusionnés, à décider")
    if not o.appliquer or not nb:
        return 0
    if not o.sauvegarde:
        sys.exit("--sauvegarde DIR est obligatoire avec --appliquer (hors des dossiers data et clients).")
    sauve = os.path.realpath(o.sauvegarde)
    if any(sauve == x or sauve.startswith(x + os.sep) for x in (data, clients)):
        sys.exit("La sauvegarde doit être hors des dossiers data et clients.")
    horo = time.strftime("%Y%m%d-%H%M%S")
    sauvegarder(os.path.join(sauve, f"migration-{horo}"), data, clients, o.db)
    print(f"Sauvegarde : {os.path.join(sauve, f'migration-{horo}')}")
    crees, ecarts = [], []
    for f, c, ds, todo in plan:
        nom = (f.get("expediteur") or {}).get("nom") or f.get("email")
        for cat, n, octets, meta in todo:
            e = d.ajouter(f["id"], cat, n, octets, nom_client=nom, versionner=True, **meta)
            with open(os.path.join(d.chemin(f["id"]), e["chemin"]), "rb") as fd:
                apres = dossiers.sha256(fd.read())
            if apres != dossiers.sha256(octets):
                ecarts.append(e["chemin"])
            crees.append({"client": f["id"], "chemin": e["chemin"], "sha256": apres, "source_sha256": dossiers.sha256(octets)})
        d.ecrire_client(f["id"], dossiers.fiche_client(f), nom)
    m = {"le": datetime.datetime.now().astimezone().isoformat(timespec="seconds"), "data": data, "clients": clients,
         "sauvegarde": os.path.join(sauve, f"migration-{horo}"), "crees": crees, "empreintes_differentes": ecarts}
    os.makedirs(os.path.join(clients, ".migrations"), mode=0o700, exist_ok=True)
    chemin_m = os.path.join(clients, ".migrations", f"{horo}.json")
    with open(chemin_m, "w", encoding="utf-8") as fd:
        json.dump(m, fd, ensure_ascii=False, indent=1)
    print(f"{len(crees)} fichier(s) copié(s), empreintes identiques : {len(crees) - len(ecarts)}/{len(crees)}. "
          f"Manifeste (pour --annuler) : {chemin_m}")
    return 1 if ecarts else 0


if __name__ == "__main__":
    sys.exit(main())
