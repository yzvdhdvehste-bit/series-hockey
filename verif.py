"""Second contrôle avant les matchs (Hugo, 24/12/2026). À 8 h, les compositions et les absences ne sont souvent pas connues.

live.py appelle Verif.tour() toutes les quelques minutes. Deux moments de contrôle :
- environ 55 min avant chaque match (compositions officielles au foot, blessures en NBA et NHL) ;
- à 22 h 30 pour les matchs de la nuit, avant que Hugo se couche.

Un pari est retiré (clé "retire" = motif, dans suivi/paris/<jour>.json) quand :
- son joueur est absent, ou n'est pas titulaire au foot ;
- le match est reporté ou annulé.
Un pari retiré ne compte pas dans le bilan. Un pari d'équipe n'est pas retiré pour un absent : le message le signale.
Les cotes sont relues une fois par pari (2 requêtes OddsPapi par jour au plus, dont une gardée pour le soir). Cote tombée sous
la cote mini : le message dit de ne plus le jouer, mais le pari pris le matin reste dans le bilan à sa cote du matin.
Pas de source gratuite pour les absents en AHL et en KHL : ces paris ne sont recontrôlés que par leur cote Winamax.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import subprocess
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

import analyse_modele as AM
import tirs_joueurs
from series_hockey import get_json

HERE = Path(__file__).resolve().parent
PARIS = HERE / "suivi" / "paris"
TZ = ZoneInfo("Europe/Paris")
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
SLUG = {"Ligue 1": "soccer/fra.1", "Liga": "soccer/esp.1", "Bundesliga": "soccer/ger.1", "Serie A": "soccer/ita.1",
        "Premier League": "soccer/eng.1", "NBA": "basketball/nba"}
AVANT_MIN, DERNIER_MIN = 55, 20       # premier contrôle 55 min avant ; compo pas encore publiée : réessais jusqu'à 20 min
SOIR = (22, 30)                       # contrôle du soir (heure de Paris) pour les matchs qui commencent après 23 h 15
REQUETES_JOUR = 2
BLESSURES_ESPN = {"NBA": "basketball/nba", "NHL": "hockey/nhl"}


def _t(p: dict) -> dt.datetime:
    t = dt.datetime.fromisoformat(str(p["time_utc"]).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=dt.timezone.utc)


def _h(t: dt.datetime) -> str:
    return t.astimezone(TZ).strftime("%H:%M")


def _fr(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")


def jour_rapport(now: dt.datetime) -> dt.date:
    """Le rapport du jour J couvre les matchs de 8 h à 8 h le lendemain."""
    return (now.astimezone(TZ) - dt.timedelta(hours=8)).date()


# --------------------------------------------------------------------------- #
# Lecture des compositions et des absences
# --------------------------------------------------------------------------- #
def compo_foot(resume: dict) -> dict | None:
    """{id joueur: titulaire ?} quand les deux compositions sont publiées (11 titulaires de chaque côté), sinon None."""
    out = {}
    for r in resume.get("rosters") or []:
        J = r.get("roster") or []
        if sum(bool(p.get("starter")) for p in J) < 11:
            return None
        out.update({str(p["athlete"]["id"]): bool(p.get("starter")) for p in J if p.get("athlete")})
    return out if len(resume.get("rosters") or []) == 2 else None


def reporte(resume: dict) -> bool:
    st = ((resume.get("header") or {}).get("competitions") or [{}])[0].get("status") or {}
    return (st.get("type") or {}).get("name") in ("STATUS_POSTPONED", "STATUS_CANCELED", "STATUS_SUSPENDED", "STATUS_ABANDONED")


class Lecteur:
    """Lit chaque page une seule fois par tour."""

    def __init__(self):
        self.resumes, self.bless, self.nhl = {}, {}, None

    def resume(self, p: dict) -> dict:
        k = p["fixture_id"]
        if k not in self.resumes:
            try:
                self.resumes[k] = get_json(f"{ESPN}/{SLUG[p['league']]}/summary?event={k}")
            except Exception as ex:  # noqa: BLE001
                print(f"Contrôle : match {k} illisible ({ex})")
                self.resumes[k] = {}
        return self.resumes[k]

    def blessures(self, league: str) -> dict:
        if league not in self.bless:
            AM._INJ.pop(BLESSURES_ESPN[league], None)
            self.bless[league] = AM.blessures(BLESSURES_ESPN[league])
        return self.bless[league]

    def nhl_reporte(self, p: dict) -> bool:
        if self.nhl is None:
            try:
                j = dt.datetime.fromisoformat(p["time_utc"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date()
                self.nhl = {str(g["id"]): g for wk in get_json(f"https://api-web.nhle.com/v1/schedule/{j}").get("gameWeek", [])
                            for g in wk.get("games", [])}
            except Exception as ex:  # noqa: BLE001
                print(f"Contrôle : calendrier NHL illisible ({ex})")
                self.nhl = {}
        return (self.nhl.get(str(p["fixture_id"])) or {}).get("gameScheduleState") in ("PPD", "CNCL", "SUSP")


def controler(p: dict, L: Lecteur) -> tuple[str, str]:
    """(verdict, texte). verdict : "retire", "ok", "attente" (compo pas publiée), "alerte" (à revoir), "inconnu"."""
    lg, ck = p["league"], p.get("check") or {}
    if ck.get("type") == "combo":   # un joueur absent suffit à retirer le combiné
        V = [(controler(j, L), j["subject"]) for j in ck["jambes"]]
        for v in ("retire", "alerte", "attente", "inconnu"):
            for (w, txt), nom in V:
                if w == v:
                    return v, f"{nom} : {txt}"
        return "ok", "aucun des deux joueurs n'est sur la liste des blessés"
    joueur = ck.get("type") == "player"
    if lg in SLUG:
        r = L.resume(p)
        if reporte(r):
            return "retire", "match reporté ou annulé"
        if lg != "NBA":
            C = compo_foot(r)
            if C is None:
                return "attente", "compositions pas encore publiées"
            if joueur:
                tit = C.get(str(ck.get("player_id")))
                return ("ok", "titulaire") if tit else ("retire", "remplaçant" if tit is False else "pas dans le groupe")
            noms = {str(x["athlete"]["id"]): x["athlete"].get("displayName", "") for q in r["rosters"] for x in q.get("roster") or [] if x.get("athlete")}
            titul = {AM.norm(noms[i]) for i, t in C.items() if t}
            manque = [b["nom"] for c in ("home", "away") for b in ((p.get("fiche") or {}).get("joueurs") or {}).get(c, [])[:1]
                      if b.get("g", 0) >= 5 and AM.norm(b["nom"]) not in titul]
            return ("alerte", "sans " + " ni ".join(manque) + " au coup d'envoi") if manque else ("ok", "compositions vérifiées")
    if lg == "NHL" and L.nhl_reporte(p):
        return "retire", "match reporté ou annulé"
    if lg not in BLESSURES_ESPN:
        return "inconnu", f"pas de source gratuite pour les absents en {lg}"
    inj = L.blessures(lg)
    if not inj:
        return "inconnu", "liste des blessés indisponible"
    espn = lambda ab: AM.NHL_TO_ESPN.get(ab, ab) if lg == "NHL" else ab
    if joueur:
        st = AM.statut_joueur(inj, espn(p.get("team") or ck.get("team")), ck.get("name") or p["subject"])
        if AM.absent(st) or (st and "doubt" in st.lower()):
            return "retire", f"joueur absent ({st})"
        return ("alerte", f"joueur incertain ({st})") if st else ("ok", "pas sur la liste des blessés")
    avant = {AM.norm(x.rsplit(" (", 1)[0]) for c in ("home", "away") for x in (((p.get("fiche") or {}).get("absents") or {}).get(c) or [])
             if AM.absent(x.rsplit(" (", 1)[-1])}
    cles = {AM.norm(b["nom"]) for c in ("home", "away") for b in ((p.get("fiche") or {}).get("cles") or {}).get(c, [])}
    neufs = [full for ab in (p["home"], p["away"]) for n, full, st in inj.get(espn(ab), []) if AM.absent(st) and n not in avant and n in cles]
    return ("alerte", "forfait depuis ce matin : " + ", ".join(neufs)) if neufs else ("ok", "pas de nouveau forfait important")


# --------------------------------------------------------------------------- #
# Contrôle périodique
# --------------------------------------------------------------------------- #
class Verif:
    def __init__(self, envoyer, git: bool = False, essai: bool = False):
        """envoyer(texte, silencieux) : envoi Telegram."""
        self.envoyer, self.git, self.essai = envoyer, git, essai
        self.dernier = 0.0
        self.tire = 0.0

    def charger(self, now: dt.datetime) -> tuple[Path, dict | None]:
        f = PARIS / f"{jour_rapport(now).isoformat()}.json"
        if not f.exists() and self.git and now.timestamp() - self.tire > 600:   # rapport du jour envoyé pendant qu'on tournait
            self.tire = now.timestamp()
            subprocess.run(["git", "pull", "--rebase", "--autostash", "-q"], cwd=HERE, check=False, capture_output=True, timeout=120)
        return f, json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

    @staticmethod
    def suivis(data: dict) -> list:
        """Paris encore en jeu qu'on sait contrôler (en AHL et KHL : seulement par la cote Winamax)."""
        return [p for p in data["paris"] if p.get("statut_conseil") != "info" and not p.get("retire") and p.get("time_utc")
                and (p["league"] in SLUG or p["league"] in BLESSURES_ESPN or p.get("cote_winamax"))]

    def a_controler(self, data: dict, now: dt.datetime) -> tuple[list, bool]:
        """Paris à contrôler maintenant, et True si c'est le contrôle du soir."""
        P = [p for p in self.suivis(data) if _t(p) > now]
        proches = [p for p in P if (_t(p) - now).total_seconds() <= AVANT_MIN * 60 and p.get("controle") != "final"]
        if proches:
            # les matchs qui démarrent dans le même quart d'heure passent ensemble : un seul message
            return [p for p in P if p.get("controle") != "final" and (_t(p) - now).total_seconds() <= (AVANT_MIN + 15) * 60], False
        loc = now.astimezone(TZ)
        if (loc.hour, loc.minute) >= SOIR and not data.get("controle_soir"):
            return [p for p in P if (_t(p) - now).total_seconds() > 45 * 60], True
        return [], False

    def prochain(self, now: dt.datetime) -> dt.datetime | None:
        """Heure du prochain contrôle à faire (live.py ne doit pas s'arrêter avant)."""
        _, data = self.charger(now)
        if not data:
            return None
        T = [max(now, _t(p) - dt.timedelta(minutes=AVANT_MIN)) for p in self.suivis(data) if _t(p) > now and p.get("controle") != "final"]
        h = tirs_joueurs.heure_suivante(data, TZ)
        T += [max(now, h)] if h else []
        return min(T) if T else None

    def relire_cotes(self, paris: list, data: dict, day: dt.date):
        """Une requête Winamax pour les paris donnés, si le quota le permet. Pose "cote_relue"."""
        import carnet
        import cotes_winamax as C
        P = [p for p in paris if p.get("cote_winamax") and p.get("bookmaker") != "bet365" and not p.get("cote_relue") and p["league"] in C.TOURNAMENTS]
        nuit = any(q.get("cote_winamax") and q.get("bookmaker") != "bet365" and q not in paris and _t(q).astimezone(TZ).date() > day for q in self.suivis(data))
        permis = REQUETES_JOUR - (1 if nuit and not data.get("controle_soir") else 0)   # une relecture gardée pour le soir
        if not P or not C._key() or int(data.get("requetes_controle") or 0) >= permis or not C.quota_ok(day):
            return
        ligues = sorted({p["league"] for p in P})[:5]
        F = [{"league": p["league"], "market": p["market"], "subject": p["subject"], "team": p.get("team"), "detail": p["detail"],
              "check": p.get("check"), "player_id": p.get("player_id"), "_p": p,
              "fixture": {"id": p["fixture_id"], "home": p["home"], "away": p["away"], "time_utc": p["time_utc"],
                          "home_name": p.get("home_name"), "away_name": p.get("away_name")}} for p in P if p["league"] in ligues]
        n0 = C.STATS["requests"]
        C.ajouter_cotes(F)
        n = C.STATS["requests"] - n0
        C.STATS["requests"] = n0   # comptées dans le fichier du jour, pas deux fois
        data["requetes_controle"] = int(data.get("requetes_controle") or 0) + n
        if not self.essai:
            carnet.compter_requetes(day, n)
        for f in F:
            if f.get("cote"):
                p = f["_p"]
                p["cote_relue"] = p["cote_cloture"] = f["cote"]
                p["clv"] = round(p["cote_winamax"] / f["cote"] - 1, 4)

    def tour(self, now: dt.datetime | None = None, force: bool = False) -> str | None:
        """À appeler souvent : ne fait rien plus d'une fois toutes les 5 minutes. Retourne le message envoyé."""
        now = now or dt.datetime.now(dt.timezone.utc)
        if not force and now.timestamp() - self.dernier < 300:
            return None
        self.dernier = now.timestamp()
        f, data = self.charger(now)
        if not data:
            return None
        try:
            self.tirs(f, data, now)
        except Exception as ex:  # noqa: BLE001
            print(f"Tirs cadrés : lecture ratée {ex!r}")
        P, soir = self.a_controler(data, now)
        if not P:
            return None
        L, R = Lecteur(), defaultdict(list)
        self.relire_cotes(P, data, dt.date.fromisoformat(data["date"]))
        hm = now.strftime("%Y-%m-%dT%H:%MZ")
        for p in P:
            v, txt = controler(p, L)
            fini = v != "attente" or (_t(p) - now).total_seconds() <= DERNIER_MIN * 60
            c, mini = p.get("cote_relue"), p.get("cote_mini")
            if v != "retire" and c and mini and c < mini and not p.get("cote_tombee"):
                v, txt, p["cote_tombee"] = "baisse", f"{_fr(p['cote_winamax'])} ce matin, {_fr(c)} maintenant, il fallait au moins {_fr(mini)}", True
            p["verifie"] = hm
            if v == "retire":
                p["retire"] = txt
            if not soir and fini:
                p["controle"] = "final"
            if v == "alerte" and p.get("alerte") == txt:
                v = "ok"   # déjà signalé
            elif v == "alerte":
                p["alerte"] = txt
            if v == "attente" and not soir and p.get("controle") != "final":
                continue   # on réessaie dans 5 minutes, sans message
            if p.get("partie") == "large" and v != "retire":
                continue   # « tous les paris » : seulement les absents, pour ne pas noyer les messages
            R[v].append((p, txt))
        if soir:
            data["controle_soir"] = hm
        msg = self.message(R, now, soir)
        if not self.essai:
            f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        nuit = now.astimezone(TZ).hour < 8
        if msg and (not nuit or R["retire"] or R["alerte"] or R["baisse"]):   # la nuit, seulement si quelque chose change
            self.envoyer(msg, nuit)
        else:
            msg = None
        if self.git:
            from live import git_push
            git_push()
        return msg

    def tirs(self, f: Path, data: dict, now: dt.datetime):
        """Tirs cadrés NHL : cotes lues vers 10 h 40, quand bet365 a ouvert le marché."""
        h = tirs_joueurs.heure_suivante(data, TZ)
        if not h or now < h:
            return
        msg = tirs_joueurs.lecture(data, now, TZ, self.essai)
        if not self.essai:
            f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        if msg:
            self.envoyer(msg, False)
        if self.git:
            from live import git_push
            git_push()

    @staticmethod
    def message(R: dict, now: dt.datetime, soir: bool) -> str | None:
        if not any(R.values()):
            return None
        L = [f"🔎 Second contrôle, {_h(now)}" + (" (matchs de la nuit)" if soir else "")]

        def bloc(cle, titre, avec_motif=True):
            if not R[cle]:
                return
            L.extend(["", titre])
            for p, txt in sorted(R[cle], key=lambda x: x[0]["time_utc"]):
                cote = ""
                if cle in ("ok", "alerte", "inconnu") and p.get("cote_mini"):
                    cote = (f" · cote {_fr(p['cote_relue'])}" if p.get("cote_relue") else "") + f" · joue à {_fr(p['cote_mini'])} ou plus"
                L.append(f"• {_h(_t(p))} {p['detail']}{' (MONTANTE)' if p.get('montante') else ''}" + (f" : {txt}" if avec_motif else "") + cote)
        bloc("retire", "❌ NE JOUE PAS")
        bloc("baisse", "⬇️ COTE TOMBÉE : pas encore joué ? Laisse passer. Déjà joué ce matin ? Garde-le, c'est bon signe")
        bloc("alerte", "⚠️ À REVOIR")
        bloc("ok", "✅ TOUJOURS BON")
        bloc("attente", "⏳ COMPO PAS PUBLIÉE")
        bloc("inconnu", "❔ PAS VÉRIFIABLE")
        return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description="Essai : contrôle les paris d'un fichier, sans rien envoyer ni enregistrer")
    ap.add_argument("--quand", help="heure simulée AAAA-MM-JJTHH:MMZ")
    a = ap.parse_args()
    now = dt.datetime.fromisoformat(a.quand.replace("Z", "+00:00")) if a.quand else dt.datetime.now(dt.timezone.utc)
    V = Verif(lambda t, s: print(t), essai=True)
    print(V.tour(now, force=True) or "Rien à contrôler maintenant.")


if __name__ == "__main__":
    main()
