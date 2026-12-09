"""Panel d'administration (application WSGI servie par waitress).

Sécurité, en résumé :
  - authentification : mot de passe Argon2id + TOTP obligatoire, message d'erreur unique,
    limitation par IP et par compte avec blocage croissant (base.py), anti-rejeu des codes ;
  - session côté serveur (SQLite), cookie __Host- HttpOnly/Secure/SameSite=Strict, jeton stocké en HMAC,
    expiration après 30 min d'inactivité et 12 h au plus ;
  - CSRF : jeton par session dans chaque formulaire + contrôle de l'en-tête Origin ;
  - en-têtes : CSP stricte (aucun script inline), HSTS, nosniff, frame-ancestors 'none', same-origin, no-store ;
  - tout contenu issu des mails est échappé (Jinja2, autoescape) ; aucun lien cliquable n'en est tiré ;
  - IP du client : CF-Connecting-IP n'est cru que si la connexion vient du socket du tunnel Cloudflare
    ou d'une adresse des plages publiées par Cloudflare (ip_client) ;
  - SQL paramétré ; identifiants de demande contrôlés par expression régulière avant tout accès disque.

Lancement : python -m huisadmin.panel   (variables HUIS_* ci-dessous)
"""
import contextlib
import datetime
import decimal
import hashlib
import hmac
import ipaddress
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import threading
import time
import urllib.parse
from http.cookies import SimpleCookie

from jinja2 import Environment, FileSystemLoader

from huisadmin import panel_agenda
from huisadmin import agenda, reponse, base, compta, comptes, devis, devis_pdf, dossiers, fiche, mail_devis, schema
from huisadmin.formulaire import LOGEMENTS, SURFACES

ICI = os.path.dirname(os.path.abspath(__file__))
INACTIVITE_S = 30 * 60
DUREE_MAX_S = 12 * 3600
RELEVE_PAUSE_S = 60  # une relève manuelle par minute au plus (IMAP et agent épargnés)
CORPS_MAX = 64 * 1024
NOTE_MAX = 2000
LIGNES_VIDES = 3
ID_RE = re.compile(r"^[0-9a-f]{16}$")
COOKIE = "__Host-huis"
COOKIE_PRE = "__Host-huis-pre"  # jeton anti-CSRF de la page de connexion (avant session)
MESSAGE_ECHEC = "Identifiant, mot de passe ou code incorrect, ou trop de tentatives. Réessayez plus tard."

# Plages publiées par Cloudflare (https://www.cloudflare.com/ips-v4 et ips-v6), relevées le 15/11/2026.
# À revérifier de temps en temps (voir README) ; une plage manquante fait seulement ignorer l'en-tête.
CLOUDFLARE = [ipaddress.ip_network(n) for n in """
173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18
190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13
104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 2400:cb00::/32 2606:4700::/32 2803:f800::/32
2405:b500::/32 2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32""".split()]

