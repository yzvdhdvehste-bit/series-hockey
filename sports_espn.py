"""
Football (7 compétitions) et NBA pour le rapport des séries, via l'API publique ESPN.

Source : site.api.espn.com (gratuite, sans clé, mais NON officielle : ESPN peut
changer le format ou couper l'accès sans prévenir). Si une ligue tombe en erreur,
elle apparaît en « erreur » dans la couverture du rapport et le reste continue.

Marchés
  Football : vainqueur, vainqueur ou nul, les deux équipes marquent (oui/non),
             plus/moins de buts dans le match, buteur, joueur décisif (but ou passe),
             tirs de l'équipe (plus/moins), tirs cadrés de l'équipe (plus/moins).
  NBA      : vainqueur (prolongation incluse), vainqueur du 1er quart-temps,
             points de l'équipe (plus/moins), total de points du match (plus/moins).

Pour les marchés à seuil (plus/moins), on garde pour chaque équipe la ligne la
plus exigeante qui atteint encore la série ≥ seuil. Les lignes « évidentes »
(réussies par au moins 80 % de toute la ligue) sont ignorées : elles n'apprennent rien.
"""
from __future__ import annotations

import datetime as dt
import json
from zoneinfo import ZoneInfo
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor

from series_hockey import CACHE, get_json, realistic, report_window, scan_series

ESPN = "https://site.api.espn.com/apis/site/v2/sports"
TRIVIAL = 0.80  # une ligne que 80 % de la ligue passe n'est pas une info


def _months(start: dt.date, end: dt.date):
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _num(x, default=None):
    try:
        return float(str(x).replace("%", ""))
    except (TypeError, ValueError):
        return default


def _stat(stats: list, *names):
    for s in stats or []:
        if s.get("name") in names:
            v = s.get("value", s.get("displayValue"))
            return _num(v)
    return None


PARIS = ZoneInfo("Europe/Paris")


def paris_window(day: dt.date):
    """Fenêtre du rapport du jour J, commune à tous les sports (report_window du moteur) :
    un match de la nuit est dans le rapport de la veille."""
    return report_window(day)


def _before_window(e, day: dt.date) -> bool:
    try:
        ko = dt.datetime.fromisoformat(e.get("date", "").replace("Z", "+00:00"))
    except ValueError:
        return e.get("date", "")[:10] < day.isoformat()
    return ko < paris_window(day)[0]


class EspnAdapter:
    sport = ""
    slug = ""
    label = ""
    season_month_day = (8, 1)

    def __init__(self):
        self.cache = CACHE / "espn" / self.slug.replace("/", "_")

    def season_start(self, day: dt.date) -> dt.date:
        m, d = self.season_month_day
        y = day.year if (day.month, day.day) >= (m, d) else day.year - 1
        return dt.date(y, m, d)

    def scoreboard(self, q: str, cache_ok: bool):
        cf = self.cache / "sb" / f"{q}.json" if cache_ok else None
        return get_json(f"{ESPN}/{self.sport}/{self.slug}/scoreboard?dates={q}&limit=1000", cf).get("events", [])

    def keep(self, ev) -> bool:
        return True

    def events_before(self, day: dt.date) -> list:
        evs = []
        start = self.season_start(day)
        for y, m in _months(start, day):
            done = (y, m) < (day.year, day.month) and (day - dt.date(y, m, 1)).days > 40
            evs += self.scoreboard(f"{y}{m:02d}", done)
        out = {}
        for e in evs:
            st = e.get("status", {}).get("type", {})
            d = e.get("date", "")[:10]
            # matchs terminés commencés avant le début de la fenêtre du jour : inclut la nuit passée (NBA)
            if st.get("completed") and start.isoformat() <= d and _before_window(e, day) and self.keep(e):
                out[e["id"]] = e
        return sorted(out.values(), key=lambda e: e["date"])

    def fixtures(self, day: dt.date) -> list:
        """Matchs du rapport du jour J : coup d'envoi dans report_window(J), heure de Paris
        (règle de Hugo : un match de la nuit doit être dans le rapport de la veille pour pouvoir parier)."""
        start, end = paris_window(day)
        out, seen = [], set()
        evs = []
        veille = [start.date() - dt.timedelta(days=1)] if start.hour < 8 else []   # nuit : encore la veille aux États-Unis
        for d in (*veille, day, day + dt.timedelta(days=1)):  # ESPN range par date américaine : on prend J et J+1
            evs += self.scoreboard(d.strftime("%Y%m%d"), False)
        for e in evs:
            if e["id"] in seen or e.get("status", {}).get("type", {}).get("state") != "pre" or not self.keep(e):
                continue
            try:
                ko = dt.datetime.fromisoformat(e.get("date", "").replace("Z", "+00:00"))
            except ValueError:
                continue
            if not (start <= ko < end):
                continue
            seen.add(e["id"])
            c = e["competitions"][0]["competitors"]
            h = next(x for x in c if x["homeAway"] == "home")
            a = next(x for x in c if x["homeAway"] == "away")
            out.append({"id": e["id"], "date": day.isoformat(), "time_utc": e.get("date", ""),
                        "home": h["team"].get("abbreviation", h["team"]["id"]),
                        "away": a["team"].get("abbreviation", a["team"]["id"]),
                        "home_id": h["team"]["id"], "away_id": a["team"]["id"],
                        "home_name": h["team"].get("displayName", ""), "away_name": a["team"].get("displayName", "")})
        return out


