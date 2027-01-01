"""Cotes Winamax (et Unibet comme repère) via l'API OddsPapi (formule gratuite : 250 requêtes / mois).

ajouter_cotes(all_res) pose f["cote"] (float, ou None si introuvable) sur chaque série.
Coût par jour : 1 requête par bookmaker et par groupe de 5 compétitions qui jouent (4 au maximum),
plus les listes d'équipes et de marchés, gardées en cache (cache/odds/) une semaine / un mois.
Sans clé ODDSPAPI_KEY, ne fait rien.

ajouter_reperes(cands) pose f["cote_repere"] (Unibet) là où Winamax n'a rien : points des joueurs NBA, KHL, AHL…
Elle sert à mesurer ces marchés et à dire à partir de quelle cote jouer ; ce n'est pas une cote Winamax.
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import datetime as dt
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache" / "odds"
BASE = "https://api.oddspapi.io/v4"
BOOK = "winamax.fr"
NOMS = {"bet365.fr": "bet365", "unibet.fr": "Unibet"}
BOOKS = {"winamax.fr": "Winamax"}   # la meilleure cote est gardée. Betclic ("betclic.fr") est refusé par la formule gratuite OddsPapi (erreur 403).
TIRS = "bet365.fr"                  # tirs cadrés des joueurs NHL : absents chez Winamax et Unibet (constat du 1/1/2027)
REPERE = "unibet.fr"                # bookmaker de repère quand Winamax n'a pas de cote (constat du 24/12/2026)
QUOTA_MOIS, QUOTA_RESERVE = 250, 40   # au-delà de 210 requêtes dans le mois : plus que les cotes Winamax du matin

# compétition du rapport -> (sportId OddsPapi, tournamentId OddsPapi)
TOURNAMENTS = {
    "Serie A": (10, 23), "NHL": (15, 234), "AHL": (15, 844), "Liiga": (15, 134), "DEL": (15, 225), "KHL": (15, 268),
    "NBA": (11, 132),
    "Premier League": (10, 17), "Bundesliga": (10, 35), "Ligue 1": (10, 34), "Liga": (10, 8),
    "Ligue des champions": (10, 7), "Ligue Europa": (10, 679), "Ligue Europa Conférence": (10, 34480),
}
# marchés joueurs hockey (prolongation incluse, comme le moteur), par ordre de préférence
HOCKEY_PLAYER = {("g",): [("players-goals", "fulltime+overtime", 0.0, "1+"),
                          ("players-anytimegoalscorer", "fulltime", 0.0, "Yes"),
                          ("playertotals-goals", "result", 0.5, "Over")],
                 ("a",): [("players-assists", "fulltime+overtime", 0.0, "1+"),
                          ("playertotals-assists", "result", 0.5, "Over")],
                 ("a", "g"): [("players-points", "fulltime+overtime", 0.0, "1+"),
                              ("playertotals-points", "result", 0.5, "Over")]}

_last_call = [0.0]
STATS = {"requests": 0, "found": 0, "missing": 0}


def _key() -> str:
    return (os.environ.get("ODDSPAPI_KEY") or "").strip()


def _get(path: str, **q):
    wait = 1.2 - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    q["apiKey"] = _key()
    url = f"{BASE}/{path}?{urllib.parse.urlencode(q)}"
    for attempt in range(3):
        _last_call[0] = time.time()
        try:
            STATS["requests"] += 1
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}), timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(5 if attempt == 0 else 20)   # limite de débit : 2 s ne suffisaient pas (31/12/2026)
                continue
            raise


def _cached(name: str, max_age_days: float, fetch):
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / name
    if f.exists() and time.time() - f.stat().st_mtime < max_age_days * 86400:
        return json.loads(f.read_text(encoding="utf-8"))
    data = fetch()
    f.write_text(json.dumps(data), encoding="utf-8")
    return data


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()


def _tokens(s: str) -> set:
    return {t for t in norm(s).split() if len(t) > 1 and t not in {"fc", "cf", "hc", "sc", "ac", "the", "de", "ehc"}}


def team_score(ours: list, theirs: str) -> float:
    """Ressemblance entre nos noms d'équipe (abréviation, nom court, nom complet) et le nom OddsPapi."""
    tt, best = _tokens(theirs), 0.0
    initials = "".join(w[0] for w in norm(theirs).split() if w)
    for name in ours:
        if not name:
            continue
        n = norm(name)
        if n and n == norm(theirs):
            return 3.0
        ot = _tokens(name)
        if ot and tt:
            common = {a for a in ot for b in tt if a == b or (min(len(a), len(b)) >= 4 and (a.startswith(b) or b.startswith(a)))}
            best = max(best, len(common) / len(ot))
        if n and len(n) >= 3 and " " not in n and (initials.startswith(n) or initials == n):
            best = max(best, 0.6)
        if n and len(n) >= 4 and (n in norm(theirs)):
            best = max(best, 0.9)
    return best


