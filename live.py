"""
Alertes de paris LIVE sur Telegram (sans IA : zéro token).

Le script tourne en boucle pendant les créneaux de matchs (GitHub Actions, workflow live.yml) :
toutes les ~30 s il lit le score et les stats en direct de TOUS les matchs en cours, et envoie
une alerte Telegram quand une équipe domine mais est menée ou à égalité, ou quand son profil
de la saison (remontadas) suggère qu'elle va marquer / gagner.

Sources live (gratuites, sans clé)
  Foot   : site.api.espn.com soccer/<compétition>/scoreboard, seulement LIVE_FOOT (les 5
           grands championnats) : score, buts, rouges, tirs, cadrés, possession, corners
  NHL    : api-web.nhle.com/v1/score/now (score, tirs au but, buts)
  NBA    : site.api.espn.com basketball/nba/scoreboard (score par quart-temps)
  AHL    : HockeyTech (score, tirs, buts)
  KHL    : pas de stats live gratuites et fiables, donc pas d'alertes.

Marchés (Hugo, 24/12/2026)
  Foot   : les deux équipes marquent, gagnant ou nul, remboursé si nul, plus de 1,5 but en 1re mi-temps
  Hockey : équipe qui domine et va marquer (jamais le nombre de buts du match)
  NBA    : gagnant

Cotes : Hugo répond à l'alerte sur Telegram avec la cote (« 2,10 ») ou « non » s'il ne joue pas.
Sans réponse, l'alerte compte quand même dans le bilan, avec la cote minimale estimée.

Suivi (CRM) : suivi/live/alertes.json. Chaque alerte est réglée à la fin du match par ce script ;
suivi.py et rapport_or.py l'ajoutent au rapport de midi (rubrique Live + bilan global).

Usage
  python live.py                 boucle (durée max : --minutes, défaut 345)
  python live.py --une-passe     une seule lecture, affiche l'état des matchs en cours (debug)
  python live.py --test          envoie une alerte de test sur Telegram (n'enregistre rien)
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path
from statistics import NormalDist
from zoneinfo import ZoneInfo

import alertes_perso

HERE = Path(__file__).resolve().parent
LIVE_DIR = HERE / "suivi" / "live"
ALERTES = LIVE_DIR / "alertes.json"
ETAT = LIVE_DIR / "etat.json"
CACHE = HERE / "cache" / "live"
TZ = ZoneInfo("Europe/Paris")
UA = {"User-Agent": "Mozilla/5.0 (series-hockey live)"}
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
NHL = "https://api-web.nhle.com/v1"

# Seuils (anti-spam et déclencheurs). Modifiables ici.
CFG = {
    "intervalle_s": 30,          # une lecture toutes les 30 s
    "max_par_match": 2,          # 2 alertes au plus par match
    "ecart_min_jeu": 15,         # 15 min de jeu au moins entre 2 alertes d'un même match
    "max_par_jour": 40,          # garde-fou global
    "confirmations": 2,          # la situation doit tenir 2 lectures de suite (évite les stats erronées)
    "attente_sortie_min": 25,    # la boucle s'arrête s'il n'y a ni match en cours ni match dans 25 min
    # foot
    "foot_minute": (20, 82),
    "foot_tirs_ecart": 6, "foot_cadres_ecart": 2, "foot_possession": 55,
    "foot_recent_min": 15, "foot_recent_tirs": 4,
    # NHL
    "nhl_min": (25, 56),         # minutes de jeu écoulées (2e et 3e période)
    "nhl_tirs_ecart": 8, "nhl_recent_min": 10, "nhl_recent_tirs": 5,
    # NBA
    "nba_retard": (3, 10), "nba_fav_proba": 0.62,
    # foot, +1,5 but en 1re mi-temps
    "mt_minute": (12, 32), "mt_cadres_90": 10, "mt_tirs_90": 26,
    # marchés perdants aux vraies cotes sur les saisons passées : plus d'alerte (Hugo, 24/12/2026)
    "sans_alerte": {"dc", "dnb", "win"},
    "proba_min": 0.50, "cote_plancher": 1.30,   # cote mini annoncée entre 1,30 et 2,00
    # profils (remontadas)
    "profil_min_n": 5, "profil_foot_taux": 0.55, "profil_nhl_taux": 0.40, "profil_nba_taux": 0.35,
}

NOMS_FR = {"UEFA Champions League": "Ligue des champions", "UEFA Europa League": "Ligue Europa",
           "UEFA Conference League": "Ligue Europa Conférence", "UEFA Europa Conference League": "Ligue Europa Conférence",
           "English Premier League": "Premier League", "Spanish LALIGA": "Liga", "LALIGA": "Liga", "Spanish LaLiga": "Liga",
           "German Bundesliga": "Bundesliga", "Italian Serie A": "Serie A", "French Ligue 1": "Ligue 1", "Ligue 1": "Ligue 1",
           "French Ligue 2": "Ligue 2", "English League Championship": "Championship", "Dutch Eredivisie": "Eredivisie",
           "Portuguese Primeira Liga": "Liga Portugal"}

SPORT_ICON = {"Foot": "⚽", "Hockey": "🏒", "Basket": "🏀"}
MARCHES = {"next": "Prochain but", "btts": "Les deux équipes marquent", "win": "Victoire", "dc": "Gagnant ou nul",
           "dnb": "Remboursé si nul", "mt": "+1,5 but en 1re mi-temps", "marque": "Équipe qui marque",
           "over": "Plus de buts", "under": "Moins de buts"}   # over / under : anciennes alertes seulement


# --------------------------------------------------------------------------- #
# Réseau
# --------------------------------------------------------------------------- #
def get_json(url: str, timeout: int = 12, retries: int = 2, cache: Path | None = None):
    if cache and cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))
    last = None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                data = json.loads(r.read().decode("utf-8"))
            if cache:
                cache.parent.mkdir(parents=True, exist_ok=True)
                cache.write_text(json.dumps(data), encoding="utf-8")
            return data
        except Exception as ex:  # noqa: BLE001
            last = ex
            time.sleep(1 + i)
    raise RuntimeError(f"{url} : {last}")


def now_utc() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def parse_iso(s: str) -> dt.datetime:
    s = s.replace("Z", "+00:00")
    if re.match(r".*T\d\d:\d\d\+", s):
        s = s.replace("+", ":00+", 1)
    return dt.datetime.fromisoformat(s)


def num(x, d=None):
    try:
        return float(str(x).replace("%", ""))
    except (TypeError, ValueError):
        return d


def vir(x, n=2) -> str:
    return f"{x:.{n}f}".replace(".", ",")


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #
class Telegram:
    def __init__(self):
        self.tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
        self.chat = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
        self.ok = bool(self.tok and self.chat)
        self.base = f"https://api.telegram.org/bot{self.tok}"

    def _post(self, method: str, params: dict, timeout=15):
        data = urllib.parse.urlencode(params).encode()
        with urllib.request.urlopen(urllib.request.Request(f"{self.base}/{method}", data=data), timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))

    def send(self, text: str, reply_to: int | None = None, silencieux: bool = False) -> int | None:
        if not self.ok:
            print("[telegram désactivé]\n" + text)
            return None
        p = {"chat_id": self.chat, "text": text, "disable_web_page_preview": "true"}
        if silencieux:
            p["disable_notification"] = "true"
        if reply_to:
            p["reply_to_message_id"] = reply_to
        for i in range(3):
            try:
                return self._post("sendMessage", p)["result"]["message_id"]
            except Exception as ex:  # noqa: BLE001
                print(f"Telegram : envoi raté ({ex}), nouvel essai")
                time.sleep(2 * (i + 1))
        return None

    def updates(self, offset: int | None) -> list:
        if not self.ok:
            return []
        p = {"timeout": 0, "allowed_updates": json.dumps(["message"])}
        if offset:
            p["offset"] = offset
        try:
            return self._post("getUpdates", p).get("result", [])
        except Exception as ex:  # noqa: BLE001  (webhook actif, réseau…) : on ignore
            print(f"Telegram : lecture des réponses impossible ({ex})")
            return []


# --------------------------------------------------------------------------- #
# Matchs normalisés
#   g = {key, sport, league, home, away, hid, aid, hs, as, state (pre/in/post), el (min de jeu écoulées),
#        total (durée réglementaire), clock (texte), start, stats {"h": {...}, "a": {...}},
#        goals [("h"|"a", minute)], red {"h": n, "a": n}, fav ("h"|"a"|None), pfav (proba du favori), src}
# --------------------------------------------------------------------------- #
def espn_soccer(ev: dict) -> dict | None:
    c = ev["competitions"][0]
    st = ev["status"]
    comp = {t["homeAway"]: t for t in c["competitors"]}
    if "home" not in comp or "away" not in comp:
        return None
    side = {comp["home"]["team"]["id"]: "h", comp["away"]["team"]["id"]: "a"}
    stats = {}
    for k, t in (("h", comp["home"]), ("a", comp["away"])):
        stats[k] = {s["name"]: num(s.get("displayValue")) for s in t.get("statistics", [])}
    goals, red = [], {"h": 0, "a": 0}
    for d in c.get("details", []):
        s = side.get((d.get("team") or {}).get("id"))
        m = num((d.get("clock") or {}).get("value"), 0) / 60
        if d.get("scoringPlay") and s and not d.get("shootout"):
            goals.append((s, m))
        if d.get("redCard") and s:
            red[s] += 1
    goals.sort(key=lambda x: x[1])
    fav, pfav = None, None
    for o in c.get("odds") or []:
        if not isinstance(o, dict):
            continue
        ml = {k: num((o.get(f"{n}TeamOdds") or {}).get("moneyLine")) for k, n in (("h", "home"), ("a", "away"))}
        ml["n"] = num((o.get("drawOdds") or {}).get("moneyLine"))
        if all(v is not None for v in ml.values()):
            imp = {k: (100 / (v + 100) if v > 0 else -v / (-v + 100)) for k, v in ml.items()}
            tot = sum(imp.values())
            fav = "h" if imp["h"] >= imp["a"] else "a"
            pfav = imp[fav] / tot
        break
    league = c.get("altGameNote") or ""
    league = league.split(",")[0].strip() or None
    league = NOMS_FR.get(league, league)
    return {
        "key": f"foot:{ev['id']}", "id": ev["id"], "sport": "Foot", "league": league, "luid": ev["uid"].split("~")[1],
        "home": comp["home"]["team"]["displayName"], "away": comp["away"]["team"]["displayName"],
        "hid": comp["home"]["team"]["id"], "aid": comp["away"]["team"]["id"],
        "hs": int(num(comp["home"].get("score"), 0)), "as": int(num(comp["away"].get("score"), 0)),
        "state": st["type"]["state"], "done": st["type"].get("completed", False),
        "el": num(st.get("clock"), 0) / 60, "total": 90, "clock": st.get("displayClock") or "",
        "halftime": st["type"].get("name") == "STATUS_HALFTIME",
        "start": parse_iso(ev["date"]), "stats": stats, "goals": goals, "red": red, "fav": fav, "pfav": pfav,
    }


def nhl_game(gm: dict) -> dict:
    stt = gm.get("gameState")
    state = {"FUT": "pre", "PRE": "pre", "LIVE": "in", "CRIT": "in"}.get(stt, "post")
    per = gm.get("period") or 0
    clk = gm.get("clock") or {}
    rem = (clk.get("secondsRemaining") or 0) / 60
    el = (per - 1) * 20 + (20 - rem) if per else 0
    if clk.get("inIntermission"):
        el = per * 20
    goals = []
    hs_prev = as_prev = 0
    for g in gm.get("goals") or []:
        h, a = g.get("homeScore", 0), g.get("awayScore", 0)
        s = "h" if h > hs_prev else "a"
        hs_prev, as_prev = h, a
        m = ((g.get("period") or 1) - 1) * 20
        mm, ss = (g.get("timeInPeriod") or "0:0").split(":")
        goals.append((s, m + int(mm) + int(ss) / 60))
    ht, at = gm["homeTeam"], gm["awayTeam"]
    fav = pfav = None
    oh = [num(o.get("value")) for o in ht.get("odds") or [] if o.get("providerId") == 6]
    oa = [num(o.get("value")) for o in at.get("odds") or [] if o.get("providerId") == 6]
    if oh and oa and oh[0] and oa[0]:
        ih, ia = 1 / oh[0], 1 / oa[0]
        fav = "h" if ih >= ia else "a"
        pfav = max(ih, ia) / (ih + ia)
    return {
        "key": f"nhl:{gm['id']}", "id": gm["id"], "sport": "Hockey", "league": "NHL",
        "home": f"{(ht.get('placeName') or {}).get('default', '')} {(ht.get('name') or {}).get('default', ht['abbrev'])}".strip(),
        "away": f"{(at.get('placeName') or {}).get('default', '')} {(at.get('name') or {}).get('default', at['abbrev'])}".strip(),
        "hid": ht["abbrev"], "aid": at["abbrev"],
        "hs": ht.get("score", 0) or 0, "as": at.get("score", 0) or 0, "state": state,
        "done": stt in ("OFF", "FINAL"), "el": el, "total": 60, "per": per,
        "ot": (gm.get("periodDescriptor") or {}).get("periodType") in ("OT", "SO"),
        "clock": f"P{per} {clk.get('timeRemaining', '')}".strip() if state == "in" else "",
        "start": parse_iso(gm["startTimeUTC"]),
        "stats": {"h": {"sog": ht.get("sog")}, "a": {"sog": at.get("sog")}}, "goals": goals,
        "red": {"h": 0, "a": 0}, "fav": fav, "pfav": pfav,
    }


def espn_nba(ev: dict) -> dict | None:
    c = ev["competitions"][0]
    st = ev["status"]
    comp = {t["homeAway"]: t for t in c["competitors"]}
    if "home" not in comp or "away" not in comp:
        return None
    per = st.get("period") or 0
    rem = num(st.get("clock"), 0) / 60
    el = min(48, (per - 1) * 12 + (12 - rem)) if per <= 4 else 48 + (per - 5) * 5 + (5 - rem)
    if st["type"].get("name") in ("STATUS_HALFTIME",):
        el = 24
    if st["type"].get("name") == "STATUS_END_PERIOD":
        el = per * 12
    q = {k: [num(x.get("value"), 0) for x in comp[n].get("linescores") or []] for k, n in (("h", "home"), ("a", "away"))}

    def pct(t):
        for r in t.get("records") or []:
            if r.get("type") == "total" or r.get("name") == "overall":
                w, l = (int(x) for x in r["summary"].split("-")[:2])
                return (w + 1) / (w + l + 2)
        return None
    fav = pfav = None
    ph, pa = pct(comp["home"]), pct(comp["away"])
    for o in c.get("odds") or []:
        if not isinstance(o, dict):
            continue
        spread = num(o.get("spread"))
        if spread is not None:  # spread < 0 : le domicile est favori
            fav = "h" if spread < 0 else "a"
            pfav = NormalDist().cdf(abs(spread) / 12.5)
        break
    if fav is None and ph and pa:  # repli : bilans victoires-défaites (+ 2,5 pts pour le domicile)
        marge = (ph - pa) * 30 + 2.5
        fav = "h" if marge >= 0 else "a"
        pfav = NormalDist().cdf(abs(marge) / 12.5)
    return {
        "key": f"nba:{ev['id']}", "id": ev["id"], "sport": "Basket", "league": "NBA",
        "home": comp["home"]["team"]["displayName"], "away": comp["away"]["team"]["displayName"],
        "hid": comp["home"]["team"]["id"], "aid": comp["away"]["team"]["id"],
        "hs": int(num(comp["home"].get("score"), 0)), "as": int(num(comp["away"].get("score"), 0)),
        "state": st["type"]["state"], "done": st["type"].get("completed", False), "el": el, "total": 48, "per": per,
        "clock": st["type"].get("shortDetail") or "", "start": parse_iso(ev["date"]),
        "stats": {"h": {"q": q["h"]}, "a": {"q": q["a"]}}, "goals": [], "red": {"h": 0, "a": 0},
        "fav": fav, "pfav": pfav,
    }


_ERR_VUES = set()


def _parse_all(fn, events) -> list:
    out = []
    for e in events:
        try:
            g = fn(e)
        except Exception as ex:  # noqa: BLE001  (un match mal formé ne bloque pas les autres)
            k = (fn.__name__, type(ex).__name__, str(ex))
            if k not in _ERR_VUES:
                _ERR_VUES.add(k)
                import traceback
                print(f"{fn.__name__} : match {e.get('id')} ignoré ({ex!r})\n{traceback.format_exc(limit=3)}")
            continue
        if g:
            out.append(g)
    return out


# Championnats suivis en live (Hugo, 24/12/2026) : les 5 grands championnats, rien d'autre.
LIVE_FOOT = {"fra.1": "Ligue 1", "esp.1": "Liga", "ger.1": "Bundesliga", "ita.1": "Serie A", "eng.1": "Premier League"}
_LIGUES: dict = {}          # "l:<id ESPN>" -> nom affiché, construit au premier passage
_JEUNES = ("U17", "U18", "U19", "U20", "U21", "U23", "Youth", "Women", "Féminin")


def ligues_suivies() -> dict:
    """Identifiants ESPN des compétitions de LIVE_FOOT (1 requête par compétition, une seule fois)."""
    if not _LIGUES:
        for slug, nom in LIVE_FOOT.items():
            try:
                lg = (get_json(f"{ESPN}/soccer/{slug}/scoreboard").get("leagues") or [{}])[0]
                lid = (lg.get("uid") or "").split("~")[-1]
                if lid.startswith("l:"):
                    _LIGUES[lid] = nom
            except Exception as ex:  # noqa: BLE001
                print(f"Compétition {slug} indisponible ({ex})")
        print(f"Foot live : {len(_LIGUES)} compétitions suivies sur {len(LIVE_FOOT)}")
    return _LIGUES


def poll_foot(date: str | None = None) -> list:
    """Tous les matchs du jour en 1 requête (soccer/all), filtrés sur les compétitions suivies."""
    ok = ligues_suivies()
    q = f"?dates={date.replace('-', '')}" if date else ""
    sb = get_json(f"{ESPN}/soccer/all/scoreboard{q}")
    evs = [e for e in sb.get("events", []) if e.get("uid", "").split("~")[1] in ok
           and not any(j in e.get("name", "") for j in _JEUNES)]
    out = []
    for g in _parse_all(espn_soccer, evs):
        g["league"] = ok.get(g["luid"], g["league"])
        out.append(g)
    return out


def poll_nhl(date: str | None = None) -> list:
    sb = get_json(f"{NHL}/score/{date or 'now'}")
    return _parse_all(nhl_game, sb.get("games", []))


def poll_nba(date: str | None = None) -> list:
    q = f"?dates={date.replace('-', '')}" if date else ""
    sb = get_json(f"{ESPN}/basketball/nba/scoreboard{q}")
    return _parse_all(espn_nba, sb.get("events", []))


# --------------------------------------------------------------------------- #
# AHL (HockeyTech, clé publique du site theahl.com) : scorebar = score, période, horloge ;
# gamesummary (GC) = tirs par période et liste des buts, lu seulement pour les matchs en cours.
# --------------------------------------------------------------------------- #
AHL = "https://lscluster.hockeytech.com/feed/index.php"
AHL_KEY = "key=50c2cd9b5e18e390&client_code=ahl"
_AHL_FINI: dict = {}   # id -> (stats, goals) des matchs terminés (lus une fois)


def _ahl_detail(gid: str):
    gs = get_json(f"{AHL}?feed=gc&tab=gamesummary&game_id={gid}&{AHL_KEY}&fmt=json&lang_code=en")
    gs = (gs.get("GC") or {}).get("Gamesummary") or {}
    tot = gs.get("totalShots") or {}
    stats = {"h": {"sog": num(tot.get("home"))}, "a": {"sog": num(tot.get("visitor"))}}
    goals = []
    for b in gs.get("goals") or []:
        try:
            per = int(b.get("period_id") or 1)
            mm, ss = (b.get("time") or "0:0").split(":")[:2]
            goals.append(("h" if str(b.get("home")) == "1" else "a", (per - 1) * 20 + int(mm) + int(ss) / 60))
        except (ValueError, TypeError):
            continue
    goals.sort(key=lambda x: x[1])
    return stats, goals


def ahl_game(m: dict) -> dict:
    st = str(m.get("GameStatus"))
    state = "pre" if st == "1" else ("post" if st == "4" else "in")
    per = int(num(m.get("Period"), 0) or 0)
    try:
        mm, ss = (m.get("GameClock") or "20:00").split(":")[-2:]
        rem = int(mm) + int(ss) / 60
    except ValueError:
        rem = 20
    el = (per - 1) * 20 + (20 - rem) if per else 0
    if str(m.get("Intermission")) == "1":
        el = per * 20
    g = {
        "key": f"ahl:{m['ID']}", "id": m["ID"], "sport": "Hockey", "league": "AHL",
        "home": m.get("HomeLongName") or m.get("HomeCode"), "away": m.get("VisitorLongName") or m.get("VisitorCode"),
        "hid": f"ahl{m.get('HomeID')}", "aid": f"ahl{m.get('VisitorID')}",
        "hs": int(num(m.get("HomeGoals"), 0)), "as": int(num(m.get("VisitorGoals"), 0)), "state": state,
        "done": state == "post", "el": el, "total": 60, "per": per, "ot": per >= 4,
        "clock": f"P{per} {m.get('GameClock', '')}" if state == "in" else "",
        "start": parse_iso(m["GameDateISO8601"]).astimezone(dt.timezone.utc),
        "stats": {"h": {"sog": None}, "a": {"sog": None}}, "goals": [], "red": {"h": 0, "a": 0},
        "fav": None, "pfav": None,
    }
    if state == "in" or (state == "post" and m["ID"] in _AHL_FINI):
        if state == "post" and _AHL_FINI.get(m["ID"]):
            g["stats"], g["goals"] = _AHL_FINI[m["ID"]]
        else:
            g["stats"], g["goals"] = _ahl_detail(m["ID"])
    return g


def poll_ahl(date: str | None = None) -> list:
    back = 1
    if date:
        back = max(1, (dt.datetime.now(TZ).date() - dt.date.fromisoformat(date)).days + 1)
    sb = get_json(f"{AHL}?feed=modulekit&view=scorebar&{AHL_KEY}&numberofdaysahead=0&numberofdaysback={back}&fmt=json")
    out = _parse_all(ahl_game, ((sb.get("SiteKit") or {}).get("Scorebar") or []))
    for g in out:   # un match qui vient de finir : on relira une fois son détail (buts) pour régler les alertes
        if g["state"] == "in":
            _AHL_FINI.setdefault(g["id"], None)
        elif g["state"] == "post" and g["id"] in _AHL_FINI and _AHL_FINI[g["id"]] is None:
            _AHL_FINI[g["id"]] = (g["stats"], g["goals"])
    return out


SOURCES = {"Foot": [poll_foot], "Hockey": [poll_nhl, poll_ahl], "Basket": [poll_nba]}

_LEAGUE_NAMES: dict = {}


def league_name(g: dict) -> str:
    """Nom de la compétition (foot) : altGameNote ou, à défaut, le résumé ESPN (1 requête, gardée en mémoire)."""
    if g.get("league"):
        return g["league"]
    lu = g.get("luid")
    if lu not in _LEAGUE_NAMES:
        try:
            s = get_json(f"{ESPN}/soccer/all/summary?event={g['id']}")
            nm = ((s.get("header") or {}).get("league") or {}).get("name") or "Foot"
            _LEAGUE_NAMES[lu] = NOMS_FR.get(nm, nm)
        except Exception:  # noqa: BLE001
            _LEAGUE_NAMES[lu] = "Foot"
    return _LEAGUE_NAMES[lu]


# --------------------------------------------------------------------------- #
# Profils de saison (remontadas, buts tardifs)
# --------------------------------------------------------------------------- #
FOOT_LIGUES = ["fra.1", "esp.1", "eng.1", "ger.1", "ita.1", "uefa.champions", "uefa.europa", "uefa.europa.conf",
               "fra.2", "eng.2", "ned.1", "por.1"]


def _months(start: dt.date, end: dt.date):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def espn_saison(chemin: str, start: dt.date, today: dt.date) -> list:
    """Tous les matchs d'une compétition ESPN depuis `start`, mois par mois (mois terminés gardés en cache)."""
    evs = []
    for y, m in _months(start, today):
        fini = (y, m) < (today.year, today.month)
        cf = CACHE / "espn" / f"{chemin.replace('/', '_')}_{y}{m:02d}{'' if fini else '_' + today.isoformat()}.json"
        evs += get_json(f"{ESPN}/{chemin}/scoreboard?dates={y}{m:02d}&limit=1000", timeout=40, cache=cf).get("events", [])
    return evs