# --------------------------------------------------------------------------- #
# Moteur commun : séries binaires et séries à seuil (plus / moins)
# --------------------------------------------------------------------------- #
class SeriesBuilder:
    def __init__(self, label, fx, cfg):
        self.label, self.fx, self.cfg = label, fx, cfg
        self.findings, self.tested = [], 0

    def binary(self, subject, market, detail, outcomes, venues, opps, venue, opp, base, team=None, player_id=None,
               check=None):
        self.tested += len(self.cfg["windows"]) + 4
        for s in scan_series(outcomes, venues, opps, venue, opp, self.cfg, base):
            f = {"league": self.label, "fixture": self.fx, "subject": subject, "team": team,
                 "market": market, "detail": detail, **s}
            if player_id is not None:
                f["player_id"] = player_id
            if check:
                f["check"] = check  # forme machine du pari, pour le régler le lendemain (settle)
            self.findings.append(f)

    def lines(self, subject, market, what, values, venues, opps, venue, opp, lines, league_vals, unit, check=None):
        """values : liste chronologique de nombres. Teste plus de X.5 et moins de X.5."""
        n_league = max(1, len(league_vals))
        for direction in ("over", "under"):
            order = sorted(lines, reverse=(direction == "over"))  # la plus exigeante d'abord
            for ln in order:
                hit = (lambda v: v > ln) if direction == "over" else (lambda v: v < ln)
                base = sum(hit(v) for v in league_vals) / n_league
                if base >= TRIVIAL:
                    continue
                oc = [1 if hit(v) else 0 for v in values]
                self.tested += len(self.cfg["windows"]) + 4
                ss = scan_series(oc, venues, opps, venue, opp, self.cfg, base)
                if ss:
                    word = "plus de" if direction == "over" else "moins de"
                    for s in ss:
                        self.findings.append({"league": self.label, "fixture": self.fx,
                                              "subject": subject, "market": f"{market} ({word})",
                                              "detail": f"{what} : {word} {ln} {unit}", **s,
                                              "check": {**(check or {}), "op": direction, "line": ln}})
                    break  # ligne la plus exigeante trouvée pour ce sens


def best_per_key(findings, cfg=None):
    best = {}
    for f in findings:
        key = (f["fixture"]["id"], f["subject"], f["market"])
        if key not in best or (f["real"], f["n"]) > (best[key]["real"], best[key]["n"]):
            best[key] = {**f, "all": best.get(key, {}).get("all", [])}
        best[key]["all"].append(f"{f['k']}/{f['n']} ({f['window']})")
    floor = (cfg or {}).get("min_real", 0)  # même seuil de proba réaliste que le hockey
    return sorted((f for f in best.values() if f["real"] >= floor), key=lambda f: -f["real"])


def team_view(games, tid):
    """Matchs d'une équipe, du point de vue de l'équipe."""
    out = []
    for g in games:
        if tid not in (g["home_id"], g["away_id"]):
            continue
        home = g["home_id"] == tid
        out.append({"g": g, "home": home, "venue": "H" if home else "A",
                    "opp": g["away"] if home else g["home"],
                    "for": g["hs"] if home else g["as"], "against": g["as"] if home else g["hs"],
                    "side": "h" if home else "a"})
    return out