def player_match(ours: str, theirs: str) -> bool:
    """ours : « M. Celebrini », « Macklin Celebrini » ; theirs (OddsPapi) : « Celebrini, Macklin »."""
    if not ours or not theirs:
        return False
    if "," in theirs:
        last, first = [x.strip() for x in theirs.split(",", 1)]
    else:
        parts = theirs.split()
        first, last = parts[0], " ".join(parts[1:])
    o = ours.replace(".", ". ").split()
    if not o:
        return False
    if o[0].endswith("."):
        o_first, o_last = o[0][:-1], " ".join(o[1:])
        return norm(o_last) == norm(last) and norm(first)[:1] == norm(o_first)[:1]
    o_last = " ".join(o[1:]) if len(o) > 1 else o[0]
    return norm(o_last) == norm(last) and (len(o) == 1 or norm(o[0])[:1] == norm(first)[:1])


def _check(f: dict):
    if f.get("check"):
        return f["check"]
    m = f.get("market")
    if m == "Vainqueur":
        return {"type": "team_win", "team": f["subject"]}
    stats = {"Buteur": ["g"], "Passeur": ["a"], "Point": ["g", "a"]}.get(m)
    if stats:
        return {"type": "player", "name": f["subject"], "team": f.get("team"), "stats": stats}
    return None


def _want(sid: int, ck: dict, side: int):
    """Spécification du marché voulu : liste de (marketType, period, handicap, outcomeName), par ordre de préférence."""
    t = ck.get("type")
    one_two = "1" if side == 1 else "2"
    if t == "team_win":
        return {15: [("moneyline", "result", 0.0, one_two), ("moneyline", "fulltime+overtime", 0.0, one_two),
                     ("moneyline", "fulltime", 0.0, one_two)],
                11: [("moneyline", "result", 0.0, one_two)],
                10: [("1x2", "fulltime", 0.0, one_two)]}[sid]
    if t == "team_not_lose" and sid == 10:
        return [("doublechance", "fulltime", 0.0, "1X" if side == 1 else "2X")]
    if t == "dnb" and sid == 10:
        return [("drawnobet", "fulltime", 0.0, one_two)]
    if t == "mt_total" and sid == 10:
        return [("totals", "p1", ck["line"], "Over")]
    if t == "but_t1" and sid == 15:
        return [(f"toscore-team{side}", "p1", 0.0, "Yes"), (f"teamtotals-team{side}", "p1", 0.5, "Over")]
    if t == "btts_t1" and sid == 15:
        return [("bothteamsscore", "p1", 0.0, "Yes" if ck.get("oui", True) else "No")]
    if t == "periode_total" and sid == 11:
        per = {(1,): "p1", (2,): "p2", (3,): "p3", (4,): "p4", (1, 2): "p1+p2", (3, 4): "p3+p4"}[tuple(ck["quarts"])]
        return [("totals", per, ck["line"], "Over" if ck["op"] == "over" else "Under")]
    if t in ("btts", "btts_no") and sid == 10:
        return [("bothteamsscore", "fulltime", 0.0, "Yes" if t == "btts" else "No")]
    if t == "team_win_q1" and sid == 11:
        return [("moneyline", "p1", 0.0, one_two)]
    ou = "Over" if ck.get("op", "over") == "over" else "Under"
    if t == "total":
        return {10: [("totals", "fulltime", ck["line"], ou)], 11: [("totals", "result", ck["line"], ou)],
                15: [("totals", "result", ck["line"], ou), ("totals", "fulltime", ck["line"], ou)]}.get(sid)
    if t == "team_stat":
        stat = ck.get("stat")
        if stat in ("goals", "points", "score"):
            per = "fulltime" if sid == 10 else "result"
            return [(f"teamtotals-team{side}", per, ck["line"], ou)]
        if stat == "shots" and sid == 10:   # les tirs cadrés par équipe n'existent pas chez OddsPapi : cote estimée
            return [(f"teamtotals-shots-team{side}", per, ck["line"], ou) for per in ("fulltime", "result")]
    return None


def _player_want(sid: int, ck: dict):
    st = tuple(sorted(ck.get("stats") or []))
    if sid == 15 and st == ("sog",):
        return [("players-shotsongoal", "fulltime+overtime", 0.0, f"{ck['min']}+"), ("playertotals-shotsongoal", "result", ck["min"] - 0.5, "Over")]
    if sid == 15 and ck.get("min", 1) == 2:
        return [("players-points", "fulltime+overtime", 0.0, "2+"), ("playertotals-points", "result", 1.5, "Over")] if st == ("a", "g") else None
    if sid == 15:
        return HOCKEY_PLAYER.get(st)
    if sid == 11 and st == ("pts",):
        return [("playertotals-points", "result", ck["line"], "Over"), ("players-points", "result", 0.0, f"{ck['min']}+")]
    if sid == 10 and st == ("g",) and ck.get("min", 1) == 1:
        return [("players-anytimegoalscorer", "fulltime", 0.0, "Yes")]
    return None