def _season_start(day: dt.date, month: int) -> dt.date:
    y = day.year if day.month >= month else day.year - 1
    return dt.date(y, month, 1)


class Profils:
    """Par équipe : n fois menée (a encaissé le 1er but / menée à la mi-temps), points pris ensuite, buts tardifs."""

    def __init__(self):
        self.p = defaultdict(lambda: {"n_mene": 0, "pas_perdu": 0, "gagne": 0, "buts": 0, "buts_tard": 0, "matchs": 0})

    def get(self, sport: str, tid) -> dict | None:
        k = (sport, str(tid))
        return self.p[k] if k in self.p else None

    def _add(self, sport, tid, gf, ga, first_against, late_goals, goals):
        d = self.p[(sport, str(tid))]
        d["matchs"] += 1
        d["buts"] += goals
        d["buts_tard"] += late_goals
        if first_against:
            d["n_mene"] += 1
            d["pas_perdu"] += gf >= ga
            d["gagne"] += gf > ga

    def build(self, today: dt.date):
        t0 = time.time()
        for fn in (self._foot, self._nhl, self._nba):
            try:
                fn(today)
            except Exception as ex:  # noqa: BLE001
                print(f"Profils : {fn.__name__} indisponible ({ex})")
        print(f"Profils : {len(self.p)} équipes en {time.time() - t0:.0f} s")

    def _foot(self, today):
        a = _season_start(today, 8)
        vus = set()
        for lg in FOOT_LIGUES:
            try:
                evs = espn_saison(f"soccer/{lg}", a, today)
            except Exception as ex:  # noqa: BLE001
                print(f"Profils foot {lg} : {ex}")
                continue
            for ev in evs:
                if ev.get("id") in vus:
                    continue
                vus.add(ev.get("id"))
                try:
                    g = espn_soccer(ev)
                except Exception:  # noqa: BLE001
                    continue
                if not g or not g["done"]:
                    continue
                first = g["goals"][0][0] if g["goals"] else None
                for s, o in (("h", "a"), ("a", "h")):
                    gf, ga = g[f"{s}s"], g[f"{o}s"]
                    late = sum(1 for x, m in g["goals"] if x == s and m >= 75)
                    self._add("Foot", g[f"{s}id"], gf, ga, first == o, late, sum(1 for x, _ in g["goals"] if x == s))

    def _nhl(self, today):
        d = max(dt.date(today.year if today.month >= 10 else today.year - 1, 10, 1), today - dt.timedelta(days=120))
        while d < today:
            try:
                sb = get_json(f"{NHL}/score/{d}", cache=CACHE / "nhl" / f"{d}.json" if d < today - dt.timedelta(days=1) else None)
            except Exception:  # noqa: BLE001
                d += dt.timedelta(days=1)
                continue
            for gm in sb.get("games", []):
                if gm.get("gameState") not in ("OFF", "FINAL") or gm.get("gameType") != 2:
                    continue
                g = nhl_game(gm)
                first = g["goals"][0][0] if g["goals"] else None
                for s, o in (("h", "a"), ("a", "h")):
                    gf, ga = g[f"{s}s"], g[f"{o}s"]
                    late = sum(1 for x, m in g["goals"] if x == s and m >= 40)
                    self._add("Hockey", g[f"{s}id"], gf, ga, first == o, late, sum(1 for x, _ in g["goals"] if x == s))
            d += dt.timedelta(days=1)

    def _nba(self, today):
        a = dt.date(today.year if today.month >= 10 else today.year - 1, 10, 15)
        for ev in espn_saison("basketball/nba", a, today):
            try:
                g = espn_nba(ev)
            except Exception:  # noqa: BLE001
                continue
            if not g or not g["done"]:
                continue
            qh, qa = g["stats"]["h"]["q"], g["stats"]["a"]["q"]
            if len(qh) < 2 or len(qa) < 2:
                continue
            mt = {"h": sum(qh[:2]), "a": sum(qa[:2])}
            for s, o in (("h", "a"), ("a", "h")):
                # « menée » = menée à la mi-temps (le 1er panier ne veut rien dire en NBA)
                self._add("Basket", g[f"{s}id"], g[f"{s}s"], g[f"{o}s"], mt[s] < mt[o], 0, 0)

    def texte(self, sport: str, tid, nom: str) -> str | None:
        d = self.get(sport, tid)
        if not d or d["n_mene"] < CFG["profil_min_n"]:
            return None
        quand = "menée à la mi-temps" if sport == "Basket" else "quand elle encaisse le 1er but"
        if sport == "Foot":
            return f"🔁 {nom} : {d['pas_perdu']}/{d['n_mene']} matchs sans défaite {quand} (saison)"
        return f"🔁 {nom} : {d['gagne']}/{d['n_mene']} victoires {quand} (saison)"

    def taux(self, sport: str, tid) -> tuple[float | None, int]:
        d = self.get(sport, tid)
        if not d or d["n_mene"] < CFG["profil_min_n"]:
            return None, 0
        k = "pas_perdu" if sport == "Foot" else "gagne"
        return d[k] / d["n_mene"], d["n_mene"]

    def tardifs(self, sport: str, tid) -> float | None:
        d = self.get(sport, tid)
        if not d or d["buts"] < 10:
            return None
        return d["buts_tard"] / d["buts"]


