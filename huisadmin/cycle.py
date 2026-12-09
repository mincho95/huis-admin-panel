"""Cycle d'ingestion et d'analyse, lancé par launchd toutes les 5 minutes sous le compte _huisingest.

1. Relève IMAP de contact@exemple.fr : TLS vérifié, boîte ouverte en LECTURE SEULE (EXAMINE),
   messages lus avec BODY.PEEK (aucun drapeau modifié). Seuls les UID nouveaux sont lus.
   Un fichier JSON par mail dans data/demandes/<id>.json ; id dérivé du Message-ID (doublons ignorés).
   Pièces jointes : octets stockés tels quels, sans extension, jamais ouverts (data/pieces/<id>/<sha256>).
0. Envoi des réponses validées dans le panel (voir envoyer()), SMTP vers OVH.
2. File d'analyse : les demandes pas encore analysées, plus ancienne d'abord, une à la fois,
   au plus MAX_PAR_CYCLE par cycle, avec une pause entre deux (limitation de débit).
   3 échecs => « à vérifier manuellement ».

Usage : python3 -m huisadmin.cycle [--sans-imap]
"""
import datetime
import email.message
import email.parser
import email.utils
import fcntl
import hashlib
import imaplib
import json
import os
import re
import shutil
import smtplib
import ssl
import sys
import time

from huisadmin import analyse, mail_devis, reponse, schema
from huisadmin.texte import lire_mail

DATA = os.environ.get("HUIS_DATA", "/Library/HuisAdmin/data")
ENV = os.environ.get("HUIS_ENV", "/Library/HuisAdmin/etc/ingestion.env")
LLM = os.environ.get("HUIS_LLM_SOCK", "/Library/HuisAdmin/run/llm/llm.sock")
MAX_MAIL = 10 * 1024 * 1024
MAX_PAR_CYCLE = 20
PAUSE_S = float(os.environ.get("HUIS_PAUSE", "5"))
MAX_TENTATIVES = 3
MODELE = os.environ.get("HUIS_MODELE_NOM", "gemma4-26b")
ENVOIS = os.environ.get("HUIS_ENVOIS", "/Library/HuisAdmin/envois")  # boîte d'envoi du panel (lecture seule ici)
ENVOI_RE = re.compile(r"^[0-9a-f]{16}-[0-9]{10}\.json$")
MAX_ENVOIS_24H = 30  # garde-fou si le panel était compromis : au plus 30 mails par 24 h
DEVIS_RE = re.compile(r"^([0-9a-f]{16})-[0-9]{10}-(devis|rdv)\.eml$")  # mails complets du panel : devis, rendez-vous
SUPPR_RE = re.compile(r"^([0-9a-f]{16})-[0-9]{10}-suppression\.json$")  # déposées par le panel, dans ENVOIS
CONSERVATION_J = 3 * 365  # CNIL : données d'un prospect effacées 3 ans après le dernier contact


# Codes de connexion envoyés par Cloudflare Access à contact@exemple.fr pour ouvrir le panel :
# ce ne sont pas des demandes. (Un mail usurpant cette adresse ne ferait qu'être ignoré.)
EXPEDITEURS_IGNORES = {"noreply@notify.cloudflare.com"}

def journal(msg):
    print(time.strftime("%F %T"), msg, flush=True)


def lire_env(chemin):
    env = {}
    with open(chemin, encoding="utf-8") as f:
        for ligne in f:
            if "=" in ligne and not ligne.lstrip().startswith("#"):
                k, v = ligne.rstrip("\n").split("=", 1)
                env[k.strip()] = v
    return env


def ecrire_json(chemin, obj):
    """Écriture atomique (fichier temporaire puis renommage) : jamais de JSON à moitié écrit."""
    tmp = chemin + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.chmod(tmp, 0o640)
    os.replace(tmp, chemin)


def identifiant(message_id, octets):
    cle = (message_id or "").strip().encode() or octets
    return hashlib.sha256(cle).hexdigest()[:16]


