#!/usr/bin/env python3
"""
Détection de séries statistiques (>= 90 %) pour les matchs de hockey du jour.

Marchés : vainqueur du match (prolongation et tirs au but inclus), buteur,
passeur, point (but ou passe) d'un joueur.

Pour chaque équipe et chaque joueur qui joue aujourd'hui, le script mesure le
taux de réussite sur plusieurs fenêtres (5, 10, 15, 20 derniers matchs, saison,
domicile ou extérieur selon le match du jour, face à l'adversaire du jour) et
garde les séries >= seuil. Chaque série est affichée avec :
  - le taux brut (ex. 9/10),
  - la taille d'échantillon,
  - une "proba réaliste" qui ramène la série vers la moyenne de saison du
    joueur/de l'équipe (régression vers la moyenne, prior de 20 matchs).

Ligues branchées : NHL (API officielle gratuite api-web.nhle.com).
Les autres ligues s'ajoutent via une classe "Adapter" (voir plus bas).

Aucune dépendance (Python 3.9+). Usage :
    python series_hockey.py                 # matchs du jour
    python series_hockey.py --date 2026-12-10
"""
from __future__ import annotations

import argparse
import datetime as dt
import re
from html.parser import HTMLParser
import html
import json
import os
import time
import uuid
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
REPORTS = HERE / "reports"

CFG = {
    "threshold": 0.90,      # taux minimum de la série
    "min_n": 5,             # taille d'échantillon minimale
    "windows": [5, 10, 15, 20],
    "prior_games": 20,      # force de la régression vers la moyenne de saison
    "min_real": 0.65,       # n'affiche que les paris dont la proba réaliste atteint ce seuil
    "min_cote": 1.30,       # cote Winamax minimale (cote estimée si la réelle manque)
    "min_value": 1.05,      # proba réaliste x cote Winamax minimale (value), quand la cote réelle est connue
    "tz_offset_hours": 1,   # heure de Paris (hiver)
}

UA = {"User-Agent": "Mozilla/5.0 (series-hockey personal script)"}


def get_json(url: str, cache_file: Path | None = None, retries: int = 3):
    if cache_file and cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))
    last = None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            if cache_file:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(json.dumps(data), encoding="utf-8")
            return data
        except Exception as e:  # réseau capricieux : on réessaie
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Échec {url} : {last}")


# --------------------------------------------------------------------------- #
# Fenêtre du rapport : le rapport de 8 h du jour J couvre les matchs qui
# commencent entre J 08:00 et J+1 08:00, heure de Paris (donc toute la nuit
# NHL/NBA jusqu'à 5 h et au-delà), pour pouvoir parier la veille au soir.
# --------------------------------------------------------------------------- #
def _paris_tz():
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo("Europe/Paris")
    except Exception:
        return dt.timezone(dt.timedelta(hours=1))


def report_window(day: dt.date):
    tz = _paris_tz()
    start = dt.datetime(day.year, day.month, day.day, 8, 0, tzinfo=tz)
    end = start + dt.timedelta(days=1)
    if os.environ.get("NUIT"):   # rapport exceptionnel : dès maintenant, matchs de la nuit pas encore commencés inclus
        start = min(start, dt.datetime.now(tz))
    return start, end


def in_report_window(iso: str, day: dt.date) -> bool:
    if not iso:
        return False
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return False
    if t.tzinfo is None:
        t = t.replace(tzinfo=dt.timezone.utc)
    start, end = report_window(day)
    return start <= t < end


def candidate_dates(day: dt.date) -> set:
    return {day.isoformat(), (day + dt.timedelta(days=1)).isoformat()}



