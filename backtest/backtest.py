"""Backtest de la stratégie des séries sur des saisons passées, contre de vraies cotes de clôture.

Rejoue, jour par jour, exactement le moteur du rapport (scan_series de series_hockey.py, mêmes
fenêtres, même proba réaliste, mêmes filtres : proba >= 65 %, cote >= 1,35, proba x cote >= 1,05).
Chaque jour, l'historique ne contient que les matchs déjà joués de la saison (aucune fuite du futur).

Données (gratuites, publiques) : panneau « The Closing Line » (github.com/ethanbell528-cmd/fda-project-1),
qui assemble NHL Stats API + cotes SportsbookReviewsOnline (NHL, NBA, moneyline jusqu'en 2021-22/2022-23)
et football-data.co.uk (Premier League, 1X2 de clôture). Pas de cotes historiques gratuites pour les
marchés joueurs (buteur, passeur, point) : pour eux, on mesure seulement si la proba annoncée se réalise.

Usage : python backtest/backtest.py [--out backtest/resultats]
"""
import argparse
import csv
import datetime as dt
import json
import math
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from series_hockey import CFG, scan_series  # noqa: E402  (le vrai moteur du rapport)

DATA_URL = "https://raw.githubusercontent.com/ethanbell528-cmd/fda-project-1/main/data/{}.csv"
CACHE = HERE / "data"

# Saisons avec cotes (régulières). NHL 2022-23 n'a que 25 % de cotes : exclue.
SEASONS = {
    "nhl": ["2016-17", "2017-18", "2018-19", "2019-20", "2020-21", "2021-22"],
    "nba": ["2016-17", "2017-18", "2018-19", "2019-20", "2020-21", "2021-22"],
    "epl": ["2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26"],
}
PLAYER_SEASONS = {"nhl": ["2024-25", "2025-26"]}
WINAMAX_HAIRCUT = 0.97   # Winamax paie en moyenne ~3 % de moins que la clôture US/Pinnacle (marge plus forte)


def load(name):
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"{name}.csv"
    if not f.exists():
        req = urllib.request.Request(DATA_URL.format(name), headers={"User-Agent": "series-hockey backtest"})
        f.write_bytes(urllib.request.urlopen(req, timeout=300).read())
    with f.open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def american_to_dec(ml):
    ml = float(ml)
    return 1 + (ml / 100 if ml > 0 else 100 / -ml)


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


# --------------------------------------------------------------------------- #
# Marchés d'équipe (vainqueur, vainqueur ou nul)
# --------------------------------------------------------------------------- #
def team_games(rows, sport, season):
    """Un enregistrement par match et par équipe, trié par date."""
    out = []
    for r in rows:
        if r["season_label"] != season or r["game_type"] != "regular":
            continue
        sf, sa = fnum(r["score_for"]), fnum(r["score_against"])
        if sf is None or sa is None:
            continue
        if sport == "epl":
            ow, od = fnum(r["odds_win"]), fnum(r["odds_draw"])
            odds = ow
            odds_dc = 1 / (1 / ow + 1 / od) if ow and od else None   # double chance déduite du 1X2
        else:
            odds = american_to_dec(r["moneyline"]) if fnum(r["moneyline"]) else None
            odds_dc = None
        out.append({"gid": r["game_id"], "date": r["date"], "team": r["team"], "opp": r["opponent"],
                    "venue": r["home_away"], "win": 1 if sf > sa else 0, "nolose": 1 if sf >= sa else 0,
                    "odds": odds, "odds_dc": odds_dc, "implied": fnum(r["implied_win"])})
    out.sort(key=lambda x: (x["date"], x["gid"]))
    return out