def maintenant():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def enregistrer(octets, uid=None):
    """Transforme un mail brut en data/demandes/<id>.json. Renvoie l'id, ou None si doublon/spam."""
    mail, pieces = lire_mail(octets)
    ident = identifiant(mail["message_id"], octets)
    chemin = os.path.join(DATA, "demandes", ident + ".json")
    if os.path.exists(chemin):
        return None
    if mail["spam_ovh"]:
        journal(f"uid {uid} : marqué spam par OVH, ignoré")
        return None
    if (mail["de"].get("email") or "").lower() in EXPEDITEURS_IGNORES:
        journal(f"uid {uid} : code de connexion Cloudflare Access, ignoré")
        return None
    if ident in set(lire_etat("supprimes")):
        return None  # dossier supprimé : jamais réimporté (si l'état IMAP était remis à zéro)
    adresse = reponse.destinataire({"brut": mail})
    if adresse and empreinte(adresse) in set(lire_etat("bloques")):
        journal(f"uid {uid} : adresse bloquée (spam), ignoré")
        return None
    dossier_pj = os.path.join(DATA, "pieces", ident)
    for meta, data in pieces:
        if data is None:
            meta["stockee"] = False  # trop grosse : métadonnées seulement
            continue
        os.makedirs(dossier_pj, mode=0o750, exist_ok=True)
        p = os.path.join(dossier_pj, meta["sha256"])  # pas d'extension : jamais exécutable ni ouvert par erreur
        with open(p, "wb") as f:
            f.write(data)
        os.chmod(p, 0o640)
        meta["stockee"] = True
    ecrire_json(chemin, {
        "id": ident, "message_id": mail["message_id"], "recu_le": mail["recu_le"], "releve_le": maintenant(),
        "imap_uid": uid, "taille": len(octets), "version_schema_agent": schema.VERSION,
        "brut": {k: mail[k] for k in ("de", "repondre_a", "objet", "texte", "texte_masque_detecte",
                                      "pieces_jointes", "spam_ovh")},
        "analyse": None, "tentatives": 0,
    })
    return ident


def relever():
    """Lit les nouveaux mails de la boîte de réception (lecture seule)."""
    preparer()
    env = lire_env(ENV)
    etat_f = os.path.join(DATA, "etat", "imap.json")
    etat = json.load(open(etat_f)) if os.path.exists(etat_f) else {}
    with imaplib.IMAP4_SSL(env["IMAP_HOST"], int(env.get("IMAP_PORT", "993")), ssl_context=_ssl(), timeout=60) as M:
        M.login(env["IMAP_USER"], env["IMAP_PASSWORD"])
        typ, _ = M.select("INBOX", readonly=True)
        if typ != "OK":
            raise RuntimeError("boîte INBOX inaccessible")
        validite = M.untagged_responses.get("UIDVALIDITY", [b"0"])[-1].decode()
        dernier = etat.get("dernier_uid", 0) if etat.get("uidvalidity") == validite else 0
        typ, d = M.uid("SEARCH", None, f"UID {dernier + 1}:*")
        uids = sorted(int(u) for u in d[0].split() if int(u) > dernier)
        nouveaux = 0
        for uid in uids:
            typ, t = M.uid("FETCH", str(uid), "(RFC822.SIZE)")
            taille = int(t[0].decode().split("RFC822.SIZE ")[1].split(")")[0])
            if taille > MAX_MAIL:
                journal(f"uid {uid} : {taille} octets, au-delà de la limite, ignoré")
            else:
                typ, data = M.uid("FETCH", str(uid), "(BODY.PEEK[])")
                if enregistrer(data[0][1], uid):
                    nouveaux += 1
            ecrire_json(etat_f, {"uidvalidity": validite, "dernier_uid": uid})
        journal(f"relève : {len(uids)} mail(s) examiné(s), {nouveaux} nouvelle(s) demande(s)")