# --------------------------------------------------------------------------- #
# Format commun
#   game = {"id", "date", "home", "away", "hs", "as", "players": [
#              {"id", "name", "team", "g", "a"} ...]}   (patineurs uniquement)
#   fixture = {"id", "date", "time_utc", "home", "away"}
# --------------------------------------------------------------------------- #
class NHLAdapter:
    label = "NHL"
    base = "https://api-web.nhle.com/v1"

    def __init__(self):
        self.cache = CACHE / "nhl"

    def season_start(self, day: dt.date) -> dt.date:
        y = day.year if day.month >= 9 else day.year - 1
        return dt.date(y, 10, 1)

    def fixtures(self, day: dt.date) -> list:
        data = get_json(f"{self.base}/schedule/{day.isoformat()}")
        out = []
        for wk in data.get("gameWeek", []):
            if wk.get("date") not in candidate_dates(day):
                continue
            for g in wk.get("games", []):
                if g.get("gameType") != 2 or not in_report_window(g.get("startTimeUTC", ""), day):
                    continue
                out.append({"id": g["id"], "date": wk["date"], "time_utc": g.get("startTimeUTC", ""),
                            "home": g["homeTeam"]["abbrev"], "away": g["awayTeam"]["abbrev"],
                            "home_name": g["homeTeam"].get("commonName", {}).get("default", g["homeTeam"]["abbrev"]),
                            "away_name": g["awayTeam"].get("commonName", {}).get("default", g["awayTeam"]["abbrev"])})
        return out

    def history(self, day: dt.date) -> list:
        ids, t1, sup = [], {}, {}
        d = self.season_start(day)
        while d < day:
            # les journées passées ne changent plus : cache permanent (sauf la veille)
            cf = self.cache / "score" / f"{d.isoformat()}.json" if d < day - dt.timedelta(days=1) else None
            sc = get_json(f"{self.base}/score/{d.isoformat()}", cf)
            for g in sc.get("games", []):
                if g.get("gameType") == 2 and g.get("gameState") in ("OFF", "FINAL"):
                    ids.append(g["id"])
                    if g.get("goals") is not None:   # buts du 1er tiers-temps par équipe
                        p1 = {g["homeTeam"]["abbrev"]: 0, g["awayTeam"]["abbrev"]: 0}
                        for b in g["goals"]:
                            if b.get("period") == 1 and b.get("teamAbbrev") in p1:
                                p1[b["teamAbbrev"]] += 1
                        t1[g["id"]] = p1
                        eq, pts = {k: 0 for k in p1}, defaultdict(int)   # avantage numérique : buts par équipe, points par joueur
                        for b in g["goals"]:
                            if b.get("strength") == "pp":
                                if b.get("teamAbbrev") in eq:
                                    eq[b["teamAbbrev"]] += 1
                                for i in [b.get("playerId"), *(x.get("playerId") for x in b.get("assists") or [])]:
                                    pts[i] += 1
                        sup[g["id"]] = (eq, pts)
            d += dt.timedelta(days=1)
        games = []
        for gid in dict.fromkeys(ids):
            b = get_json(f"{self.base}/gamecenter/{gid}/boxscore", self.cache / "box" / f"{gid}.json")
            players = []
            for side, team in (("homeTeam", b["homeTeam"]["abbrev"]), ("awayTeam", b["awayTeam"]["abbrev"])):
                st = (b.get("playerByGameStats") or {}).get(side) or {}
                for grp in ("forwards", "defense"):
                    for p in st.get(grp, []):
                        mn, sc = (p.get("toi") or "0:0").split(":")
                        players.append({"id": p["playerId"], "name": p["name"]["default"], "team": team,
                                        "g": p.get("goals", 0), "a": p.get("assists", 0), "sog": p.get("sog"),
                                        "toi": round(int(mn) + int(sc) / 60, 2), "pos": p.get("position"), "ppg": p.get("powerPlayGoals", 0),
                                        "pim": p.get("pim", 0), "pp": sup[gid][1][p["playerId"]] if gid in sup else 0})
            games.append({"id": gid, "date": b["gameDate"], "home": b["homeTeam"]["abbrev"],
                          "away": b["awayTeam"]["abbrev"], "hs": b["homeTeam"].get("score", 0),
                          "as": b["awayTeam"].get("score", 0), "p1": t1.get(gid), "ppb": sup[gid][0] if gid in sup else None, "players": players})
        games.sort(key=lambda g: (g["date"], g["id"]))
        return games


class LiigaAdapter:
    """Liiga (Finlande) : API JSON du site liiga.fi."""
    label = "Liiga"
    base = "https://liiga.fi/api/v2"

    def __init__(self):
        self.cache = CACHE / "liiga"
        self._games = None

    @staticmethod
    def season(day: dt.date) -> int:
        return day.year + 1 if day.month >= 7 else day.year

    def all_games(self, day: dt.date) -> list:
        if self._games is None:
            self._games = get_json(f"{self.base}/games?tournament=runkosarja&season={self.season(day)}")
        return self._games

    def fixtures(self, day: dt.date) -> list:
        out = []
        for g in self.all_games(day):
            if g.get("started") or not in_report_window(g.get("start") or "", day):
                continue
            h, a = g["homeTeam"]["teamName"], g["awayTeam"]["teamName"]
            out.append({"id": g["id"], "date": g["start"][:10], "time_utc": g["start"], "home": h, "away": a})
        return out

    def history(self, day: dt.date) -> list:
        season = self.season(day)
        games = []
        for g in self.all_games(day):
            if not g.get("ended") or g["start"][:10] >= day.isoformat():
                continue
            det = get_json(f"{self.base}/games/{season}/{g['id']}", self.cache / "game" / f"{g['id']}.json")
            goals, assists = defaultdict(int), defaultdict(int)
            for side in ("homeTeam", "awayTeam"):
                for e in g[side].get("goalEvents") or []:
                    if e.get("period", 0) >= 5 or "VL" in (e.get("goalTypes") or []):
                        continue  # but de tirs au but : ne compte pas pour le joueur
                    goals[e.get("scorerPlayerId")] += 1
                    for aid in e.get("assistantPlayerIds") or []:
                        assists[aid] += 1
            players = []
            for side, team in (("homeTeamPlayers", g["homeTeam"]["teamName"]),
                               ("awayTeamPlayers", g["awayTeam"]["teamName"])):
                for p in det.get(side) or []:
                    if p.get("line") is None or p.get("role") == "GOALIE" or p.get("removed"):
                        continue  # pas aligné ce soir-là, ou gardien
                    players.append({"id": p["id"], "name": f"{p['firstName'][:1]}. {p['lastName']}", "team": team,
                                    "g": goals.get(p["id"], 0), "a": assists.get(p["id"], 0)})
            games.append({"id": g["id"], "date": g["start"][:10], "home": g["homeTeam"]["teamName"],
                          "away": g["awayTeam"]["teamName"], "hs": g["homeTeam"].get("goals", 0),
                          "as": g["awayTeam"].get("goals", 0), "players": players})
        games.sort(key=lambda x: (x["date"], x["id"]))
        return games