def _index_markets(cat: list) -> dict:
    idx = {}
    for m in cat:
        k = (m.get("marketType"), m.get("period"), float(m.get("handicap") or 0))
        for o in m.get("outcomes", []):
            idx[(k, o.get("outcomeName"))] = (str(m["marketId"]), str(o["outcomeId"]))
    return idx


def _parse_t(s: str):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def _prix(f, m, sid, idx):
    """(cote, marge du bookmaker sur ce marché ou None) du pari f (match m déjà associé), ou None."""
    fx = f["fixture"]
    ofx, home_side, book = m
    ck = _check(f) or {}
    team = ck.get("team") or f.get("team")
    side = None
    if team is not None:
        side = home_side if team == fx["home"] else (3 - home_side if team == fx["away"] else None)
    markets = ((ofx.get("bookmakerOdds") or {}).get(book) or {}).get("markets") or {}
    joueur = ck.get("type") == "player"
    if not joueur and not side and ck.get("type") not in ("total", "btts", "btts_no", "btts_t1", "mt_total", "periode_total"):
        return None
    for want in (_player_want(sid, ck) if joueur else _want(sid, ck, side or 1)) or []:
        ids = idx.get(((want[0], want[1], float(want[2])), want[3]))
        if not ids or ids[0] not in markets:
            continue
        issues = markets[ids[0]].get("outcomes") or {}
        pl = issues.get(ids[1], {}).get("players") or {}
        for p in (pl.values() if joueur else [pl.get("0") or {}]):
            if joueur and not player_match(ck.get("name") or f.get("subject"), p.get("playerName") or ""):
                continue
            if p.get("active", True) and p.get("price") and float(p["price"]) > 1:
                return round(float(p["price"]), 2), None if joueur else _marge(want, ids[0], issues, idx)
    return None


def _marge(want, mid: str, issues: dict, idx) -> float | None:
    """Marge du bookmaker : somme des 1/cote de toutes les issues du marché, moins 1. None s'il manque une issue."""
    attendues = {v[1] for v in idx.values() if v[0] == mid}
    prix = [float(p["price"]) for oid in attendues for p in [((issues.get(oid) or {}).get("players") or {}).get("0") or {}]
            if p.get("active", True) and (p.get("price") or 0) > 1]
    if len(prix) != len(attendues) or len(prix) not in (2, 3):
        return None
    m = sum(1 / x for x in prix) / (2 if want[0] == "doublechance" else 1) - 1   # double chance : chaque résultat y est deux fois
    return round(m, 3) if 0 <= m <= 0.4 else None


def quota_ok(jour: dt.date | None = None) -> bool:
    """Reste-t-il assez de requêtes ce mois-ci pour les relevés facultatifs ? Compte tenu dans suivi/cotes/<jour>.json."""
    jour = jour or dt.date.today()
    n = 0
    for f in (HERE / "suivi" / "cotes").glob(f"{jour:%Y-%m}-*.json"):
        try:
            n += int(json.loads(f.read_text(encoding="utf-8")).get("requetes") or 0)
        except (ValueError, OSError):
            continue
    n += STATS["requests"]
    if n >= QUOTA_MOIS - QUOTA_RESERVE:
        print(f"Quota OddsPapi : {n} requêtes ce mois-ci, relevés facultatifs suspendus")
        return False
    return True


def _est_tirs(f: dict) -> bool:
    return (f.get("check") or {}).get("stats") == ["sog"]


def ajouter_tirs(cands: list) -> int:
    """Cotes bet365.fr des tirs cadrés par joueur (NHL). UNE requête."""
    T = [f for f in cands if _est_tirs(f) and not f.get("cote")]
    if not T or not _key() or not quota_ok():
        return 0
    ajouter_cotes(T, [TIRS])
    n = sum(1 for f in T if f.get("cote"))
    print(f"Tirs cadrés bet365 : {n} cotes sur {len(T)} paris étudiés")
    return n