# --------------------------------------------------------------------------- #
# Football
# --------------------------------------------------------------------------- #
SOCCER_LEAGUES = [
    ("eng.1", "Premier League"), ("ger.1", "Bundesliga"), ("fra.1", "Ligue 1"), ("esp.1", "Liga"), ("ita.1", "Serie A"),
    ("uefa.champions", "Ligue des champions"), ("uefa.europa", "Ligue Europa"),
    ("uefa.europa.conf", "Ligue Europa Conférence"),
]
CHAMPIONNATS = {"Premier League", "Bundesliga", "Ligue 1", "Liga", "Serie A"}   # paris proposés ; les coupes ne servent que d'historique
GOAL_LINES = [0.5, 1.5, 2.5, 3.5, 4.5]
SHOT_LINES = [6.5, 8.5, 10.5, 12.5, 14.5, 16.5, 18.5, 20.5]
SOT_LINES = [1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5]


class SoccerPool:
    """Historique commun aux 7 compétitions (un club joue championnat + coupe d'Europe)."""
    _games = None
    _errors = {}

    @classmethod
    def games(cls, day: dt.date) -> list:
        if cls._games is not None:
            return cls._games
        allg = {}
        for slug, label in SOCCER_LEAGUES:
            ad = SoccerAdapter(slug, label)
            try:
                for e in ad.events_before(day):
                    g = ad.parse(e)
                    if g:
                        allg[g["id"]] = g
            except Exception as ex:  # une compétition en panne n'arrête pas les autres
                cls._errors[label] = str(ex)
        cls._games = sorted(allg.values(), key=lambda g: g["date"])
        return cls._games