def analyser_file():
    preparer()
    dossier = os.path.join(DATA, "demandes")
    a_faire = []
    for nom in os.listdir(dossier):
        if nom.endswith(".json"):
            d = json.load(open(os.path.join(dossier, nom), encoding="utf-8"))
            perimee = d["analyse"] is not None and d.get("version_schema_agent") != schema.VERSION
            if (d["analyse"] is None and d["tentatives"] < MAX_TENTATIVES) or perimee:
                a_faire.append((d["releve_le"], nom, d))
    for i, (_, nom, d) in enumerate(sorted(a_faire)[:MAX_PAR_CYCLE]):
        if i:
            time.sleep(PAUSE_S)
        r = analyse.analyser(d["brut"], LLM)
        if d["analyse"] is not None:  # schéma de l'agent changé : une seule reprise, l'ancienne analyse gardée si échec
            d["version_schema_agent"] = schema.VERSION
            if r["structure"]:
                d["analyse"] = {**r, "analyse_le": maintenant(), "modele": MODELE}
            journal(f"{d['id']} : réanalysé (schéma {schema.VERSION}) : {r['etat'] if r['structure'] else 'échec, ancienne analyse gardée'}")
            ecrire_json(os.path.join(dossier, nom), d)
            continue
        d["tentatives"] += 1
        echec_appel = any(e.startswith("échec") for e in r["erreurs"])
        if echec_appel and d["tentatives"] < MAX_TENTATIVES:
            journal(f"{d['id']} : échec de l'appel, nouvel essai au prochain cycle")
        else:
            d["analyse"] = {**r, "analyse_le": maintenant(), "modele": MODELE}
            journal(f"{d['id']} : {r['etat']} en {r['duree_s']} s")
        ecrire_json(os.path.join(dossier, nom), d)


def _ssl():
    return ssl.create_default_context()  # certificat et nom d'hôte vérifiés


def _dossier_imap(M, attribut):
    """Nom du dossier annoncé par le serveur avec cet attribut (« \\sent », « \\trash »), sinon None."""
    for l in M.list()[1] or []:
        g = re.match(r'\(([^)]*)\) (?:"[^"]*"|NIL) (.+)$', l.decode(errors="replace") if isinstance(l, bytes) else "")
        if g and attribut in g.group(1).lower():
            return g.group(2)
    return None


def copier_dans_envoyes(env, msg):  # msg : EmailMessage ou octets
    """Copie le mail envoyé dans le dossier « Envoyés » de la boîte (attribut IMAP \\Sent), pour le retrouver
    dans la messagerie. Sans dossier \\Sent annoncé par le serveur : pas de copie (le panel garde l'historique)."""
    try:
        with imaplib.IMAP4_SSL(env["IMAP_HOST"], int(env.get("IMAP_PORT", "993")), ssl_context=_ssl(), timeout=60) as M:
            M.login(env["IMAP_USER"], env["IMAP_PASSWORD"])
            envoyes = _dossier_imap(M, "\\sent")
            if envoyes:
                return M.append(envoyes, "(\\Seen)", imaplib.Time2Internaldate(time.time()),
                                msg if isinstance(msg, bytes) else msg.as_bytes())[0] == "OK"
    except (OSError, imaplib.IMAP4.error):
        pass
    return False


MSGID_RE = re.compile(r"<[^\s\"\\<>]{1,250}>")
ADRESSE_SURE = re.compile(r"[^\s\"\\()<>,;]{1,254}@[^\s\"\\()<>,;@]+")


def _adresses(v):
    return {a.lower() for _, a in email.utils.getaddresses([str(v or "")]) if a}