EN_TETES = [
    ("Content-Security-Policy", "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
                                "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"),
    ("Strict-Transport-Security", "max-age=63072000; includeSubDomains"),
    ("X-Content-Type-Options", "nosniff"),
    ("X-Frame-Options", "DENY"),
    ("Referrer-Policy", "same-origin"),  # « no-referrer » ferait envoyer « Origin: null » sur les formulaires
    ("Cross-Origin-Opener-Policy", "same-origin"),
    ("Cross-Origin-Resource-Policy", "same-origin"),
    ("Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
    ("Cache-Control", "no-store"),
]

LIBELLES = {
    # statuts
    "nouveau": "Nouveau", "a_completer": "À compléter", "pret_pour_devis": "Prêt pour devis",
    "devis_en_preparation": "Devis en préparation", "devis_suggere": "Devis suggéré", "devis_en_echec": "Devis en échec",
    "devis_en_cours": "Devis en cours", "devis_valide": "Devis validé", "devis_genere": "Devis généré",
    "mail_prepare": "Mail préparé", "devis_envoye": "Devis envoyé", "echec_envoi": "Échec d'envoi", "refuse": "Refusé", "archive": "Archivé",
    # types d'équipement
    "volets": "Volets", "eclairage": "Éclairage", "chauffage_clim": "Chauffage / clim", "thermostat": "Thermostat",
    "home_cinema": "Home cinéma", "enceinte": "Enceintes", "camera": "Caméras", "alarme": "Alarme",
    "interphone": "Interphone", "serrure": "Serrure", "portail": "Portail", "prise": "Prises",
    "capteur": "Capteurs", "electromenager": "Électroménager", "autre": "Autre",
    # informations manquantes
    "nom": "nom", "email": "e-mail", "telephone": "téléphone", "adresse": "ville", "equipements": "appareils",
    "marques_modeles": "marques / modèles", "box_et_applications": "box et applications",
"type_logement": "type de logement", "surface": "surface",
    "budget_indicatif": "budget", "delai_souhaite": "délai",
    # divers
    "complet": "Complet", "incomplet": "Incomplet", "inexploitable": "Inexploitable",
    "faible": "Faible", "moyenne": "Moyenne", "elevee": "Élevée",
    "formulaire": "Formulaire du site", "hors_formulaire": "Mail libre",
    "agent": "Agent", "saisie_manuelle": "Saisie manuelle", "code": "Contrôle automatique",
    "modele": "par le modèle", "manuelle_requise": "manuelle requise",
    "demande_de_prestation": "Demande de prestation",
    # alertes de l'agent comptable
    "securite": "Sécurité (serrures, accès)", "vie_privee": "Vie privée (caméras)", "injection": "Tentative d'injection",
    "classification_manuelle_requise": "Classement manuel requis", "hors_cible": "Hors cible",
    "alerte_dossier": "Alerte dans le dossier", "aucun_appareil": "Aucun appareil", "ecart_modele": "Écart modèle / moteur",
    "libelle_suspect": "Libellé suspect", "quantite_ambigue": "Quantité ambiguë", "revue_manuelle": "Revue manuelle",
    "surface_incoherente": "Surface incohérente", "valeur_absurde": "Valeur absurde",
}


def libelle(code):
    if code is None:
        return "—"
    return LIBELLES.get(code) or str(code).replace("_", " ")


def ip_client(environ, via_socket_tunnel):
    """IP réelle du visiteur. CF-Connecting-IP n'est cru que si la requête arrive par le socket Unix
    du tunnel Cloudflare (seul cloudflared peut s'y connecter) ou d'une IP des plages Cloudflare."""
    pair = environ.get("REMOTE_ADDR", "")
    cf = environ.get("HTTP_CF_CONNECTING_IP", "").strip()
    try:
        pair_ip = ipaddress.ip_address(pair)
    except ValueError:
        pair_ip = None
    digne_de_foi = via_socket_tunnel or (pair_ip is not None and any(pair_ip in n for n in CLOUDFLARE))
    if digne_de_foi and cf:
        try:
            return str(ipaddress.ip_address(cf))
        except ValueError:
            pass  # en-tête mal formé : on retombe sur l'adresse du pair
    return pair or "inconnue"


def _eur0(c, signe=False):
    """Centimes -> « 12 345 € » (arrondi à l'euro) ; « — » si absent."""
    if c is None:
        return "—"
    e = round(c / 100)
    return f"{'+' if signe and e > 0 else ''}{e:,} €".replace(",", "\u202f").replace("-", "−")


FILTRES_COMPTA = {
    "eur0": _eur0,
    "pct": lambda v: "—" if v is None else f"{v:.1f}".replace(".", ",") + " %",
    "nb0": lambda v: f"{v:,.0f}".replace(",", "\u202f"),
    "jour": lambda d: d.strftime("%d/%m/%Y") if d else "—",
    "ko": lambda o: f"{o / 1024:.1f}".replace(".", ",") + " Ko",
    "jours": lambda v: "—" if v is None else (f"{v * 24:.0f} h" if v < 1 else f"{v:.1f} j".replace(".", ",")),
    "secondes": lambda v: "—" if v is None else (f"{v:.0f} s" if v < 120 else f"{v / 60:.0f} min" if v < 7200
                                                 else f"{v / 3600:.0f} h"),
    "entonnoir": lambda e: (e["etape"], e["n"], f"{e['n']}" + (f" · {e['taux_etape']:.0f} %".replace(".", ",")
                                                                if e["taux_etape"] is not None else "")),
    "statut_barre": lambda x: (libelle(x[0]), x[1], str(x[1])),
    "compte": lambda x: (x[0], x[1], str(x[1])),
    "categorie": lambda x: (libelle(x[0]), x[1], str(x[1])),
}


ENVOI_RE = re.compile(r"^[0-9a-f]{16}-[0-9]{10}\.json$")
REF = r"(DEV-[0-9]{4}-[0-9]{4,6}(?:-v[0-9]{1,3})?)"
PDF_MAX = 250 * 1024  # plafond dur du poids d'un devis PDF
SUPPR_RE = re.compile(r"^([0-9a-f]{16})-[0-9]{10}-suppression\.json$")


def _epoque(v):
    try:
        return datetime.datetime.fromisoformat(v).timestamp()
    except (TypeError, ValueError):
        return 0


def date_fr(v):
    try:
        d = datetime.datetime.fromtimestamp(v) if isinstance(v, (int, float)) else datetime.datetime.fromisoformat(v)
        return d.strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return "—"


class Reponse(Exception):
    """Levée pour répondre immédiatement (erreur, redirection)."""

    def __init__(self, statut, corps=b"", en_tetes=()):
        self.statut, self.corps, self.en_tetes = statut, corps, list(en_tetes)


class Panel(panel_agenda.Calendrier):
    def __init__(self, data, db, env, fiches, origine, via_socket_tunnel=False, releve=None, envois=None,
                 compta_inbox=None, compta_outbox=None, demo_compta=False, clients=None):
        self.data, self.db, self.env_chemin, self.fiches, self.releve = data, db, env, fiches, releve
        # Un dossier par client (hors de tout dossier servi) ; None = fonction désactivée (ancienne structure seule).
        self.dossiers = dossiers.Dossiers(clients) if clients else None
        # Agent comptable : le panel dépose les dossiers figés dans inbox/ et lit les devis suggérés dans outbox/.
        self.compta_inbox, self.compta_outbox = compta_inbox, compta_outbox
        self.compta = None
        if compta_inbox and compta_outbox:
            from agent_comptable import schemas as compta  # copié dans app/ par agent_comptable/deploiement
            self.compta = compta
        # Données synthétiques de l'onglet Comptabilité : jamais derrière le tunnel (voir aussi demo_active).
        self.demo_compta = bool(demo_compta) and not via_socket_tunnel
        self.envois = envois  # boîte d'envoi : le panel y dépose les réponses, l'ingestion les envoie
        self.origine = origine.rstrip("/")
        if not self.origine.startswith("https://"):
            raise SystemExit("HUIS_ORIGINE doit être en https:// : les cookies du panel sont toujours « Secure ».")
        self.via_socket = via_socket_tunnel
        cle = comptes.lire_env(env).get("SESSION_KEY", "")
        if len(cle) < 32:
            raise SystemExit("SESSION_KEY absente de %s : créez d'abord un compte (python -m huisadmin.comptes creer)." % env)
        self.cle = cle.encode()
        self._local = threading.local()
        self.jinja = Environment(loader=FileSystemLoader(os.path.join(ICI, "gabarits")), autoescape=True)
        self.jinja.filters.update(libelle=libelle, date=date_fr, **FILTRES_COMPTA,
                                  paris=lambda v, f="%d/%m %H:%M": agenda.paris(v).strftime(f),
                                  type_rdv=lambda v: agenda.TYPES.get(v, v), nature_mail=lambda v: agenda.NATURES.get(v, v), statut_rdv=lambda v: agenda.STATUTS.get(v, v))
        base.ouvrir(db).close()

    # --- outils -------------------------------------------------------------

    @property
    def con(self):
        if not hasattr(self._local, "con"):  # une connexion SQLite par fil d'exécution
            self._local.con = base.ouvrir(self.db)
        return self._local.con

    def _hmac(self, jeton):
        return hmac.new(self.cle, jeton.encode(), hashlib.sha256).hexdigest()

    def page(self, gabarit, statut="200 OK", en_tetes=(), **ctx):
        corps = self.jinja.get_template(gabarit).render(**ctx).encode()
        return statut, [("Content-Type", "text/html; charset=utf-8"), *en_tetes], corps

    @staticmethod
    def rediriger(vers, en_tetes=()):
        return "303 See Other", [("Location", vers), *en_tetes], b""

    def erreur(self, statut, message):
        return Reponse(statut, self.jinja.get_template("erreur.html").render(message=message).encode(),
                       [("Content-Type", "text/html; charset=utf-8")])

    @staticmethod
    def cookie(nom, valeur, max_age=None):
        c = f"{nom}={valeur}; Path=/; Secure; HttpOnly; SameSite=Strict"
        return ("Set-Cookie", c + (f"; Max-Age={max_age}" if max_age is not None else ""))

    def lire_formulaire(self, environ):
        try:
            n = int(environ.get("CONTENT_LENGTH") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= CORPS_MAX:
            raise self.erreur("413 Content Too Large", "Requête trop volumineuse.")
        if n and not environ.get("CONTENT_TYPE", "").startswith("application/x-www-form-urlencoded"):
            raise self.erreur("415 Unsupported Media Type", "Format de requête non accepté.")
        corps = environ["wsgi.input"].read(n).decode("utf-8", "replace")
        return urllib.parse.parse_qs(corps, keep_blank_values=True, max_num_fields=200)

    def controler_origine(self, environ):
        """Contrôle complémentaire au jeton CSRF : un navigateur envoie Origin sur tout POST."""
        o = environ.get("HTTP_ORIGIN")
        if o is not None and o != self.origine:
            raise self.erreur("403 Forbidden", "Origine de la requête refusée.")

    def _lire(self, *chemin):
        try:
            with open(os.path.join(self.data, *chemin), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return None

    def _clients(self):
        """Index des clients (data/clients, tenu par l'ingestion) : une adresse e-mail = un client."""
        dos = os.path.join(self.data, "clients")
        for nom in sorted(os.listdir(dos)) if os.path.isdir(dos) else []:
            c = self._lire("clients", nom) if nom.endswith(".json") else None
            if c and ID_RE.match(c.get("id", "")):
                yield c

    def _messages(self, c):
        return [d for d in (self._lire("demandes", i + ".json") or self._copie_conversation(c["id"], i)
                            for i in c["demandes"] if ID_RE.match(i)) if d]

    def _copie_conversation(self, id_client, id_message):
        """Repli : message absent de data/demandes (source de l'ingestion), lu dans sa dernière copie du dossier
        client. Le panel lit d'abord data/demandes, qui reçoit l'analyse après coup (la copie peut être plus ancienne)."""
        if not self.dossiers:
            return None
        try:
            es = [e for e in self.dossiers.index(id_client)["fichiers"]
                  if e["categorie"] == "conversations" and e.get("demande") == id_message]
            return json.loads(self.dossiers.lire(id_client, max(es, key=lambda e: e["date"])["chemin"])[1]) if es else None
        except (KeyError, ValueError, OSError):
            return None

    def ranger(self, id_, c=None, ds=None):
        """Complète le dossier du client depuis l'ancienne structure (copies : rien n'est déplacé ni supprimé)
        et réécrit client.json. Une erreur de disque n'empêche jamais d'afficher la page (journal seulement)."""
        if not self.dossiers:
            return
        try:
            if c is None:
                c, ds = self.client(id_)
            f = fiche.dossier(c, ds, base.decision(self.con, id_))
            nom = (f.get("expediteur") or {}).get("nom") or f.get("email")
            srcs = dossiers.sources(self.data, c, ds, self.compta_inbox, base.devis_jobs(self.con, id_))
            for cat, n, octets, meta in dossiers.a_faire(self.dossiers, id_, srcs):
                self.dossiers.ajouter(id_, cat, n, octets, nom_client=nom, versionner=True, **meta)
            self.dossiers.ecrire_client(id_, dossiers.fiche_client(f, *self.historique_client(id_)), nom)
        except (OSError, ValueError) as e:
            print(time.strftime("%F %T"), "dossier client", id_, type(e).__name__, file=sys.stderr, flush=True)

    def historique_client(self, id_):
        """(devis, mails) pour client.json."""
        quand = lambda t: datetime.datetime.fromtimestamp(t).astimezone().isoformat(timespec="seconds")
        return ([{"reference": r["reference"], "genere_le": quand(r["cree"]), "sha256": r["sha256"]}
                 for r in base.devis_pdfs(self.con, id_)],
                [{"reference": m["reference"], "etat": m["etat"], "mode": m["mode"], "envoye_le": m["envoye_le"],
                  "destinataire": m["destinataire"]} for m in base.mails_devis(self.con, id_) if m["etat"] != "brouillon"])

    def client(self, id_):
        """(client, ses messages) ; 404 si inconnu."""
        c = next((c for c in self._clients() if c["id"] == id_), None) if ID_RE.match(id_) else None
        ds = self._messages(c) if c else []
        if not ds:
            raise self.erreur("404 Not Found", "Client introuvable.")
        return c, ds

    def tous(self):
        # ponytail: relit tous les fichiers à chaque affichage de la liste ; suffisant pour quelques milliers
        # de messages. Au-delà : index dans SQLite, mis à jour par l'ingestion.
        decs = base.decisions(self.con)
        faits = os.path.join(self.data, "envois")
        dernier_envoi = {}
        for nom in os.listdir(faits) if os.path.isdir(faits) else []:
            if ENVOI_RE.match(nom):
                dernier_envoi[nom[:16]] = max(dernier_envoi.get(nom[:16], 0), int(nom[17:27]))
        clients = list(self._clients())
        ids = {c["id"] for c in clients}
        en_suppression = set()
        for n in os.listdir(self.envois) if self.envois and os.path.isdir(self.envois) else []:
            m = SUPPR_RE.match(n)
            if m and m[1] in ids:
                en_suppression.add(m[1])
            elif m:  # déjà traitée par l'ingestion : la demande de suppression n'a plus lieu d'être
                os.remove(os.path.join(self.envois, n))
        r = []
        for c in clients:
            if decs.get(c["id"], {}).get("statut") == "devis_en_preparation" and self.synchroniser_devis(c["id"]):
                decs[c["id"]] = base.decision(self.con, c["id"])
            ds = self._messages(c) if c["id"] not in en_suppression else []
            if not ds:
                continue
            f = fiche.dossier(c, ds, decs.get(c["id"]))
            f["_dernier"] = ds[-1].get("releve_le") or ""
            f["_nb"] = len(ds)
            # Message du client arrivé après notre dernière réponse : à lire.
            f["_nouveau"] = c["id"] in dernier_envoi and _epoque(f["_dernier"]) > dernier_envoi[c["id"]]
            r.append(f)
        return sorted(r, key=lambda x: x["_dernier"], reverse=True)

    def publier_fiche(self, id_):
        """Dossier pour l'agent comptable : <fiches>/<id client>.json, écrit de façon atomique, seulement si valide."""
        c, ds = self.client(id_)
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        if fiche.valider(f):
            base.auditer(self.con, "fiche_invalide", cible=id_)
            return
        os.makedirs(self.fiches, exist_ok=True)
        dest = os.path.join(self.fiches, id_ + ".json")
        tmp = dest + ".tmp"
        with open(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o640), "w", encoding="utf-8") as fd:
            json.dump(f, fd, ensure_ascii=False, indent=1)
        os.replace(tmp, dest)

    # --- WSGI ---------------------------------------------------------------

    def __call__(self, environ, start_response):
        try:
            statut, en_tetes, corps = self.traiter(environ)
        except Reponse as r:
            statut, en_tetes, corps = r.statut, r.en_tetes, r.corps
        except Exception as e:  # jamais de trace ni de donnée dans la réponse ; nom du type seul dans le journal
            print(time.strftime("%F %T"), "erreur", type(e).__name__, file=sys.stderr, flush=True)
            statut, en_tetes, corps = "500 Internal Server Error", [("Content-Type", "text/plain; charset=utf-8")], \
                "Erreur interne.".encode()
        start_response(statut, [*EN_TETES, *en_tetes, ("Content-Length", str(len(corps)))])
        return [corps]

    ROUTES = [
        ("GET", r"/statique/(panel\.css|panel\.js|calendrier\.js|fullcalendar/main\.min\.(?:js|css)"
                r"|fullcalendar/locales/fr\.js)", "statique", False),
        ("GET", r"/connexion", "connexion_page", False),
        ("POST", r"/connexion", "connexion", False),
        ("POST", r"/deconnexion", "deconnexion", True),
        ("GET", r"/", "liste", True),
        ("POST", r"/relever", "relever", True),
        ("GET", r"/journal", "journal", True),
        ("GET", r"/comptabilite", "comptabilite", True),
        ("GET", r"/comptabilite\.csv", "comptabilite_csv", True),
        ("GET", r"/client/([0-9a-f]{16})", "detail", True),
        ("GET", r"/client/([0-9a-f]{16})/export\.json", "export", True),
        ("GET", r"/client/([0-9a-f]{16})/fichier", "fichier", True),
        ("POST", r"/client/([0-9a-f]{16})/statut", "statut", True),
        ("POST", r"/client/([0-9a-f]{16})/note", "note", True),
        ("POST", r"/client/([0-9a-f]{16})/repondre", "repondre", True),
        ("POST", r"/client/([0-9a-f]{16})/supprimer", "supprimer", True),
        ("GET", r"/client/([0-9a-f]{16})/verifier", "verifier_page", True),
        ("POST", r"/client/([0-9a-f]{16})/devis/envoyer", "devis_envoyer", True),
        ("POST", r"/client/([0-9a-f]{16})/devis/modifier", "devis_modifier", True),
        ("POST", r"/client/([0-9a-f]{16})/devis/valider", "devis_valider", True),
        ("GET", r"/client/([0-9a-f]{16})/devis\.md", "devis_export", True),
        ("POST", r"/client/([0-9a-f]{16})/devis/pdf", "devis_pdf_generer", True),
        ("GET", r"/client/([0-9a-f]{16})/devis/apercu\.pdf", "devis_pdf_apercu", True),
        ("GET", r"/client/([0-9a-f]{16})/devis/" + REF + r"\.pdf", "devis_pdf_telecharger", True),
        ("POST", r"/client/([0-9a-f]{16})/devis/" + REF + "/mail", "mail_preparer", True),
        ("GET", r"/client/([0-9a-f]{16})/devis/" + REF + r"/mail\.eml", "mail_eml", True),
        ("POST", r"/client/([0-9a-f]{16})/devis/" + REF + "/envoyer", "mail_envoyer", True),
        ("POST", r"/client/([0-9a-f]{16})/devis/" + REF + "/marquer-envoye", "mail_marquer", True),
        ("POST", r"/client/([0-9a-f]{16})/paiement", "paiement_ajouter", True),
        ("POST", r"/client/([0-9a-f]{16})/paiement/([0-9]{1,9})/supprimer", "paiement_supprimer", True),
        ("POST", r"/client/([0-9a-f]{16})/verifier", "verifier", True),
        *panel_agenda.ROUTES,
    ]

    def traiter(self, environ):
        methode, chemin = environ["REQUEST_METHOD"], environ.get("PATH_INFO", "/")
        ip = ip_client(environ, self.via_socket)
        for m, motif, nom, protege in self.ROUTES:
            g = re.fullmatch(motif, chemin)
            if not g:
                continue
            if m != methode:
                continue
            ctx = {"ip": ip, "environ": environ}
            if protege:
                s = self.session_courante(environ)
                if not s:
                    if methode == "GET":
                        return self.rediriger("/connexion")
                    raise self.erreur("403 Forbidden", "Session expirée : reconnectez-vous.")
                ctx["session"] = s
                if methode == "POST":
                    ctx["form"] = self.lire_formulaire(environ)
                    self.controler_origine(environ)
                    jeton = (ctx["form"].get("csrf") or [""])[0]
                    if not hmac.compare_digest(jeton, s["csrf"]):
                        base.auditer(self.con, "csrf_refuse", s["login"], ip, chemin)
                        raise self.erreur("403 Forbidden", "Jeton de sécurité invalide : rechargez la page.")
            return getattr(self, nom)(ctx, *g.groups())
        if any(re.fullmatch(m, chemin) for _, m, _, _ in self.ROUTES):
            raise self.erreur("405 Method Not Allowed", "Méthode non autorisée.")
        raise self.erreur("404 Not Found", "Page introuvable.")

    def session_courante(self, environ):
        c = SimpleCookie()
        try:
            c.load(environ.get("HTTP_COOKIE", ""))
        except Exception:
            return None
        if COOKIE not in c:
            return None
        return base.session(self.con, self._hmac(c[COOKIE].value), INACTIVITE_S, DUREE_MAX_S)

    # --- pages ----------------------------------------------------------------

    def statique(self, ctx, nom):
        types = {"css": "text/css; charset=utf-8", "js": "text/javascript; charset=utf-8"}
        with open(os.path.join(ICI, "statique", nom), "rb") as f:
            return "200 OK", [("Content-Type", types[nom.rsplit(".", 1)[1]])], f.read()

    def connexion_page(self, ctx, message=None, statut="200 OK"):
        pre = secrets.token_urlsafe(32)
        return self.page("connexion.html", statut, [self.cookie(COOKIE_PRE, pre, 600)], csrf=pre, message=message)

    def connexion(self, ctx):
        environ, ip = ctx["environ"], ctx["ip"]
        form = self.lire_formulaire(environ)
        self.controler_origine(environ)
        c = SimpleCookie()
        try:
            c.load(environ.get("HTTP_COOKIE", ""))
        except Exception:
            pass
        pre = c[COOKIE_PRE].value if COOKIE_PRE in c else ""
        if not pre or not hmac.compare_digest(pre, (form.get("csrf") or [""])[0]):
            return self.connexion_page(ctx, "Page expirée : réessayez.", "403 Forbidden")
        champ = lambda k: (form.get(k) or [""])[0]
        login = champ("login").strip().lower()[:64]
        cles = ["ip:" + ip, "compte:" + login]
        con = self.con
        if base.bloque(con, cles):
            base.auditer(con, "connexion_bloquee", login, ip)
            return self.connexion_page(ctx, MESSAGE_ECHEC, "401 Unauthorized")
        cpt = base.compte(con, login) if comptes.LOGIN_RE.match(login) else None
        ok_mdp = comptes.verifier_mot_de_passe(cpt["hash"] if cpt else None, champ("mot_de_passe"))
        secret = comptes.lire_env(self.env_chemin).get(comptes.cle_totp(login)) if cpt else None
        pas = comptes.verifier_totp(secret, champ("code").replace(" ", ""))
        if not (cpt and ok_mdp and pas is not None and base.pas_utilise(con, login, pas)):
            base.noter_echec(con, cles)
            base.auditer(con, "connexion_echec", login, ip)
            return self.connexion_page(ctx, MESSAGE_ECHEC, "401 Unauthorized")
        base.effacer_echecs(con, cles)
        if comptes.HACHEUR.check_needs_rehash(cpt["hash"]):
            base.maj_hash(con, login, comptes.HACHEUR.hash(champ("mot_de_passe")))
        jeton = secrets.token_urlsafe(32)  # toujours un nouveau jeton à la connexion (pas de fixation de session)
        base.creer_session(con, self._hmac(jeton), login, secrets.token_urlsafe(32), ip)
        base.auditer(con, "connexion", login, ip)
        return self.rediriger("/", [self.cookie(COOKIE, jeton), self.cookie(COOKIE_PRE, "", 0)])

    def deconnexion(self, ctx):
        base.fermer_session(self.con, ctx["session"]["jeton"])
        base.auditer(self.con, "deconnexion", ctx["session"]["login"], ctx["ip"])
        return self.rediriger("/connexion", [self.cookie(COOKIE, "", 0)])

    def liste(self, ctx):
        q = urllib.parse.parse_qs(ctx["environ"].get("QUERY_STRING", ""))
        filtre = (q.get("statut") or ["actives"])[0]
        if filtre not in fiche.STATUTS + ["actives", "toutes", "a_verifier"]:
            filtre = "actives"
        tout = self.tous()
        comptes_ = {s: sum(1 for f in tout if f["statut"] == s) for s in fiche.STATUTS}
        garde = {"toutes": lambda f: True, "actives": lambda f: f["statut"] not in ("archive", "refuse"),
                 "a_verifier": lambda f: f["a_verifier"]}.get(filtre, lambda f: f["statut"] == filtre)
        return self.page("liste.html", fiches=[f for f in tout if garde(f)], filtre=filtre, comptes=comptes_,
                         nb_a_verifier=sum(1 for f in tout if f["a_verifier"]), nb_total=len(tout),
                         statuts=fiche.STATUTS, releve="releve" in q and bool(self.releve),
                         suppression="suppression" in q, s=ctx["session"], agenda=self.resume_agenda())

    def relever(self, ctx):
        """Relève immédiate. Le panel n'a ni réseau ni accès IMAP : il modifie seulement un fichier signal,
        surveillé par launchd (WatchPaths de fr.huisadmin.cycle), qui lance le cycle sous _huisingest."""
        if not self.releve:
            raise self.erreur("503 Service Unavailable", "Relève manuelle non configurée.")
        try:
            recente = time.time() - os.stat(self.releve).st_mtime < RELEVE_PAUSE_S
        except FileNotFoundError:
            recente = False
        if not recente:
            with open(self.releve, "w") as f:
                f.write(time.strftime("%F %T\n"))
            base.auditer(self.con, "releve_demandee", ctx["session"]["login"], ctx["ip"])
        return self.rediriger("/?releve=1")

    def envois_de(self, id_):
        """(résultats des envois, noms des envois en attente) pour une demande."""
        faits, res = os.path.join(self.data, "envois"), []
        for nom in sorted(os.listdir(faits)) if os.path.isdir(faits) else []:
            if nom.startswith(id_ + "-") and nom.endswith(".json") and "-devis" not in nom and "-rdv" not in nom:
                try:
                    with open(os.path.join(faits, nom), encoding="utf-8") as f:
                        res.append(json.load(f))
                except (OSError, ValueError):
                    continue
        boite = sorted(os.listdir(self.envois)) if self.envois and os.path.isdir(self.envois) else []
        attente = [n for n in boite if n.startswith(id_ + "-") and ENVOI_RE.match(n)
                   and not os.path.exists(os.path.join(faits, n))]
        return res, attente

    def detail(self, ctx, id_, message=None, corps=None, lignes_saisies=None, paiement=None):
        c, ds = self.client(id_)
        self.synchroniser_devis(id_)
        self.synchroniser_mails(id_)
        self.ranger(id_, c, ds)
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        envois, attente = self.envois_de(id_)
        q = urllib.parse.parse_qs(ctx["environ"].get("QUERY_STRING", ""))
        cherche = " ".join((q.get("q") or [""])[0].split())[:80]
        deja = any(e.get("statut") == "envoye" for e in envois)
        if corps is None:  # dernier envoi en échec : on reprend son texte, sinon le brouillon
            corps = (envois[-1]["corps"] if envois and envois[-1].get("statut") == "echec"
                     else reponse.brouillon(f, suite=deja))
        # Fil des échanges : messages reçus et réponses envoyées, du plus ancien au plus récent.
        echanges = sorted([{"sens": "recu", "quand": _epoque(d.get("releve_le")), "d": d} for d in ds]
                          + [{"sens": "envoye", "quand": _epoque(e.get("envoye_le") or e.get("traite_le")), "e": e}
                             for e in envois], key=lambda x: x["quand"])
        # Destinataire et objet : ceux que l'ingestion recalculera depuis le premier message du client.
        return self.page("demande.html", f=f, ds=ds, echanges=echanges, notes=base.notes(self.con, id_),
                         statuts=fiche.STATUTS, message=message, s=ctx["session"], corps=corps, attente=attente,
                         destinataire=reponse.destinataire(ds[0]), objet=reponse.objet(ds[0]),
                         envoi_actif=bool(self.envois), compta_actif=bool(self.compta), devis=self.devis_courant(id_),
                         lignes_saisies=lignes_saisies, euros=devis.euros, paiements=base.paiements(self.con, id_),
                         aujourdhui=datetime.datetime.now(compta.PARIS).date().isoformat(), paiement_saisi=paiement,
                         fichiers=self.fichiers_par_categorie(id_, cherche), cherche=cherche,
                         dossiers_actif=bool(self.dossiers), apres_validation=fiche.APRES_VALIDATION,
                         rdvs=base.evenements(self.con, client_id=id_),
                         **self.contexte_pdf(id_, ds))

    def fichiers_par_categorie(self, id_, cherche=""):
        """[(libellé, [entrées])] pour la section « Fichiers », filtrées par nom (recherche sans accents)."""
        if not self.dossiers:
            return []
        q = dossiers.nettoyer(cherche, defaut="").lower()
        es = [e for e in self.dossiers.index(id_)["fichiers"]
              if not q or q in e["nom"].lower() or q in (e.get("numero") or "").lower()]
        return [(dossiers.LIBELLES[c], sorted((e for e in es if e["categorie"] == c), key=lambda e: e["date"], reverse=True))
                for c in dossiers.CATEGORIES]

    def fichier(self, ctx, id_):
        """Téléchargement d'un fichier du dossier client : seulement un chemin inscrit dans index.json, empreinte
        revérifiée (un fichier modifié sur le disque est refusé), toujours en pièce jointe."""
        self.client(id_)
        if not self.dossiers:
            raise self.erreur("404 Not Found", "Fichier introuvable.")
        rel = (urllib.parse.parse_qs(ctx["environ"].get("QUERY_STRING", "")).get("chemin") or [""])[0]
        try:
            e, octets = self.dossiers.lire(id_, rel)
        except (KeyError, OSError):
            raise self.erreur("404 Not Found", "Fichier introuvable.")
        except ValueError:
            base.auditer(self.con, "fichier_altere", ctx["session"]["login"], ctx["ip"], id_, rel[:200])
            raise self.erreur("409 Conflict", "Ce fichier a été modifié sur le disque depuis son inventaire : "
                                              "téléchargement refusé (voir le script de réindexation).")
        base.auditer(self.con, "fichier_telecharge", ctx["session"]["login"], ctx["ip"], id_,
                     json.dumps({"chemin": e["chemin"], "sha256": e["sha256"]}))
        return self.telecharger(octets, e["nom"], inline=False)

    @staticmethod
    def telecharger(octets, nom, inline=False):
        nom = dossiers.nettoyer(nom)
        type_ = {"pdf": "application/pdf", "json": "application/json", "eml": "message/rfc822"}.get(
            nom.rsplit(".", 1)[-1].lower(), "application/octet-stream")
        if inline and type_ != "application/pdf":
            inline = False
        return "200 OK", [("Content-Type", type_), ("Content-Disposition",
                          f'{"inline" if inline else "attachment"}; filename="{nom}"')], octets

    def repondre(self, ctx, id_):
        """Dépose la réponse dans la boîte d'envoi. Le panel ne choisit ni le destinataire ni l'objet : l'ingestion
        les recalcule depuis le mail d'origine, puis envoie (le panel n'a ni réseau ni mot de passe du mail)."""
        c, ds = self.client(id_)
        if not self.envois:
            raise self.erreur("503 Service Unavailable", "Envoi de mails non configuré.")
        corps = reponse.nettoyer_corps((ctx["form"].get("corps") or [""])[0])
        if not corps or len(corps) > reponse.CORPS_MAX:
            return self.detail(ctx, id_, f"Le mail doit faire entre 1 et {reponse.CORPS_MAX} caractères.", corps)
        if not reponse.destinataire(ds[0]):
            return self.detail(ctx, id_, "Pas d'adresse e-mail fiable pour ce client : répondez-lui par téléphone.", corps)
        if self.envois_de(id_)[1]:
            return self.detail(ctx, id_, "Un envoi est déjà en cours pour cette demande.", corps)
        nom = f"{id_}-{int(time.time())}.json"
        tmp = os.path.join(self.envois, "." + nom)  # nom caché : ignoré par l'envoi tant qu'il n'est pas complet
        with open(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o640), "w", encoding="utf-8") as fd:
            json.dump({"corps": corps, "par": ctx["session"]["login"], "depose_le": time.strftime("%FT%T%z")},
                      fd, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.envois, nom))
        base.auditer(self.con, "reponse_deposee", ctx["session"]["login"], ctx["ip"], id_)
        return self.rediriger(f"/client/{id_}#reponse")

    def supprimer(self, ctx, id_):
        """« Supprimer » ou « Spam » (supprimer et bloquer l'adresse). Le panel efface ce qui lui appartient
        (statut, notes, fiche, réponses non envoyées) et dépose la demande ; l'ingestion efface les messages."""
        self.client(id_)
        action = (ctx["form"].get("action") or [""])[0]
        if action not in ("supprimer", "spam") or not self.envois:
            raise self.erreur("400 Bad Request", "Action inconnue.")
        for n in os.listdir(self.envois):
            if n.startswith(id_ + "-") and (ENVOI_RE.match(n) or n.endswith(("-devis.eml", "-rdv.eml"))):
                os.remove(os.path.join(self.envois, n))
        nom = f"{id_}-{int(time.time())}-suppression.json"
        tmp = os.path.join(self.envois, "." + nom)
        with open(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o640), "w", encoding="utf-8") as fd:
            json.dump({"action": action, "par": ctx["session"]["login"]}, fd)
        os.replace(tmp, os.path.join(self.envois, nom))
        fiche_publiee = os.path.join(self.fiches, id_ + ".json")
        if os.path.exists(fiche_publiee):
            os.remove(fiche_publiee)
        dossier_client = self.dossiers.chemin(id_) if self.dossiers else None
        if dossier_client:  # archive du panel : copies des messages, devis PDF, mails envoyés
            shutil.rmtree(dossier_client)
        base.oublier(self.con, id_)
        base.auditer(self.con, action, ctx["session"]["login"], ctx["ip"], id_)
        return self.rediriger("/?suppression=1")

    def export(self, ctx, id_):
        c, ds = self.client(id_)
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        base.auditer(self.con, "export", ctx["session"]["login"], ctx["ip"], id_)
        return "200 OK", [("Content-Type", "application/json; charset=utf-8"),
                          ("Content-Disposition", f'attachment; filename="client-{id_}.json"')], \
            json.dumps(f, ensure_ascii=False, indent=1).encode()

    def statut(self, ctx, id_):
        self.client(id_)
        nouveau = (ctx["form"].get("statut") or [""])[0]
        if nouveau not in fiche.STATUTS:
            raise self.erreur("400 Bad Request", "Statut inconnu.")
        avant = base.decision(self.con, id_).get("statut", "nouveau")
        base.ecrire_decision(self.con, id_, ctx["session"]["login"], statut=nouveau)
        base.auditer(self.con, "statut", ctx["session"]["login"], ctx["ip"], id_, f"{avant} -> {nouveau}")
        self.publier_fiche(id_)
        return self.rediriger(f"/client/{id_}")

    def note(self, ctx, id_):
        self.client(id_)
        texte = (ctx["form"].get("texte") or [""])[0].strip()
        if not texte or len(texte) > NOTE_MAX:
            return self.detail(ctx, id_, f"La note doit faire entre 1 et {NOTE_MAX} caractères.")
        base.ajouter_note(self.con, id_, texte, ctx["session"]["login"])
        base.auditer(self.con, "note", ctx["session"]["login"], ctx["ip"], id_)
        return self.rediriger(f"/client/{id_}#notes")

    # --- vérification manuelle -------------------------------------------------

    def verifier_page(self, ctx, id_, champs=None, erreurs=()):
        c, ds = self.client(id_)
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        v = champs or f
        lignes = list(v.get("equipements_existants") or []) + [
            {"libelle": "", "type": "autre", "marque_modele": None}] * LIGNES_VIDES
        return self.page("verifier.html", "422 Unprocessable Content" if erreurs else "200 OK", ds=ds, f=f, v=v,
                         lignes=lignes, erreurs=erreurs, types=schema.EQUIPEMENTS, logements=list(LOGEMENTS.values()),
                         surfaces=list(SURFACES.values()), s=ctx["session"])

    def verifier(self, ctx, id_):
        self.client(id_)
        champs, erreurs = lire_saisie(ctx["form"])
        if not erreurs:
            structure, erreurs = fiche.saisie_manuelle(champs)
        if erreurs:
            return self.verifier_page(ctx, id_, champs, erreurs)
        structure["saisi_le"] = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
        base.ecrire_decision(self.con, id_, ctx["session"]["login"], saisie_manuelle=structure)
        base.auditer(self.con, "saisie_manuelle", ctx["session"]["login"], ctx["ip"], id_)
        self.publier_fiche(id_)
        return self.rediriger(f"/client/{id_}")

    # --- agent comptable ----------------------------------------------------------

    def devis_courant(self, id_):
        """(job, résultat, lignes affichées) du dernier envoi à l'agent comptable, ou None."""
        jobs = base.devis_jobs(self.con, id_)
        if not jobs:
            return None
        j = jobs[0]
        r = json.loads(j["resultat"]) if j["resultat"] else None
        lignes = devis.lignes_finales(j, r) if r and r.get("chiffrage") else []
        return {"job": j, "r": r, "lignes": lignes, "total": sum(l["montant_centimes"] for l in lignes),
                "nb_envois": len(jobs)}

    def synchroniser_devis(self, id_):
        """Si le résultat du job en cours est arrivé dans outbox/, le relit, le contrôle et met le statut à jour.
        Un résultat illisible ou incohérent donne « devis en échec » : le panel ne plante jamais. True si mis à jour."""
        if not self.compta or base.decision(self.con, id_).get("statut") != "devis_en_preparation":
            return False
        jobs = base.devis_jobs(self.con, id_)
        if not jobs or jobs[0]["resultat"]:
            return False
        j = jobs[0]
        try:
            chemin = os.path.join(self.compta_outbox, j["job"] + ".json")
            if os.path.getsize(chemin) > 2 * 1024 * 1024:
                raise ValueError("trop volumineux")
            with open(chemin, encoding="utf-8") as fd:
                r = json.load(fd)
            erreurs = self.compta.verifier_resultat(r)
            if not erreurs and (r["job"] != j["job"] or r["sha256_dossier"] not in (j["sha256"], "")):
                erreurs = ["résultat d'un autre dossier"]
        except FileNotFoundError:
            return False
        except (OSError, ValueError) as e:
            r, erreurs = None, [f"résultat illisible ({type(e).__name__})"]
        if erreurs:
            r = {"statut": "devis_en_echec", "raison": ("résultat refusé par le panel : " + "; ".join(erreurs[:2]))[:300],
                 "chiffrage": None, "grille_version": None, "modele": None, "classification": None}
        cur = self.con.execute("UPDATE devis SET resultat=? WHERE job=? AND resultat IS NULL",
                               (json.dumps(r, ensure_ascii=False), j["job"]))
        if cur.rowcount != 1:  # déjà relu par un autre fil d'exécution
            return False
        base.ecrire_decision(self.con, id_, "agent_comptable", statut=r["statut"])
        base.auditer(self.con, "devis_recu", "agent_comptable", None, id_, json.dumps({
            "statut": r["statut"], "job": j["job"], "sha256": j["sha256"], "grille": r.get("grille_version"),
            "modele": r.get("modele"), "classification": r.get("classification"), "raison": r.get("raison"),
            "total_centimes": (r.get("chiffrage") or {}).get("total_centimes")}, ensure_ascii=False))
        self.publier_fiche(id_)
        return True

    def devis_envoyer(self, ctx, id_):
        """Fige le dossier (SHA-256), le dépose dans inbox/ et passe à « devis en préparation ». Idempotent :
        seul un dossier « prêt pour devis » part ; un double clic trouve le statut déjà changé."""
        c, ds = self.client(id_)
        if not self.compta:
            raise self.erreur("503 Service Unavailable", "Agent comptable non configuré.")
        login, con = ctx["session"]["login"], self.con
        con.execute("BEGIN IMMEDIATE")  # sérialise deux clics simultanés
        try:
            dec = base.decision(con, id_)
            f = fiche.dossier(c, ds, dec)
            if f["statut"] != "pret_pour_devis":
                con.execute("ROLLBACK")
                return self.detail(ctx, id_, "Ce dossier n'est pas « Prêt pour devis » : rien n'a été envoyé "
                                             "(il est peut-être déjà chez l'agent comptable).")
            if fiche.valider(f):
                con.execute("ROLLBACK")
                return self.detail(ctx, id_, "Dossier invalide : corrigez-le avant de l'envoyer.")
            df = self.compta.figer(f)
            n = len(base.devis_jobs(con, id_))
            if n > 999:
                con.execute("ROLLBACK")
                return self.detail(ctx, id_, "Trop d'envois pour ce dossier.")
            job = f"{id_}-{df['sha256'][:16]}-{n}"
            tmp = os.path.join(self.compta_inbox, "." + job + ".json")  # nom caché tant qu'il n'est pas complet
            with open(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o640), "w", encoding="utf-8") as fd:
                json.dump(df, fd, ensure_ascii=False)
            os.replace(tmp, os.path.join(self.compta_inbox, job + ".json"))
            con.execute("INSERT INTO devis(job, id, sha256, depose, par) VALUES (?,?,?,?,?)",
                        (job, id_, df["sha256"], time.time(), login))
            base.ecrire_decision(con, id_, login, statut="devis_en_preparation")
            base.auditer(con, "devis_envoye_agent", login, ctx["ip"], id_,
                         json.dumps({"job": job, "sha256": df["sha256"], "fige_le": df["fige_le"]}))
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        self.publier_fiche(id_)
        return self.rediriger(f"/client/{id_}#devis")

    def _devis_modifiable(self, ctx, id_, statuts):
        self.client(id_)
        self.synchroniser_devis(id_)
        d = self.devis_courant(id_)
        if base.decision(self.con, id_).get("statut") not in statuts or not d or not (d["r"] or {}).get("chiffrage"):
            raise self.erreur("409 Conflict", "Aucun devis suggéré à traiter pour ce dossier.")
        return d

    def devis_modifier(self, ctx, id_):
        d = self._devis_modifiable(ctx, id_, ("devis_suggere",))
        lignes, erreurs = devis.lire_lignes(ctx["form"])
        if erreurs:
            return self.detail(ctx, id_, " ".join(erreurs[:5]), lignes_saisies=ctx["form"])
        self.con.execute("UPDATE devis SET lignes_modifiees=?, valide=NULL WHERE job=?",  # à revalider
                         (json.dumps(lignes, ensure_ascii=False), d["job"]["job"]))
        base.auditer(self.con, "devis_modifie", ctx["session"]["login"], ctx["ip"], id_, json.dumps(
            {"job": d["job"]["job"], "total_centimes": sum(l["montant_centimes"] for l in lignes)}))
        return self.rediriger(f"/client/{id_}#devis")

    def devis_valider(self, ctx, id_):
        d = self._devis_modifiable(ctx, id_, ("devis_suggere",))
        login = ctx["session"]["login"]
        self.con.execute("UPDATE devis SET valide=? WHERE job=?", (time.time(), d["job"]["job"]))
        base.ecrire_decision(self.con, id_, login, statut="devis_valide")
        base.auditer(self.con, "devis_valide", login, ctx["ip"], id_, json.dumps({
            "job": d["job"]["job"], "sha256": d["job"]["sha256"], "grille": d["r"]["grille_version"],
            "modele": d["r"]["modele"], "total_centimes": d["total"],
            "modifie": bool(d["job"]["lignes_modifiees"])}, ensure_ascii=False))
        self.publier_fiche(id_)
        return self.rediriger(f"/client/{id_}#devis")

    def devis_export(self, ctx, id_):
        d = self._devis_modifiable(ctx, id_, ("devis_suggere", *fiche.APRES_VALIDATION))
        c, ds = self.client(id_)
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        md = devis.markdown(f, d["job"], d["r"], d["lignes"], bool(d["job"]["valide"]))
        base.auditer(self.con, "devis_exporte", ctx["session"]["login"], ctx["ip"], id_, d["job"]["job"])
        return "200 OK", [("Content-Type", "text/markdown; charset=utf-8"),
                          ("Content-Disposition", f'attachment; filename="brouillon-devis-{id_}.md"')], md.encode()

    # --- devis PDF (numérotation, versions figées) et mail ---------------------------------------------------

    def reglage(self, nom):
        """Réglage booléen lu dans l'environnement puis dans web.env (relu à chaque requête). Défaut : false."""
        v = os.environ.get(nom) or comptes.lire_env(self.env_chemin).get(nom) or "false"
        return v.strip().lower() in ("1", "true", "oui", "yes")

    def mode_envoi(self):
        """« simulation » (écrit le mail dans le dossier client sans contacter de serveur), « smtp » (déposé pour
        l'ingestion, qui l'envoie) ou None (envoi direct désactivé : .eml à télécharger). La simulation l'emporte."""
        if self.reglage("ENVOI_MAIL_SIMULATION"):
            return "simulation"
        return "smtp" if self.reglage("ENVOI_MAIL_ACTIF") and self.envois else None

    def _devis_valide(self, id_):
        c, ds = self.client(id_)
        self.synchroniser_devis(id_)
        d = self.devis_courant(id_)
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        if f["statut"] not in fiche.APRES_VALIDATION or not d or not d["job"]["valide"] \
                or not (d["r"] or {}).get("chiffrage"):
            raise self.erreur("409 Conflict", "Aucun devis validé pour ce dossier.")
        return c, ds, f, d

    def _pdf_courant(self, id_, ref):
        """(ligne devis_pdf, octets vérifiés) ; 404 si inconnu, 409 si le fichier ne correspond plus."""
        r = self.con.execute("SELECT * FROM devis_pdf WHERE reference=? AND id=?", (ref, id_)).fetchone()
        if not r or not self.dossiers:
            raise self.erreur("404 Not Found", "Devis introuvable.")
        try:
            e, octets = self.dossiers.lire(id_, r["chemin"])
        except (KeyError, OSError):
            raise self.erreur("404 Not Found", "Fichier du devis introuvable.")
        except ValueError:
            octets = None
        if octets is None or dossiers.sha256(octets) != r["sha256"]:
            base.auditer(self.con, "fichier_altere", None, None, id_, ref)
            raise self.erreur("409 Conflict", "Le PDF de ce devis a été modifié sur le disque : refusé.")
        return r, octets

    def nom_pdf(self, ref, f):
        nom = (f.get("expediteur") or {}).get("nom") or "Client"
        return f"Devis-{ref}-{dossiers.nettoyer(nom, 40, 'Client')}.pdf"

    def devis_pdf_generer(self, ctx, id_):
        """Génère le PDF officiel du devis validé : numéro attribué, fichier écrit dans le dossier client et ligne en
        base dans UNE transaction (aucun numéro perdu ni doublon). Contenu inchangé : aucune nouvelle version."""
        if not self.dossiers:
            raise self.erreur("503 Service Unavailable", "Dossiers clients non configurés (HUIS_CLIENTS).")
        c, ds, f, d = self._devis_valide(id_)
        login, ip, con = ctx["session"]["login"], ctx["ip"], self.con
        jour = datetime.datetime.now(compta.PARIS).date()
        try:
            donnees = devis_pdf.donnees(f, d["job"], d["r"], d["lignes"], devis_pdf.charger_entreprise(), jour, libelle)
        except devis_pdf.ErreurDevis as e:
            base.auditer(con, "devis_pdf_refuse", login, ip, id_, str(e)[:300])
            return self.detail(ctx, id_, f"PDF non généré : {e}")
        contenu = devis_pdf.empreinte_contenu(donnees)
        nom_client = (f.get("expediteur") or {}).get("nom") or f.get("email")
        ecrits = []
        con.execute("BEGIN IMMEDIATE")  # sérialise deux générations simultanées (fils ou processus)
        try:
            prec = base.devis_pdfs(con, id_)
            if prec and prec[0]["contenu_sha256"] == contenu:
                con.execute("ROLLBACK")
                return self.detail(ctx, id_, f"Le devis {prec[0]['reference']} est déjà à jour : aucune nouvelle version.")
            numero = prec[0]["numero"] if prec else base.nouveau_numero(con, jour.year)
            version = max(r["version"] for r in prec) + 1 if prec else 1
            ref = devis_pdf.reference(numero, version)
            donnees.update(numero=numero, version=version, reference=ref)
            octets = devis_pdf.pdf(donnees)
            if len(octets) > PDF_MAX:
                raise devis_pdf.ErreurDevis(f"PDF trop lourd ({len(octets) // 1024} Ko).")
            meta = {"devis": d["job"]["job"], "numero": ref}
            ecrits.append(self.dossiers.ajouter(id_, "devis", ref + ".json", json.dumps(
                donnees, ensure_ascii=False, indent=1, sort_keys=True).encode(), nom_client, **meta))
            e = self.dossiers.ajouter(id_, "devis", ref + ".pdf", octets, nom_client, **meta)
            ecrits.append(e)
            con.execute("INSERT INTO devis_pdf(reference, numero, version, id, job, chemin, sha256, taille, contenu_sha256,"
                        " grille, modele_pdf, cree, par) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (ref, numero, version, id_, d["job"]["job"], e["chemin"], e["sha256"], len(octets), contenu,
                         donnees["grille_version"], devis_pdf.MODELE_PDF, time.time(), login))
            base.ecrire_decision(con, id_, login, statut="devis_genere")
            base.auditer(con, "devis_pdf_genere", login, ip, id_, json.dumps({
                "reference": ref, "sha256": e["sha256"], "taille": len(octets), "grille": donnees["grille_version"],
                "modele_pdf": devis_pdf.MODELE_PDF, "job": d["job"]["job"], "total_centimes": donnees["total_centimes"]}))
            con.execute("COMMIT")
        except BaseException as x:
            if con.in_transaction:
                con.execute("ROLLBACK")
            self._retirer(id_, ecrits)  # aucune version à moitié créée
            if isinstance(x, (devis_pdf.ErreurDevis, FileExistsError, OSError)):
                base.auditer(con, "devis_pdf_refuse", login, ip, id_, f"{type(x).__name__}: {x}"[:300])
                return self.detail(ctx, id_, f"PDF non généré : {x if isinstance(x, devis_pdf.ErreurDevis) else 'erreur d’écriture'}.")
            raise
        self.publier_fiche(id_)
        return self.rediriger(f"/client/{id_}#devis-pdf")

    def _retirer(self, id_, entrees):
        if not entrees:
            return
        d = self.dossiers.chemin(id_)
        for e in entrees:
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(d, e["chemin"]))
        self.dossiers.reindexer(id_)

    def devis_pdf_telecharger(self, ctx, id_, ref):
        c, ds = self.client(id_)
        r, octets = self._pdf_courant(id_, ref)
        apercu = "apercu=1" in ctx["environ"].get("QUERY_STRING", "")
        base.auditer(self.con, "devis_pdf_telecharge", ctx["session"]["login"], ctx["ip"], id_,
                     json.dumps({"reference": ref, "sha256": r["sha256"], "apercu": apercu}))
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        return self.telecharger(octets, self.nom_pdf(ref, f), inline=apercu)

    def devis_pdf_apercu(self, ctx, id_):
        """Brouillon filigrané « BROUILLON : NON VALIDÉ » : aucun numéro consommé, rien d'archivé."""
        c, ds = self.client(id_)
        self.synchroniser_devis(id_)
        d = self.devis_courant(id_)
        f = fiche.dossier(c, ds, base.decision(self.con, id_))
        if not d or not (d["r"] or {}).get("chiffrage") or f["statut"] not in ("devis_suggere", *fiche.APRES_VALIDATION):
            raise self.erreur("409 Conflict", "Aucun devis à prévisualiser pour ce dossier.")
        try:
            donnees = devis_pdf.donnees(f, d["job"], d["r"], d["lignes"], devis_pdf.charger_entreprise(),
                                        datetime.datetime.now(compta.PARIS).date(), libelle)
        except devis_pdf.ErreurDevis as e:
            return self.detail(ctx, id_, f"Aperçu impossible : {e}")
        donnees.update(numero="BROUILLON", version=0, reference="BROUILLON")
        base.auditer(self.con, "devis_apercu", ctx["session"]["login"], ctx["ip"], id_, d["job"]["job"])
        return self.telecharger(devis_pdf.pdf(donnees, brouillon=True), "Devis-BROUILLON.pdf", inline=True)

    def contexte_pdf(self, id_, ds):
        """Variables de la carte « Devis PDF et mail »."""
        pdfs = base.devis_pdfs(self.con, id_)
        mails = base.mails_devis(self.con, id_)
        par_ref = {}
        for m in mails:  # le plus récent d'abord
            par_ref.setdefault(m["reference"], m)
        dest = reponse.destinataire(ds[0]) if ds else None
        nom = self.nom_pdf(pdfs[0]["reference"], fiche.dossier(*self.client(id_), base.decision(self.con, id_))) if pdfs else None
        return {"pdfs": pdfs, "mail_de": par_ref, "nom_pdf_courant": nom, "envoyes": {m["reference"]: m for m in mails if m["etat"] == "envoye"},
                "mode_envoi": self.mode_envoi(), "destinataire_devis": dest if mail_devis.adresse_valide(dest) else None}

    # --- mail du devis -----------------------------------------------------------------------------------------

    def _mail(self, ctx, id_, ref, dernier_requis=True):
        """(client, messages, fiche, ligne pdf, octets pdf, dernier brouillon/envoi ou None)."""
        c, ds = self.client(id_)
        r, octets = self._pdf_courant(id_, ref)
        pdfs = base.devis_pdfs(self.con, id_)
        if dernier_requis and pdfs[0]["reference"] != ref:
            raise self.erreur("409 Conflict", f"Le devis {ref} a été remplacé par {pdfs[0]['reference']}.")
        m = self.con.execute("SELECT * FROM mails_devis WHERE reference=? ORDER BY n DESC LIMIT 1", (ref,)).fetchone()
        return c, ds, fiche.dossier(c, ds, base.decision(self.con, id_)), r, octets, m

    def _donnees_figees(self, id_, r):
        return json.loads(self.dossiers.lire(id_, r["chemin"][:-4] + ".json")[1])

    def mail_preparer(self, ctx, id_, ref):
        """Crée le brouillon (texte écrit par le code) ou enregistre les retouches de l'objet et du texte."""
        c, ds, f, r, octets, m = self._mail(ctx, id_, ref)
        login, form = ctx["session"]["login"], ctx["form"]
        if m and m["etat"] in ("en_cours", "envoye"):
            return self.detail(ctx, id_, "Ce devis est déjà envoyé (ou en cours d'envoi) : le mail n'est plus modifiable.")
        d = self._donnees_figees(id_, r)
        try:
            objet = mail_devis.nettoyer_objet((form.get("objet") or [None])[0] or (m["objet"] if m else mail_devis.objet_defaut(d)))
            texte = mail_devis.nettoyer_texte((form.get("texte") or [None])[0] or (m["texte"] if m else mail_devis.texte_defaut(d)))
        except mail_devis.ErreurMail as e:
            return self.detail(ctx, id_, f"Mail non enregistré : {e}")
        t = time.time()
        if m:
            self.con.execute("UPDATE mails_devis SET objet=?, texte=?, etat='brouillon', erreur=NULL, maj=?, par=? "
                             "WHERE n=? AND etat IN ('brouillon', 'echec')", (objet, texte, t, login, m["n"]))
        else:
            self.con.execute("INSERT INTO mails_devis(reference, id, objet, texte, etat, prepare, maj, par) "
                             "VALUES (?,?,?,?, 'brouillon', ?,?,?)", (ref, id_, objet, texte, t, t, login))
        if base.decision(self.con, id_).get("statut") in ("devis_genere", "echec_envoi"):
            base.ecrire_decision(self.con, id_, login, statut="mail_prepare")
        base.auditer(self.con, "mail_modifie" if m else "mail_prepare", login, ctx["ip"], id_,
                     json.dumps({"reference": ref, "pdf_sha256": r["sha256"]}))
        return self.rediriger(f"/client/{id_}#devis-pdf")

    def _construire(self, f, ds, r, octets, m, ref):
        e = devis_pdf.charger_entreprise()
        return mail_devis.construire(m["objet"], m["texte"], octets, self.nom_pdf(ref, f), reponse.destinataire(ds[0]),
                                     e["email"], e.get("nom_commercial") or "Huis")

    def mail_eml(self, ctx, id_, ref):
        """Brouillon en .eml (avec le PDF joint), à ouvrir dans la messagerie si l'envoi direct est désactivé."""
        c, ds, f, r, octets, m = self._mail(ctx, id_, ref, dernier_requis=False)
        if not m:
            raise self.erreur("409 Conflict", "Préparez d'abord le mail.")
        try:
            eml = self._construire(f, ds, r, octets, m, ref)
        except (mail_devis.ErreurMail, devis_pdf.ErreurDevis) as e:
            return self.detail(ctx, id_, f"Mail impossible : {e}")
        base.auditer(self.con, "mail_eml_telecharge", ctx["session"]["login"], ctx["ip"], id_,
                     json.dumps({"reference": ref, "pdf_sha256": r["sha256"], "eml_sha256": dossiers.sha256(eml)}))
        return self.telecharger(eml, f"Devis-{ref}.eml")

    def _archiver_mail(self, id_, ref, eml, meta, nom_client):
        """Copie du mail tel que parti (.eml, pièce jointe comprise) + métadonnées, dans le dossier client."""
        base_nom = f"{ref}-{time.strftime('%Y%m%d-%H%M%S')}"
        out = []
        if eml is not None:
            out.append(self.dossiers.ajouter(id_, "mails", base_nom + ".eml", eml, nom_client, versionner=True, numero=ref))
        out.append(self.dossiers.ajouter(id_, "mails", base_nom + ".json", json.dumps(
            meta, ensure_ascii=False, indent=1, sort_keys=True).encode(), nom_client, versionner=True, numero=ref))
        return out

    def mail_envoyer(self, ctx, id_, ref):
        """Après confirmation de Paul. Verrou (transaction + index unique) : un seul envoi par version ; l'état est
        enregistré AVANT de rendre la main ; aucune nouvelle tentative automatique."""
        mode = self.mode_envoi()
        if not mode:
            return self.detail(ctx, id_, "Envoi direct désactivé (ENVOI_MAIL_ACTIF=false) : téléchargez le .eml, "
                                         "envoyez-le depuis votre messagerie, puis « Marquer comme envoyé ».")
        c, ds, f, r, octets, m = self._mail(ctx, id_, ref)
        login, ip, con = ctx["session"]["login"], ctx["ip"], self.con
        if not m:
            return self.detail(ctx, id_, "Préparez d'abord le mail.")
        try:
            eml = self._construire(f, ds, r, octets, m, ref)
        except (mail_devis.ErreurMail, devis_pdf.ErreurDevis) as e:
            return self.detail(ctx, id_, f"Envoi impossible : {e}")
        msg_id = re.search(rb"^Message-ID: (<[^>\r\n]+>)", eml, re.M | re.I)[1].decode()
        dest, sha = reponse.destinataire(ds[0]), dossiers.sha256(eml)
        nom_client = (f.get("expediteur") or {}).get("nom") or f.get("email")
        ecrits, depose = [], None
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("SELECT 1 FROM mails_devis WHERE reference=? AND etat IN ('en_cours', 'envoye')", (ref,)).fetchone():
                con.execute("ROLLBACK")
                return self.detail(ctx, id_, "Ce devis est déjà envoyé ou en cours d'envoi : rien n'a été renvoyé.")
            if mode == "simulation":
                quand = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
                ecrits = self._archiver_mail(id_, ref, eml, {
                    "mode": "simulation", "reference": ref, "envoye_le": quand, "destinataire": dest,
                    "objet": m["objet"], "message_id": msg_id, "eml_sha256": sha, "pdf_sha256": r["sha256"],
                    "note": "SIMULATION : aucun serveur contacté, le client n'a rien reçu."}, nom_client)
                con.execute("UPDATE mails_devis SET etat='envoye', mode='simulation', envoye_le=?, destinataire=?, "
                            "message_id=?, eml_sha256=?, fichier=?, maj=?, erreur=NULL WHERE n=?",
                            (quand, dest, msg_id, sha, ecrits[0]["chemin"], time.time(), m["n"]))
                base.ecrire_decision(con, id_, login, statut="devis_envoye")
            else:
                nom = f"{id_}-{int(time.time())}-devis.eml"
                tmp = os.path.join(self.envois, "." + nom)  # nom caché : ignoré par l'ingestion tant qu'incomplet
                with open(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o640), "wb") as fd:
                    fd.write(eml)
                os.link(tmp, os.path.join(self.envois, nom))
                os.unlink(tmp)
                depose = os.path.join(self.envois, nom)
                con.execute("UPDATE mails_devis SET etat='en_cours', mode='smtp', destinataire=?, message_id=?, "
                            "eml_sha256=?, fichier=?, maj=?, erreur=NULL WHERE n=?",
                            (dest, msg_id, sha, nom, time.time(), m["n"]))
            base.auditer(con, "mail_envoye" if mode == "simulation" else "mail_depose", login, ip, id_, json.dumps(
                {"reference": ref, "mode": mode, "destinataire": dest, "message_id": msg_id, "eml_sha256": sha,
                 "pdf_sha256": r["sha256"], "taille": len(eml)}))
            con.execute("COMMIT")
        except BaseException as x:
            if con.in_transaction:
                con.execute("ROLLBACK")
            self._retirer(id_, ecrits)
            if depose:
                with contextlib.suppress(OSError):
                    os.unlink(depose)
            if isinstance(x, (sqlite3.IntegrityError, OSError)):
                return self.detail(ctx, id_, "Envoi non effectué (déjà en cours, ou erreur d'écriture) : rien n'est parti.")
            raise
        if mode == "smtp" and self.releve:  # demande un passage immédiat de l'ingestion (comme « Relever »)
            with contextlib.suppress(OSError), open(self.releve, "w") as fd:
                fd.write(time.strftime("%F %T\n"))
        return self.rediriger(f"/client/{id_}#devis-pdf")

    def synchroniser_mails(self, id_):
        """Envois confiés à l'ingestion : lit leur résultat (data/envois/<fichier>.json), archive le mail tel que parti
        et met le statut à jour. Échec : état « échec d'envoi », jamais de nouvelle tentative automatique."""
        if not self.dossiers:
            return
        for m in self.con.execute("SELECT * FROM mails_devis WHERE id=? AND etat='en_cours'", (id_,)).fetchall():
            res = self._lire("envois", m["fichier"] + ".json")
            if not res:
                continue
            ok = res.get("statut") == "envoye" and res.get("eml_sha256") == m["eml_sha256"]
            try:
                with open(os.path.join(self.envois, m["fichier"]), "rb") as fd:
                    eml = fd.read()
            except (OSError, TypeError):
                eml = None
            cur = self.con.execute("UPDATE mails_devis SET etat=?, envoye_le=?, erreur=?, maj=? WHERE n=? AND etat='en_cours'",
                                   ("envoye" if ok else "echec", res.get("envoye_le") if ok else None,
                                    None if ok else str(res.get("erreur") or "échec")[:200], time.time(), m["n"]))
            if cur.rowcount != 1:
                continue  # déjà traité par un autre fil
            c, ds = self.client(id_)
            f = fiche.dossier(c, ds, base.decision(self.con, id_))
            if ok:
                try:
                    self._archiver_mail(id_, m["reference"], eml if eml and dossiers.sha256(eml) == m["eml_sha256"] else None, {
                        "mode": "smtp", "reference": m["reference"], "envoye_le": res.get("envoye_le"),
                        "destinataire": res.get("destinataire"), "objet": m["objet"], "message_id": m["message_id"],
                        "eml_sha256": m["eml_sha256"], "copie_envoyes": res.get("copie_envoyes")},
                        (f.get("expediteur") or {}).get("nom") or f.get("email"))
                except (OSError, ValueError) as e:
                    print(time.strftime("%F %T"), "archive mail", id_, type(e).__name__, file=sys.stderr, flush=True)
            base.ecrire_decision(self.con, id_, "ingestion", statut="devis_envoye" if ok else "echec_envoi")
            base.auditer(self.con, "mail_envoye" if ok else "mail_echec", "ingestion", None, id_, json.dumps(
                {"reference": m["reference"], "mode": "smtp", "message_id": m["message_id"],
                 "erreur": None if ok else res.get("erreur")}, ensure_ascii=False))

    def mail_marquer(self, ctx, id_, ref):
        """Paul a envoyé le devis lui-même depuis sa messagerie : date saisie, aucun mail n'est envoyé ici."""
        c, ds, f, r, octets, m = self._mail(ctx, id_, ref, dernier_requis=False)
        login = ctx["session"]["login"]
        jour = (ctx["form"].get("envoye_le") or [""])[0]
        try:
            j = datetime.date.fromisoformat(jour)
            if not datetime.date(2020, 1, 1) <= j <= datetime.datetime.now(compta.PARIS).date():
                raise ValueError
        except ValueError:
            return self.detail(ctx, id_, "Date d'envoi invalide (pas dans le futur).")
        con = self.con
        con.execute("BEGIN IMMEDIATE")
        try:
            if con.execute("SELECT 1 FROM mails_devis WHERE reference=? AND etat IN ('en_cours', 'envoye')", (ref,)).fetchone():
                con.execute("ROLLBACK")
                return self.detail(ctx, id_, "Ce devis est déjà marqué comme envoyé.")
            t, d = time.time(), self._donnees_figees(id_, r)
            if m and m["etat"] in ("brouillon", "echec"):
                con.execute("UPDATE mails_devis SET etat='envoye', mode='manuel', envoye_le=?, maj=?, par=? WHERE n=?",
                            (j.isoformat(), t, login, m["n"]))
            else:
                con.execute("INSERT INTO mails_devis(reference, id, objet, texte, etat, mode, prepare, maj, par, envoye_le) "
                            "VALUES (?,?,?,?, 'envoye', 'manuel', ?,?,?,?)",
                            (ref, id_, mail_devis.objet_defaut(d), mail_devis.texte_defaut(d), t, t, login, j.isoformat()))
            self._archiver_mail(id_, ref, None, {"mode": "manuel", "reference": ref, "envoye_le": j.isoformat(),
                                                 "pdf_sha256": r["sha256"], "note": "envoyé par Paul depuis sa messagerie"},
                                (f.get("expediteur") or {}).get("nom") or f.get("email"))
            base.ecrire_decision(con, id_, login, statut="devis_envoye")
            base.auditer(con, "mail_marque_envoye", login, ctx["ip"], id_, json.dumps({"reference": ref, "envoye_le": j.isoformat()}))
            con.execute("COMMIT")
        except BaseException:
            if con.in_transaction:
                con.execute("ROLLBACK")
            raise
        return self.rediriger(f"/client/{id_}#devis-pdf")

    # --- paiements reçus (saisie manuelle) --------------------------------------------------

    def paiement_ajouter(self, ctx, id_):
        """Acompte ou solde reçu, saisi par l'administrateur. Rien n'est vérifié auprès d'une banque."""
        self.client(id_)
        form = ctx["form"]
        saisi = {k: ((form.get(k) or [""])[0]).strip() for k in ("nature", "montant", "recu_le")}
        nature, centimes, jour = lire_paiement(saisi, datetime.datetime.now(compta.PARIS).date())
        if not centimes or not jour or not nature:
            return self.detail(ctx, id_, "Paiement non enregistré : nature, montant (> 0, en euros) et date "
                               "(pas dans le futur) attendus.", paiement=saisi)
        login = ctx["session"]["login"]
        base.ajouter_paiement(self.con, id_, nature, centimes, jour, login)
        base.auditer(self.con, "paiement_ajoute", login, ctx["ip"], id_,
                     json.dumps({"nature": nature, "montant_centimes": centimes, "recu_le": jour}))
        return self.rediriger(f"/client/{id_}#paiements")

    def paiement_supprimer(self, ctx, id_, n):
        self.client(id_)
        r = base.supprimer_paiement(self.con, id_, int(n))
        if not r:
            raise self.erreur("404 Not Found", "Paiement introuvable.")
        base.auditer(self.con, "paiement_supprime", ctx["session"]["login"], ctx["ip"], id_, json.dumps(
            {"nature": r["nature"], "montant_centimes": r["montant_centimes"], "recu_le": r["recu_le"]}))
        return self.rediriger(f"/client/{id_}#paiements")

    # --- onglet Comptabilité (lecture seule) ----------------------------------------------

    TRIS = [("recu", "Date de réception"), ("statut", "Statut"), ("surface", "Surface"), ("appareils", "Appareils"),
            ("suggere", "Montant suggéré"), ("valide", "Montant validé"), ("ecart", "Écart"),
            ("encaisse", "Encaissé")]
    AFFICHES_MAX = 500

    def demo_active(self, environ):
        return self.demo_compta and environ.get("REMOTE_ADDR") in ("127.0.0.1", "::1")

    def _compta_params(self, ctx):
        q = urllib.parse.parse_qs(ctx["environ"].get("QUERY_STRING", ""))
        v = lambda k, d: (q.get(k) or [d])[0]
        periode = v("periode", compta.PERIODE_DEFAUT)
        statut = v("statut", "")
        tri, ordre = v("tri", "recu"), v("ordre", "desc")
        return (periode if periode in compta.PERIODES else compta.PERIODE_DEFAUT,
                statut if statut in fiche.STATUTS else None,
                tri if tri in dict(self.TRIS) else "recu", ordre if ordre in ("asc", "desc") else "desc", v)

    def _compta_donnees(self, ctx, maintenant):
        if self.demo_active(ctx["environ"]):
            from huisadmin import compta_demo
            return compta_demo.enregistrements(maintenant), True
        return compta.collecter(self), False

    def comptabilite(self, ctx):
        periode, statut, tri, ordre, _ = self._compta_params(ctx)
        maintenant = datetime.datetime.now(compta.PARIS)
        recs, demo = self._compta_donnees(ctx, maintenant)
        p = compta.filtrer(recs, periode, maintenant)
        lignes = compta.tableau([r for r in p if statut is None or r["statut"] == statut], tri, ordre)
        return self.page("comptabilite.html", s=ctx["session"], demo=demo, nb_total=len(recs), periode=periode,
                         filtre=statut, tri=tri, ordre=ordre, tris=self.TRIS, statuts=fiche.STATUTS,
                         debut=compta.debut_periode(periode, maintenant), i=compta.tout(p, periode, maintenant),
                         jauge=compta.jauge_tva(recs, maintenant), lignes=lignes, affiches=lignes[:self.AFFICHES_MAX])

    def comptabilite_csv(self, ctx):
        """Export des chiffres affichés. Les noms des clients n'y sont qu'à la demande explicite (noms=1) ;
        chaque export est inscrit au journal d'audit, comme l'export d'un dossier."""
        periode, statut, tri, ordre, v = self._compta_params(ctx)
        quoi, noms = v("quoi", "indicateurs"), v("noms", "") == "1"
        if quoi not in ("indicateurs", "dossiers"):
            raise self.erreur("400 Bad Request", "Export inconnu.")
        maintenant = datetime.datetime.now(compta.PARIS)
        recs, demo = self._compta_donnees(ctx, maintenant)
        p = compta.filtrer(recs, periode, maintenant)
        if quoi == "indicateurs":
            corps = compta.csv_indicateurs(compta.tout(p, periode, maintenant), periode)
        else:
            corps = compta.csv_dossiers(compta.tableau([r for r in p if statut is None or r["statut"] == statut],
                                                       tri, ordre), avec_noms=noms)
        if not demo:
            base.auditer(self.con, "export_comptabilite", ctx["session"]["login"], ctx["ip"], None,
                         json.dumps({"quoi": quoi, "periode": periode, "statut": statut, "noms": noms}))
        nom = f"comptabilite-{quoi}-{periode}-{maintenant:%Y%m%d}{'-demo' if demo else ''}.csv"
        return "200 OK", [("Content-Type", "text/csv; charset=utf-8"),
                          ("Content-Disposition", f'attachment; filename="{nom}"')], ("\ufeff" + corps).encode()

    def journal(self, ctx):
        return self.page("journal.html", lignes=base.journal_audit(self.con), s=ctx["session"])