class SoccerAdapter(EspnAdapter):
    sport = "soccer"
    season_month_day = (7, 1)

    def __init__(self, slug, label):
        self.slug, self.label = slug, label
        super().__init__()

    def parse(self, e) -> dict | None:
        s = get_json(f"{ESPN}/soccer/{self.slug}/summary?event={e['id']}",
                     self.cache.parent / "summary" / f"{e['id']}.json")
        comp = e["competitions"][0]["competitors"]
        h = next(x for x in comp if x["homeAway"] == "home")
        a = next(x for x in comp if x["homeAway"] == "away")
        g = {"id": e["id"], "date": e["date"][:10], "comp": self.label,
             "home": h["team"].get("abbreviation", h["team"]["id"]), "away": a["team"].get("abbreviation", a["team"]["id"]),
             "home_id": h["team"]["id"], "away_id": a["team"]["id"],
             "hs": int(_num(h.get("score"), 0)), "as": int(_num(a.get("score"), 0)),
             "winner": "h" if h.get("winner") else ("a" if a.get("winner") else None),
             "shots": {}, "sot": {}, "players": []}
        for t in (s.get("boxscore") or {}).get("teams", []):
            side = "h" if t.get("homeAway") == "home" else "a"
            g["shots"][side] = _stat(t.get("statistics"), "totalShots", "shots")
            g["sot"][side] = _stat(t.get("statistics"), "shotsOnTarget", "shotsOnGoal")
        for r in s.get("rosters") or []:
            side = "h" if r.get("homeAway") == "home" else "a"
            tid = g["home_id"] if side == "h" else g["away_id"]
            for p in r.get("roster") or []:
                played = p.get("starter") or p.get("subbedIn") or (_stat(p.get("stats"), "appearances") or 0) >= 1
                if not played:
                    continue
                pos = (p.get("position") or {}).get("abbreviation", "")
                g["players"].append({"id": p["athlete"]["id"], "name": p["athlete"].get("displayName", "?"),
                                     "team_id": tid, "gk": pos == "G", "starter": bool(p.get("starter")),
                                     "g": int(_stat(p.get("stats"), "totalGoals") or 0),
                                     "a": int(_stat(p.get("stats"), "goalAssists") or 0)})
        mt = {}   # buts à la mi-temps
        for t in ((s.get("header") or {}).get("competitions") or [{}])[0].get("competitors") or []:
            ls = t.get("linescores") or []
            if ls:
                mt["h" if t.get("homeAway") == "home" else "a"] = _num(ls[0].get("displayValue", ls[0].get("value")))
        g["mt"] = [mt.get("h"), mt.get("a")] if mt.get("h") is not None and mt.get("a") is not None else None
        g["stats"] = {g["home"]: {"goals": g["hs"], "shots": g["shots"].get("h"), "sot": g["sot"].get("h")},
                      g["away"]: {"goals": g["as"], "shots": g["shots"].get("a"), "sot": g["sot"].get("a")}}
        # Le vainqueur d'un match de coupe aux tirs au but n'est pas compté comme une victoire « 90 min »
        if g["hs"] != g["as"]:
            g["winner"] = "h" if g["hs"] > g["as"] else "a"
        else:
            g["winner"] = None
        return g

    def history(self, day: dt.date) -> list:
        return SoccerPool.games(day)

    def result(self, event_id) -> dict | None:
        """Match terminé au format de l'historique (None s'il n'est pas fini)."""
        s = get_json(f"{ESPN}/soccer/{self.slug}/summary?event={event_id}")
        comp = (s.get("header") or {}).get("competitions", [{}])[0]
        if not (comp.get("status") or {}).get("type", {}).get("completed"):
            return None
        cache_file = self.cache.parent / "summary" / f"{event_id}.json"
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(s), encoding="utf-8")
        ev = {"id": str(event_id), "date": comp.get("date", ""), "competitions": [comp]}
        return self.parse(ev)

    def analyse(self, day: dt.date, cfg: dict):
        fixtures = self.fixtures(day)
        if not fixtures:
            return [], {"games": 0, "patterns_tested": 0}
        hist = SoccerPool.games(day)
        if not hist:
            raise RuntimeError(SoccerPool._errors.get(self.label, "aucun historique"))
        # références de ligue (moyennes) sur la compétition elle-même quand elle a assez de matchs
        own = [g for g in hist if g["comp"] == self.label]
        ref = own if len(own) >= 40 else hist
        totals = [g["hs"] + g["as"] for g in ref]
        shots = [g["shots"][s] for g in ref for s in "ha" if g["shots"].get(s) is not None]
        sots = [g["sot"][s] for g in ref for s in "ha" if g["sot"].get(s) is not None]
        rows = [p for g in ref for p in g["players"] if not p["gk"]]
        base = {"win": sum(g["winner"] is not None for g in ref) / max(1, 2 * len(ref)),
                "nolose": 1 - sum(g["winner"] is not None for g in ref) / max(1, 2 * len(ref)),
                "btts": sum(g["hs"] > 0 and g["as"] > 0 for g in ref) / max(1, len(ref)),
                "buteur": sum(p["g"] >= 1 for p in rows) / max(1, len(rows)),
                "decisif": sum(p["g"] + p["a"] >= 1 for p in rows) / max(1, len(rows))}
        builders = []
        for fx in fixtures:
            sb = SeriesBuilder(self.label, fx, cfg)
            builders.append(sb)
            for tid, tab, opp, venue in ((fx["home_id"], fx["home"], fx["away"], "H"),
                                         (fx["away_id"], fx["away"], fx["home"], "A")):
                tv = team_view(hist, tid)
                if len(tv) < cfg["min_n"]:
                    continue
                ven = [x["venue"] for x in tv]
                ops = [x["opp"] for x in tv]
                sb.binary(tab, "Vainqueur", f"{tab} gagne (90 min)",
                          [1 if x["g"]["winner"] == x["side"] else 0 for x in tv], ven, ops, venue, opp, base["win"],
                          check={"type": "team_win", "team": tab})
                sb.binary(tab, "Vainqueur ou nul", f"{tab} ne perd pas (90 min)",
                          [0 if x["g"]["winner"] not in (None, x["side"]) else 1 for x in tv], ven, ops, venue, opp,
                          base["nolose"], check={"type": "team_not_lose", "team": tab})
                btts = [1 if x["for"] > 0 and x["against"] > 0 else 0 for x in tv]
                sb.binary(f"LDEM {tab}", "Les deux équipes marquent", f"Les deux équipes marquent (matchs de {tab})",
                          btts, ven, ops, venue, opp, base["btts"], check={"type": "btts"})
                sb.binary(f"LDEM non {tab}", "Les deux équipes marquent : non",
                          f"Au moins une équipe ne marque pas (matchs de {tab})",
                          [1 - b for b in btts], ven, ops, venue, opp, 1 - base["btts"],
                          check={"type": "btts_no"})
                sb.lines(f"Buts {tab}", "Buts du match", f"Matchs de {tab}", [x["for"] + x["against"] for x in tv],
                         ven, ops, venue, opp, GOAL_LINES, totals, "buts", check={"type": "total", "stat": "goals"})
                for key, lines, mk, unit, lv in (("shots", SHOT_LINES, "Tirs de l'équipe", "tirs", shots),
                                                 ("sot", SOT_LINES, "Tirs cadrés de l'équipe", "tirs cadrés", sots)):
                    tvk = [x for x in tv if x["g"][key].get(x["side"]) is not None]
                    if len(tvk) >= cfg["min_n"]:
                        sb.lines(f"{mk} {tab}", mk, tab, [x["g"][key][x["side"]] for x in tvk],
                                 [x["venue"] for x in tvk], [x["opp"] for x in tvk], venue, opp, lines, lv, unit,
                                 check={"type": "team_stat", "team": tab, "stat": key})
                # joueurs : ceux qui ont joué le dernier match de l'équipe (proxy de l'alignement, non confirmé)
                last = tv[-1]["g"]
                roster = {p["id"]: p["name"] for p in last["players"] if p["team_id"] == tid and not p["gk"]}
                for pid, pname in roster.items():
                    seq = []
                    for x in tv:
                        p = next((p for p in x["g"]["players"] if p["id"] == pid and p["team_id"] == tid), None)
                        if p:
                            seq.append((p["g"], p["a"], x["venue"], x["opp"]))
                    if len(seq) < cfg["min_n"]:
                        continue
                    vf, op = [s[2] for s in seq], [s[3] for s in seq]
                    sb.binary(pname, "Buteur", f"{pname} ({tab}) marque",
                              [1 if s[0] >= 1 else 0 for s in seq], vf, op, venue, opp, base["buteur"], team=tab, player_id=pid,
                              check={"type": "player", "player_id": pid, "stats": ["g"], "min": 1})
                    sb.binary(pname, "Joueur décisif", f"{pname} ({tab}) marque ou fait une passe décisive",
                              [1 if s[0] + s[1] >= 1 else 0 for s in seq], vf, op, venue, opp, base["decisif"], team=tab, player_id=pid,
                              check={"type": "player", "player_id": pid, "stats": ["g", "a"], "min": 1})
        res = best_per_key([f for b in builders for f in b.findings], cfg)
        return res, {"games": len(fixtures), "patterns_tested": sum(b.tested for b in builders),
                     "history": len(own) if own else len(hist)}