def ajouter_reperes(cands: list, max_ligues: int = 5) -> int:
    """Pose f["cote_repere"] et f["repere"] (Unibet) sur les paris sans cote Winamax. UNE requête (5 compétitions)."""
    sans = [f for f in cands if not f.get("cote") and f["league"] in TOURNAMENTS and not _est_tirs(f)]
    if not sans or not _key() or not quota_ok():
        return 0
    manque = {}
    for f in sans:
        manque[f["league"]] = manque.get(f["league"], 0) + 1
    # les petits marchés d'abord (points NBA, KHL, AHL, NHL), puis le foot (tirs) s'il reste de la place
    ordre = sorted(manque, key=lambda l: (TOURNAMENTS[l][0] == 10, -manque[l]))[:max_ligues]
    copies = [{**f, "cote": None, "_f": f} for f in sans if f["league"] in ordre]
    ajouter_cotes(copies, [REPERE])
    n = 0
    for c in copies:
        if c.get("cote"):
            c["_f"]["cote_repere"], c["_f"]["repere"], c["_f"]["marge_cote"] = c["cote"], "Unibet", c.get("marge_cote")
            n += 1
    print(f"Repère Unibet : {n} cotes sur {len(copies)} paris sans cote Winamax ({', '.join(ordre)})")
    return n


def ajouter_cotes(all_res: list, books=None) -> dict:
    """Pose f["cote"] et f["bookmaker"]. books : bookmakers à interroger (Winamax par défaut)."""
    for f in all_res:
        f.setdefault("cote", None)
    if not _key() or not all_res:
        return STATS
    leagues = sorted({f["league"] for f in all_res if f["league"] in TOURNAMENTS})
    if not leagues:
        return STATS
    try:
        sids = sorted({TOURNAMENTS[l][0] for l in leagues})
        parts = {sid: _cached(f"participants_{sid}.json", 14, lambda sid=sid: _get("participants", sportId=sid)) for sid in sids}
        cats = {sid: _cached(f"markets_{sid}.json", 30, lambda sid=sid: _get("markets", sportId=sid)) for sid in sids}
        mkts = {sid: _index_markets(cats[sid]) for sid in sids}
    except Exception as ex:  # noqa: BLE001
        print(f"Cotes indisponibles : {ex}")
        return STATS
    tids = [TOURNAMENTS[l][1] for l in leagues]
    trouvees = {}
    for book in books or BOOKS:
        by_t = {}
        try:
            for i in range(0, len(tids), 5):
                for fx in _get("odds-by-tournaments", bookmaker=book, tournamentIds=",".join(map(str, tids[i:i + 5]))) or []:
                    by_t.setdefault(fx.get("tournamentId"), []).append(fx)
        except Exception as ex:  # noqa: BLE001  (un bookmaker en panne n'empêche pas l'autre)
            print(f"Cotes {BOOKS.get(book, book)} indisponibles : {ex}")
            continue
        assoc, n = {}, 0
        for f in all_res:
            if f["league"] not in TOURNAMENTS:
                continue
            sid, tid = TOURNAMENTS[f["league"]]
            key = (f["league"], f["fixture"]["id"])
            if key not in assoc:
                r = _match_fixture(f["fixture"], by_t.get(tid, []), parts[sid])
                assoc[key] = (r[0], r[1], book) if r else None
            lu = _prix(f, assoc[key], sid, mkts[sid]) if assoc[key] else None
            if lu:
                n += 1
                if lu[0] > (f["cote"] or 0):
                    f["cote"], f["marge_cote"], f["bookmaker"] = *lu, BOOKS.get(book) or NOMS.get(book, book)
        trouvees[BOOKS.get(book, book)] = n
        print(f"  {BOOKS.get(book, book)} : {sum(len(v) for v in by_t.values())} matchs reçus, "
              f"{sum(1 for v in assoc.values() if v)}/{len(assoc)} matchs reconnus, {n} cotes")
    STATS["found"] = sum(1 for f in all_res if f["cote"])
    STATS["missing"] = len(all_res) - STATS["found"]
    print(f"Cotes : {STATS['found']} trouvées, {STATS['missing']} manquantes, {STATS['requests']} requêtes OddsPapi")
    return STATS


def names_of(names, c):
    return (names.get(str(c.get("participant1Id"))), names.get(str(c.get("participant2Id"))), c.get("startTime"))


def _match_fixture(fx: dict, cands: list, names: dict):
    """Retourne (fixture OddsPapi, côté de notre équipe à domicile : 1 ou 2) ou None."""
    t0 = _parse_t(fx.get("time_utc", ""))
    ours_h = [fx.get("home"), fx.get("home_name")]
    ours_a = [fx.get("away"), fx.get("away_name")]
    best, best_s = None, 0.0
    for c in cands:
        t1 = _parse_t(c.get("startTime", ""))
        if t0 and t1 and abs((t1 - t0).total_seconds()) > 4 * 3600:
            continue
        n1, n2 = names.get(str(c.get("participant1Id")), ""), names.get(str(c.get("participant2Id")), "")
        for side, (a, b) in ((1, (n1, n2)), (2, (n2, n1))):
            sh, sa = team_score(ours_h, a), team_score(ours_a, b)
            if sh > 0 and sa > 0 and sh + sa > best_s:
                best, best_s = (c, side), sh + sa
    return best if best_s >= 1.0 else None