# --------------------------------------------------------------------------- #
# Règles
# --------------------------------------------------------------------------- #
class Historique:
    """Instantanés (minute de jeu, stats) par match, pour mesurer la pression récente."""

    def __init__(self):
        self.snaps = defaultdict(list)

    def add(self, g):
        self.snaps[g["key"]].append((g["el"], g["stats"]))
        self.snaps[g["key"]] = self.snaps[g["key"]][-400:]

    def delta(self, g, stat: str, minutes: float):
        """(Δ domicile, Δ extérieur) de la stat sur les `minutes` dernières minutes de jeu, ou None si trop peu d'historique."""
        S = self.snaps.get(g["key"]) or []
        if not S:
            return None
        cible = g["el"] - minutes
        old = None
        for el, st in S:
            if el <= cible:
                old = st
        if old is None:
            if S[0][0] > cible + 3:   # le script a démarré trop tard pour cette fenêtre
                return None
            old = S[0][1]
        h0, a0 = num(old["h"].get(stat)), num(old["a"].get(stat))
        h1, a1 = num(g["stats"]["h"].get(stat)), num(g["stats"]["a"].get(stat))
        if None in (h0, a0, h1, a1):
            return None
        return h1 - h0, a1 - a0


def clamp(x, lo, hi):
    return max(lo, min(hi, x))