# --------------------------------------------------------------------------- #
# NBA
# --------------------------------------------------------------------------- #
TEAM_PTS_LINES = [95.5, 100.5, 105.5, 110.5, 115.5, 120.5, 125.5, 130.5, 135.5]
TOTAL_PTS_LINES = [200.5, 205.5, 210.5, 215.5, 220.5, 225.5, 230.5, 235.5, 240.5, 245.5, 250.5]


def jour_us(iso: str) -> str:
    """Date américaine d'un match à partir de son heure UTC (un match du soir y a déjà changé de jour)."""
    return (dt.datetime.fromisoformat(iso.replace("Z", "+00:00")) - dt.timedelta(hours=5)).date().isoformat()


class NBAAdapter(EspnAdapter):
    sport = "basketball"
    slug = "nba"
    label = "NBA"
    season_month_day = (10, 1)

    def keep(self, ev) -> bool:
        return (ev.get("season") or {}).get("type") != 1  # tout sauf la présaison (Coupe NBA et play-offs inclus)

    def history(self, day):
        games = []
        for e in self.events_before(day):
            comp = e["competitions"][0]["competitors"]
            h = next(x for x in comp if x["homeAway"] == "home")
            a = next(x for x in comp if x["homeAway"] == "away")
            q1 = lambda c: _num(((c.get("linescores") or [{}])[0]).get("value"), None)
            qs = lambda c: [_num(x.get("value", x.get("displayValue"))) for x in c.get("linescores") or []]
            games.append({"id": e["id"], "date": e["date"][:10], "jour": jour_us(e["date"]),
                          "home": h["team"]["abbreviation"], "away": a["team"]["abbreviation"],
                          "home_id": h["team"]["id"], "away_id": a["team"]["id"],
                          "hs": int(_num(h.get("score"), 0)), "as": int(_num(a.get("score"), 0)),
                          "q1": {"h": q1(h), "a": q1(a)}, "q": [qs(h), qs(a)]})
            g = games[-1]
            g["stats"] = {g["home"]: {"points": g["hs"], "q1": g["q1"]["h"]},
                          g["away"]: {"points": g["as"], "q1": g["q1"]["a"]}}
        with ThreadPoolExecutor(6) as ex:   # points par joueur : 1 feuille de match par match, gardée en cache
            for g, pl in zip(games, ex.map(self._joueurs, [g["id"] for g in games])):
                g["players"] = pl
        return games

    def _joueurs(self, eid, s=None) -> list:
        cf = self.cache / "joueurs2" / f"{eid}.json"
        if cf.exists():
            return json.loads(cf.read_text(encoding="utf-8"))
        try:
            s = s or get_json(f"{ESPN}/basketball/nba/summary?event={eid}")
        except Exception:  # noqa: BLE001  (feuille indisponible : le match compte sans ses joueurs)
            return []
        out = []
        for t in (s.get("boxscore") or {}).get("players") or []:
            tid = (t.get("team") or {}).get("id")
            for bloc in t.get("statistics") or []:
                noms = bloc.get("names") or bloc.get("labels") or []
                if "PTS" not in noms or "MIN" not in noms:
                    continue
                ip, im = noms.index("PTS"), noms.index("MIN")
                tentes = lambda st, k: int(_num(st[noms.index(k)].split("-")[-1], 0)) if k in noms and noms.index(k) < len(st) else 0
                for a in bloc.get("athletes") or []:
                    st = a.get("stats") or []
                    if a.get("didNotPlay") or len(st) <= max(ip, im) or not _num(st[im]):
                        continue
                    out.append({"id": a["athlete"]["id"], "name": a["athlete"].get("displayName", "?"), "team_id": tid,
                                "pts": int(_num(st[ip], 0)), "min": _num(st[im], 0), "fga": tentes(st, "FG"), "tpa": tentes(st, "3PT"),
                                "fta": tentes(st, "FT"), "tit": bool(a.get("starter")), "g": 0, "a": 0})
        if out:
            cf.parent.mkdir(parents=True, exist_ok=True)
            cf.write_text(json.dumps(out), encoding="utf-8")
        return out

    def result(self, event_id) -> dict | None:
        s = get_json(f"{ESPN}/basketball/nba/summary?event={event_id}")
        comp = (s.get("header") or {}).get("competitions", [{}])[0]
        if not (comp.get("status") or {}).get("type", {}).get("completed"):
            return None
        c = comp["competitors"]
        h = next(x for x in c if x["homeAway"] == "home")
        a = next(x for x in c if x["homeAway"] == "away")
        q1 = lambda t: _num(((t.get("linescores") or [{}])[0]).get("displayValue",
                             ((t.get("linescores") or [{}])[0]).get("value")), None)
        g = {"id": str(event_id), "home": h["team"]["abbreviation"], "away": a["team"]["abbreviation"],
             "hs": int(_num(h.get("score"), 0)), "as": int(_num(a.get("score"), 0)), "q1": {"h": q1(h), "a": q1(a)}}
        g["stats"] = {g["home"]: {"points": g["hs"], "q1": g["q1"]["h"]}, g["away"]: {"points": g["as"], "q1": g["q1"]["a"]}}
        g["q"] = [[_num(x.get("displayValue", x.get("value"))) for x in t.get("linescores") or []] for t in (h, a)]
        g["players"] = self._joueurs(event_id, s)
        return g

    def analyse(self, day: dt.date, cfg: dict):
        fixtures = self.fixtures(day)
        if not fixtures:
            return [], {"games": 0, "patterns_tested": 0}
        hist = self.history(day)
        team_pts = [g[s] for g in hist for s in ("hs", "as")]
        totals = [g["hs"] + g["as"] for g in hist]
        q1ok = [g for g in hist if None not in g["q1"].values()]
        q1_win = sum(g["q1"]["h"] != g["q1"]["a"] for g in q1ok) / max(1, 2 * len(q1ok))
        builders = []
        for fx in fixtures:
            sb = SeriesBuilder(self.label, fx, cfg)
            builders.append(sb)
            for tid, tab, opp, venue in ((fx["home_id"], fx["home"], fx["away"], "H"),
                                         (fx["away_id"], fx["away"], fx["home"], "A")):
                tv = team_view(hist, tid)
                if len(tv) < cfg["min_n"]:
                    continue
                ven, ops = [x["venue"] for x in tv], [x["opp"] for x in tv]
                sb.binary(tab, "Vainqueur", f"{tab} gagne (prolongation incluse)",
                          [1 if x["for"] > x["against"] else 0 for x in tv], ven, ops, venue, opp, 0.5,
                          check={"type": "team_win", "team": tab})
                tq = [x for x in tv if None not in x["g"]["q1"].values()]
                if len(tq) >= cfg["min_n"]:
                    other = lambda s: "a" if s == "h" else "h"
                    sb.binary(f"Q1 {tab}", "Vainqueur 1er quart-temps", f"{tab} gagne le 1er quart-temps",
                              [1 if x["g"]["q1"][x["side"]] > x["g"]["q1"][other(x["side"])] else 0 for x in tq],
                              [x["venue"] for x in tq], [x["opp"] for x in tq], venue, opp, q1_win,
                              check={"type": "team_win_q1", "team": tab})
                sb.lines(f"Pts {tab}", "Points de l'équipe", tab, [x["for"] for x in tv], ven, ops, venue, opp,
                         TEAM_PTS_LINES, team_pts, "points",
                         check={"type": "team_stat", "team": tab, "stat": "points"})
                sb.lines(f"Total {tab}", "Total de points du match", f"Matchs de {tab}",
                         [x["for"] + x["against"] for x in tv], ven, ops, venue, opp, TOTAL_PTS_LINES, totals, "points",
                         check={"type": "total", "stat": "points"})
        res = best_per_key([f for b in builders for f in b.findings], cfg)
        return res, {"games": len(fixtures), "patterns_tested": sum(b.tested for b in builders), "history": len(hist)}


