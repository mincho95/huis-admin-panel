"""Un dossier par client : tout ce qui le concerne, au même endroit, inventorié.

    <racine>/<id client>-<nom nettoyé>/
      client.json   fiche (identité, contacts, adresse du chantier, historique des devis et des mails)
      index.json    inventaire : catégorie, nom, date, taille, SHA-256, demande ou devis associé
      conversations/ demandes/ devis/ mails/ factures/ acomptes/ pieces/

Règles : noms nettoyés (aucune traversée de chemin), écriture atomique (fichier temporaire puis lien dur, qui
échoue si la cible existe), jamais d'écrasement : un contenu différent sous un nom déjà pris reçoit un nouveau nom
(suffixe d'empreinte) ou est refusé. Verrou fcntl par dossier client (fils du panel et scripts).
La racine est hors de tout dossier servi : le panel n'y donne accès que par des routes authentifiées, et seulement
aux fichiers présents dans index.json.
"""
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import re
import threading
import unicodedata

CATEGORIES = ("conversations", "demandes", "devis", "mails", "factures", "acomptes", "pieces")
LIBELLES = {"conversations": "Conversations", "demandes": "Dossiers finaux", "devis": "Devis", "mails": "Mails",
            "factures": "Factures", "acomptes": "Acomptes", "pieces": "Pièces du client"}
ID_RE = re.compile(r"^[0-9a-f]{16}$")
NOM_MAX = 120


def maintenant():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def sha256(octets):
    return hashlib.sha256(octets).hexdigest()


def nettoyer(nom, n=NOM_MAX, defaut="sans-nom"):
    """Nom de fichier ou de dossier sûr : ASCII, lettres, chiffres, « . _ - » ; ni « / », ni « .. » en tête,
    ni caractère de contrôle ; longueur bornée en gardant l'extension."""
    t = unicodedata.normalize("NFKD", str(nom or "")).encode("ascii", "ignore").decode()
    t = re.sub(r"[^A-Za-z0-9._-]+", "-", t)
    t = re.sub(r"-{2,}", "-", re.sub(r"\.{2,}", ".", t)).strip(".-_")
    if len(t) > n:
        base, point, ext = t.rpartition(".")
        t = (base[:n - len(ext) - 1] + "." + ext) if point and 0 < len(ext) <= 8 else t[:n]
        t = t.strip(".-_")
    return t or defaut


def _ecrire_atomique(chemin, octets, remplacer):
    """Fichier temporaire du même dossier, fsync, puis renommage (remplacer=True, réservé aux fichiers de
    gestion client.json / index.json) ou lien dur (échoue si la cible existe : aucun écrasement possible)."""
    tmp = f"{chemin}.{os.getpid()}-{threading.get_ident()}.tmp"
    fd = os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(octets)
            f.flush()
            os.fsync(f.fileno())
        if remplacer:
            os.replace(tmp, chemin)
        else:
            os.link(tmp, chemin)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)