def mettre_a_la_corbeille(env, adresse, message_ids):
    """Dossier supprimé dans le panel : déplace dans la Corbeille (attribut IMAP \\Trash) les mails liés au client,
    c.-à-d. dans la boîte de réception ceux qu'il a envoyés (From/Reply-To = son adresse) et dans « Envoyés » ceux
    qui lui ont été écrits (To/Cc), plus tout mail dont le Message-ID est connu du dossier. Correspondance EXACTE
    de l'adresse, revérifiée sur les en-têtes (la recherche IMAP, elle, est une sous-chaîne). Rien n'est effacé
    définitivement : la Corbeille se vide depuis la messagerie. Renvoie le nombre de mails déplacés ; lève une
    exception si le serveur est injoignable (la suppression est alors retentée au cycle suivant)."""
    adresse = (adresse or "").strip().lower()
    adresse = adresse if ADRESSE_SURE.fullmatch(adresse) else ""
    ids = {m.strip().lower() for m in message_ids if m and MSGID_RE.fullmatch(m.strip())}
    if not adresse and not ids:
        return 0
    n = 0
    with imaplib.IMAP4_SSL(env["IMAP_HOST"], int(env.get("IMAP_PORT", "993")), ssl_context=_ssl(), timeout=60) as M:
        M.login(env["IMAP_USER"], env["IMAP_PASSWORD"])
        corbeille = _dossier_imap(M, "\\trash")
        if not corbeille:
            raise RuntimeError("aucun dossier Corbeille annoncé par le serveur")
        for dossier, champs in (("INBOX", ("From", "Reply-To")), (_dossier_imap(M, "\\sent"), ("To", "Cc"))):
            if not dossier or M.select(dossier)[0] != "OK":
                continue
            criteres = [f'HEADER Message-ID "{i}"' for i in ids] + [f'{c.upper()} "{adresse}"' for c in champs if adresse]
            uids = set()
            for c in criteres:
                typ, data = M.uid("SEARCH", None, c)
                if typ == "OK" and data and data[0]:
                    uids.update(data[0].split())
            garder = []
            for u in sorted(uids, key=int):
                typ, data = M.uid("FETCH", u, f"(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID {' '.join(champs).upper()})])")
                brut = next((x[1] for x in data or [] if isinstance(x, tuple)), b"") if typ == "OK" else b""
                h = email.parser.BytesHeaderParser().parsebytes(brut)
                if (str(h["Message-ID"] or "").strip().lower() in ids
                        or (adresse and any(adresse in _adresses(h[c]) for c in champs))):
                    garder.append(u.decode() if isinstance(u, bytes) else u)
            if garder:
                lot = ",".join(garder)
                caps = {str(c, "ascii") if isinstance(c, bytes) else str(c) for c in M.capabilities}
                caps = {c.upper() for c in caps}
                if "MOVE" in caps:
                    if M.uid("MOVE", lot, corbeille)[0] != "OK":
                        raise RuntimeError("déplacement vers la Corbeille refusé")
                else:  # sans MOVE : copie puis marque ; effacement limité à ces UID (UIDPLUS), jamais un EXPUNGE global
                    if M.uid("COPY", lot, corbeille)[0] != "OK":
                        raise RuntimeError("copie vers la Corbeille refusée")
                    M.uid("STORE", lot, "+FLAGS.SILENT", "(\\Deleted)")
                    if "UIDPLUS" in caps:
                        M.uid("EXPUNGE", lot)
                n += len(garder)
    return n


def _envoyer_un(nom, env, recents):
    """Un fichier de la boîte d'envoi -> un résultat. Seuls le NOM du fichier (id de la demande) et le texte
    viennent du panel ; destinataire et objet sont recalculés ici depuis le mail d'origine."""
    r = {"fichier": nom, "demande": nom[:16], "traite_le": maintenant(), "statut": "echec", "erreur": None}
    try:
        with open(os.path.join(ENVOIS, nom), encoding="utf-8") as f:
            dem = json.load(f)
        corps = reponse.nettoyer_corps(dem.get("corps") if isinstance(dem.get("corps"), str) else "")
        r.update(par=str(dem.get("par") or "")[:32], corps=corps[:reponse.CORPS_MAX])
        with open(os.path.join(DATA, "demandes", nom[:16] + ".json"), encoding="utf-8") as f:
            demande = json.load(f)
    except (OSError, ValueError, AttributeError):
        return {**r, "erreur": "demande d'envoi illisible"}
    if not r["corps"]:
        return {**r, "erreur": "texte vide"}
    if recents >= MAX_ENVOIS_24H:
        return {**r, "erreur": f"limite de {MAX_ENVOIS_24H} envois par 24 h atteinte"}
    msg, dest = reponse.message(demande, r["corps"], env["IMAP_USER"])
    if not dest:
        return {**r, "erreur": "aucune adresse de réponse fiable dans le mail d'origine"}
    r.update(destinataire=dest, objet=msg["Subject"], message_id=msg["Message-ID"])
    try:
        with smtplib.SMTP_SSL(env.get("SMTP_HOST", env["IMAP_HOST"]), int(env.get("SMTP_PORT", "465")),
                              context=_ssl(), timeout=60) as s:
            s.login(env["IMAP_USER"], env["IMAP_PASSWORD"])
            s.send_message(msg)
    except (OSError, smtplib.SMTPException) as e:
        return {**r, "erreur": f"envoi impossible ({type(e).__name__})"}  # jamais le détail du serveur
    return {**r, "statut": "envoye", "envoye_le": maintenant(), "copie_envoyes": copier_dans_envoyes(env, msg)}


