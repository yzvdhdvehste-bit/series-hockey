"""KHL : résultats via les feuilles de match PDF publiques de khl.ru, calendrier via OddsPapi.

- Historique : https://www.khl.ru/pdf/{stage}/{id}/game-{id}-en.pdf (page publique, une par match).
  Les numéros de match se suivent dans une saison : on lit les PDF un par un à partir du
  premier, jusqu'au premier match pas encore joué (404). Chaque match lu est gardé dans
  cache/khl/ (sauvegardé entre deux lancements par le cache GitHub Actions) : après le
  premier passage, seuls les matchs de la veille sont téléchargés.
  Le site pose un cookie puis redirige vers la même adresse : on garde simplement les cookies.
- Calendrier : 1 requête OddsPapi par jour (tous les matchs KHL), gardée en cache.
- Buteurs et passeurs : tableau SCORING SUMMARY (tirs au but exclus, comme les autres ligues).
"""
from __future__ import annotations

import datetime as dt
import http.cookiejar
import io
import json
import re
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache" / "khl"

# (stage khl.ru, premier numéro de match) ; saison régulière 2026/2027.
# Pour les séries éliminatoires, ajouter ici la nouvelle étape quand elle commence.
STAGES = [(1436, 901977)]
ODDSPAPI_KHL = 268

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36", "Accept-Language": "en"}

# noms khl.ru (anglais) -> mots du nom complet OddsPapi quand ils diffèrent
ALIASES = {"Dynamo Msk": "Dynamo Moscow", "Dinamo Mn": "Dinamo Minsk", "Metallurg Mg": "Metallurg Magnitogorsk",
           "Dynamo SPb": "Dynamo St Petersburg", "Dragons": "Shanghai Dragons", "Kunlun RS": "Kunlun Red Star"}

MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August",
                                      "September", "October", "November", "December"], 1)}


def _norm(s: str) -> list:
    return [w for w in re.sub(r"[^a-z0-9 ]+", " ", str(s).lower()).split() if w not in {"hc", "the"}]


def parse_pdf(data: bytes) -> dict | None:
    """Feuille de match PDF -> match au format commun (None si le match n'est pas terminé)."""
    from pypdf import PdfReader
    pages = [p.extract_text(extraction_mode="layout") or "" for p in PdfReader(io.BytesIO(data)).pages]
    if len(pages) < 2:
        return None
    p0, p1 = pages[0], "\n".join(pages[1:])
    lines0 = p0.splitlines()
    if not any(l.strip() in ("Final", "Overtime", "Shootouts") for l in lines0):  # match terminé
        return None
    dm = re.search(r"\b(\d{1,2}) (January|February|March|April|May|June|July|August|September|October|November|December) (\d{4})", p0)
    sm = next((re.match(r"^\s*(\d+)\s+Start:.*\s(\d+)\s*$", l) for l in lines0 if "Start:" in l), None)
    teams = [m.group(1).strip() for m in (re.match(r"^\s*(\S.*?)\s{2,}G\s+A\s+PTS\b", l) for l in lines0) if m]
    if not dm or not sm or len(teams) < 2:
        return None
    home, away = teams[0], teams[1]
    date = dt.date(int(dm.group(3)), MONTHS[dm.group(2)], int(dm.group(1))).isoformat()
    # joueurs : patineurs (d/f) avec un temps de jeu, donc alignés
    roster, side = {}, None
    for l in lines0:
        m = re.match(r"^\s*(\S.*?)\s{2,}G\s+A\s+PTS\b", l)
        if m:
            side = m.group(1).strip()
            continue
        m = re.match(r"^\s*(\d+)\s+([dfg])\s+(\S.*?)(?:\s{2,}(.*))?$", l)
        if not m or side is None or m.group(2) == "g" or not re.search(r"\d+:\d\d", m.group(4) or ""):
            continue
        roster[(side, m.group(1))] = {"id": f"khl:{m.group(3).strip()}", "name": m.group(3).strip(),
                                      "team": side, "g": 0, "a": 0}
    # buts : tableau SCORING SUMMARY (page 2)
    t1 = {home: 0, away: 0}   # buts du 1er tiers-temps
    sec = p1.split("SCORING SUMMARY", 1)[-1].split("PENALTY SUMMARY", 1)[0]
    for l in sec.splitlines():
        m = re.match(r"^\s*\d+\s+\d+\s*[–-]\s*\d+\s+(\d+):(\d\d)\s+([A-Z]+(?: ?\([A-Z]+\))?)\s+(\S.*)$", l)
        if not m:
            continue
        if int(m.group(1)) >= 65 or m.group(3).upper() in ("SO", "GWS"):
            continue  # tir au but : ni but ni passe
        segs = [s.strip() for s in re.split(r"\s{2,}", m.group(4)) if s.strip()]
        team = segs[0] if segs else ""
        if team not in (home, away):
            continue
        if int(m.group(1)) < 20:
            t1[team] += 1
        nums, i = [], 1
        while i < len(segs) and len(nums) < 3:
            s = segs[i]
            if "," in s:
                break
            mm = re.match(r"^(\d+)\s*(\D.*)?$", s)
            if not mm:
                break
            nums.append(mm.group(1))
            i += 1 if mm.group(2) else 2
        for k, n in enumerate(nums):
            p = roster.get((team, n))
            if p:
                p["g" if k == 0 else "a"] += 1
    return {"date": date, "home": home, "away": away, "hs": int(sm.group(1)), "as": int(sm.group(2)), "p1": t1,
            "players": list(roster.values())}