def _json(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode()


class Dossiers:
    def __init__(self, racine):
        self.racine = os.path.abspath(racine)

    # --- emplacement -------------------------------------------------------------------------------------

    def chemin(self, id_, nom=None, creer=False):
        """Dossier du client (trouvé par son id, quel que soit le nom choisi à la création) ; None s'il n'existe pas
        et creer=False. Le nom n'est jamais changé ensuite : l'id suffit à le retrouver."""
        if not ID_RE.match(id_ or ""):
            raise ValueError("identifiant de client invalide")
        d = self._trouver(id_)
        if d or not creer:
            return d
        os.makedirs(self.racine, mode=0o700, exist_ok=True)
        with self.verrou(self.racine):  # création sous verrou : jamais deux dossiers ni un dossier à moitié créé
            d = self._trouver(id_)
            if not d:
                tmp = os.path.join(self.racine, f".{id_}.creation")
                os.makedirs(tmp, mode=0o700, exist_ok=True)
                for c in CATEGORIES:
                    os.makedirs(os.path.join(tmp, c), mode=0o700, exist_ok=True)
                d = os.path.join(self.racine, f"{id_}-{nettoyer(nom, 60)}")
                os.rename(tmp, d)  # apparaît d'un coup, sous-dossiers compris
            return d

    def _trouver(self, id_):
        if os.path.isdir(self.racine):
            for n in os.listdir(self.racine):
                if n == id_ or n.startswith(id_ + "-"):
                    return os.path.join(self.racine, n)
        return None

    @contextlib.contextmanager
    def verrou(self, d):
        with open(os.path.join(d, ".verrou"), "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(f, fcntl.LOCK_UN)

    # --- inventaire ----------------------------------------------------------------------------------------

    @staticmethod
    def _lire_index(d):
        try:
            with open(os.path.join(d, "index.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {"fichiers": []}

    def index(self, id_):
        d = self.chemin(id_)
        return self._lire_index(d) if d else {"fichiers": []}

    def _ecrire_index(self, d, idx):
        idx["fichiers"].sort(key=lambda e: (e["categorie"], e["chemin"]))
        idx["maj_le"] = maintenant()
        _ecrire_atomique(os.path.join(d, "index.json"), _json(idx), remplacer=True)

    def ajouter(self, id_, categorie, nom, octets, nom_client=None, versionner=False, **meta):
        """Ajoute un fichier et l'inscrit dans index.json. Même nom et même contenu : rien n'est écrit (idempotent).
        Même nom, contenu différent : FileExistsError, ou nouveau nom « <nom>-<sha12>.<ext> » si versionner=True.
        meta : demande, devis, numero… (valeurs JSON). Renvoie l'entrée de l'index."""
        if categorie not in CATEGORIES:
            raise ValueError("catégorie inconnue")
        d = self.chemin(id_, nom_client, creer=True)
        nom, empreinte = nettoyer(nom), sha256(octets)
        with self.verrou(d):
            idx = self._lire_index(d)
            for essai in (nom, "{0}-{2}{1}".format(*os.path.splitext(nom), empreinte[:12])):
                rel = f"{categorie}/{essai}"
                cible = os.path.join(d, categorie, essai)
                if os.path.exists(cible):
                    with open(cible, "rb") as f:
                        if sha256(f.read()) == empreinte:
                            e = next((e for e in idx["fichiers"] if e["chemin"] == rel), None)
                            if e is None:  # présent sur le disque mais pas inventorié : on l'inscrit
                                e = self._entree(categorie, rel, cible, empreinte, meta)
                                idx["fichiers"].append(e)
                                self._ecrire_index(d, idx)
                            return e
                    if not versionner:
                        raise FileExistsError(f"{rel} existe déjà avec un autre contenu")
                    continue
                _ecrire_atomique(cible, octets, remplacer=False)
                e = self._entree(categorie, rel, cible, empreinte, meta)
                idx["fichiers"] = [x for x in idx["fichiers"] if x["chemin"] != rel] + [e]
                self._ecrire_index(d, idx)
                return e
            raise FileExistsError(f"{categorie}/{nom} : aucun nom libre")

    @staticmethod
    def _entree(categorie, rel, cible, empreinte, meta):
        st = os.stat(cible)
        return {"categorie": categorie, "chemin": rel, "nom": os.path.basename(rel), "taille": st.st_size,
                "sha256": empreinte, "date": datetime.datetime.fromtimestamp(st.st_mtime).astimezone()
                .isoformat(timespec="seconds"), **{k: v for k, v in meta.items() if v is not None}}

    def lire(self, id_, rel):
        """(entrée, octets) d'un fichier INVENTORIÉ ; l'empreinte est revérifiée (fichier figé).
        KeyError si inconnu, ValueError si le contenu sur le disque ne correspond plus à l'inventaire."""
        d = self.chemin(id_)
        e = next((e for e in self._lire_index(d)["fichiers"] if e["chemin"] == rel), None) if d else None
        if not e:
            raise KeyError(rel)
        p = os.path.realpath(os.path.join(d, rel))
        if not p.startswith(os.path.realpath(d) + os.sep):
            raise KeyError(rel)
        with open(p, "rb") as f:
            octets = f.read()
        if sha256(octets) != e["sha256"]:
            raise ValueError("empreinte différente de l'inventaire")
        return e, octets

    def ecrire_client(self, id_, fiche_client, nom_client=None):
        """client.json : réécrit seulement si son contenu change (hors date de mise à jour)."""
        d = self.chemin(id_, nom_client, creer=True)
        with self.verrou(d):
            p = os.path.join(d, "client.json")
            try:
                with open(p, encoding="utf-8") as f:
                    avant = json.load(f)
            except (OSError, ValueError):
                avant = {}
            if {k: v for k, v in avant.items() if k != "maj_le"} == fiche_client:
                return False
            _ecrire_atomique(p, _json({**fiche_client, "maj_le": maintenant()}), remplacer=True)
            return True

    def reindexer(self, id_):
        """Reconstruit index.json depuis le disque. Garde les métadonnées des fichiers inchangés.
        Renvoie {nouveaux, disparus, modifies} (chemins) : un fichier modifié est signalé, jamais « réparé »."""
        d = self.chemin(id_)
        if not d:
            return None
        with self.verrou(d):
            avant = {e["chemin"]: e for e in self._lire_index(d)["fichiers"]}
            apres, r = [], {"nouveaux": [], "disparus": [], "modifies": []}
            for c in CATEGORIES:
                dos = os.path.join(d, c)
                for n in sorted(os.listdir(dos)) if os.path.isdir(dos) else []:
                    p = os.path.join(dos, n)
                    if n.startswith(".") or n.endswith(".tmp") or not os.path.isfile(p) or os.path.islink(p):
                        continue
                    with open(p, "rb") as f:
                        h = sha256(f.read())
                    rel = f"{c}/{n}"
                    meta = {k: v for k, v in avant.get(rel, {}).items()
                            if k not in ("categorie", "chemin", "nom", "taille", "sha256", "date")}
                    if rel not in avant:
                        r["nouveaux"].append(rel)
                    elif avant[rel]["sha256"] != h:
                        r["modifies"].append(rel)
                        meta["alerte"] = f"empreinte changée (inventaire : {avant[rel]['sha256'][:12]})"
                    apres.append(self._entree(c, rel, p, h, meta))
            r["disparus"] = sorted(set(avant) - {e["chemin"] for e in apres})
            self._ecrire_index(d, {"fichiers": apres})
            return r

    def clients(self):
        """Ids des clients qui ont un dossier."""
        if not os.path.isdir(self.racine):
            return []
        return sorted(n[:16] for n in os.listdir(self.racine) if ID_RE.match(n[:16]) and os.path.isdir(
            os.path.join(self.racine, n)))


# --- Rassemblement des fichiers d'un client (panel et script de migration : même code) --------------------------

def sources(data, client, demandes, inbox=None, jobs=()):
    """Ce qui doit se trouver dans le dossier du client, d'après l'ancienne structure :
    [(catégorie, nom, octets, meta)]. Lecture seule. Les originaux ne sont jamais déplacés ni modifiés."""
    out = []
    for i in client.get("demandes", []):
        if not ID_RE.match(i):
            continue
        try:
            with open(os.path.join(data, "demandes", i + ".json"), "rb") as f:
                out.append(("conversations", f"{i}.json", f.read(), {"demande": i}))
        except OSError:
            continue
    for d in demandes:
        for pj in (d.get("brut") or {}).get("pieces_jointes") or []:
            h = str(pj.get("sha256") or "")
            if not (pj.get("stockee") and re.fullmatch(r"[0-9a-f]{64}", h)):
                continue
            try:
                with open(os.path.join(data, "pieces", d["id"], h), "rb") as f:
                    octets = f.read()
            except OSError:
                continue
            out.append(("pieces", pj.get("nom") or h[:16], octets, {"demande": d["id"], "type": pj.get("type_declare")}))
    for j in jobs:
        if inbox:
            try:
                with open(os.path.join(inbox, j["job"] + ".json"), "rb") as f:
                    out.append(("demandes", f"{j['job']}-dossier_final.json", f.read(), {"devis": j["job"]}))
            except OSError:
                pass
        if j["resultat"]:
            out.append(("devis", f"{j['job']}-suggestion.json", j["resultat"].encode(), {"devis": j["job"]}))
        if j["valide"]:
            out.append(("devis", f"{j['job']}-valide.json", _json(valide(j)), {"devis": j["job"]}))
    return out


def valide(job):
    """Instantané du devis validé (lignes retenues et total), tel qu'il est en base."""
    r = json.loads(job["resultat"])
    lignes = json.loads(job["lignes_modifiees"]) if job["lignes_modifiees"] else r["chiffrage"]["lignes"]
    return {"job": job["job"], "valide_le": datetime.datetime.fromtimestamp(job["valide"]).astimezone()
            .isoformat(timespec="seconds"), "lignes": lignes,
            "total_centimes": sum(l["montant_centimes"] for l in lignes), "modifie": bool(job["lignes_modifiees"])}


def a_faire(dossiers, id_, srcs):
    """Sous-ensemble de srcs pas encore dans le dossier (même nom et même empreinte = déjà là)."""
    deja = {(e["chemin"], e["sha256"]) for e in dossiers.index(id_)["fichiers"]}
    deja_sha = {(e["categorie"], e.get("demande"), e.get("devis"), e["sha256"]) for e in dossiers.index(id_)["fichiers"]}
    return [s for s in srcs if (f"{s[0]}/{nettoyer(s[1])}", sha256(s[2])) not in deja
            and (s[0], s[3].get("demande"), s[3].get("devis"), sha256(s[2])) not in deja_sha]


def fiche_client(f, numeros=(), mails=()):
    """client.json depuis la fiche du panel (fiche.dossier) et l'historique des devis et mails."""
    e = f.get("expediteur") or {}
    return {"id": f["id"], "nom": e.get("nom"), "email": f.get("email") or e.get("email"),
            "telephone": e.get("telephone"), "adresse_chantier": f.get("adresse"), "statut": f.get("statut"),
            "demandes": [m["id"] for m in f.get("messages") or []],
            "premier_contact": (f.get("messages") or [{}])[0].get("recu_le"),
            "devis": list(numeros), "mails": list(mails)}
