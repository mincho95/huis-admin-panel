"""Aperçu LOCAL de l'onglet Comptabilité en mode démo, sans compte ni vraie donnée.

  cd ~/Documents/AdminPanel && .venv/bin/python3 agent_comptable/scripts/apercu_demo.py
  puis ouvrir http://127.0.0.1:8792/comptabilite  (Ctrl-C pour arrêter)

Le panel est lancé sur un dossier TEMPORAIRE vide (aucun dossier client, base neuve, supprimée à l'arrêt), en mode
démo, sur la boucle locale uniquement. Une session est créée d'office pour CETTE instance jetable : sur le vrai
panel, la connexion (mot de passe + TOTP, cookies Secure) reste obligatoire et n'est pas touchée.
"""
import os
import secrets
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from waitress import serve  # noqa: E402

from huisadmin import base, panel  # noqa: E402

PORT = 8792
d = tempfile.mkdtemp(prefix="huis-apercu-")
try:
    with open(os.path.join(d, "web.env"), "w") as f:
        f.write("SESSION_KEY=" + secrets.token_hex(32) + "\n")
    app = panel.Panel(os.path.join(d, "data"), os.path.join(d, "p.sqlite"), os.path.join(d, "web.env"),
                      os.path.join(d, "fiches"), "https://admin.exemple.fr", demo_compta=True)
    jeton = secrets.token_urlsafe(32)
    base.creer_session(app.con, app._hmac(jeton), "apercu", secrets.token_urlsafe(32), "127.0.0.1")

    def wsgi(environ, start_response):
        environ["HTTP_COOKIE"] = f"{panel.COOKIE}={jeton}"  # http local : le cookie Secure ne serait pas renvoyé
        return app(environ, start_response)

    print(f"Aperçu démo : http://127.0.0.1:{PORT}/comptabilite (Ctrl-C pour arrêter)")
    serve(wsgi, host="127.0.0.1", port=PORT, threads=2)
finally:
    shutil.rmtree(d, ignore_errors=True)