MONTANT_MAX_CENTIMES = 1_000_000_00


def lire_paiement(saisi, aujourdhui):
    """(nature, centimes, date ISO) ; None à la place d'une valeur invalide. Montant « 1 234,56 » ou « 1234.5 »."""
    nature = saisi.get("nature") if saisi.get("nature") in ("acompte", "solde") else None
    m = re.sub(r"[\s\u00a0\u202f€]", "", saisi.get("montant") or "").replace(",", ".")
    centimes = None
    if re.fullmatch(r"\d{1,7}(\.\d{1,2})?", m):
        centimes = int(decimal.Decimal(m) * 100)
        if not 0 < centimes <= MONTANT_MAX_CENTIMES:
            centimes = None
    try:
        jour = datetime.date.fromisoformat(saisi.get("recu_le") or "")
        jour = jour.isoformat() if datetime.date(2020, 1, 1) <= jour <= aujourdhui else None
    except ValueError:
        jour = None
    return nature, centimes, jour


def lire_saisie(form):
    """Formulaire de vérification -> dictionnaire au format de schema.SCHEMA. Champ vide = null.
    Aucune valeur n'est complétée ni corrigée : ce qui est invalide est signalé et renvoyé à l'écran."""
    v = lambda k: ((form.get(k) or [""])[0]).strip() or None
    erreurs, equipements = [], []
    def entier(texte, nom, bas, haut):
        if not texte:
            return None
        if not re.fullmatch(r"\d{1,6}", texte) or not bas <= int(texte) <= haut:
            erreurs.append(f"{nom} : nombre entier entre {bas} et {haut} attendu.")
            return None
        return int(texte)
    cols = {k: form.get("e_" + k, []) for k in ("libelle", "quantite", "type", "marque_modele")}
    for i in range(len(cols["libelle"])):
        ligne = {k: (c[i].strip() if i < len(c) else "") or None for k, c in cols.items()}
        if ligne["libelle"]:  # ligne sans texte = ignorée
            q = entier(ligne["quantite"], f"Nombre de « {ligne['libelle'][:40]} »", 1, 999)
            equipements.append({"libelle": ligne["libelle"], "quantite": q, "type": ligne["type"] or "autre",
                                "marque_modele": ligne["marque_modele"]})
    par_ligne = lambda k: [l.strip() for l in (v(k) or "").splitlines() if l.strip()]
    champs = {
        "resume": v("resume") or "", "nature": v("nature"),
        "expediteur": {"nom": v("nom"), "email": v("email"), "telephone": v("telephone")},
        "equipements_existants": equipements, "box_et_applications": par_ligne("box_et_applications"), "adresse": v("adresse"),
        "type_logement": v("type_logement"), "surface": v("surface"),
        "surface_m2": entier(v("surface_m2"), "Surface habitable", 1, 100000),
        "niveaux": entier(v("niveaux"), "Niveaux", 1, 10),
        "sous_sol": {"oui": True, "non": False}.get(v("sous_sol")),
        "budget_indicatif": v("budget_indicatif"), "delai_souhaite": v("delai_souhaite"),
        "confiance": "elevee", "alertes_securite": [],
    }
    if champs["expediteur"]["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", champs["expediteur"]["email"]):
        erreurs.append("Adresse e-mail invalide.")
    return champs, erreurs