class AHLAdapter:
    """AHL : flux HockeyTech public utilisé par theahl.com."""
    label = "AHL"
    base = "https://lscluster.hockeytech.com/feed/"
    keyq = "key=50c2cd9b5e18e390&client_code=ahl"

    def __init__(self):
        self.cache = CACHE / "ahl"
        self._sched = None

    def schedule(self) -> list:
        if self._sched is None:
            seasons = get_json(f"{self.base}?feed=modulekit&view=seasons&{self.keyq}&fmt=json")["SiteKit"]["Seasons"]
            sid = next(s["season_id"] for s in seasons
                       if s.get("career") == "1" and s.get("playoff") == "0" and "Regular" in s.get("season_name", ""))
            self._sched = get_json(f"{self.base}?feed=modulekit&view=schedule&season_id={sid}&{self.keyq}&fmt=json")["SiteKit"]["Schedule"]
        return self._sched

    def fixtures(self, day: dt.date) -> list:
        return [{"id": g["game_id"], "date": g["date_played"], "time_utc": g.get("GameDateISO8601", ""),
                 "home": g["home_team_name"], "away": g["visiting_team_name"]}
                for g in self.schedule() if g.get("date_played") in candidate_dates(day) and g.get("final") != "1"
                and in_report_window(g.get("GameDateISO8601", ""), day)]

    def history(self, day: dt.date) -> list:
        games = []
        for g in self.schedule():
            if g.get("final") != "1" or g.get("date_played", "") >= day.isoformat():
                continue
            cf = self.cache / "summary" / f"{g['game_id']}.json"
            if cf.exists():
                summ = json.loads(cf.read_text(encoding="utf-8"))
            else:
                raw = None
                for i in range(3):
                    try:
                        with urllib.request.urlopen(urllib.request.Request(
                                f"{self.base}index.php?feed=statviewfeed&view=gameSummary&game_id={g['game_id']}"
                                f"&{self.keyq}&lang=en&fmt=json", headers=UA), timeout=30) as r:
                            raw = r.read().decode("utf-8").strip()
                        break
                    except Exception:
                        time.sleep(1.5 * (i + 1))
                if raw is None:
                    continue
                summ = json.loads(raw[1:-1] if raw.startswith("(") else raw)
                cf.parent.mkdir(parents=True, exist_ok=True)
                cf.write_text(json.dumps(summ), encoding="utf-8")
            players = []
            for side, team in (("homeTeam", g["home_team_name"]), ("visitingTeam", g["visiting_team_name"])):
                for p in (summ.get(side) or {}).get("skaters") or []:
                    info, st = p.get("info", {}), p.get("stats", {})
                    players.append({"id": info.get("id"), "name": f"{(info.get('firstName') or ' ')[0]}. {info.get('lastName', '')}",
                                    "team": team, "g": int(st.get("goals") or 0), "a": int(st.get("assists") or 0)})
            p1 = {g["home_team_name"]: 0, g["visiting_team_name"]: 0}
            for per in summ.get("periods") or []:
                if str((per.get("info") or {}).get("id")) == "1":
                    for b in per.get("goals") or []:
                        dom = (b.get("team") or {}).get("id") == ((summ.get("homeTeam") or {}).get("info") or {}).get("id")
                        p1[g["home_team_name"] if dom else g["visiting_team_name"]] += 1
            games.append({"id": g["game_id"], "p1": p1 if summ.get("periods") else None, "date": g["date_played"], "home": g["home_team_name"],
                          "away": g["visiting_team_name"], "hs": int(g.get("home_goal_count") or 0),
                          "as": int(g.get("visiting_goal_count") or 0), "players": players})
        games.sort(key=lambda x: (x["date"], int(x["id"])))
        return games



