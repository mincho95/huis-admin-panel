"""Passerelle de l'agent d'analyse : seule porte d'entrée vers le LLM.

Tourne sous le compte _huisagent, dans la sandbox deploiement/agent.sb (aucun réseau IP, aucune
écriture hors du dossier des sockets). Elle :
  - écoute sur un socket Unix (groupe _huisllm) et n'accepte que POST /v1/chat/completions ;
  - ne garde de la requête que les messages (rôles system/user, tailles bornées) et IMPOSE elle-même
    le schéma JSON, la température 0 et la limite de jetons : le client ne peut rien activer d'autre ;
  - démarre llama-server à la demande, avec un environnement vide (les variables LLAMA_ARG_* pourraient
    sinon activer ses outils d'agent), et l'arrête après une période d'inactivité (économie de mémoire) ;
  - traite une requête à la fois (file d'attente naturelle), avec un plafond horaire ;
  - ne journalise jamais le contenu des mails.

Usage : python3 -m huisadmin.passerelle_llm ECOUTE.sock MODELE.gguf DOSSIER_PRIVE
"""
import http.client
import http.server
import json
import os
import signal
import socket
import socketserver
import subprocess
import sys
import threading
import time

from huisadmin import schema

MAX_CORPS = 64 * 1024
MAX_CONTENU = 20000
MAX_TOKENS = 3000
INACTIVITE_S = int(os.environ.get("HUIS_LLM_INACTIVITE", "600"))
PLAFOND_HEURE = int(os.environ.get("HUIS_LLM_PLAFOND_HEURE", "120"))
DELAI_REPONSE_S = 180
LLAMA = "/opt/homebrew/bin/llama-server"


def journal(msg):
    print(time.strftime("%F %T"), msg, flush=True)


class _Unix(http.client.HTTPConnection):
    def __init__(self, chemin, timeout):
        super().__init__("localhost", timeout=timeout)
        self.chemin = chemin

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.chemin)


