"""Onglet Calendrier du panel (mêlé à la classe Panel) : événements, mails de rendez-vous, flux .ics privé.

Règles :
  - toutes les routes sont derrière la session du panel (et donc le jeton CSRF sur chaque POST), sauf le flux .ics,
    protégé par un jeton aléatoire de 256 bits dont seule l'empreinte HMAC est en base (régénérable = révocable) ;
  - un mail au client n'est JAMAIS envoyé sans clic de l'administrateur sur « Envoyer » dans l'aperçu ; aucun agent
    IA n'a accès au calendrier (le panel n'expose rien à la passerelle LLM ni à l'agent comptable) ;
  - comme le devis, le mail est construit ici puis déposé dans la boîte d'envoi ; l'ingestion le contrôle
    (destinataire recalculé = adresse du client, pièce jointe text/calendar) et l'envoie ;
  - le journal d'audit ne reçoit que des numéros d'événement et des types, jamais de nom, d'adresse ni de note.
"""
import datetime
import hmac
import json
import os
import re
import secrets
import time
import urllib.parse

from huisadmin import agenda, base, devis_pdf, dossiers, fiche, mail_devis, reponse

JETON_RE = r"([A-Za-z0-9_-]{43})"
RELANCE_J = 7
FLUX_PASSE_J = 60
SEMAINE = datetime.timedelta(days=7)

ROUTES = [
    ("GET", r"/calendrier", "calendrier", True),
    ("GET", r"/calendrier/nouveau", "evenement_nouveau", True),
    ("POST", r"/calendrier/nouveau", "evenement_creer", True),
    ("POST", r"/calendrier/deplacer", "evenement_deplacer", True),
    ("POST", r"/calendrier/jeton", "agenda_jeton", True),
    ("GET", r"/calendrier/evenement/([0-9]{1,9})", "evenement_fiche", True),
    ("GET", r"/calendrier/evenement/([0-9]{1,9})/modifier", "evenement_formulaire", True),
    ("POST", r"/calendrier/evenement/([0-9]{1,9})/modifier", "evenement_modifier", True),
    ("POST", r"/calendrier/evenement/([0-9]{1,9})/annuler", "evenement_annuler", True),
    ("POST", r"/calendrier/evenement/([0-9]{1,9})/mail/envoyer", "rdv_mail_envoyer", True),
    ("POST", r"/calendrier/evenement/([0-9]{1,9})/mail/ignorer", "rdv_mail_ignorer", True),
    ("GET", r"/agenda/" + JETON_RE + r"\.ics", "agenda_flux", False),
]


def maintenant_utc():
    return datetime.datetime.now(agenda.UTC)