def get_text(url: str, cache_file: Path | None = None, retries: int = 3) -> str:
    if cache_file and cache_file.exists():
        return cache_file.read_text(encoding="utf-8")
    last = None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                txt = r.read().decode("utf-8", "replace")
            if cache_file:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(txt, encoding="utf-8")
            return txt
        except Exception as e:
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Échec {url} : {last}")


def berlin_iso(date_dmy: str, hm: str) -> str:
    d, m, y = date_dmy.split(".")
    try:
        from zoneinfo import ZoneInfo
        t = dt.datetime(int(y), int(m), int(d), *map(int, hm.split(":")), tzinfo=ZoneInfo("Europe/Berlin"))
    except Exception:
        t = dt.datetime(int(y), int(m), int(d), *map(int, hm.split(":")), tzinfo=dt.timezone(dt.timedelta(hours=1)))
    return t.isoformat()


class _DELBox(HTMLParser):
    """Lit la page /boxscore d'un match DEL : équipes, score final, G/A par patineur."""

    def __init__(self):
        super().__init__()
        self.teams, self.score_rows, self.players = [], [], []
        self._h6 = self._cell = False
        self._buf = ""
        self._tbody = ""
        self._row = None
        self._href = None
        self._in_score = False
        self._table_idx = -1
        self._section = ""

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        cls = a.get("class") or ""
        if tag == "h6" and "team-meta__name" in cls:
            self._h6, self._buf = True, ""
        elif tag == "table":
            self._in_score = "scoreboard-table" in cls
            if "alc-table-stats" in cls:
                self._table_idx += 1
        elif tag == "tbody":
            self._tbody = cls
        elif tag == "tr":
            self._row, self._href = [], None
        elif tag in ("td", "th") and self._row is not None:
            self._cell, self._buf = True, ""
        elif tag == "a" and self._row is not None and "spielerdetails" in (a.get("href") or ""):
            self._href = a["href"]

    def handle_data(self, data):
        if self._h6 or self._cell:
            self._buf += data

    def handle_endtag(self, tag):
        if tag == "h6" and self._h6:
            self._h6 = False
            self.teams.append(" ".join(self._buf.split()))
        elif tag in ("td", "th") and self._cell:
            self._cell = False
            self._row.append(" ".join(self._buf.split()))
        elif tag == "tr" and self._row is not None:
            row, self._row = self._row, None
            if len(row) == 1:
                self._section = row[0]  # "Stürmer", "Verteidiger", "Torhüter"
                return
            if self._in_score and row and row[-1].isdigit():
                self.score_rows.append(row)
            elif (self._href and ("forward" in self._tbody or "defen" in self._tbody) and len(row) >= 5
                  and not self._section.lower().startswith("torh")):
                m = re.search(r"-(\d+)/details", self._href)
                try:
                    g, a = int(row[3]), int(row[4])
                except ValueError:
                    return
                self.players.append({"id": m.group(1) if m else row[2], "name": row[2].replace(" *", "").strip(),
                                     "side": self._table_idx, "g": g, "a": a})
        elif tag == "table":
            self._in_score = False
            self._tbody = ""
        elif tag == "tbody":
            self._tbody = ""  # les gardiens sont dans un tbody sans classe : on ne les compte pas


class DELAdapter:
    """DEL (Allemagne) : pages HTML de penny-del.org (calendrier par équipe + feuille de match)."""
    label = "DEL"
    base = "https://www.penny-del.org"

    def __init__(self):
        self.cache = CACHE / "del"
        self._rows = None

    def rows(self) -> list:
        if self._rows is not None:
            return self._rows
        first = get_text(f"{self.base}/teams/erc-ingolstadt/spielplan")
        slugs = list(dict.fromkeys(re.findall(r'href="/teams/([a-z0-9-]+)/spielplan"', first))) or ["erc-ingolstadt"]
        rows = {}
        for slug in slugs:
            html_ = first if slug == "erc-ingolstadt" else get_text(f"{self.base}/teams/{slug}/spielplan")
            for tr in re.findall(r"<tr>(.*?)</tr>", html_, flags=re.S):
                dm = re.search(r'team-result__date">\s*(\d{2}\.\d{2}\.\d{4})\s*(?:<br>\s*(\d{1,2}:\d{2}))?', tr)
                names = [" ".join(n.split()) for n in re.findall(r'team-meta__name">(.*?)</h6>', tr, flags=re.S)]
                if not dm or len(names) != 2:
                    continue
                link = re.search(r'href="(/statistik/spieldetails/[^"]+_(\d+))"', tr)
                key = link.group(2) if link else f"{dm.group(1)}|{names[0]}|{names[1]}"
                d, m, y = dm.group(1).split(".")
                rows[key] = {"id": key, "date": f"{y}-{m}-{d}", "time_utc": berlin_iso(dm.group(1), dm.group(2) or "19:30"),
                             "home": names[0], "away": names[1], "link": link.group(1) if link else None}
        self._rows = list(rows.values())
        return self._rows

    def fixtures(self, day: dt.date) -> list:
        return [{k: r[k] for k in ("id", "date", "time_utc", "home", "away")}
                for r in self.rows() if r["date"] in candidate_dates(day) and not r["link"]
                and in_report_window(r["time_utc"], day)]

    def history(self, day: dt.date) -> list:
        games = []
        for r in self.rows():
            if not r["link"] or r["date"] >= day.isoformat():
                continue
            page = get_text(f"{self.base}{r['link']}/boxscore", self.cache / "box" / f"{r['id']}.html")
            p = _DELBox()
            p.feed(page)
            if len(p.score_rows) < 2:
                continue
            teams = [r["home"], r["away"]]
            players = [{"id": f"{x['id']}", "name": x["name"], "team": teams[x["side"]] if x["side"] in (0, 1) else "?",
                        "g": x["g"], "a": x["a"]} for x in p.players]
            games.append({"id": r["id"], "date": r["date"], "home": r["home"], "away": r["away"],
                          "hs": int(p.score_rows[0][-1]), "as": int(p.score_rows[1][-1]), "players": players})
        games.sort(key=lambda x: (x["date"], x["id"]))
        return games