def run_team(sport, rows, cfg):
    bets = []
    markets = [("Vainqueur", "win", "odds")] + ([("Vainqueur ou nul", "nolose", "odds_dc")] if sport == "epl" else [])
    for season in SEASONS[sport]:
        tg = team_games(rows, sport, season)
        by_date = defaultdict(list)
        for x in tg:
            by_date[x["date"]].append(x)
        past = defaultdict(list)     # équipe -> matchs déjà joués
        n_rows = 0
        won = drawn_or_won = 0
        for d in sorted(by_date):
            today = by_date[d]
            for x in today:
                hist = past[x["team"]]
                if len(hist) >= cfg["min_n"]:
                    for market, key, okey in markets:
                        base = 0.5 if sport != "epl" else (won if key == "win" else drawn_or_won) / max(1, n_rows)
                        found = scan_series([h[key] for h in hist], [h["venue"] for h in hist],
                                            [h["opp"] for h in hist], x["venue"], x["opp"], cfg, base)
                        if not found:
                            continue
                        best = max(found, key=lambda f: (f["real"], f["n"]))
                        odds = x[okey]
                        if not odds:
                            continue
                        bets.append({"sport": sport, "season": season, "date": d, "market": market,
                                     "subject": x["team"], "real": best["real"], "window": best["window"],
                                     "k": best["k"], "n": best["n"], "odds": odds, "won": x[key],
                                     "implied": (1 / odds) if okey == "odds_dc" else x["implied"]})
            for x in today:   # on n'ajoute les résultats qu'après avoir « parié » sur la journée
                past[x["team"]].append(x)
                n_rows += 1
                won += x["win"]
                drawn_or_won += x["nolose"]
    return bets


# --------------------------------------------------------------------------- #
# Marchés joueurs NHL (sans cotes : calibration seulement)
# --------------------------------------------------------------------------- #
def run_players(rows, games, cfg):
    out = []
    res_by_gid = {}
    for g in games:
        res_by_gid.setdefault(g["game_id"], {})[g["team"]] = g
    for season in PLAYER_SEASONS["nhl"]:
        y = season[:4]
        pr = [r for r in rows if r["season"] == y and r["game_id"][4:6] == "02" and r["position"] != "G"]
        by_date = defaultdict(lambda: defaultdict(list))   # date -> team -> lignes joueurs
        for r in pr:
            by_date[r["date"]][r["team"]].append(r)
        seq = defaultdict(list)          # player_id -> [(g, a, venue, opp)]
        last_roster = {}                 # team -> player_ids du dernier match
        tot = {"n": 0, "g": 0, "a": 0, "p": 0}
        for d in sorted(by_date):
            teams = by_date[d]
            base = {m: tot[k] / max(1, tot["n"]) for m, k in (("Buteur", "g"), ("Passeur", "a"), ("Point", "p"))}
            for team, plist in teams.items():
                venue, opp = plist[0]["home_away"], plist[0]["opponent"]
                played = {r["player_id"]: r for r in plist}
                for pid in last_roster.get(team, []):
                    s = seq[pid]
                    if len(s) < cfg["min_n"]:
                        continue
                    r = played.get(pid)
                    if r is None:     # le joueur n'a pas joué : pari remboursé (on l'ignore)
                        continue
                    g, a = int(r["goals"]), int(r["assists"])
                    for market, fn, result in (("Buteur", lambda t: t[0] >= 1, g >= 1),
                                               ("Passeur", lambda t: t[1] >= 1, a >= 1),
                                               ("Point", lambda t: t[0] + t[1] >= 1, g + a >= 1)):
                        found = scan_series([1 if fn(t) else 0 for t in s], [t[2] for t in s], [t[3] for t in s],
                                            venue, opp, cfg, base[market])
                        if found:
                            best = max(found, key=lambda f: (f["real"], f["n"]))
                            out.append({"sport": "nhl", "season": season, "date": d, "market": market,
                                        "subject": r["player"], "real": best["real"], "won": int(result)})
            for team, plist in teams.items():
                last_roster[team] = [r["player_id"] for r in plist]
                for r in plist:
                    g, a = int(r["goals"]), int(r["assists"])
                    seq[r["player_id"]].append((g, a, r["home_away"], r["opponent"]))
                    tot["n"] += 1
                    tot["g"] += g >= 1
                    tot["a"] += a >= 1
                    tot["p"] += g + a >= 1
    return out