def p_marque(lam_min: float, reste: float) -> float:
    return 1 - math.exp(-lam_min * max(reste, 0))


def issues(diff: int, mx: float, my: float) -> tuple:
    """(P(gagne), P(nul), P(perd)) pour une équipe à `diff` buts d'écart, avec mx et my buts attendus d'ici la fin."""
    w = n = 0.0
    px = [math.exp(-mx) * mx ** i / math.factorial(i) for i in range(9)]
    py = [math.exp(-my) * my ** i / math.factorial(i) for i in range(9)]
    for i, a in enumerate(px):
        for j, b in enumerate(py):
            e = diff + i - j
            w += a * b * (e > 0)
            n += a * b * (e == 0)
    return w, n, max(0.0, 1 - w - n)


def regles_foot(g, H: Historique, P: Profils) -> list:
    out = []
    lo, hi = CFG["foot_minute"]
    if g["state"] != "in" or g.get("halftime") or not (CFG["mt_minute"][0] <= g["el"] <= hi):
        return out
    st = g["stats"]
    has = all(st[k].get("totalShots") is not None for k in "ha") and (st["h"].get("totalShots") or 0) + (st["a"].get("totalShots") or 0) > 0
    reste = 93 - g["el"]
    if has:
        out += mi_temps_foot(g)
    if g["el"] < lo:
        return out
    for x, y in (("h", "a"), ("a", "h")):
        diff = g[f"{x}s"] - g[f"{y}s"]
        if diff not in (-1, 0) or g["red"][x] > g["red"][y]:
            continue
        nom = g["home"] if x == "h" else g["away"]
        raisons = []
        dom_total = dom_recent = False
        share = 0.5
        if has:
            shx, shy = st[x]["totalShots"] or 0, st[y]["totalShots"] or 0
            otx, oty = st[x].get("shotsOnTarget") or 0, st[y].get("shotsOnTarget") or 0
            pos = st[x].get("possessionPct")
            dom_total = (shx >= shy + CFG["foot_tirs_ecart"] and shx >= 2 * shy and otx >= oty + CFG["foot_cadres_ecart"]
                         and (pos is None or pos >= CFG["foot_possession"]))
            d = H.delta(g, "totalShots", CFG["foot_recent_min"])
            if d:
                dom_recent = d[0 if x == "h" else 1] >= CFG["foot_recent_tirs"] and d[1 if x == "h" else 0] <= 1
            share = (otx + 0.5 * shx + 1) / (otx + oty + 0.5 * (shx + shy) + 2)
            raisons.append(f"📊 Tirs {int(shx)}-{int(shy)} · cadrés {int(otx)}-{int(oty)}"
                           + (f" · possession {pos:.0f} %" if pos is not None else "")
                           + (f" · corners {int(st[x].get('wonCorners') or 0)}-{int(st[y].get('wonCorners') or 0)}" if st[x].get("wonCorners") is not None else ""))
            if dom_recent and d:
                raisons.append(f"🔥 {int(d[0 if x == 'h' else 1])} tirs à {int(d[1 if x == 'h' else 0])} sur les {CFG['foot_recent_min']} dernières minutes")
        if g["red"][y] > g["red"][x]:
            raisons.append("🟥 L'adversaire joue à 10")
        tid = g[f"{x}id"]
        taux, n = P.taux("Foot", tid)
        prof = P.texte("Foot", tid, nom)
        remontada = diff == -1 and taux is not None and taux >= CFG["profil_foot_taux"] and 50 <= g["el"] <= 80 and share >= 0.45
        if not (dom_total or dom_recent or remontada):
            continue
        if prof:
            raisons.append(prof)
        tard = P.tardifs("Foot", tid)
        if tard is not None and tard >= 0.30 and g["el"] >= 60:
            raisons.append(f"⏱ {tard * 100:.0f} % de ses buts après la 75e")
        # buts par minute de l'équipe, gonflés par la domination
        lam_x = 1.35 / 90 * clamp(2 * share, 0.6, 1.8) * (1.25 if g["red"][y] > g["red"][x] else 1)
        lam_y = 1.35 / 90 * clamp(2 * (1 - share), 0.4, 1.4)
        w, nul, l = issues(diff, lam_x * reste, lam_y * reste)
        if diff == -1 and g[f"{x}s"] == 0:
            out.append({"side": x, "market": "btts", "p": p_marque(lam_x, reste), "raisons": raisons,
                        "pourquoi": f"{nom} domine mais n'a pas encore marqué" if (dom_total or dom_recent) else f"{nom} revient souvent au score"})
        elif diff == 0:
            out.append({"side": x, "market": "dnb", "p": w / max(0.01, w + l), "raisons": raisons,
                        "pourquoi": f"{nom} domine à égalité"})
        else:
            out.append({"side": x, "market": "dc", "p": w + nul, "raisons": raisons,
                        "pourquoi": f"{nom} domine mais est mené" if (dom_total or dom_recent)
                        else f"{nom} est mené mais revient souvent au score"})
    return out


