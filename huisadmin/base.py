"""Base SQLite du panel : comptes, sessions, limites de tentatives, décisions, notes, journal d'audit.

Toutes les requêtes sont paramétrées (jamais de SQL construit avec des valeurs).
Aucun secret en clair ici : mots de passe en Argon2id, jetons de session sous forme de HMAC.
Les secrets TOTP et la clé de session sont dans le fichier d'environnement du panel (web.env).
"""
import json
import os
import sqlite3
import time

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS comptes (
  login TEXT PRIMARY KEY, hash TEXT NOT NULL, dernier_pas INTEGER NOT NULL DEFAULT 0, cree REAL NOT NULL);
CREATE TABLE IF NOT EXISTS sessions (
  jeton TEXT PRIMARY KEY, login TEXT NOT NULL, csrf TEXT NOT NULL, cree REAL NOT NULL, vu REAL NOT NULL, ip TEXT);
CREATE TABLE IF NOT EXISTS echecs (
  cle TEXT PRIMARY KEY, nb INTEGER NOT NULL, dernier REAL NOT NULL, bloque_jusqua REAL NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
  id TEXT PRIMARY KEY, statut TEXT NOT NULL, saisie_manuelle TEXT, maj REAL NOT NULL, par TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS notes (
  n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, texte TEXT NOT NULL, quand REAL NOT NULL, par TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS audit (
  n INTEGER PRIMARY KEY AUTOINCREMENT, quand REAL NOT NULL, login TEXT, ip TEXT,
  action TEXT NOT NULL, cible TEXT, detail TEXT);
CREATE INDEX IF NOT EXISTS notes_id ON notes(id);
-- Agent comptable : un job par envoi (dossier figé), son résultat relu et les lignes modifiées par l'administrateur.
CREATE TABLE IF NOT EXISTS devis (
  job TEXT PRIMARY KEY, id TEXT NOT NULL, sha256 TEXT NOT NULL, depose REAL NOT NULL, par TEXT NOT NULL,
  resultat TEXT, lignes_modifiees TEXT, valide REAL);
CREATE INDEX IF NOT EXISTS devis_id ON devis(id);
-- Paiements saisis à la main par l'administrateur (acompte, solde) : suivi indicatif, pas le livre des recettes.
CREATE TABLE IF NOT EXISTS paiements (
  n INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT NOT NULL, nature TEXT NOT NULL CHECK (nature IN ('acompte', 'solde')),
  montant_centimes INTEGER NOT NULL CHECK (montant_centimes > 0), recu_le TEXT NOT NULL, saisi REAL NOT NULL,
  par TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS paiements_id ON paiements(id);
-- Devis PDF : compteur annuel (numéros continus, attribués dans la même transaction que l'enregistrement du PDF),
-- versions figées (jamais modifiées : déclencheur), brouillons et envois de mails.
CREATE TABLE IF NOT EXISTS compteurs (annee INTEGER PRIMARY KEY, dernier INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS devis_pdf (
  reference TEXT PRIMARY KEY, numero TEXT NOT NULL, version INTEGER NOT NULL, id TEXT NOT NULL, job TEXT NOT NULL,
  chemin TEXT NOT NULL, sha256 TEXT NOT NULL, taille INTEGER NOT NULL, contenu_sha256 TEXT NOT NULL, grille TEXT,
  modele_pdf TEXT NOT NULL, cree REAL NOT NULL, par TEXT NOT NULL, UNIQUE (numero, version));
CREATE INDEX IF NOT EXISTS devis_pdf_id ON devis_pdf(id);
CREATE TRIGGER IF NOT EXISTS devis_pdf_fige BEFORE UPDATE ON devis_pdf
  BEGIN SELECT RAISE(ABORT, 'devis PDF figé'); END;
CREATE TABLE IF NOT EXISTS mails_devis (
  n INTEGER PRIMARY KEY AUTOINCREMENT, reference TEXT NOT NULL, id TEXT NOT NULL, objet TEXT NOT NULL,
  texte TEXT NOT NULL, etat TEXT NOT NULL CHECK (etat IN ('brouillon', 'en_cours', 'envoye', 'echec')),
  mode TEXT, prepare REAL NOT NULL, maj REAL NOT NULL, par TEXT NOT NULL, destinataire TEXT, envoye_le TEXT,
  message_id TEXT, eml_sha256 TEXT, fichier TEXT, erreur TEXT);
CREATE INDEX IF NOT EXISTS mails_devis_id ON mails_devis(id);
-- Un seul mail en cours ou envoyé par version de devis : la base refuse le double envoi.
CREATE UNIQUE INDEX IF NOT EXISTS mails_devis_un_envoi ON mails_devis(reference) WHERE etat IN ('en_cours', 'envoye');
-- Calendrier : dates en UTC (ISO 8601, « Z »), affichées en heure de Paris. Mail au client : jamais envoyé sans
-- validation de l'administrateur (mail_propose = nature du mail proposé à l'aperçu, en attente de sa décision).
CREATE TABLE IF NOT EXISTS evenements (
  n INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT,
  type TEXT NOT NULL CHECK (type IN ('rdv_devis', 'visite_technique', 'intervention', 'relance', 'autre')),
  titre TEXT NOT NULL, debut TEXT NOT NULL, fin TEXT NOT NULL, lieu TEXT NOT NULL DEFAULT '',
  statut TEXT NOT NULL CHECK (statut IN ('prevu', 'confirme', 'fait', 'annule')), notes TEXT NOT NULL DEFAULT '',
  devis_ref TEXT, sequence INTEGER NOT NULL DEFAULT 0, mail_envoye INTEGER NOT NULL DEFAULT 0, mail_envoye_le TEXT,
  mail_propose TEXT CHECK (mail_propose IN ('creation', 'maj', 'annulation')),
  mail_etat TEXT CHECK (mail_etat IN ('en_cours', 'envoye', 'echec')), mail_nature TEXT, mail_fichier TEXT,
  mail_eml_sha256 TEXT, mail_message_id TEXT, mail_erreur TEXT, cree REAL NOT NULL, maj REAL NOT NULL, par TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS evenements_debut ON evenements(debut);
CREATE INDEX IF NOT EXISTS evenements_client ON evenements(client_id);
-- Jeton du flux .ics privé : seule son empreinte HMAC est gardée (une ligne au plus).
CREATE TABLE IF NOT EXISTS agenda_jeton (un INTEGER PRIMARY KEY CHECK (un = 1), hmac TEXT NOT NULL, cree REAL NOT NULL);
-- Journal d'audit en ajout seul : toute modification ou suppression d'une ligne est refusée par la base.
CREATE TRIGGER IF NOT EXISTS audit_sans_modification BEFORE UPDATE ON audit
  BEGIN SELECT RAISE(ABORT, 'journal d''audit en ajout seul'); END;
CREATE TRIGGER IF NOT EXISTS audit_sans_suppression BEFORE DELETE ON audit
  BEGIN SELECT RAISE(ABORT, 'journal d''audit en ajout seul'); END;
"""

# Limitation des tentatives de connexion (par IP et par compte).
ESSAIS_LIBRES = 5          # échecs tolérés avant blocage
BLOCAGE_BASE_S = 30        # puis 30 s, 60 s, 2 min… (doublement à chaque échec)
BLOCAGE_MAX_S = 3600       # plafond : 1 h
OUBLI_S = 24 * 3600        # compteur remis à zéro après 24 h sans échec


def ouvrir(chemin):
    nouvelle = not os.path.exists(chemin)
    if nouvelle:  # créée en 600 : la base n'est lisible que par le compte du panel
        os.close(os.open(chemin, os.O_CREAT | os.O_WRONLY, 0o600))
    con = sqlite3.connect(chemin, timeout=10, isolation_level=None)  # autocommit ; transactions explicites si besoin
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA_SQL)
    return con


# --- Comptes ---------------------------------------------------------------

def compte(con, login):
    return con.execute("SELECT * FROM comptes WHERE login=?", (login,)).fetchone()


def creer_compte(con, login, hash_):
    con.execute("INSERT OR REPLACE INTO comptes(login, hash, dernier_pas, cree) VALUES (?,?,0,?)",
                (login, hash_, time.time()))


def maj_hash(con, login, hash_):
    con.execute("UPDATE comptes SET hash=? WHERE login=?", (hash_, login))


def pas_utilise(con, login, pas):
    """Anti-rejeu TOTP : un code (pas de 30 s) ne sert qu'une fois. Renvoie False s'il a déjà servi."""
    cur = con.execute("UPDATE comptes SET dernier_pas=? WHERE login=? AND dernier_pas<?", (pas, login, pas))
    return cur.rowcount == 1


# --- Limitation des tentatives ---------------------------------------------

def bloque(con, cles, maintenant=None):
    t = maintenant or time.time()
    q = "SELECT MAX(bloque_jusqua) FROM echecs WHERE cle IN (%s)" % ",".join("?" * len(cles))  # placeholders seuls
    return (con.execute(q, cles).fetchone()[0] or 0) > t


def noter_echec(con, cles, maintenant=None):
    t = maintenant or time.time()
    for cle in cles:
        r = con.execute("SELECT nb, dernier FROM echecs WHERE cle=?", (cle,)).fetchone()
        nb = 1 if not r or t - r["dernier"] > OUBLI_S else r["nb"] + 1
        attente = 0 if nb < ESSAIS_LIBRES else min(BLOCAGE_BASE_S * 2 ** (nb - ESSAIS_LIBRES), BLOCAGE_MAX_S)
        con.execute("INSERT OR REPLACE INTO echecs(cle, nb, dernier, bloque_jusqua) VALUES (?,?,?,?)",
                    (cle, nb, t, t + attente))


def effacer_echecs(con, cles):
    con.executemany("DELETE FROM echecs WHERE cle=?", [(c,) for c in cles])


# --- Sessions ----------------------------------------------------------------

def creer_session(con, jeton_hmac, login, csrf, ip):
    t = time.time()
    con.execute("INSERT INTO sessions(jeton, login, csrf, cree, vu, ip) VALUES (?,?,?,?,?,?)",
                (jeton_hmac, login, csrf, t, t, ip))


def session(con, jeton_hmac, inactivite_s, duree_max_s):
    t = time.time()
    con.execute("DELETE FROM sessions WHERE vu<? OR cree<?", (t - inactivite_s, t - duree_max_s))
    s = con.execute("SELECT * FROM sessions WHERE jeton=?", (jeton_hmac,)).fetchone()
    if s:
        con.execute("UPDATE sessions SET vu=? WHERE jeton=?", (t, jeton_hmac))
    return s


def fermer_session(con, jeton_hmac):
    con.execute("DELETE FROM sessions WHERE jeton=?", (jeton_hmac,))


def fermer_sessions_de(con, login):
    con.execute("DELETE FROM sessions WHERE login=?", (login,))


# --- Décisions, notes, audit ------------------------------------------------

def decision(con, id_):
    r = con.execute("SELECT statut, saisie_manuelle FROM decisions WHERE id=?", (id_,)).fetchone()
    if not r:
        return {}
    return {"statut": r["statut"], "saisie_manuelle": json.loads(r["saisie_manuelle"]) if r["saisie_manuelle"] else None}


def decisions(con):
    return {r["id"]: {"statut": r["statut"],
                      "saisie_manuelle": json.loads(r["saisie_manuelle"]) if r["saisie_manuelle"] else None}
            for r in con.execute("SELECT id, statut, saisie_manuelle FROM decisions")}


def ecrire_decision(con, id_, par, statut=None, saisie_manuelle=None):
    """Met à jour le statut et/ou la saisie manuelle ; l'autre valeur est conservée."""
    d = decision(con, id_)
    statut = statut or d.get("statut", "nouveau")
    sm = saisie_manuelle if saisie_manuelle is not None else d.get("saisie_manuelle")
    con.execute("INSERT OR REPLACE INTO decisions(id, statut, saisie_manuelle, maj, par) VALUES (?,?,?,?,?)",
                (id_, statut, json.dumps(sm, ensure_ascii=False) if sm else None, time.time(), par))


def ajouter_note(con, id_, texte, par):
    con.execute("INSERT INTO notes(id, texte, quand, par) VALUES (?,?,?,?)", (id_, texte, time.time(), par))


def oublier(con, id_):
    """Dossier supprimé : statut, saisie et notes effacés (le journal d'audit garde seulement l'id et l'action)."""
    con.execute("DELETE FROM decisions WHERE id=?", (id_,))
    con.execute("DELETE FROM notes WHERE id=?", (id_,))
    con.execute("DELETE FROM devis WHERE id=?", (id_,))
    con.execute("DELETE FROM paiements WHERE id=?", (id_,))
    con.execute("DELETE FROM mails_devis WHERE id=?", (id_,))
    con.execute("DELETE FROM devis_pdf WHERE id=?", (id_,))  # numéros consommés : gardés par le compteur
    con.execute("UPDATE evenements SET client_id=NULL, titre='Rendez-vous (dossier supprimé)', lieu='', notes='' "
                "WHERE client_id=?", (id_,))


def devis_jobs(con, id_):
    """Jobs de l'agent comptable pour ce client, du plus récent au plus ancien."""
    return con.execute("SELECT * FROM devis WHERE id=? ORDER BY depose DESC", (id_,)).fetchall()


def paiements(con, id_=None):
    """Paiements saisis, du plus ancien au plus récent ; tous les dossiers si id_ est None."""
    if id_ is None:
        return con.execute("SELECT * FROM paiements ORDER BY recu_le, n").fetchall()
    return con.execute("SELECT * FROM paiements WHERE id=? ORDER BY recu_le, n", (id_,)).fetchall()


def ajouter_paiement(con, id_, nature, montant_centimes, recu_le, par):
    con.execute("INSERT INTO paiements(id, nature, montant_centimes, recu_le, saisi, par) VALUES (?,?,?,?,?,?)",
                (id_, nature, montant_centimes, recu_le, time.time(), par))


def supprimer_paiement(con, id_, n):
    """Supprime une saisie erronée ; renvoie la ligne supprimée (pour le journal d'audit) ou None."""
    r = con.execute("SELECT * FROM paiements WHERE id=? AND n=?", (id_, n)).fetchone()
    if r:
        con.execute("DELETE FROM paiements WHERE id=? AND n=?", (id_, n))
    return r


def notes(con, id_):
    return con.execute("SELECT texte, quand, par FROM notes WHERE id=? ORDER BY n", (id_,)).fetchall()


def auditer(con, action, login=None, ip=None, cible=None, detail=None):
    """Journal d'audit. Ne JAMAIS y passer de mot de passe, de code TOTP ni de jeton."""
    con.execute("INSERT INTO audit(quand, login, ip, action, cible, detail) VALUES (?,?,?,?,?,?)",
                (time.time(), login, ip, action, cible, detail))


def journal_audit(con, limite=200):
    return con.execute("SELECT * FROM audit ORDER BY n DESC LIMIT ?", (limite,)).fetchall()


# --- Devis PDF et mails ---------------------------------------------------------------------------------------

def devis_pdfs(con, id_):
    """Versions de devis PDF du client, de la plus récente à la plus ancienne."""
    return con.execute("SELECT * FROM devis_pdf WHERE id=? ORDER BY cree DESC, version DESC", (id_,)).fetchall()


def nouveau_numero(con, annee):
    """Numéro suivant de l'année. À appeler DANS une transaction BEGIN IMMEDIATE (numéro rendu si annulée)."""
    n = con.execute("INSERT INTO compteurs(annee, dernier) VALUES (?, 1) ON CONFLICT(annee) DO UPDATE "
                    "SET dernier = dernier + 1 RETURNING dernier", (annee,)).fetchone()[0]
    return f"DEV-{annee}-{n:04d}"


def mails_devis(con, id_):
    return con.execute("SELECT * FROM mails_devis WHERE id=? ORDER BY n DESC", (id_,)).fetchall()


# --- Calendrier ---------------------------------------------------------------------------------------------------

def evenements(con, debut=None, fin=None, client_id=None):
    """Événements qui chevauchent [debut, fin) (ISO UTC), ou ceux d'un client ; du plus tôt au plus tard."""
    if client_id:
        return con.execute("SELECT * FROM evenements WHERE client_id=? ORDER BY debut", (client_id,)).fetchall()
    return con.execute("SELECT * FROM evenements WHERE fin>? AND debut<? ORDER BY debut",
                       (debut or "", fin or "9999")).fetchall()


def evenement(con, n):
    return con.execute("SELECT * FROM evenements WHERE n=?", (n,)).fetchone()


def conflits(con, debut, fin, sauf=None):
    """Autres événements non annulés qui chevauchent le créneau (ISO UTC : l'ordre des chaînes est celui des dates)."""
    return con.execute("SELECT * FROM evenements WHERE statut<>'annule' AND fin>? AND debut<? AND n IS NOT ? "
                       "ORDER BY debut", (debut, fin, sauf)).fetchall()