# --------------------------------------------------------------------------- #
# Synthèse
# --------------------------------------------------------------------------- #
def roi(bets, haircut=1.0):
    if not bets:
        return {"paris": 0}
    profit = sum((b["odds"] * haircut - 1) if b["won"] else -1 for b in bets)
    n = len(bets)
    p = sum(b["won"] for b in bets) / n
    # écart type du ROI (mise fixe) pour savoir si le résultat est distinguable du hasard
    var = sum(((b["odds"] * haircut - 1 if b["won"] else -1) - profit / n) ** 2 for b in bets) / max(1, n - 1)
    return {"paris": n, "gagnes": sum(b["won"] for b in bets), "taux": round(p, 4),
            "proba_annoncee": round(sum(b["real"] for b in bets) / n, 4),
            "proba_bookmaker": round(sum(1 / b["odds"] for b in bets) / n, 4),
            "cote_moy": round(sum(b["odds"] for b in bets) / n, 3),
            "roi": round(profit / n, 4), "roi_erreur": round(math.sqrt(var / n), 4)}


def strategy(bets, cfg, haircut=1.0):
    return [b for b in bets if b["real"] >= cfg["min_real"] and b["odds"] * haircut >= cfg["min_cote"]
            and b["real"] * b["odds"] * haircut >= cfg["min_value"]]


def calibration(bets, edges=(0.5, 0.55, 0.6, 0.65, 0.7, 0.75, 0.8, 1.01)):
    out = []
    for lo, hi in zip(edges, edges[1:]):
        bb = [b for b in bets if lo <= b["real"] < hi]
        if bb:
            out.append({"tranche": f"{lo*100:.0f}-{min(hi,1)*100:.0f} %", "paris": len(bb),
                        "proba_annoncee": round(sum(b["real"] for b in bb) / len(bb), 4),
                        "taux_reel": round(sum(b["won"] for b in bb) / len(bb), 4),
                        "proba_bookmaker": round(sum(1 / b["odds"] for b in bb) / len(bb), 4) if "odds" in bb[0] else None})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(HERE / "resultats"))
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = dict(CFG)
    summary = {"config": {k: cfg[k] for k in ("threshold", "min_n", "windows", "prior_games",
                                              "min_real", "min_cote", "min_value")}, "sports": {}}
    all_bets = []
    for sport in ("nhl", "nba", "epl"):
        rows = load(sport)
        bets = run_team(sport, rows, cfg)
        all_bets += bets
        s = {}
        for market in sorted({b["market"] for b in bets}):
            mb = [b for b in bets if b["market"] == market]
            st = strategy(mb, cfg)
            s[market] = {
                "strategie_cloture": roi(st),
                "strategie_winamax": roi(strategy(mb, cfg, WINAMAX_HAIRCUT), WINAMAX_HAIRCUT),
                "sans_filtre_value": roi([b for b in mb if b["real"] >= cfg["min_real"]]),
                "toutes_series": roi(mb),
                "par_saison": {se: roi([b for b in st if b["season"] == se]) for se in SEASONS[sport]},
                "calibration": calibration(mb),
            }
        summary["sports"][sport] = s
    nhl_rows = load("nhl")
    pb = run_players(load("nhl_players"), nhl_rows, cfg)
    summary["joueurs_nhl"] = {m: {"proba_annoncee_moy": round(sum(b["real"] for b in bb) / len(bb), 4),
                                  "taux_reel": round(sum(b["won"] for b in bb) / len(bb), 4),
                                  "paris_65": len([b for b in bb if b["real"] >= 0.65]),
                                  "calibration": calibration(bb, (0.3, 0.4, 0.5, 0.55, 0.6, 0.65, 0.7, 0.8, 1.01))}
                              for m in ("Buteur", "Passeur", "Point")
                              for bb in [[b for b in pb if b["market"] == m]] if bb}
    (out / "resume.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    with (out / "paris.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(all_bets[0].keys()))
        w.writeheader()
        w.writerows(all_bets)
    print(json.dumps(summary, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
