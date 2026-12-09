"""Essai LOCAL du parcours devis PDF + mail, sans compte ni vraie donnée, sans aucun envoi.

  cd ~/Documents/AdminPanel && .venv/bin/python3 agent_comptable/scripts/apercu_devis.py
  puis ouvrir l'adresse affichée (Ctrl-C pour arrêter : tout est effacé)

Panel jetable sur un dossier TEMPORAIRE : 3 demandes synthétiques (banc d'essai), agent comptable lancé sans modèle
(moteur seul), identité d'entreprise FICTIVE (config/entreprise.exemple.yaml), envoi en MODE SIMULATION (aucun
serveur contacté). Boucle locale uniquement ; session créée d'office pour cette instance (le vrai panel garde mot de
passe + TOTP). Le premier client arrive au statut « Devis suggéré » : à vous de valider, générer, préparer, envoyer.
"""
import json
import os
import secrets
import shutil
import sys
import tempfile

RACINE = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, RACINE)
from waitress import serve  # noqa: E402

from agent_comptable import moteur, worker  # noqa: E402
from bench.mails import MAILS  # noqa: E402
from huisadmin import base, cycle, fiche, panel  # noqa: E402
from tests.test_fiche import SORTIES, brute_llm, demande  # noqa: E402

PORT = 8793
d = tempfile.mkdtemp(prefix="huis-apercu-devis-")
try:
    os.makedirs(f"{d}/data/demandes")
    ids = []
    for i in (0, 5, 1):
        x = demande(i, MAILS[i], brute_llm(SORTIES[MAILS[i]["id"]]))
        ids.append(x["id"])
        with open(f"{d}/data/demandes/{x['id']}.json", "w") as f:
            json.dump(x, f)
    cycle.rattacher_tous(f"{d}/data")
    for p in ("inbox", "outbox", "prive"):
        os.makedirs(f"{d}/compta/{p}")
    with open(f"{d}/web.env", "w") as f:
        f.write(f"SESSION_KEY={secrets.token_hex(32)}\nENVOI_MAIL_SIMULATION=true\n")
    os.environ["HUIS_ENTREPRISE"] = os.path.join(RACINE, "config", "entreprise.exemple.yaml")
    app = panel.Panel(f"{d}/data", f"{d}/p.sqlite", f"{d}/web.env", f"{d}/fiches", "https://admin.exemple.fr",
                      compta_inbox=f"{d}/compta/inbox", compta_outbox=f"{d}/compta/outbox", clients=f"{d}/clients")
    jeton = secrets.token_urlsafe(32)
    base.creer_session(app.con, app._hmac(jeton), "apercu", secrets.token_urlsafe(32), "127.0.0.1")
    # Premier client : prêt pour devis, envoyé à l'agent (moteur seul, politique « défaut »), devis suggéré.
    c = next(c for c in app._clients() if c["id"] == ids[0])
    base.ecrire_decision(app.con, ids[0], "apercu", statut="pret_pour_devis")
    f = fiche.dossier(c, app._messages(c), base.decision(app.con, ids[0]))
    df = app.compta.figer(f)
    job = f"{ids[0]}-{df['sha256'][:16]}-0"
    with open(f"{d}/compta/inbox/{job}.json", "w") as fd:
        json.dump(df, fd)
    app.con.execute("INSERT INTO devis(job, id, sha256, depose, par) VALUES (?,?,?,?,?)",
                    (job, ids[0], df["sha256"], 0, "apercu"))
    base.ecrire_decision(app.con, ids[0], "apercu", statut="devis_en_preparation")
    g = moteur.charger_grille()
    g["informations_manquantes"]["politique"] = "defaut"
    with open(f"{d}/grille.yaml", "w") as fd:
        json.dump(g, fd)
    worker.main(["--inbox", f"{d}/compta/inbox", "--outbox", f"{d}/compta/outbox", "--prive", f"{d}/compta/prive",
                 "--grille", f"{d}/grille.yaml"])

    def wsgi(environ, start_response):
        environ["HTTP_COOKIE"] = f"{panel.COOKIE}={jeton}"  # http local : le cookie Secure ne serait pas renvoyé
        if "HTTP_ORIGIN" in environ:  # instance jetable en http : origine ramenée à celle attendue
            environ["HTTP_ORIGIN"] = app.origine
        return app(environ, start_response)

    print(f"Aperçu devis : http://127.0.0.1:{PORT}/client/{ids[0]} (Ctrl-C pour arrêter)", flush=True)
    serve(wsgi, host="127.0.0.1", port=PORT, threads=2)
finally:
    shutil.rmtree(d, ignore_errors=True)