def envoyer():
    """Envoie les réponses déposées par le panel dans ENVOIS. Le résultat, dans data/envois/<même nom>,
    marque aussi l'envoi comme traité (ce compte ne peut ni modifier ni effacer la boîte d'envoi)."""
    faits = os.path.join(DATA, "envois")
    a_faire = [n for n in sorted(os.listdir(ENVOIS)) if ENVOI_RE.match(n)
               and not os.path.exists(os.path.join(faits, n))] if os.path.isdir(ENVOIS) else []
    if not a_faire:
        return
    env = lire_env(ENV)
    recents = sum(1 for n in os.listdir(faits) if time.time() - os.stat(os.path.join(faits, n)).st_mtime < 86400)
    for nom in a_faire:
        r = _envoyer_un(nom, env, recents)
        recents += 1
        ecrire_json(os.path.join(faits, nom), r)
        journal(f"{r['demande']} : réponse {'envoyée' if r['statut'] == 'envoye' else 'non envoyée : ' + r['erreur']}")


def _envoyer_devis_un(nom, env, recents):
    """Un devis déposé par le panel -> un résultat. Le mail est CONTRÔLÉ (mail_devis.verifier : destinataire = adresse
    du mail d'origine du client recalculée ici, expéditeur = cette boîte, aucune copie, texte + HTML + un PDF,
    < 1 Mo) puis envoyé octet pour octet : la copie archivée par le panel est exactement ce qui est parti."""
    id_ = DEVIS_RE.match(nom)[1]
    r = {"fichier": nom, "demande": id_, "traite_le": maintenant(), "statut": "echec", "erreur": None}
    try:
        with open(os.path.join(ENVOIS, nom), "rb") as f:
            octets = f.read(mail_devis.TAILLE_MAX + 1)
        with open(os.path.join(DATA, "demandes", id_ + ".json"), encoding="utf-8") as f:
            demande = json.load(f)  # id du client = id de son premier message
    except (OSError, ValueError):
        return {**r, "erreur": "devis ou demande d'origine illisible"}
    r["eml_sha256"] = hashlib.sha256(octets).hexdigest()
    if (env.get("ENVOI_MAIL_ACTIF") or "").strip().lower() not in ("1", "true", "oui", "yes"):
        return {**r, "erreur": "envoi direct désactivé sur l'ingestion (ENVOI_MAIL_ACTIF)"}
    if recents >= MAX_ENVOIS_24H:
        return {**r, "erreur": f"limite de {MAX_ENVOIS_24H} envois par 24 h atteinte"}
    dest = reponse.destinataire(demande)
    piece = "text/calendar" if DEVIS_RE.match(nom)[2] == "rdv" else "application/pdf"
    erreurs = mail_devis.verifier(octets, dest, env["IMAP_USER"], piece)
    if erreurs:
        return {**r, "erreur": "mail refusé : " + "; ".join(erreurs)[:200]}
    r["destinataire"] = dest
    r["message_id"] = str(email.parser.BytesHeaderParser().parsebytes(octets)["Message-ID"] or "")[:300]
    try:
        with smtplib.SMTP_SSL(env.get("SMTP_HOST", env["IMAP_HOST"]), int(env.get("SMTP_PORT", "465")),
                              context=_ssl(), timeout=60) as s:
            s.login(env["IMAP_USER"], env["IMAP_PASSWORD"])
            s.sendmail(env["IMAP_USER"], [dest], octets)  # enveloppe : ce seul destinataire, jamais de copie
    except (OSError, smtplib.SMTPException) as e:
        return {**r, "erreur": f"envoi impossible ({type(e).__name__})"}  # jamais le détail du serveur
    return {**r, "statut": "envoye", "envoye_le": maintenant(), "copie_envoyes": copier_dans_envoyes(env, octets)}


def envoyer_devis():
    """Devis déposés par le panel (<id>-<horodatage>-devis.eml). Résultat dans data/envois/<nom>.json, qui marque
    aussi le dépôt comme traité : jamais de nouvelle tentative automatique (un échec reste un échec)."""
    faits = os.path.join(DATA, "envois")
    a_faire = [n for n in sorted(os.listdir(ENVOIS)) if DEVIS_RE.match(n)
               and not os.path.exists(os.path.join(faits, n + ".json"))] if os.path.isdir(ENVOIS) else []
    if not a_faire:
        return
    os.makedirs(faits, mode=0o750, exist_ok=True)
    env = lire_env(ENV)
    recents = sum(1 for n in os.listdir(faits) if time.time() - os.stat(os.path.join(faits, n)).st_mtime < 86400)
    for nom in a_faire:
        r = _envoyer_devis_un(nom, env, recents)
        recents += 1
        ecrire_json(os.path.join(faits, nom + ".json"), r)
        quoi = "rendez-vous" if nom.endswith("-rdv.eml") else "devis"
        journal(f"{r['demande']} : {quoi} {'envoyé' if r['statut'] == 'envoye' else 'non envoyé : ' + r['erreur']}")