class KHLAdapter:
    label = "KHL"

    def __init__(self):
        self.cache = CACHE
        self._op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self._hist = None

    def _pdf(self, stage: int, gid: int):
        url = f"https://www.khl.ru/pdf/{stage}/{gid}/game-{gid}-en.pdf"
        for i in range(3):
            try:
                with self._op.open(urllib.request.Request(url, headers=UA), timeout=40) as r:
                    return r.read()
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    return None
                last = e
            except Exception as e:  # noqa: BLE001
                last = e
            time.sleep(2 * (i + 1))
        raise RuntimeError(f"KHL {gid} : {last}")

    def _one(self, stage: int, gid: int):
        data = self._pdf(stage, gid)
        g = parse_pdf(data) if data and data[:4] == b"%PDF" else None
        if g:
            g["id"] = str(gid)
        return g

    def history(self, day: dt.date) -> list:
        if self._hist is not None:
            return [g for g in self._hist if g["date"] < day.isoformat()]
        self.cache.mkdir(parents=True, exist_ok=True)
        games, fetched = [], 0
        for stage, first in STAGES:
            gid, misses = first, 0
            while misses < 4:
                ids = list(range(gid, gid + 12))
                todo = [i for i in ids if not (self.cache / f"{i}.v2.json").exists()]
                with ThreadPoolExecutor(4) as ex:   # 4 téléchargements à la fois, pas plus
                    got = dict(zip(todo, ex.map(lambda i: self._one(stage, i), todo)))
                fetched += len(todo)
                for i in ids:
                    f = self.cache / f"{i}.v2.json"
                    g = json.loads(f.read_text(encoding="utf-8")) if f.exists() else got.get(i)
                    if g:
                        if not f.exists():
                            f.write_text(json.dumps(g), encoding="utf-8")
                        games.append(g)
                        misses = 0
                    else:
                        misses += 1
                    if misses >= 4:
                        break
                gid += 12
        print(f"KHL : {len(games)} matchs connus, {fetched} feuilles de match téléchargées")
        games.sort(key=lambda x: (x["date"], int(x["id"])))
        self._hist = games
        return [g for g in games if g["date"] < day.isoformat()]

    def _teams(self) -> list:
        return sorted({t for g in (self._hist or []) for t in (g["home"], g["away"])})

    def _map(self, odds_name: str, teams: list):
        on = _norm(odds_name)
        best, best_s = None, 0.0
        for t in teams:
            tw = _norm(ALIASES.get(t, t))
            hit = sum(1 for w in tw if any(o == w or (len(w) >= 3 and o.startswith(w)) for o in on))
            s = hit / len(tw) if tw else 0
            if s > best_s or (s == best_s and best is not None and len(tw) > len(_norm(ALIASES.get(best, best)))):
                best, best_s = t, s
        return best if best_s >= 1.0 else None

    def calendar(self, day: dt.date) -> list:
        import cotes_winamax as cw
        if not cw._key():
            print("KHL : pas de clé ODDSPAPI_KEY, calendrier indisponible")
            return []
        return cw._cached(f"khl_fixtures_{day.isoformat()}.json", 1,
                          lambda: cw._get("fixtures", tournamentId=ODDSPAPI_KHL) or [])

    def fixtures(self, day: dt.date) -> list:
        from series_hockey import in_report_window
        try:
            cal = self.calendar(day)
        except Exception as e:  # noqa: BLE001
            print(f"KHL : calendrier indisponible ({e})")
            return []
        todays = [c for c in cal if in_report_window(c.get("startTime", ""), day)]
        if not todays:
            return []
        self.history(day)
        teams = self._teams()
        out = []
        for c in todays:
            h, a = self._map(c.get("participant1Name", ""), teams), self._map(c.get("participant2Name", ""), teams)
            if not h or not a or h == a:
                print(f"KHL : équipe non reconnue {c.get('participant1Name')} / {c.get('participant2Name')}")
                continue
            out.append({"id": str(c.get("fixtureId")), "date": c["startTime"][:10],
                        "time_utc": c["startTime"].replace(".000Z", "Z"), "home": h, "away": a,
                        "home_name": c.get("participant1Name"), "away_name": c.get("participant2Name")})
        return out