class Calendrier:
    # --- outils ----------------------------------------------------------------------------------------------------

    def _ev(self, n):
        ev = base.evenement(self.con, int(n))
        if not ev:
            raise self.erreur("404 Not Found", "Événement introuvable.")
        return ev

    def _q(self, ctx):
        return {k: v[0] for k, v in urllib.parse.parse_qs(ctx["environ"].get("QUERY_STRING", "")).items()}

    def _champs(self, ctx):
        return {k: (ctx["form"].get(k) or [""])[0] for k in
                ("type", "statut", "client_id", "titre", "debut", "fin", "lieu", "notes", "devis_ref")}

    def _client_infos(self, cid):
        """(fiche, adresse e-mail du client ou None) ; None si le dossier a disparu."""
        try:
            c, ds = self.client(cid)
        except Exception:
            return None, None
        return fiche.dossier(c, ds, base.decision(self.con, cid)), reponse.destinataire(ds[0])

    def _nom(self, f):
        return ((f or {}).get("expediteur") or {}).get("nom") or (f or {}).get("email")

    def _entreprise(self):
        e = devis_pdf.charger_entreprise()
        return {**e, "signataire": mail_devis.signataire(e)}

    def _auditer(self, ctx, action, ev, detail=None):
        base.auditer(self.con, action, ctx["session"]["login"], ctx["ip"], ev["client_id"] if ev else None,
                     json.dumps({"evenement": ev["n"] if ev else None, **(detail or {})}))

    def publier_agenda(self):
        """Prochains événements, pour les rappels envoyés par l'ingestion (seul compte qui a le réseau) :
        <envois>/agenda.json. Titre, type, heures, lieu ; ni notes ni coordonnées."""
        if not self.envois:
            return
        t = maintenant_utc()
        evs = [{"n": e["n"], "type": e["type"], "titre": e["titre"], "debut": e["debut"], "fin": e["fin"],
                "lieu": e["lieu"]}
               for e in base.evenements(self.con, agenda.iso(t - datetime.timedelta(days=1)),
                                        agenda.iso(t + datetime.timedelta(days=40)))
               if e["statut"] in ("prevu", "confirme")]
        tmp = os.path.join(self.envois, ".agenda.json")
        with open(os.open(tmp, os.O_CREAT | os.O_TRUNC | os.O_WRONLY, 0o640), "w", encoding="utf-8") as fd:
            json.dump({"genere_le": agenda.iso(t), "evenements": evs}, fd, ensure_ascii=False)
        os.replace(tmp, os.path.join(self.envois, "agenda.json"))

    # --- pages ------------------------------------------------------------------------------------------------------

    def calendrier(self, ctx, url_flux=None):
        self.synchroniser_rdv()
        t = maintenant_utc()
        evs = base.evenements(self.con, agenda.iso(t - datetime.timedelta(days=400)),
                              agenda.iso(t + datetime.timedelta(days=730)))
        donnees = [{"id": e["n"], "title": e["titre"], "start": agenda.paris(e["debut"]).strftime("%Y-%m-%dT%H:%M:%S"),
                    "end": agenda.paris(e["fin"]).strftime("%Y-%m-%dT%H:%M:%S"), "type": e["type"],
                    "statut": e["statut"], "url": f"/calendrier/evenement/{e['n']}"} for e in evs]
        jeton = self.con.execute("SELECT cree FROM agenda_jeton").fetchone()
        return self.page("calendrier.html", s=ctx["session"], donnees=donnees, types=agenda.TYPES,
                         maintenant=t.astimezone(agenda.PARIS).strftime("%Y-%m-%dT%H:%M:%S"),
                         jeton_cree=jeton["cree"] if jeton else None, url_flux=url_flux)

    def resume_agenda(self):
        """Accueil : événements des 7 prochains jours, relances en retard, relances proposées à J+7 d'un devis."""
        self.synchroniser_rdv()
        t = maintenant_utc()
        auj = t.astimezone(agenda.PARIS).replace(hour=0, minute=0, second=0, microsecond=0)
        semaine = [e for e in base.evenements(self.con, agenda.iso(auj), agenda.iso(auj + SEMAINE))
                   if e["statut"] != "annule"]
        retard = self.con.execute("SELECT * FROM evenements WHERE type='relance' AND statut IN ('prevu', 'confirme') "
                                  "AND debut<? ORDER BY debut", (agenda.iso(t),)).fetchall()
        relances = {e["client_id"]: e["debut"] for e in self.con.execute(
            "SELECT client_id, MAX(debut) debut FROM evenements WHERE type='relance' GROUP BY client_id")}
        propositions, decs = [], base.decisions(self.con)
        for m in self.con.execute("SELECT id, reference, MAX(envoye_le) envoye_le FROM mails_devis "
                                  "WHERE etat='envoye' AND envoye_le IS NOT NULL GROUP BY id"):
            jour = datetime.date.fromisoformat(m["envoye_le"][:10])
            if decs.get(m["id"], {}).get("statut") != "devis_envoye" or relances.get(m["id"], "") >= jour.isoformat():
                continue
            f, _ = self._client_infos(m["id"])
            if f:
                propositions.append({"client": m["id"], "nom": self._nom(f), "reference": m["reference"],
                                     "jour": (jour + datetime.timedelta(days=RELANCE_J)).isoformat()})
        return {"semaine": semaine, "retard": retard, "propositions": propositions}

    def evenement_nouveau(self, ctx, champs=None, message=None):
        q = self._q(ctx)
        if champs is None:
            cid = q.get("client") if re.fullmatch(r"[0-9a-f]{16}", q.get("client", "")) else None
            f, _ = self._client_infos(cid) if cid else (None, None)
            type_ = q.get("type") if q.get("type") in agenda.TYPES else "rdv_devis"
            debut = q.get("debut") if agenda.SAISIE_RE.match(q.get("debut", "")) else None
            if not debut:
                d = (maintenant_utc().astimezone(agenda.PARIS) + datetime.timedelta(days=1)).replace(hour=9, minute=0)
                debut = d.strftime("%Y-%m-%dT%H:%M")
            fin = q.get("fin") if agenda.SAISIE_RE.match(q.get("fin", "")) else (
                datetime.datetime.fromisoformat(debut) + datetime.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
            ref = (base.devis_pdfs(self.con, cid) or [{}])[0].get("reference") if cid else None
            champs = {"type": type_, "statut": "prevu", "client_id": cid if f else "", "debut": debut, "fin": fin,
                      "lieu": (f or {}).get("adresse") or "", "notes": "", "devis_ref": ref or "",
                      "titre": f"{agenda.TYPES[type_]} : {self._nom(f)}" if f else ""}
        return self.page("evenement_form.html", "422 Unprocessable Content" if message else "200 OK",
                         s=ctx["session"], v=champs, ev=None, message=message, **self._listes())

    def _listes(self):
        return {"types": agenda.TYPES, "statuts": agenda.STATUTS,
                "clients": [(f["id"], self._nom(f) or f["id"]) for f in self.tous()]}

    def evenement_creer(self, ctx):
        champs = self._champs(ctx)
        try:
            v = agenda.valider(champs, {f["id"] for f in self.tous()})
        except agenda.ErreurSaisie as e:
            return self.evenement_nouveau(ctx, champs, str(e))
        t, login = time.time(), ctx["session"]["login"]
        propose = "creation" if v["client_id"] and v["type"] not in agenda.SANS_MAIL and v["statut"] != "annule" else None
        n = self.con.execute(
            "INSERT INTO evenements(client_id, type, titre, debut, fin, lieu, statut, notes, devis_ref, mail_propose, "
            "cree, maj, par) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (v["client_id"], v["type"], v["titre"], v["debut"], v["fin"], v["lieu"], v["statut"], v["notes"],
             v["devis_ref"], propose, t, t, login)).lastrowid
        ev = base.evenement(self.con, n)
        self._auditer(ctx, "evenement_cree", ev, {"type": v["type"], "debut": v["debut"]})
        self.publier_agenda()
        return self.rediriger(f"/calendrier/evenement/{n}")

    def evenement_fiche(self, ctx, n, message=None, objet=None, texte=None):
        self.synchroniser_rdv()
        ev = self._ev(n)
        f, dest = self._client_infos(ev["client_id"]) if ev["client_id"] else (None, None)
        apercu = None
        if ev["mail_propose"] and f:
            try:
                e = self._entreprise()
                apercu = {"nature": ev["mail_propose"], "destinataire": dest, "expediteur": e["email"],
                          "objet": objet or agenda.objet_defaut(ev, ev["mail_propose"]),
                          "texte": texte or agenda.texte_defaut(ev, ev["mail_propose"],
                                                                (f.get("expediteur") or {}).get("nom") or "", e)}
            except devis_pdf.ErreurDevis as x:
                message = message or f"Aperçu du mail impossible : {x}"
        return self.page("evenement.html", "422 Unprocessable Content" if message else "200 OK", s=ctx["session"],
                         ev=ev, f=f, message=message, apercu=apercu, mode_envoi=self.mode_envoi(),
                         conflits=[] if ev["statut"] == "annule" else base.conflits(self.con, ev["debut"], ev["fin"], ev["n"]),
                         types=agenda.TYPES, statuts=agenda.STATUTS, quand=agenda.date_longue(ev["debut"]),
                         fin=agenda.paris(ev["fin"]), duree=agenda.duree(ev["debut"], ev["fin"]),
                         maps="https://www.google.com/maps/search/?api=1&query=" + urllib.parse.quote(ev["lieu"])
                         if ev["lieu"] else None)

    def evenement_formulaire(self, ctx, n, champs=None, message=None):
        ev = self._ev(n)
        v = champs or {**dict(ev), "debut": agenda.saisie(ev["debut"]), "fin": agenda.saisie(ev["fin"]),
                       "client_id": ev["client_id"] or "", "devis_ref": ev["devis_ref"] or ""}
        return self.page("evenement_form.html", "422 Unprocessable Content" if message else "200 OK",
                         s=ctx["session"], v=v, ev=ev, message=message, **self._listes())

    def _mettre_a_jour(self, ctx, ev, v):
        """Enregistre et décide du mail à proposer : mise à jour (horaire ou lieu changé) ou annulation, si le client
        avait été prévenu ; sinon la confirmation reste à proposer. Le numéro de séquence du .ics suit chaque changement."""
        change = (v["debut"], v["fin"], v["lieu"]) != (ev["debut"], ev["fin"], ev["lieu"])
        annule = v["statut"] == "annule" and ev["statut"] != "annule"
        propose = ev["mail_propose"]
        if annule:
            propose = "annulation" if ev["mail_envoye"] else None
        elif change and v["statut"] != "annule":
            propose = "maj" if ev["mail_envoye"] else "creation"
        if not v["client_id"] or v["type"] in agenda.SANS_MAIL:
            propose = None
        seq = ev["sequence"] + (1 if change or annule else 0)
        self.con.execute("UPDATE evenements SET client_id=?, type=?, titre=?, debut=?, fin=?, lieu=?, statut=?, notes=?, "
                         "devis_ref=?, sequence=?, mail_propose=?, maj=?, par=? WHERE n=?",
                         (v["client_id"], v["type"], v["titre"], v["debut"], v["fin"], v["lieu"], v["statut"], v["notes"],
                          v["devis_ref"], seq, propose, time.time(), ctx["session"]["login"], ev["n"]))
        self._auditer(ctx, "evenement_annule" if annule else "evenement_modifie", ev,
                      {"debut": v["debut"], "fin": v["fin"], "statut": v["statut"], "sequence": seq})
        self.publier_agenda()
        return self.rediriger(f"/calendrier/evenement/{ev['n']}")

    def evenement_modifier(self, ctx, n):
        ev, champs = self._ev(n), self._champs(ctx)
        connus = {f["id"] for f in self.tous()} | ({ev["client_id"]} if ev["client_id"] else set())
        try:
            v = agenda.valider(champs, connus)
        except agenda.ErreurSaisie as e:
            return self.evenement_formulaire(ctx, n, champs, str(e))
        return self._mettre_a_jour(ctx, ev, v)

    def evenement_deplacer(self, ctx):
        """Glisser-déposer ou redimensionnement dans le calendrier : seul le créneau change."""
        n = (ctx["form"].get("n") or [""])[0]
        if not re.fullmatch(r"[0-9]{1,9}", n):
            raise self.erreur("400 Bad Request", "Événement inconnu.")
        ev = self._ev(n)
        champs = {**dict(ev), "debut": (ctx["form"].get("debut") or [""])[0], "fin": (ctx["form"].get("fin") or [""])[0]}
        try:
            v = agenda.valider(champs, {ev["client_id"]} if ev["client_id"] else set())
        except agenda.ErreurSaisie as e:
            return self.evenement_fiche(ctx, n, f"Déplacement refusé : {e}")
        return self._mettre_a_jour(ctx, ev, v)

    def evenement_annuler(self, ctx, n):
        ev = self._ev(n)
        return self._mettre_a_jour(ctx, ev, {**dict(ev), "statut": "annule"})

    # --- mails au client --------------------------------------------------------------------------------------------

    def rdv_mail_ignorer(self, ctx, n):
        """« Ne pas prévenir le client » : la proposition disparaît, rien n'est envoyé."""
        ev = self._ev(n)
        self.con.execute("UPDATE evenements SET mail_propose=NULL WHERE n=?", (ev["n"],))
        self._auditer(ctx, "rdv_mail_ignore", ev, {"nature": ev["mail_propose"]})
        return self.rediriger(f"/calendrier/evenement/{ev['n']}")

    def rdv_mail_envoyer(self, ctx, n):
        """Après clic sur « Envoyer » dans l'aperçu. Destinataire : l'adresse du client (recalculée par l'ingestion)."""
        ev = self._ev(n)
        form = ctx["form"]
        nature = (form.get("nature") or [""])[0]
        objet, texte = (form.get("objet") or [""])[0], (form.get("texte") or [""])[0]
        if not ev["mail_propose"] or nature != ev["mail_propose"]:
            return self.evenement_fiche(ctx, n, "Aucun mail à envoyer pour cet événement (déjà envoyé ou ignoré ?).")
        if ev["mail_etat"] == "en_cours":
            return self.evenement_fiche(ctx, n, "Un mail est déjà en cours d'envoi pour cet événement.", objet, texte)
        mode = self.mode_envoi()
        if not mode:
            return self.evenement_fiche(ctx, n, "Envoi direct désactivé (ENVOI_MAIL_ACTIF=false) : rien n'est parti.",
                                        objet, texte)
        f, dest = self._client_infos(ev["client_id"])
        if not f:
            return self.evenement_fiche(ctx, n, "Dossier client introuvable : envoi impossible.")
        if not mail_devis.adresse_valide(dest):
            return self.evenement_fiche(ctx, n, "Ce client n'a pas d'adresse e-mail fiable dans son dossier : envoi "
                                                "bloqué. Prévenez-le par téléphone.", objet, texte)
        try:
            e = self._entreprise()
            ics = agenda.ics_client(ev, nature, e)
            eml = mail_devis.construire(objet, texte, None, f"rendez-vous-{ev['n']}.ics", dest, e["email"],
                                        e.get("nom_commercial") or "Huis", ics=ics)
        except (mail_devis.ErreurMail, devis_pdf.ErreurDevis) as x:
            return self.evenement_fiche(ctx, n, f"Mail non envoyé : {x}", objet, texte)
        msg_id = re.search(rb"^Message-ID: (<[^>\r\n]+>)", eml, re.M | re.I)[1].decode()
        sha, login, cid = dossiers.sha256(eml), ctx["session"]["login"], ev["client_id"]
        if mode == "simulation":
            quand = datetime.datetime.now().astimezone().isoformat(timespec="seconds")
            self._archiver_rdv(ev, nature, eml, {"mode": "simulation", "envoye_le": quand, "destinataire": dest,
                                                 "objet": objet, "message_id": msg_id, "eml_sha256": sha,
                                                 "note": "SIMULATION : aucun serveur contacté, le client n'a rien reçu."}, f)
            self.con.execute("UPDATE evenements SET mail_propose=NULL, mail_etat='envoye', mail_nature=?, mail_envoye=1, "
                             "mail_envoye_le=?, mail_message_id=?, mail_eml_sha256=?, mail_erreur=NULL WHERE n=?",
                             (nature, quand, msg_id, sha, ev["n"]))
        else:
            nom = f"{cid}-{int(time.time())}-rdv.eml"
            tmp = os.path.join(self.envois, "." + nom)
            try:
                with open(os.open(tmp, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o640), "wb") as fd:
                    fd.write(eml)
                os.link(tmp, os.path.join(self.envois, nom))  # échoue si le nom existe : jamais d'écrasement
            except OSError:
                return self.evenement_fiche(ctx, n, "Envoi non effectué (un autre envoi part à la même seconde, ou "
                                                    "erreur d'écriture) : réessayez.", objet, texte)
            finally:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            self.con.execute("UPDATE evenements SET mail_propose=NULL, mail_etat='en_cours', mail_nature=?, "
                             "mail_fichier=?, mail_message_id=?, mail_eml_sha256=?, mail_erreur=NULL WHERE n=?",
                             (nature, nom, msg_id, sha, ev["n"]))
            if self.releve:  # passage immédiat de l'ingestion
                with open(self.releve, "w") as fd:
                    fd.write(time.strftime("%F %T\n"))
        self._auditer(ctx, "rdv_mail_envoye" if mode == "simulation" else "rdv_mail_depose", ev,
                      {"nature": nature, "mode": mode, "message_id": msg_id, "eml_sha256": sha})
        return self.rediriger(f"/calendrier/evenement/{ev['n']}")

    def _archiver_rdv(self, ev, nature, eml, meta, f):
        """Copie du mail tel que parti (.ics compris) dans le dossier du client, catégorie « mails »."""
        if self.dossiers:
            self._archiver_mail(ev["client_id"], f"RDV-{ev['n']}-{nature}", eml,
                                {**meta, "evenement": ev["n"], "nature": nature}, self._nom(f))

    def synchroniser_rdv(self):
        """Mails confiés à l'ingestion : lit leur résultat, archive le mail envoyé, ou repropose l'envoi en cas d'échec
        (l'événement est toujours conservé ; jamais de nouvelle tentative automatique)."""
        for ev in self.con.execute("SELECT * FROM evenements WHERE mail_etat='en_cours'").fetchall():
            res = self._lire("envois", ev["mail_fichier"] + ".json")
            if not res:
                continue
            ok = res.get("statut") == "envoye" and res.get("eml_sha256") == ev["mail_eml_sha256"]
            cur = self.con.execute(
                "UPDATE evenements SET mail_etat=?, mail_erreur=?, mail_envoye=mail_envoye OR ?, "
                "mail_envoye_le=COALESCE(?, mail_envoye_le), mail_propose=? WHERE n=? AND mail_etat='en_cours'",
                ("envoye" if ok else "echec", None if ok else str(res.get("erreur") or "échec")[:200], ok,
                 res.get("envoye_le") if ok else None, None if ok else ev["mail_nature"], ev["n"]))
            if cur.rowcount != 1:
                continue
            if ok:
                try:
                    with open(os.path.join(self.envois, ev["mail_fichier"]), "rb") as fd:
                        eml = fd.read()
                    f, _ = self._client_infos(ev["client_id"])
                    self._archiver_rdv(ev, ev["mail_nature"], eml if dossiers.sha256(eml) == ev["mail_eml_sha256"] else None,
                                       {"mode": "smtp", "envoye_le": res.get("envoye_le"), "destinataire": res.get("destinataire"),
                                        "message_id": ev["mail_message_id"], "eml_sha256": ev["mail_eml_sha256"]}, f)
                except (OSError, ValueError, TypeError) as e:
                    print(time.strftime("%F %T"), "archive mail rdv", ev["n"], type(e).__name__, flush=True)
            base.auditer(self.con, "rdv_mail_envoye" if ok else "rdv_mail_echec", "ingestion", None, ev["client_id"],
                         json.dumps({"evenement": ev["n"], "nature": ev["mail_nature"], "erreur": res.get("erreur")},
                                    ensure_ascii=False))

    # --- flux .ics privé ----------------------------------------------------------------------------------------------

    def agenda_jeton(self, ctx):
        """Nouveau jeton (l'ancien cesse aussitôt de fonctionner). L'adresse n'est affichée qu'une fois."""
        jeton = secrets.token_urlsafe(32)
        self.con.execute("INSERT OR REPLACE INTO agenda_jeton(un, hmac, cree) VALUES (1, ?, ?)",
                         (self._hmac("agenda:" + jeton), time.time()))
        base.auditer(self.con, "agenda_jeton_regenere", ctx["session"]["login"], ctx["ip"])
        return self.calendrier(ctx, url_flux=f"{self.origine}/agenda/{jeton}.ics")

    def agenda_flux(self, ctx, jeton):
        r = self.con.execute("SELECT hmac FROM agenda_jeton").fetchone()
        if not r or not hmac.compare_digest(r["hmac"], self._hmac("agenda:" + jeton)):
            raise self.erreur("404 Not Found", "Page introuvable.")
        t = maintenant_utc()
        evs = base.evenements(self.con, agenda.iso(t - datetime.timedelta(days=FLUX_PASSE_J)), "9999")
        return "200 OK", [("Content-Type", "text/calendar; charset=utf-8"),
                          ("Content-Disposition", 'inline; filename="huis.ics"')], agenda.flux(evs).encode()