RAPPEL_FENETRE_S = 6 * 3600  # un rappel manqué (Mac éteint) n'est plus envoyé 6 h après son heure


def moments_rappel(debut_utc):
    """[(clé, instant UTC)] : la veille à 18 h et le jour même à 7 h (heure de Paris, heure d'été comprise)."""
    from huisadmin import agenda
    d = agenda.lire(debut_utc).astimezone(agenda.PARIS)
    veille = (d - datetime.timedelta(days=1)).replace(hour=18, minute=0, second=0)
    matin = d.replace(hour=7, minute=0, second=0)
    return [(k, m.astimezone(datetime.timezone.utc)) for k, m in (("veille", veille), ("matin", matin))
            if m.replace(tzinfo=None) < d.replace(tzinfo=None)]


def rappels(maintenant_utc=None):
    """Rappels à l'administrateur pour les événements publiés par le panel (<ENVOIS>/agenda.json) : la veille au
    soir et le matin. Destinataire fixé ici (RAPPEL_A, sinon la boîte elle-même), jamais choisi par le panel.
    Déjà envoyés : data/etat/rappels.json (une clé par événement, horaire et moment)."""
    from huisadmin import agenda
    try:
        with open(os.path.join(ENVOIS, "agenda.json"), encoding="utf-8") as f:
            evs = json.load(f)["evenements"]
    except (OSError, ValueError, KeyError, TypeError):
        return
    t = maintenant_utc or datetime.datetime.now(datetime.timezone.utc)
    faits = set(lire_etat("rappels"))
    a_envoyer = []
    for e in evs[:500]:
        try:
            for k, m in moments_rappel(e["debut"]):
                cle = f"{int(e['n'])}-{e['debut']}-{k}"
                if cle not in faits and m <= t < min(m + datetime.timedelta(seconds=RAPPEL_FENETRE_S), agenda.lire(e["debut"])):
                    a_envoyer.append((cle, k, e))
        except (KeyError, TypeError, ValueError):
            continue
    if not a_envoyer:
        return
    env = lire_env(ENV)
    if (env.get("ENVOI_MAIL_ACTIF") or "").strip().lower() not in ("1", "true", "oui", "yes"):
        return journal(f"{len(a_envoyer)} rappel(s) non envoyé(s) : ENVOI_MAIL_ACTIF désactivé")
    dest = env.get("RAPPEL_A") or env["IMAP_USER"]
    for cle, k, e in a_envoyer:
        msg = email.message.EmailMessage()
        msg["From"], msg["To"], msg["Date"] = env["IMAP_USER"], dest, email.utils.formatdate(localtime=True)
        msg["Message-ID"] = email.utils.make_msgid(domain=reponse.DOMAINE)
        quand = agenda.date_longue(e["debut"])
        titre = " ".join(str(e.get("titre") or "").split())[:120]
        msg["Subject"] = f"Rappel {'demain' if k == 'veille' else 'aujourd’hui'} : {titre}"
        msg.set_content("\n".join([f"{agenda.TYPES.get(e.get('type'), 'Rendez-vous')} : {titre}", f"Quand : {quand}",
                                    f"Durée : {agenda.duree(e['debut'], e['fin'])}",
                                    f"Adresse : {e.get('lieu') or '—'}", "", "https://admin.exemple.fr/calendrier/evenement/"
                                    + str(int(e["n"]))]))
        try:
            with smtplib.SMTP_SSL(env.get("SMTP_HOST", env["IMAP_HOST"]), int(env.get("SMTP_PORT", "465")),
                                  context=_ssl(), timeout=60) as s:
                s.login(env["IMAP_USER"], env["IMAP_PASSWORD"])
                s.send_message(msg)
        except (OSError, smtplib.SMTPException) as x:
            journal(f"rappel {e['n']} non envoyé ({type(x).__name__})")
            continue
        faits.add(cle)
        ecrire_json(os.path.join(DATA, "etat", "rappels.json"), sorted(faits)[-2000:])
        journal(f"rappel {e['n']} ({k}) envoyé")