def mi_temps_foot(g) -> list:
    """Plus de 1,5 but en 1re mi-temps : il manque 1 but et le match est très ouvert."""
    st, el = g["stats"], max(g["el"], 1)
    lo, hi = CFG["mt_minute"]
    if not (lo <= g["el"] <= hi) or g["hs"] + g["as"] != 1:
        return []
    sh = (st["h"].get("totalShots") or 0) + (st["a"].get("totalShots") or 0)
    ot = (st["h"].get("shotsOnTarget") or 0) + (st["a"].get("shotsOnTarget") or 0)
    if ot / el * 90 < CFG["mt_cadres_90"] or sh / el * 90 < CFG["mt_tirs_90"]:
        return []
    lam = 2.7 / 90 * clamp(ot / el * 90 / 8, 0.9, 1.35)
    return [{"side": "t", "market": "mt", "ligne": 1.5, "p": p_marque(lam, 47 - el),
             "raisons": [f"📊 Tirs {int(st['h'].get('totalShots') or 0)}-{int(st['a'].get('totalShots') or 0)} · "
                         f"cadrés {int(st['h'].get('shotsOnTarget') or 0)}-{int(st['a'].get('shotsOnTarget') or 0)}"],
             "pourquoi": "Match très ouvert, il manque 1 but avant la pause"}]