def main():
    from waitress import serve
    sock = os.environ.get("HUIS_PANEL_SOCK")
    app = Panel(data=os.environ.get("HUIS_DATA", "/Library/HuisAdmin/data"),
                db=os.environ.get("HUIS_WEB_DB", "/Library/HuisAdmin/web/panel.sqlite"),
                env=os.environ.get("HUIS_WEB_ENV", "/Library/HuisAdmin/web/web.env"),
                fiches=os.environ.get("HUIS_FICHES", "/Library/HuisAdmin/fiches"),
                origine=os.environ.get("HUIS_ORIGINE", "https://admin.exemple.fr"),
                releve=os.environ.get("HUIS_RELEVE"), envois=os.environ.get("HUIS_ENVOIS"),
                compta_inbox=os.environ.get("HUIS_COMPTA_INBOX"), compta_outbox=os.environ.get("HUIS_COMPTA_OUTBOX"),
                demo_compta=os.environ.get("HUIS_COMPTA_DEMO") == "1" and not sock,
                clients=os.environ.get("HUIS_CLIENTS"),
                via_socket_tunnel=bool(sock))
    reglages = dict(threads=4, ident="", max_request_body_size=CORPS_MAX, channel_timeout=30)
    if sock:  # production : seul le tunnel Cloudflare (groupe du socket) peut se connecter
        serve(app, unix_socket=sock, unix_socket_perms="660", **reglages)
    else:     # développement : boucle locale uniquement
        serve(app, host="127.0.0.1", port=int(os.environ.get("HUIS_PANEL_PORT", "8791")), **reglages)


if __name__ == "__main__":
    main()