CLE_SURE = re.compile(r"[a-z0-9_+-][a-z0-9._+-]{0,63}@[a-z0-9-]+(\.[a-z0-9-]+)+")


def cle_client(email, id_demande):
    """Nom du fichier client : l'adresse elle-même (facile à retrouver), sinon une empreinte si elle contient
    des caractères inhabituels ; sans adresse fiable, un dossier par message."""
    if not email:
        return "sans-adresse-" + id_demande
    return email if CLE_SURE.fullmatch(email) else "h-" + hashlib.sha256(email.encode()).hexdigest()[:16]


def rattacher_tous(data=None):
    """Une adresse e-mail = un client : data/clients/<adresse>.json liste ses messages, dans l'ordre d'arrivée.
    L'id du client est celui de son premier message (statut, notes et envois du panel y sont rattachés).
    Rattrape aussi les messages arrivés avant l'index (migration) : chaque cycle relit seulement les nouveaux."""
    data = data or DATA
    dos_c, dos_d = os.path.join(data, "clients"), os.path.join(data, "demandes")
    os.makedirs(dos_c, mode=0o750, exist_ok=True)
    clients = {}
    for nom in os.listdir(dos_c):
        if nom.endswith(".json"):
            with open(os.path.join(dos_c, nom), encoding="utf-8") as f:
                clients[nom[:-5]] = json.load(f)
    deja = {i for c in clients.values() for i in c["demandes"]}
    nouveaux = []
    for nom in os.listdir(dos_d):
        if nom.endswith(".json") and nom[:-5] not in deja:
            with open(os.path.join(dos_d, nom), encoding="utf-8") as f:
                d = json.load(f)
            nouveaux.append((d.get("releve_le") or "", d["id"], d))
    for _, id_, d in sorted(nouveaux):
        email = reponse.destinataire(d)
        cle = cle_client(email, id_)
        c = clients.setdefault(cle, {"id": id_, "email": email, "cree_le": maintenant(), "demandes": []})
        c["demandes"].append(id_)
        c["maj_le"] = maintenant()
        ecrire_json(os.path.join(dos_c, cle + ".json"), c)
        if len(c["demandes"]) > 1:
            journal(f"{id_} : rattaché au client {c['id']} ({len(c['demandes'])} messages)")