def regles_nhl(g, H: Historique, P: Profils) -> list:
    out = []
    lo, hi = CFG["nhl_min"]
    if g["state"] != "in" or g.get("ot") or not (lo <= g["el"] <= hi):
        return out
    sh, sa = num(g["stats"]["h"].get("sog")), num(g["stats"]["a"].get("sog"))
    if sh is None or sa is None:
        return out
    reste = 60 - g["el"]
    for x, y in (("h", "a"), ("a", "h")):
        diff = g[f"{x}s"] - g[f"{y}s"]
        if diff not in (-1, 0):
            continue
        nom = g["home"] if x == "h" else g["away"]
        sx, sy = (sh, sa) if x == "h" else (sa, sh)
        dom_total = sx >= sy + CFG["nhl_tirs_ecart"] and sx >= 1.4 * sy
        d = H.delta(g, "sog", CFG["nhl_recent_min"])
        rx = ry = None
        if d:
            rx, ry = (d[0], d[1]) if x == "h" else (d[1], d[0])
        dom_recent = d is not None and rx >= CFG["nhl_recent_tirs"] and rx >= ry + 4
        taux, n = P.taux("Hockey", g[f"{x}id"])
        remontada = diff == -1 and taux is not None and taux >= CFG["profil_nhl_taux"] and g["el"] >= 40 and sx >= sy
        if not (dom_total or dom_recent or remontada):
            continue
        raisons = [f"📊 Tirs au but {int(sx)}-{int(sy)}"]
        if dom_recent:
            raisons.append(f"🔥 {int(rx)} tirs à {int(ry)} sur les {CFG['nhl_recent_min']} dernières minutes")
        prof = P.texte("Hockey", g[f"{x}id"], nom)
        if prof:
            raisons.append(prof)
        share = (sx + 2) / (sx + sy + 4)
        if dom_recent and rx + ry > 0:
            share = 0.5 * share + 0.5 * (rx + 1) / (rx + ry + 2)
        lam = 3.0 / 60  # buts par minute et par équipe
        p = p_marque(2 * lam * clamp(share, 0.5, 0.72), reste)
        pq = f"{nom} domine mais est mené" if diff == -1 else f"{nom} pousse à égalité"
        if remontada and not (dom_total or dom_recent):
            pq = f"{nom} est mené mais revient souvent"
        out.append({"side": x, "market": "marque", "p": p, "raisons": raisons, "pourquoi": pq})
    return out


def regles_nba(g, H: Historique, P: Profils) -> list:
    out = []
    if g["state"] != "in" or not (22 <= g["el"] <= 40):
        return out
    lo, hi = CFG["nba_retard"]
    for x, y in (("h", "a"), ("a", "h")):
        retard = g[f"{y}s"] - g[f"{x}s"]
        if not (lo <= retard <= hi):
            continue
        nom = g["home"] if x == "h" else g["away"]
        fav = g["fav"] == x and (g["pfav"] or 0) >= CFG["nba_fav_proba"]
        taux, n = P.taux("Basket", g[f"{x}id"])
        bon_profil = taux is not None and taux >= CFG["profil_nba_taux"]
        # dynamique : quart-temps en cours gagné de 6+ points
        qx, qy = g["stats"][x]["q"], g["stats"][y]["q"]
        run = (qx[-1] - qy[-1]) if qx and qy else 0
        if not (fav and (bon_profil or run >= 6 or retard <= 6)):
            continue
        reste = 48 - g["el"]
        marge = NormalDist().inv_cdf(clamp(g["pfav"], 0.5, 0.97)) * 12.5  # marge attendue avant match
        p_win = NormalDist().cdf((marge * reste / 48 - retard) / (12.5 * math.sqrt(max(reste, 1) / 48)))
        raisons = [f"📊 Favori avant match ({g['pfav'] * 100:.0f} %)"]
        if run >= 6:
            raisons.append(f"🔥 Gagne le quart-temps en cours de {int(run)} points")
        prof = P.texte("Basket", g[f"{x}id"], nom)
        if prof:
            raisons.append(prof)
        out.append({"side": x, "market": "win", "p": p_win, "raisons": raisons,
                    "pourquoi": f"{nom}, favori, n'est mené que de {retard} points"})
    return out


REGLES = {"Foot": regles_foot, "Hockey": regles_nhl, "Basket": regles_nba}


# --------------------------------------------------------------------------- #
# Alertes, suivi et règlement
# --------------------------------------------------------------------------- #
def charger(path: Path, defaut):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return defaut


def libelle(market: str, nom: str, sport: str, ligne=None) -> str:
    if market in ("over", "under"):
        return f"{'Plus' if market == 'over' else 'Moins'} de {vir(ligne, 1)} buts dans le match" + (
            " (prolongation incluse)" if sport == "Hockey" else "")
    if market == "next":
        return f"Prochain but : {nom}"
    if market == "marque":
        return f"{nom} marque encore au moins 1 but (temps réglementaire)"
    if market == "mt":
        return "Plus de 1,5 but en 1re mi-temps"
    if market == "dnb":
        return f"{nom} gagne, remboursé si nul"
    if market == "btts":
        return "Les deux équipes marquent : oui"
    if market == "win":
        return f"Victoire {nom}" + (" (prolongation incluse)" if sport in ("Hockey", "Basket") else "")
    return f"{nom} ou nul"


def message(a: dict) -> str:
    ic = SPORT_ICON.get(a["sport"], "•")
    p = a["proba"]
    L = [f"⚡ LIVE {ic} {a['league']}",
         f"{a['home']} {a['score_alerte']} {a['away']} · {a['minute']}",
         f"👉 {a['detail']}",
         f"💡 {a['pourquoi']}"]
    L += a.get("raisons", [])
    L.append(f"🎯 Proba estimée {p * 100:.0f} % · cote mini {vir(a['cote_mini'])}")
    L.append("↩️ Réponds à ce message avec la cote si tu joues (ex. 2,10), ou « non ».")
    return "\n".join(L)


def settle(a: dict, g: dict):
    """True / False si le pari est réglé, None si on ne sait pas encore."""
    if not g.get("done"):
        return None
    x = a["side"]
    y = "a" if x == "h" else "h"
    if a["market"] == "over":
        return g["hs"] + g["as"] > a["ligne"]
    if a["market"] == "under":
        return g["hs"] + g["as"] < a["ligne"]
    if a["market"] == "next":
        n0 = a["buts_alerte"]
        if len(g["goals"]) > n0:
            return g["goals"][n0][0] == x
        if g[f"{x}s"] + g[f"{y}s"] > n0:   # buts sans détail (rare) : on ne sait pas
            return None
        return False                        # plus aucun but
    if a["market"] == "marque":
        if len(g["goals"]) < min(g["hs"] + g["as"], 1):
            return None
        avant = int(a["score_alerte"].split("-")[0 if x == "h" else 1])
        return sum(c == x and m <= 60 for c, m in g["goals"]) > avant
    if a["market"] == "mt":
        if len(g["goals"]) < g["hs"] + g["as"]:   # buts sans minute : on ne sait pas
            return None
        return sum(m < 46 for _, m in g["goals"]) > 1.5   # ESPN : 45'+x = 45, la 46e = 46
    if a["market"] == "dnb":
        d = g[f"{x}s"] - g[f"{y}s"]
        return "void" if d == 0 else d > 0
    if a["market"] == "btts":
        return g["hs"] > 0 and g["as"] > 0
    if a["market"] == "win":
        return g[f"{x}s"] > g[f"{y}s"]
    if a["market"] == "dc":
        return g[f"{x}s"] >= g[f"{y}s"]
    return None