class Modele:
    """llama-server lancé à la demande, arrêté après INACTIVITE_S secondes sans requête."""

    def __init__(self, gguf, prive):
        self.gguf, self.sock = gguf, os.path.join(prive, "srv.sock")
        self.proc, self.dernier = None, 0.0
        self.verrou = threading.Lock()
        threading.Thread(target=self._surveiller, daemon=True).start()

    def _demarrer(self):
        if os.path.exists(self.sock):
            os.unlink(self.sock)
        cmd = [LLAMA, "-m", self.gguf, "--host", self.sock, "-c", "8192", "-np", "1", "-ngl", "99",
               "--no-webui", "--no-agent", "--no-slots", "--reasoning", "off", "--cache-ram", "0",
               "--timeout", str(DELAI_REPONSE_S)]
        self.proc = subprocess.Popen(cmd, env={"HOME": "/var/empty", "PATH": "/usr/bin:/bin"},
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        debut = time.monotonic()
        while time.monotonic() - debut < 180:
            if self.proc.poll() is not None:
                raise RuntimeError("llama-server s'est arrêté au démarrage")
            try:
                c = _Unix(self.sock, 2)
                c.request("GET", "/health")
                if c.getresponse().status == 200:
                    journal(f"modèle chargé en {time.monotonic() - debut:.1f} s")
                    return
            except OSError:
                pass
            time.sleep(0.5)
        self.arreter("démarrage trop long")
        raise RuntimeError("llama-server n'a pas démarré à temps")

    def arreter(self, raison):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(15)
            except subprocess.TimeoutExpired:
                self.proc.kill()
            journal(f"modèle arrêté ({raison})")
        self.proc = None

    def _surveiller(self):
        while True:
            time.sleep(15)
            with self.verrou:
                if self.proc and time.monotonic() - self.dernier > INACTIVITE_S:
                    self.arreter("inactivité")

    def completer(self, corps):
        with self.verrou:  # une seule requête à la fois
            if not self.proc or self.proc.poll() is not None:
                self._demarrer()
            self.dernier = time.monotonic()
            c = _Unix(self.sock, DELAI_REPONSE_S)
            try:
                c.request("POST", "/v1/chat/completions", json.dumps(corps), {"Content-Type": "application/json"})
                r = c.getresponse()
                donnees = r.read()
            except (socket.timeout, TimeoutError):
                self.arreter("délai dépassé")  # modèle bloqué : on repart d'un processus neuf
                raise
            finally:
                c.close()
                self.dernier = time.monotonic()
            if r.status != 200:
                raise RuntimeError(f"llama-server HTTP {r.status}")
            return json.loads(donnees)["choices"][0]["message"]["content"]


def requete_propre(brut):
    """Reconstruit la requête à partir des seuls messages ; lève ValueError si quelque chose cloche."""
    d = json.loads(brut)
    msgs = d.get("messages") if isinstance(d, dict) else None
    if not isinstance(msgs, list) or not 1 <= len(msgs) <= 4:
        raise ValueError("messages")
    propres = []
    for m in msgs:
        if (not isinstance(m, dict) or m.get("role") not in ("system", "user")
                or not isinstance(m.get("content"), str) or len(m["content"]) > MAX_CONTENU):
            raise ValueError("message")
        propres.append({"role": m["role"], "content": m["content"]})
    return {"messages": propres, "temperature": 0, "max_tokens": MAX_TOKENS,
            "response_format": {"type": "json_schema", "json_schema": {"name": "demande", "schema": schema.SCHEMA}}}


class Gestionnaire(http.server.BaseHTTPRequestHandler):
    modele = None
    appels = []  # horodatages de la dernière heure

    def log_message(self, *args):  # pas de journal HTTP par défaut (rien du contenu)
        pass

    def _repondre(self, code, obj):
        corps = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        self._repondre(404, {"erreur": "inconnu"})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = do_GET

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self._repondre(404, {"erreur": "inconnu"})
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = -1
        if not 0 < n <= MAX_CORPS:
            return self._repondre(413, {"erreur": "taille"})
        maintenant = time.monotonic()
        Gestionnaire.appels = [t for t in Gestionnaire.appels if maintenant - t < 3600]
        if len(Gestionnaire.appels) >= PLAFOND_HEURE:
            journal("plafond horaire atteint : requête refusée")
            return self._repondre(429, {"erreur": "plafond horaire"})
        Gestionnaire.appels.append(maintenant)
        try:
            corps = requete_propre(self.rfile.read(n))
        except (ValueError, UnicodeDecodeError):
            return self._repondre(400, {"erreur": "requête refusée"})
        debut = time.monotonic()
        try:
            contenu = self.modele.completer(corps)
        except Exception as e:  # noqa: BLE001 — on ne renvoie jamais de détail au client
            journal(f"échec : {type(e).__name__}")
            return self._repondre(502, {"erreur": "analyse impossible"})
        journal(f"analyse en {time.monotonic() - debut:.1f} s")
        self._repondre(200, {"choices": [{"message": {"role": "assistant", "content": contenu}}]})


class Serveur(socketserver.UnixStreamServer):
    def get_request(self):  # BaseHTTPRequestHandler attend une adresse de client
        req, _ = super().get_request()
        return req, ("unix", 0)


def main():
    ecoute, gguf, prive = sys.argv[1:4]
    os.umask(0o007)  # socket accessible au groupe (_huisllm) seulement
    if os.path.exists(ecoute):
        os.unlink(ecoute)
    Gestionnaire.modele = Modele(gguf, prive)
    # launchd arrête le service par SIGTERM : on le transforme en sortie propre pour arrêter aussi llama-server
    # (sinon il resterait orphelin avec ~28 Go de mémoire).
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    with Serveur(ecoute, Gestionnaire) as srv:
        os.chmod(ecoute, 0o660)
        journal(f"passerelle prête ({ecoute}), arrêt du modèle après {INACTIVITE_S} s d'inactivité")
        try:
            srv.serve_forever()
        finally:
            Gestionnaire.modele.arreter("arrêt de la passerelle")


if __name__ == "__main__":
    main()