def settle_check(check: dict, g: dict):
    """True / False selon le résultat du match g (format history/result), None si impossible à dire."""
    if not check or not g:
        return None
    t = check.get("type")
    teams = (g["home"], g["away"])
    if t == "dnb":   # remboursé si nul
        if check["team"] not in teams:
            return None
        d = (g["hs"] - g["as"]) * (1 if check["team"] == g["home"] else -1)
        return "void" if d == 0 else d > 0
    if t == "mt_total":
        return None if not g.get("mt") else sum(g["mt"]) > check["line"]
    if t == "periode_total":   # NBA : quarts-temps (1 à 4), prolongation exclue
        q = g.get("q") or [[], []]
        if min(len(q[0]), len(q[1])) < max(check["quarts"]):
            return None
        v = sum(c[i - 1] for c in q for i in check["quarts"])
        return v > check["line"] if check["op"] == "over" else v < check["line"]
    if t in ("team_win", "team_not_lose", "team_win_q1"):
        team = check["team"]
        if team not in teams:
            return None
        other = teams[1] if team == teams[0] else teams[0]
        key = "q1" if t == "team_win_q1" else ("goals" if "goals" in g["stats"][team] else "points")
        mine, theirs = g["stats"][team].get(key), g["stats"][other].get(key)
        if mine is None or theirs is None:
            return None
        return mine >= theirs if t == "team_not_lose" else mine > theirs
    if t in ("btts", "btts_no"):
        both = g["hs"] > 0 and g["as"] > 0
        return both if t == "btts" else not both
    if t in ("total", "team_stat"):
        if t == "total":
            v = g["hs"] + g["as"]
        else:
            v = (g["stats"].get(check["team"]) or {}).get(check["stat"])
        if v is None:
            return None
        return v > check["line"] if check["op"] == "over" else v < check["line"]
    if t == "player":
        p = next((p for p in g.get("players", []) if str(p["id"]) == str(check["player_id"])), None)
        if p is None:
            return "void" if g.get("players") else None  # n'a pas joué : pari annulé chez la plupart des bookmakers
        return sum(p.get(k, 0) for k in check["stats"]) >= check["min"]
    return None


def _settle(self, pick: dict, game: dict | None = None):
    """Règle un pari du rapport : True (gagné), False (perdu), None (pas fini / inconnu)."""
    check = pick.get("check")
    if game is None or (check and check.get("type") == "player" and not game.get("players")):
        game = self.result(pick["fixture"]["id"])
    return settle_check(check, game)


EspnAdapter.settle = _settle


def sport_adapters():
    return [SoccerAdapter(s, l) for s, l in SOCCER_LEAGUES if l in CHAMPIONNATS] + [NBAAdapter()]
