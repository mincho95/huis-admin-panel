"""Comptes du panel : mots de passe Argon2id, TOTP (RFC 6238), secrets dans le fichier web.env.

Gestion des comptes UNIQUEMENT en ligne de commande, par l'administrateur, dans son terminal :
    python -m huisadmin.comptes creer <login>     (crée ou réinitialise : mot de passe + nouveau TOTP)
    python -m huisadmin.comptes supprimer <login>
Variables : HUIS_WEB_DB (base SQLite), HUIS_WEB_ENV (fichier des secrets du panel, 600).
Le mot de passe est saisi masqué (getpass) ; il n'est jamais affiché, journalisé ni écrit en clair.
Le secret TOTP (relu à chaque connexion, sans redémarrage) est affiché UNE fois, dans ce terminal seulement, pour l'ajouter à l'application d'authentification.
"""
import base64
import getpass
import hashlib
import hmac
import os
import re
import secrets
import shutil
import struct
import subprocess
import sys
import time
import urllib.parse

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from huisadmin import base

# Argon2id, profil RFC 9106 « deuxième recommandation » (64 Mio, 3 passes, 4 voies) = défauts d'argon2-cffi.
HACHEUR = PasswordHasher()
FAUX_HASH = HACHEUR.hash(secrets.token_hex(16))  # pour un login inconnu : même coût de calcul
LOGIN_RE = re.compile(r"^[a-z0-9_]{2,32}$")
MOT_DE_PASSE_MIN = 12
EMETTEUR = "HuisAdmin"


# --- TOTP (RFC 6238 : HMAC-SHA1, 6 chiffres, pas de 30 s) -----------------------

def code_totp(secret_b32, pas):
    cle = base64.b32decode(secret_b32)
    h = hmac.new(cle, struct.pack(">Q", pas), hashlib.sha1).digest()
    o = h[-1] & 0x0F
    return "%06d" % ((struct.unpack(">I", h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000)


def verifier_totp(secret_b32, code, maintenant=None, fenetre=1):
    """Renvoie le pas accepté (pour l'anti-rejeu) ou None. Tolère ±1 pas (dérive d'horloge du téléphone)."""
    if not secret_b32 or not re.fullmatch(r"\d{6}", code or ""):
        return None
    pas = int((maintenant or time.time()) // 30)
    for p in range(pas - fenetre, pas + fenetre + 1):
        if hmac.compare_digest(code_totp(secret_b32, p), code):
            return p
    return None


# --- Mots de passe -------------------------------------------------------------

def verifier_mot_de_passe(hash_, mot_de_passe):
    """True/False, en temps comparable que le compte existe ou non (hash_ None -> faux hash)."""
    try:
        return HACHEUR.verify(hash_ or FAUX_HASH, mot_de_passe) and hash_ is not None
    except (VerificationError, InvalidHashError):
        return False


# --- Fichier de secrets (web.env) ----------------------------------------------

def cle_totp(login):
    return "TOTP_" + login.upper()


def ecrire_env(chemin, cle, valeur):
    """Ajoute, remplace (ou retire si valeur None) `cle`, de façon atomique, en 600. N'affiche rien."""
    lignes = []
    if os.path.exists(chemin):
        with open(chemin, encoding="utf-8") as f:
            lignes = [l for l in f.read().splitlines() if not l.startswith(cle + "=")]
    if valeur is not None:
        lignes.append(f"{cle}={valeur}")
    tmp = f"{chemin}.{os.getpid()}.tmp"
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lignes) + "\n")
    os.replace(tmp, chemin)


def lire_env(chemin):
    env = {}
    if os.path.exists(chemin):
        with open(chemin, encoding="utf-8") as f:
            for l in f:
                if "=" in l and not l.lstrip().startswith("#"):
                    k, v = l.rstrip("\n").split("=", 1)
                    env[k.strip()] = v
    return env


# --- Ligne de commande ---------------------------------------------------------

def _afficher_enrolement(login, secret):
    uri = "otpauth://totp/%s?%s" % (urllib.parse.quote(f"{EMETTEUR}:{login}"),
                                    urllib.parse.urlencode({"secret": secret, "issuer": EMETTEUR}))
    print("\nAjoutez ce compte dans votre application d'authentification (scannez le QR code) :\n")
    try:  # QR code dans le terminal ; l'URI passe par l'entrée standard (jamais dans la liste des processus)
        subprocess.run([shutil.which("qrencode") or "/opt/homebrew/bin/qrencode", "-t", "ANSIUTF8"], input=uri.encode(), check=True)
    except (OSError, subprocess.CalledProcessError):
        pass
    print("Ou saisissez la clé à la main : %s\n" % " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)))


def creer(login, db, env_chemin):
    if not LOGIN_RE.match(login):
        sys.exit("Login invalide : 2 à 32 caractères parmi a-z, 0-9 et _.")
    mdp = getpass.getpass("Mot de passe (12 caractères minimum, saisie masquée) : ")
    if len(mdp) < MOT_DE_PASSE_MIN:
        sys.exit("Trop court.")
    if getpass.getpass("Confirmez : ") != mdp:
        sys.exit("Les deux saisies diffèrent.")
    secret = base64.b32encode(secrets.token_bytes(20)).decode()
    _afficher_enrolement(login, secret)
    for _ in range(3):
        if verifier_totp(secret, input("Code à 6 chiffres affiché par l'application : ").strip()) is not None:
            break
        print("Code incorrect.")
    else:
        sys.exit("Abandon : rien n'a été enregistré.")
    env = lire_env(env_chemin)
    if not env.get("SESSION_KEY"):
        ecrire_env(env_chemin, "SESSION_KEY", secrets.token_urlsafe(48))
    ecrire_env(env_chemin, cle_totp(login), secret)
    con = base.ouvrir(db)
    base.creer_compte(con, login, HACHEUR.hash(mdp))
    base.fermer_sessions_de(con, login)
    base.auditer(con, "compte_cree", login=login, detail="ligne de commande")
    print(f"Compte « {login} » enregistré : vous pouvez vous connecter.")


def supprimer(login, db, env_chemin):
    con = base.ouvrir(db)
    con.execute("DELETE FROM comptes WHERE login=?", (login,))
    base.fermer_sessions_de(con, login)
    ecrire_env(env_chemin, cle_totp(login), None)
    base.auditer(con, "compte_supprime", login=login, detail="ligne de commande")
    print(f"Compte « {login} » supprimé.")


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("creer", "supprimer"):
        sys.exit(__doc__)
    db = os.environ.get("HUIS_WEB_DB", "/Library/HuisAdmin/web/panel.sqlite")
    env_chemin = os.environ.get("HUIS_WEB_ENV", "/Library/HuisAdmin/web/web.env")
    {"creer": creer, "supprimer": supprimer}[sys.argv[1]](sys.argv[2], db, env_chemin)