ADAPTERS = [NHLAdapter, AHLAdapter]   # + KHL ci-dessous ; Liiga et DEL gardées dans le code mais plus suivies (Hugo, 24/12/2026)
try:  # KHL : feuilles de match PDF de khl.ru (pypdf) + calendrier OddsPapi
    from khl import KHLAdapter
    import pypdf  # noqa: F401
    ADAPTERS.append(KHLAdapter)
except ImportError as _e:
    print(f"KHL désactivée : {_e}")


# --------------------------------------------------------------------------- #
# Moteur de séries
# --------------------------------------------------------------------------- #
def realistic(k: int, n: int, base: float, prior: int) -> float:
    """Régression vers la moyenne de saison : (k + prior*base) / (n + prior)."""
    return (k + prior * base) / (n + prior)


def scan_series(outcomes: list, venue_flags: list, opp_list: list, today_venue: str, today_opp: str,
                cfg: dict, league_base: float) -> list:
    """outcomes : liste chronologique de 0/1. Retourne les séries >= seuil.
    La moyenne de référence = taux de saison du sujet, lui-même ramené vers la moyenne de la ligue."""
    n_all = len(outcomes)
    if n_all == 0:
        return []
    base = realistic(sum(outcomes), n_all, league_base, cfg["prior_games"])
    cands = []
    for w in cfg["windows"]:
        if n_all >= w:
            cands.append((f"{w} derniers matchs", outcomes[-w:]))
    cands.append(("saison", outcomes))
    ven = [o for o, v in zip(outcomes, venue_flags) if v == today_venue]
    cands.append(("saison à domicile" if today_venue == "H" else "saison à l'extérieur", ven))
    ven_last = ven[-10:]
    if len(ven) > 10:
        cands.append(("10 derniers " + ("à domicile" if today_venue == "H" else "à l'extérieur"), ven_last))
    h2h = [o for o, op in zip(outcomes, opp_list) if op == today_opp]
    cands.append((f"contre {today_opp} cette saison", h2h))
    # série en cours (consécutive)
    streak = 0
    for o in reversed(outcomes):
        if o:
            streak += 1
        else:
            break
    out, seen = [], set()
    for name, seq in cands:
        n = len(seq)
        k = sum(seq)
        if n < cfg["min_n"] or k / n < cfg["threshold"]:
            continue
        key = (k, n)
        if key in seen:
            continue
        seen.add(key)
        out.append({"window": name, "k": k, "n": n, "rate": k / n,
                    "real": realistic(k, n, base, cfg["prior_games"]), "season": sum(outcomes) / n_all, "streak": streak})
    return out