def lire_etat(nom):
    try:
        with open(os.path.join(DATA, "etat", nom + ".json"), encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return []


def empreinte(email):
    """On ne garde pas les adresses bloquées en clair : seulement leur empreinte SHA-256."""
    return hashlib.sha256(email.strip().lower().encode()).hexdigest()


def _epoque(v):
    try:
        return datetime.datetime.fromisoformat(v).timestamp()
    except (TypeError, ValueError):
        return 0


def supprimer_client(cle, c, motif):
    """Efface tout le dossier : messages, pièces jointes, réponses envoyées, index. Il ne reste que les ids des
    messages (empreintes de Message-ID, pour ne jamais les réimporter). Les mails de la boîte OVH sont mis à la
    Corbeille avant (mettre_a_la_corbeille), seulement pour une suppression demandée dans le panel."""
    for i in c["demandes"]:
        if re.fullmatch(r"[0-9a-f]{16}", i):
            for p in (os.path.join(DATA, "demandes", i + ".json"), os.path.join(DATA, "demandes", i + ".json.tmp")):
                if os.path.exists(p):
                    os.remove(p)
            shutil.rmtree(os.path.join(DATA, "pieces", i), ignore_errors=True)
    faits = os.path.join(DATA, "envois")
    for n in os.listdir(faits):
        if n.startswith(c["id"] + "-"):
            os.remove(os.path.join(faits, n))
    os.remove(os.path.join(DATA, "clients", cle + ".json"))
    ecrire_json(os.path.join(DATA, "etat", "supprimes.json"), sorted(set(lire_etat("supprimes")) | set(c["demandes"])))
    journal(f"{c['id']} : dossier supprimé ({motif}, {len(c['demandes'])} message(s))")


def ids_messages(c):
    """Message-ID des mails reçus du client et des réponses / devis envoyés depuis le panel."""
    ids = []
    for i in c["demandes"]:
        try:
            with open(os.path.join(DATA, "demandes", i + ".json"), encoding="utf-8") as f:
                ids.append(json.load(f).get("message_id"))
        except (OSError, ValueError, AttributeError):
            pass
    faits = os.path.join(DATA, "envois")
    for n in os.listdir(faits):
        if n.startswith(c["id"] + "-"):
            try:
                with open(os.path.join(faits, n), encoding="utf-8") as f:
                    ids.append(json.load(f).get("message_id"))
            except (OSError, ValueError, AttributeError):
                pass
    return [i for i in ids if isinstance(i, str)]


def supprimer(imap=False):
    """1. Suppressions demandées dans le panel (« Supprimer », ou « Spam » qui bloque aussi l'adresse) : mails du
       client mis à la Corbeille de la boîte (si imap), puis dossier effacé ; boîte injoignable => retenté au
       cycle suivant (le dossier reste masqué dans le panel en attendant).
    2. Durée de conservation : dossier sans aucun échange depuis CONSERVATION_J jours => effacé."""
    dos = os.path.join(DATA, "clients")
    clients = {}
    for nom in os.listdir(dos):
        if nom.endswith(".json"):
            with open(os.path.join(dos, nom), encoding="utf-8") as f:
                c = json.load(f)
            clients[c["id"]] = (nom[:-5], c)
    bloques = set(lire_etat("bloques"))
    env = None
    for n in sorted(os.listdir(ENVOIS)) if os.path.isdir(ENVOIS) else []:
        m = SUPPR_RE.match(n)
        if not m or m[1] not in clients:
            continue
        try:
            with open(os.path.join(ENVOIS, n), encoding="utf-8") as f:
                spam = json.load(f).get("action") == "spam"
        except (OSError, ValueError, AttributeError):
            continue
        cle, c = clients.pop(m[1])
        if imap:
            try:
                env = env or lire_env(ENV)
                n_mails = mettre_a_la_corbeille(env, c.get("email"), ids_messages(c))
                journal(f"{c['id']} : {n_mails} mail(s) mis à la Corbeille de la boîte")
            except (OSError, imaplib.IMAP4.error, RuntimeError, KeyError) as e:
                journal(f"{c['id']} : mails non mis à la Corbeille ({type(e).__name__}), suppression retentée plus tard")
                continue
        if spam and c.get("email"):
            bloques.add(empreinte(c["email"]))
            ecrire_json(os.path.join(DATA, "etat", "bloques.json"), sorted(bloques))
        supprimer_client(cle, c, "spam, adresse bloquée" if spam else "à la demande")
    limite = time.time() - CONSERVATION_J * 86400
    faits = os.path.join(DATA, "envois")
    envois = os.listdir(faits)
    for cle, c in clients.values():
        dernier = max([_epoque(c.get("maj_le"))] + [os.stat(os.path.join(faits, n)).st_mtime
                                                    for n in envois if n.startswith(c["id"] + "-")])
        if dernier and dernier < limite:
            supprimer_client(cle, c, f"aucun échange depuis {CONSERVATION_J // 365} ans")


def preparer():
    for sous in ("demandes", "pieces", "etat", "envois", "clients"):
        os.makedirs(os.path.join(DATA, sous), mode=0o750, exist_ok=True)


def main():
    preparer()
    with open(os.path.join(DATA, "etat", "cycle.verrou"), "w") as v:
        try:
            fcntl.flock(v, fcntl.LOCK_EX | fcntl.LOCK_NB)  # jamais deux cycles en même temps
        except BlockingIOError:
            return journal("cycle précédent encore en cours : rien à faire")
        if "--sans-imap" not in sys.argv:
            try:
                envoyer()
            except (OSError, KeyError) as e:
                journal(f"envoi impossible : {type(e).__name__}")
            try:
                envoyer_devis()
            except (OSError, KeyError) as e:
                journal(f"envoi des devis impossible : {type(e).__name__}")
            try:
                rappels()
            except (OSError, KeyError) as e:
                journal(f"rappels impossibles : {type(e).__name__}")
            try:
                relever()
            except (OSError, imaplib.IMAP4.error, RuntimeError, KeyError) as e:
                journal(f"relève impossible : {type(e).__name__}")  # jamais le détail (pourrait contenir un secret)
        rattacher_tous()
        try:
            supprimer(imap="--sans-imap" not in sys.argv)
        except (OSError, ValueError, KeyError) as e:
            journal(f"suppression impossible : {type(e).__name__}")
        analyser_file()


if __name__ == "__main__":
    main()