class Live:
    def __init__(self, envoyer=True):
        LIVE_DIR.mkdir(parents=True, exist_ok=True)
        self.alertes = charger(ALERTES, [])
        self.etat = charger(ETAT, {})
        self.tg = Telegram()
        self.envoyer = envoyer
        self.H = Historique()
        self.P = Profils()
        self.vu = defaultdict(int)       # confirmations : (match, marché, côté) -> nb de lectures de suite
        self.games = {}
        self.dirty = False
        for a in self.alertes:           # alertes AHL pas encore réglées : relire le détail du match fini
            if a.get("statut") == "en cours" and a.get("key", "").startswith("ahl:"):
                _AHL_FINI.setdefault(a["key"].split(":", 1)[1], None)
        self.relu = 0.0                  # dernière relecture des journées passées (règlement)

    # ---- lecture
    def poll(self) -> list:
        out = []
        for sp, fns in SOURCES.items():
            for fn in fns:
                try:
                    out += fn()
                except Exception as ex:  # noqa: BLE001
                    print(f"{fn.__name__} : lecture impossible ({ex})")
        return out

    # ---- alertes
    def alertes_du_jour(self) -> int:
        j = dt.datetime.now(TZ).date().isoformat()
        return sum(1 for a in self.alertes if a["date"] == j)

    def peut_alerter(self, g, market, side) -> bool:
        A = [a for a in self.alertes if a["key"] == g["key"]]
        if len(A) >= CFG["max_par_match"]:
            return False
        if any(a["market"] == market and a["side"] == side for a in A):
            return False
        if A and g["el"] - max(a["el"] for a in A) < CFG["ecart_min_jeu"]:
            return False
        return self.alertes_du_jour() < CFG["max_par_jour"]

    def examiner(self, g):
        cands = [c for c in REGLES[g["sport"]](g, self.H, self.P) if c["market"] not in CFG["sans_alerte"]]
        vus = set()
        for c in cands:
            k = (g["key"], c["market"], c["side"])
            vus.add(k)
            self.vu[k] += 1
            if self.vu[k] < CFG["confirmations"] or not self.peut_alerter(g, c["market"], c["side"]):
                continue
            if c["p"] < CFG["proba_min"]:   # cote mini au-dessus de 2,00 : trop incertain
                continue
            self.alerter(g, c)
        for k in [k for k in self.vu if k[0] == g["key"] and k not in vus]:
            self.vu[k] = 0

    def alerter(self, g, c):
        nom = {"h": g["home"], "a": g["away"]}.get(c["side"], "")
        p = clamp(c["p"], 0.05, 0.95)
        now = dt.datetime.now(TZ)
        minute = g["clock"] or f"{g['el']:.0f}'"
        a = {
            "uid": f"live-{g['key']}-{c['market']}-{c['side']}", "live": True, "key": g["key"], "fixture_id": str(g["id"]),
            "date": now.date().isoformat(), "heure": now.strftime("%H:%M"), "sport": g["sport"],
            "league": league_name(g) if g["sport"] == "Foot" else g["league"],
            "home": g["home"], "away": g["away"], "side": c["side"], "team": nom,
            "market": c["market"], "market_label": f"Live · {MARCHES[c['market']]}",
            "ligne": c.get("ligne"), "detail": libelle(c["market"], nom, g["sport"], c.get("ligne")), "pourquoi": c["pourquoi"], "raisons": c["raisons"],
            "score_alerte": f"{g['hs']}-{g['as']}", "buts_alerte": g["hs"] + g["as"], "el": round(g["el"], 1), "minute": minute,
            "proba": round(p, 3), "real": round(p, 3), "cote_mini": max(CFG["cote_plancher"], round(1 / p, 2)),
            "statut": "en cours", "joue": None, "cote_hugo": None, "message_id": None,
        }
        print(f"ALERTE {a['detail']} | {a['home']} {a['score_alerte']} {a['away']} {minute} | p={p:.2f}")
        if self.envoyer:
            a["message_id"] = self.tg.send(message(a))
        self.alertes.append(a)
        self.dirty = True

    # ---- réponses de Hugo (cote ou « non »)
    def reponses(self):
        off = self.etat.get("tg_offset")
        ups = self.tg.updates(off)
        for u in ups:
            self.etat["tg_offset"] = u["update_id"] + 1
            self.dirty = True
            m = u.get("message") or {}
            if str((m.get("chat") or {}).get("id")) != self.tg.chat:
                continue
            try:   # « Alertes : … » : sa liste d'équipes et de joueurs (privée, jamais imprimée)
                rep_alertes = alertes_perso.enregistrer(m)
            except Exception as ex:  # noqa: BLE001
                print(f"Alertes sur mesure : message non enregistré ({type(ex).__name__})")
                rep_alertes = "⚠️ Je n'ai pas pu enregistrer ta liste d'alertes, renvoie-la dans quelques minutes."
            if rep_alertes:
                self.tg.send(rep_alertes)
                continue
            txt = (m.get("text") or "").strip().lower()
            rep = (m.get("reply_to_message") or {}).get("message_id")
            cible = None
            if rep:
                cible = next((a for a in self.alertes if a.get("message_id") == rep), None)
            if cible is None:  # pas une réponse : on prend la dernière alerte de moins de 30 min
                recents = [a for a in self.alertes if a.get("message_id") and a["date"] == dt.datetime.now(TZ).date().isoformat()]
                cible = recents[-1] if recents else None
            if cible is None:
                continue
            mc = re.search(r"(\d+[.,]\d+|\d+)", txt)
            if txt.startswith(("non", "pas", "no")):
                cible["joue"] = False
                self.tg.send("👌 Noté : pas joué, elle ne comptera pas dans le bilan.", cible.get("message_id"))
            elif mc:
                cote = float(mc.group(1).replace(",", "."))
                if 1.01 <= cote <= 50:
                    cible["joue"], cible["cote_hugo"] = True, cote
                    v = cible["proba"] * cote
                    av = "✅ value" if v >= 1.05 else ("➖ cote juste" if v >= 0.97 else "⚠️ cote trop basse")
                    self.tg.send(f"👌 Cote {vir(cote)} notée ({av}, proba estimée {cible['proba'] * 100:.0f} %).", cible.get("message_id"))

    # ---- règlement
    def regler(self, games: dict):
        attente = [a for a in self.alertes if a["statut"] == "en cours"]
        if not attente:
            return
        manque = defaultdict(set)
        for a in attente:
            g = games.get(a["key"])
            if g is None:
                manque[a["sport"]].add(a["date"])
                continue
            self._regle(a, g)
        if not manque or time.time() - self.relu < 600:
            return
        self.relu = time.time()
        for sp, dates in manque.items():  # match plus sur le tableau du jour : on relit sa journée (toutes les 10 min)
            for d in dates:
                for dd in {d, (dt.date.fromisoformat(d) - dt.timedelta(days=1)).isoformat()}:
                    try:
                        for g in [x for fn in SOURCES[sp] for x in fn(dd)]:
                            for a in attente:
                                if a["key"] == g["key"] and a["statut"] == "en cours":
                                    self._regle(a, g)
                    except Exception as ex:  # noqa: BLE001
                        print(f"Règlement {sp} {dd} : {ex}")

    def _regle(self, a, g):
        r = settle(a, g)
        if r is None:
            return
        a["statut"] = "annulé" if r == "void" else ("gagné" if r else "perdu")
        a["score"] = f"{g['hs']}-{g['as']}"
        cote = a.get("cote_hugo") or a["cote_mini"]
        a["cote"], a["cote_source"] = cote, ("Hugo" if a.get("cote_hugo") else "estimée")
        a["mise"] = 1.0
        a["profit"] = 0.0 if r == "void" else round(cote - 1 if r else -1.0, 4)
        a["regle_le"] = dt.datetime.now(TZ).date().isoformat()
        self.dirty = True
        print(f"Réglé : {a['detail']} ({a['home']}-{a['away']}) → {a['statut']}")

    # ---- sauvegarde
    def sauver(self, git=False):
        if not self.dirty:
            return
        ALERTES.write_text(json.dumps(self.alertes, ensure_ascii=False, indent=1), encoding="utf-8")
        ETAT.write_text(json.dumps(self.etat), encoding="utf-8")
        self.dirty = False
        if git:
            git_push()

    # ---- boucle
    def tour(self) -> list:
        games = self.poll()
        self.games = {g["key"]: g for g in games}
        for g in games:
            if g["state"] == "in":
                self.H.add(g)
                try:
                    self.examiner(g)
                except Exception as ex:  # noqa: BLE001
                    print(f"Règles {g['key']} : {ex}")
        self.reponses()
        self.regler(self.games)
        return games