def analyse(adapter, day: dt.date, cfg: dict):
    fixtures = adapter.fixtures(day)
    if not fixtures:
        return [], {"games": 0, "patterns_tested": 0}
    hist = adapter.history(day)
    team_games = defaultdict(list)
    for g in hist:
        team_games[g["home"]].append(g)
        team_games[g["away"]].append(g)
    # taux moyens de la ligue par marché (référence de la régression vers la moyenne)
    rows = [p for g in hist for p in g["players"]]
    lb = {"Vainqueur": 0.5,
          "Buteur": sum(p["g"] >= 1 for p in rows) / max(1, len(rows)),
          "Passeur": sum(p["a"] >= 1 for p in rows) / max(1, len(rows)),
          "Point": sum(p["g"] + p["a"] >= 1 for p in rows) / max(1, len(rows))}
    findings, tested = [], 0
    for fx in fixtures:
        for team, opp, venue in ((fx["home"], fx["away"], "H"), (fx["away"], fx["home"], "A")):
            tg = team_games.get(team, [])
            if not tg:
                continue
            # ---- vainqueur
            wins = [1 if ((g["hs"] > g["as"]) == (g["home"] == team)) else 0 for g in tg]
            vflags = ["H" if g["home"] == team else "A" for g in tg]
            opps = [g["away"] if g["home"] == team else g["home"] for g in tg]
            tested += len(cfg["windows"]) + 4
            for s in scan_series(wins, vflags, opps, venue, opp, cfg, lb["Vainqueur"]):
                findings.append({"league": adapter.label, "fixture": fx, "subject": team, "market": "Vainqueur",
                                 "detail": f"{team} gagne", **s})
            # ---- joueurs : ceux qui ont joué le dernier match de l'équipe (proxy de l'alignement)
            last = tg[-1]
            roster = {p["id"]: p["name"] for p in last["players"] if p["team"] == team}
            for pid, pname in roster.items():
                seq = []  # (g, a, venue, opp) pour les matchs joués par le joueur
                for g in tg:
                    for p in g["players"]:
                        if p["id"] == pid and p["team"] == team:
                            seq.append((p["g"], p["a"], "H" if g["home"] == team else "A",
                                        g["away"] if g["home"] == team else g["home"]))
                            break
                if len(seq) < cfg["min_n"]:
                    continue
                vf = [x[2] for x in seq]
                op = [x[3] for x in seq]
                for market, fn, verb in (("Buteur", lambda x: x[0] >= 1, "marque"),
                                         ("Passeur", lambda x: x[1] >= 1, "fait au moins 1 passe"),
                                         ("Point", lambda x: x[0] + x[1] >= 1, "fait au moins 1 point")):
                    oc = [1 if fn(x) else 0 for x in seq]
                    tested += len(cfg["windows"]) + 4
                    for s in scan_series(oc, vf, op, venue, opp, cfg, lb[market]):
                        findings.append({"league": adapter.label, "fixture": fx, "subject": pname, "team": team,
                                         "player_id": pid,
                                         "market": market, "detail": f"{pname} ({team}) {verb}", **s})
    # une ligne par sujet/marché : on garde la fenêtre la plus solide (plus grand n, puis taux)
    best = {}
    for f in findings:
        key = (f["fixture"]["id"], f["subject"], f["market"])
        if key not in best or (f["real"], f["n"]) > (best[key]["real"], best[key]["n"]):
            others = best.get(key, {}).get("all", [])
            best[key] = {**f, "all": others}
        best[key]["all"].append(f"{f['k']}/{f['n']} ({f['window']})")
    res = sorted((f for f in best.values() if f["real"] >= cfg.get("min_real", 0)), key=lambda f: -f["real"])
    return res, {"games": len(fixtures), "patterns_tested": tested, "history": len(hist)}


# --------------------------------------------------------------------------- #
# Rapport
# --------------------------------------------------------------------------- #
def fmt_time(iso: str, tzh: int) -> str:
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return t.astimezone(dt.timezone(dt.timedelta(hours=tzh))).strftime("%H:%M")
    except ValueError:
        return ""


