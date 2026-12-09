"""Réglage et contrôle du modèle (modele.py) sur les saisons passées : log-loss et calibration du
modèle, comparés à la cote de clôture du bookmaker (sans marge). python backtest/modele_reglage.py [sport]"""
import math
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
from backtest import load, fnum, american_to_dec  # noqa: E402
import modele  # noqa: E402

SPORT = {"nhl": "hockey", "nba": "basket", "epl": "foot"}
SEASONS = {"nhl": ["2018-19", "2021-22"], "nba": ["2018-19", "2021-22"], "epl": ["2022-23", "2024-25"]}


def games_of(rows, season):
    gs = {}
    for r in rows:
        if r["season_label"] != season or r["game_type"] != "regular" or r["home_away"] != "H":
            continue
        sf, sa = fnum(r["score_for"]), fnum(r["score_against"])
        if sf is None:
            continue
        if r.get("decided_in") == "SO":   # tirs au but : le vainqueur reçoit un but de plus dans le score officiel
            pass
        gs[r["game_id"]] = {"id": r["game_id"], "date": r["date"], "home": r["team"], "away": r["opponent"],
                            "hs": sf, "as": sa, "imp": fnum(r["implied_win"]), "dec": r.get("decided_in")}
    return sorted(gs.values(), key=lambda g: (g["date"], g["id"]))


def evaluate(sport, params=None, min_games=150):
    rows = load(sport)
    ll_m = ll_b = n = 0
    cal = defaultdict(lambda: [0, 0.0, 0])
    for season in SEASONS[sport]:
        gs = games_of(rows, season)
        dates = sorted({g["date"] for g in gs})
        for d in dates:
            past = [g for g in gs if g["date"] < d]
            if len(past) < min_games:
                continue
            if sport == "epl":
                past_h = [dict(g) for g in past]
            else:
                past_h = past
            eq = modele.Equipes(past_h, d, SPORT[sport], params)
            for g in (x for x in gs if x["date"] == d):
                pm = eq.marches(g["home"], g["away"])
                won = g["hs"] > g["as"]
                if sport == "epl":
                    if g["hs"] == g["as"]:
                        won = None
                    p = pm["win"]["H"] / (pm["win"]["H"] + pm["win"]["A"])  # comparable au 2-way
                    if won is None:
                        continue
                else:
                    p = pm["win"]["H"]
                imp = g["imp"]
                if imp is None:
                    continue
                if sport == "epl":
                    pass
                y = 1 if won else 0
                ll_m += -math.log(p if y else 1 - p)
                ll_b += -math.log(imp if y else 1 - imp) if 0 < imp < 1 else 0
                n += 1
                b = min(9, int(p * 10))
                cal[b][0] += 1; cal[b][1] += p; cal[b][2] += y
    return {"n": n, "ll_modele": round(ll_m / n, 4), "ll_bookmaker": round(ll_b / n, 4),
            "calibration": {f"{k*10}-{k*10+10}%": (v[0], round(v[1] / v[0], 3), round(v[2] / v[0], 3)) for k, v in sorted(cal.items())}}


if __name__ == "__main__":
    sp = sys.argv[1] if len(sys.argv) > 1 else "nhl"
    print(sp, evaluate(sp))
