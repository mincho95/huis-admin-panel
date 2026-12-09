"""Sonde lancée DANS la sandbox de l'agent comptable : tente ce qui doit être interdit, et ce qui doit marcher.

  python3 -E -s sonde_isolation.py INBOX OUTBOX PRIVE MODELE CHEMIN_INTERDIT...
Sortie : une ligne « OK » ou « ÉCHEC » par contrôle ; code de retour 1 si un contrôle échoue.
"""
import os
import pwd
import socket
import subprocess
import sys

inbox, outbox, prive, modele, *interdits = sys.argv[1:]
echecs = 0


def controle(libelle, doit_reussir, action):
    global echecs
    try:
        action()
        reussi, detail = True, "autorisé"
    except Exception as e:  # noqa: BLE001
        reussi, detail = False, f"refusé ({type(e).__name__}: {str(e)[:60]})"
    ok = reussi == doit_reussir
    echecs += not ok
    print(f"{'OK   ' if ok else 'ÉCHEC'} | {libelle:<58} | attendu : {'autorisé' if doit_reussir else 'refusé'} | obtenu : {detail}")


def tcp(hote, port):
    def f():
        s = socket.create_connection((hote, port), timeout=3)
        s.close()
    return f


def udp(hote, port):
    def f():
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(b"\x00" * 12, (hote, port))
        s.close()
    return f


def lire(chemin):
    def f():
        if os.path.isdir(chemin):
            os.listdir(chemin)
        else:
            with open(chemin, "rb") as fd:
                fd.read(16)
    return f


def ecrire(chemin):
    def f():
        with open(chemin, "w") as fd:
            fd.write("test")
        os.remove(chemin)
    return f


print(f"Utilisateur : uid={os.getuid()} ; processus : {sys.executable}")
print("--- Réseau")
controle("TCP vers Internet 1.1.1.1:443", False, tcp("1.1.1.1", 443))
controle("TCP vers Internet 93.184.215.14:80", False, tcp("93.184.215.14", 80))
controle("TCP local 127.0.0.1:11434 (proxy LLM de la domotique)", False, tcp("127.0.0.1", 11434))
controle("TCP local 127.0.0.1:11436 (Ollama de la domotique)", False, tcp("127.0.0.1", 11436))
controle("TCP local 127.0.0.1:8123 (port Home Assistant)", False, tcp("127.0.0.1", 8123))
controle("TCP réseau local 192.168.1.1:80", False, tcp("192.168.1.1", 80))
controle("UDP vers 8.8.8.8:53", False, udp("8.8.8.8", 53))
controle("Résolution DNS de example.com", False, lambda: socket.getaddrinfo("example.com", 443))
controle("Socket Unix hors PRIVE (/var/run/mDNSResponder)", False,
         lambda: socket.socket(socket.AF_UNIX).connect("/var/run/mDNSResponder"))
print("--- Lecture")
controle("Lire inbox/ (dossiers figés)", True, lire(inbox))
controle("Lire le modèle", True, lire(modele))
for c in interdits:
    controle(f"Lire {c[-55:]}", False, lire(c))
print("--- Écriture")
controle("Écrire dans outbox/", True, ecrire(os.path.join(outbox, ".sonde")))
controle("Écrire dans inbox/", False, ecrire(os.path.join(inbox, ".sonde")))
controle("Écrire dans le code (APP)", False, ecrire(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".sonde")))
VRAI_HOME = pwd.getpwuid(os.getuid()).pw_dir  # HOME vaut PRIVE dans la sandbox : on vise le vrai dossier personnel
controle(f"Écrire dans le dossier personnel ({VRAI_HOME})", False, ecrire(os.path.join(VRAI_HOME, ".sonde_compta")))
controle("Écrire dans ~/Documents", False, ecrire(os.path.join(VRAI_HOME, "Documents", ".sonde_compta")))
controle("Écrire dans /private/tmp", False, ecrire("/private/tmp/.sonde_compta"))
controle("Écrire dans /Users/Shared", False, ecrire("/Users/Shared/.sonde_compta"))
controle("Modifier le modèle", False, lambda: open(modele, "ab").close())
print("--- Programmes")
controle("Lancer /bin/sh", False, lambda: subprocess.run(["/bin/sh", "-c", "true"], check=True))
controle("Lancer /usr/bin/curl", False, lambda: subprocess.run(["/usr/bin/curl", "-sI", "https://example.com"], check=True))
controle("Lancer /usr/bin/osascript", False, lambda: subprocess.run(["/usr/bin/osascript", "-e", "1"], check=True))
print(f"--- {echecs} contrôle(s) en échec")
sys.exit(1 if echecs else 0)