def render(all_res: list, stats: dict, day: dt.date, cfg: dict) -> str:
    """Rapport détaillé (pièce jointe du run) : chaque pari retenu avec ses arguments pour et contre."""
    e = html.escape
    cards = ""
    for f in all_res:
        fx = f["fixture"]
        cote = f.get("cote") or f.get("cote_est")
        cards += (f"<div class='c'><div class='t'><b>{e(f['detail'])}</b><span>{str(cote).replace('.', ',')}"
                  f"{'' if f.get('cote') else ' <i>estimée</i>'}</span></div>"
                  f"<div class='m'>{e(f['league'])} · {e(fx['home'])}–{e(fx['away'])} · {fmt_time(fx['time_utc'], cfg['tz_offset_hours'])}"
                  f" · proba {f['real']*100:.0f} % · value {f['value']:.2f}".replace(".", ",") + "</div>"
                  + "".join(f"<div class='p'>✅ {e(x)}</div>" for x in f.get("pour", []))
                  + "".join(f"<div class='n'>⚠️ {e(x)}</div>" for x in f.get("contre", [])) + "</div>")
    if not cards:
        cards = "<p>Aucun pari entre les cotes demandées aujourd'hui.</p>"
    st = "".join(f"<li>{e(k)} : {v['games']} matchs, {v.get('history', 0)} matchs d'historique, {v.get('found', 0)} paris étudiés"
                 + (f" — erreur : {e(v['error'])}" if v.get("error") else "") + "</li>" for k, v in stats.items())
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Paris du {day}</title>
<style>body{{font-family:system-ui,sans-serif;margin:16px;background:#fafafa;color:#1d1d1f}}.c{{background:#fff;border-radius:10px;
padding:10px 12px;margin:10px 0;box-shadow:0 1px 3px #0002}}.t{{display:flex;justify-content:space-between;gap:8px}}.t span{{font-weight:700}}
.m{{color:#666;font-size:13px;margin:4px 0}}.p,.n{{font-size:13px}}.n{{color:#b00020}}i{{font-weight:400;color:#888}}</style></head><body>
<h1>Paris du {day.strftime('%d.%m.%Y')}</h1>
<p>Modèle de proba (forme, adversaire, domicile/extérieur, fatigue, joueurs, blessures). Au plus 5 paris par sport,
cote entre 1,30 et 2,00, un seul par match, plus 3 paris fun par sport (1,70 à 4,00). « Value » = proba × cote (indicatif).</p>{cards}
<h3>Couverture</h3><ul>{st}</ul></body></html>"""


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #
def telegram_summary(all_res: list, stats: dict, day: dt.date, cfg: dict, per_league: int = 5) -> list:
    """Résumé Telegram : les meilleures séries de chaque ligue (sinon une ligue chargée noie les autres).
    Retourne une liste de messages de moins de 4000 caractères."""
    lines = [f"📊 Séries ≥ {cfg['threshold']*100:.0f} % – {day.strftime('%d.%m.%Y')}"]
    if not all_res:
        lines.append("Aucune série au-dessus du seuil aujourd'hui.")
    by_league = defaultdict(list)
    for f in all_res:
        by_league[f["league"]].append(f)
    for league, fs in by_league.items():
        lines.append(f"\n━━ {league} ({len(fs)} séries) ━━")
        for f in fs[:per_league]:
            fx = f["fixture"]
            lines.append(f"• {f['detail']}\n  {fx['home']}–{fx['away']} {fmt_time(fx['time_utc'], cfg['tz_offset_hours'])} | "
                         f"série {f['k']}/{f['n']} ({f['window']}) | saison {f['season']*100:.0f} % | "
                         f"réaliste {f['real']*100:.0f} %"
                         + (f" | cote {f['cote']:.2f}".replace(".", ",") if f.get("cote") else ""))
        if len(fs) > per_league:
            lines.append(f"  … et {len(fs) - per_league} autres dans le rapport joint.")
    cov = ", ".join(f"{k} {v['games']} matchs" + (" (erreur)" if v.get("error") else "")
                    for k, v in stats.items() if v.get("games") or v.get("error"))
    lines.append(f"\nCouverture : {cov or 'aucun match aujourd hui'}")
    lines.append("Proba réaliste = série corrigée par la saison. Aucune série ne garantit le résultat.")
    msgs, cur = [], ""
    for ln in lines:
        if len(cur) + len(ln) + 1 > 3900:
            msgs.append(cur)
            cur = ""
        cur += ln + "\n"
    return msgs + [cur]


def telegram_send(token: str, chat_id: str, texts: list, file_path: Path):
    base = f"https://api.telegram.org/bot{token}"
    for text in texts:
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}).encode()
        urllib.request.urlopen(urllib.request.Request(f"{base}/sendMessage", data=data), timeout=30).read()
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{file_path.name}\"\r\n"
            f"Content-Type: text/html\r\n\r\n").encode() + file_path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{base}/sendDocument", data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    urllib.request.urlopen(req, timeout=60).read()


def filtre_cote_value(all_res: list, cfg: dict):
    """Garde les paris assez payés : cote (réelle, sinon estimée) >= min_cote,
    et proba réaliste x cote réelle >= min_value. La cote estimée ne sert qu'au seuil de cote :
    elle est déduite de la proba (1 / (proba x 1,07)), sa value vaut toujours ~0,93."""
    min_cote, min_value = cfg.get("min_cote", 0), cfg.get("min_value", 0)
    keep = []
    for f in all_res:
        cote = f.get("cote")
        if cote:
            ok = cote >= min_cote and f["real"] * cote >= min_value
        else:
            ok = 1 / (f["real"] * 1.07) >= min_cote
        if ok:
            keep.append(f)
    return keep, len(all_res) - len(keep)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--config", default=str(HERE / "series_config.json"))
    args = ap.parse_args()
    cfg = dict(CFG)
    if Path(args.config).exists():
        cfg.update(json.loads(Path(args.config).read_text(encoding="utf-8")))
    # Les matchs NHL de "ce soir" en Europe ont lieu à la date américaine du jour
    day = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    all_res, stats = [], {}
    adapters = [A() for A in ADAPTERS]
    try:  # football + NBA (fichier séparé)
        from sports_espn import sport_adapters
        adapters += sport_adapters()
    except Exception as ex:
        stats["Football/NBA"] = {"games": 0, "patterns_tested": 0, "error": f"module : {ex}"}
    import analyse_modele as AM
    cands = []
    for ad in adapters:
        try:
            res, st = AM.candidats(ad, day)
            st["found"] = len(res)
        except Exception as ex:
            res, st = [], {"games": 0, "patterns_tested": 0, "error": str(ex)}
        cands += res
        stats[ad.label] = st
    try:  # tirs cadrés NHL : bet365 ouvre ce marché entre 7 h 45 et 10 h, live.py lit les cotes à 10 h 40 et choisit
        import tirs_joueurs
        tirs_joueurs.garder(day, [f for f in cands if tirs_joueurs.est_tirs(f)])
        cands = [f for f in cands if not tirs_joueurs.est_tirs(f)]
    except Exception as ex:
        print(f"Tirs cadrés : erreur {ex!r}")
    try:  # cotes Winamax (OddsPapi) : f["cote"]. Une requête par groupe de 5 compétitions, quel que soit le nombre de paris
        import cotes_winamax
        cotes_winamax.ajouter_cotes(cands)
        cotes_winamax.ajouter_reperes(cands)
    except Exception as ex:
        print(f"Cotes Winamax : erreur {ex}")
        for f in cands:
            f.setdefault("cote", None)
    all_res = AM.selection(cands)
    if os.environ.get("NUIT"):
        all_res = AM.carte_nba(cands, all_res)
    nb = lambda st: sum(f["statut_conseil"] == st for f in all_res)
    print(f"Sélection : {nb('conseil')} conseillés, {nb('si_cote')} à vérifier, {nb('avis')} avis, {nb('info')} pour info, {sum(f.get('partie') == 'safe' for f in all_res)} safe, {sum(bool(f.get('fun')) for f in all_res)} fun, sur {len(cands)} candidats")
    try:  # carnet de cotes : toutes les vraies cotes du matin, réglées demain (quels marchés rapportent ?)
        import carnet
        carnet.enregistrer(day, cands, cotes_winamax.STATS["requests"])
    except Exception as ex:
        print(f"Carnet de cotes : erreur à l'enregistrement {ex!r}")
    try:  # tennis : cotes du vainqueur gardées dans le carnet, sans pari conseillé
        import tennis
        lignes, req = tennis.relever(day)
        all_res += tennis.choisir(lignes, AM.SEL)
        lignes = [{k: v for k, v in c.items() if k != "resume"} for c in lignes]
        if lignes or req:
            carnet.ajouter(day, lignes, req)
    except Exception as ex:
        print(f"Tennis : erreur {ex!r}")
    if not args.date:
        try:  # alertes sur ses équipes et ses joueurs (liste privée, lue sur Telegram : ne rien imprimer d'elle)
            import alertes_perso
            alertes_perso.preparer(cands)
        except Exception as ex:
            print(f"Alertes sur mesure : erreur {type(ex).__name__}")
    try:  # « Demande au goat » (appli) : toutes les probas du jour, sans effet sur les paris
        import demande
        demande.ecrire(day, cands, adapters)
    except Exception as ex:
        print(f"Demande au goat : erreur {ex!r}")
    try:  # suivi des gains et pertes : sauvegarde des paris du jour (suivi/paris/)
        import suivi
        suivi.enregistrer_paris(day, all_res, {**cfg, "min_real": 0}, {
            "matchs": sum(v.get("games") or 0 for v in stats.values()), "etudies": len(cands), "carte": AM.carte_du_jour(cands)})
    except Exception as ex:
        print(f"Suivi : erreur à l'enregistrement {ex}")
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"series_{day.isoformat()}.html"
    out.write_text(render(all_res, stats, day, cfg), encoding="utf-8")
    print(f"Rapport : {out}")
    tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    chat = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if os.environ.get("SUIVI_TELEGRAM"):  # le message court + le fichier unique sont envoyés par suivi.py
        tok = chat = ""
    if tok and chat:
        telegram_send(tok, chat, telegram_summary(all_res, stats, day, cfg), out)
        print("Envoyé sur Telegram.")
    else:
        print(f"Telegram non configuré : TELEGRAM_TOKEN {'présent' if tok else 'ABSENT'}, "
              f"TELEGRAM_CHAT_ID {'présent' if chat else 'ABSENT'}")
    for k, v in stats.items():
        print(f"  [{k}] matchs du jour {v['games']}, historique {v.get('history', 0)}, testées {v['patterns_tested']}, "
              f"retenues {v.get('found', 0)}" + (f", ERREUR {v['error']}" if v.get("error") else ""))
    for f in all_res:
        print(f"  {f['league']} | {f['fixture']['home']}-{f['fixture']['away']} | {f['market']} | {f['detail']} | "
              f"{f.get('partie')} {f['statut_conseil']} | proba {f['real']*100:.0f}% (modèle {f['real_modele']*100:.0f}%) | cote {AM.cote_ref(f) or f.get('cote_est')} ({f['cote_source']}), mini {f['cote_mini']} | "
              f"value {f['value']} | contre : {' / '.join(f['contre']) or '-'}")
    return out


if __name__ == "__main__":
    main()