def prochain_match(games: list) -> dt.datetime | None:
    """Début du prochain match suivi d'ici demain 8 h (Paris). Relit aussi la journée d'aujourd'hui : le matin,
    les tableaux « en direct » américains montrent encore la veille."""
    now = now_utc()
    loc = now.astimezone(TZ)
    fin = loc.replace(hour=8, minute=0, second=0, microsecond=0)
    if loc.hour >= 7:   # la veille de 8 h incluse : le rapport lance la surveillance vers 7 h 45
        fin += dt.timedelta(days=1)
    tous = list(games)
    for fn in (poll_foot, poll_nhl, poll_nba):
        try:
            tous += fn(loc.date().isoformat())
        except Exception as ex:  # noqa: BLE001
            print(f"{fn.__name__} : programme du jour illisible ({ex})")
    d = [g["start"] for g in tous if g["state"] == "pre" and now - dt.timedelta(hours=1) <= g["start"] <= fin]
    return min(d) if d else None


def demander_relais():
    """Dit au workflow de se relancer (limite de durée atteinte alors qu'il reste des matchs)."""
    print("Durée maximale atteinte : relais demandé.")
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            f.write("relais=true\n")


def git_push():
    # l'identité sert aussi au « pull --rebase » : sans elle il échoue dès que main a avancé (2/1/2027, tirs cadrés non enregistrés)
    moi = ["git", "-c", "user.name=live-bot", "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com"]
    lance = lambda *c: subprocess.run([*moi, *c], cwd=HERE, check=False, capture_output=True, text=True, timeout=120)
    try:
        lance("add", "suivi/live", "suivi/paris", "suivi/cotes")
        lance("commit", "-q", "-m", f"Alertes live et second contrôle : {dt.datetime.now(TZ):%Y-%m-%d %H:%M}")
        for _ in range(3):
            tire = lance("pull", "--rebase", "--autostash", "-q")
            if tire.returncode:
                lance("rebase", "--abort")   # ne pas rester bloqué au milieu, sinon plus rien ne part de la journée
            pousse = lance("push", "-q")
            if pousse.returncode == 0:
                return
            time.sleep(5)
        print("git : sauvegarde impossible pour l'instant (nouvel essai plus tard) " + (tire.stderr or pousse.stderr).strip()[-200:])
    except Exception as ex:  # noqa: BLE001
        print(f"git : {ex}")


def resume(games: list, L: Live):
    actifs = [g for g in games if g["state"] == "in"]
    print(f"{dt.datetime.now(TZ):%H:%M:%S} · {len(actifs)} matchs en cours")
    for g in actifs:
        st = g["stats"]
        if g["sport"] == "Foot":
            s = f"tirs {st['h'].get('totalShots')}-{st['a'].get('totalShots')} cadrés {st['h'].get('shotsOnTarget')}-{st['a'].get('shotsOnTarget')} poss {st['h'].get('possessionPct')}"
        elif g["sport"] == "Hockey":
            s = f"sog {st['h'].get('sog')}-{st['a'].get('sog')}"
        else:
            s = f"QT {st['h'].get('q')}-{st['a'].get('q')} fav={g['fav']} {g['pfav']}"
        c = REGLES[g["sport"]](g, L.H, L.P)
        print(f"  {g['sport']:6} {g.get('league') or g.get('luid')} | {g['home']} {g['hs']}-{g['as']} {g['away']} {g['clock']} "
              f"(el {g['el']:.0f}) | {s} | {[(x['market'], x['side'], round(x['p'], 2)) for x in c]}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=345, help="durée max de la boucle")
    ap.add_argument("--une-passe", action="store_true")
    ap.add_argument("--test", action="store_true", help="envoie une alerte de test sur Telegram")
    ap.add_argument("--git", action="store_true", help="sauvegarde suivi/live dans le dépôt après chaque changement")
    ap.add_argument("--sans-profils", action="store_true")
    ap.add_argument("--sans-envoi", action="store_true", help="boucle normale, mais affiche les alertes au lieu de les envoyer")
    args = ap.parse_args()

    if args.test:
        a = {"sport": "Foot", "league": "Ligue des champions (TEST)", "home": "Arsenal", "away": "Real Madrid",
             "score_alerte": "0-1", "minute": "63'", "detail": "Les deux équipes marquent : oui",
             "pourquoi": "Arsenal domine mais n'a pas encore marqué",
             "raisons": ["📊 Tirs 14-4 · cadrés 6-1 · possession 64 % · corners 7-1",
                         "🔥 5 tirs à 0 sur les 15 dernières minutes",
                         "🔁 Arsenal : 6/9 matchs sans défaite quand elle encaisse le 1er but (saison)"],
             "proba": 0.62, "cote_mini": 1.61}
        txt = "🧪 ALERTE DE TEST (rien à jouer)\n\n" + message(a)
        mid = Telegram().send(txt)
        print(f"Alerte de test envoyée (message {mid})" if mid else "Alerte de test NON envoyée")
        sys.exit(0 if mid else 1)

    L = Live(envoyer=not (args.une_passe or args.sans_envoi))
    if not args.sans_profils:
        L.P.build(dt.datetime.now(TZ).date())
    if args.une_passe:
        games = L.tour()
        resume(games, L)
        return

    from verif import Verif   # second contrôle avant les matchs : absents, compositions, cotes
    V = Verif(lambda txt, silence: L.tg.send(txt, silencieux=silence) if L.envoyer else print(txt), git=args.git, essai=args.sans_envoi)

    def controle():
        try:
            V.tour()
        except Exception as ex:  # noqa: BLE001
            print(f"Second contrôle raté : {ex!r}")

    fin = time.time() + args.minutes * 60
    vide, dernier_git = 0, 0.0
    while time.time() < fin:
        t0 = time.time()
        controle()
        try:
            games = L.tour()
        except Exception as ex:  # noqa: BLE001
            print(f"Tour raté : {ex}")
            games = []
        bientot = now_utc() + dt.timedelta(minutes=CFG["attente_sortie_min"])
        actif = any(g["state"] == "in" or (g["state"] == "pre" and g["start"] <= bientot) for g in games)
        attente = any(a["statut"] == "en cours" for a in L.alertes)
        vide = 0 if actif else vide + 1
        if int(t0) % 600 < CFG["intervalle_s"]:
            resume(games, L)
        if L.dirty and (time.time() - dernier_git > 60 or not actif):
            L.sauver(git=args.git)
            dernier_git = time.time()
        if vide >= 3 and not (attente and vide < 20):   # plus rien en cours : attendre le prochain match, ou finir
            debut, ctrl = prochain_match(games), V.prochain(now_utc())
            if debut is None and ctrl is None:
                print("Plus aucun match suivi d'ici demain 8 h : arrêt.")
                L.sauver(git=args.git)
                return
            suite = [debut - dt.timedelta(minutes=10)] if debut else []
            suite += [ctrl] if ctrl else []
            reveil = min(fin, max(time.time() + 60, min(suite).timestamp()))
            print(f"Rien avant {min(suite).astimezone(TZ):%H:%M} : pause.")
            while time.time() < reveil:
                time.sleep(min(300, max(1, reveil - time.time())))
                L.reponses()   # les réponses de Hugo sur Telegram restent lues pendant la pause
                controle()
            vide = 0
            continue
        time.sleep(max(1.0, CFG["intervalle_s"] - (time.time() - t0)))
    L.sauver(git=args.git)
    demander_relais()


if __name__ == "__main__":
    main()
