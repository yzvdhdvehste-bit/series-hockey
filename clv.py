"""CLV (closing line value) : relève la cote Winamax une seconde fois, peu avant les matchs du soir, et la compare
à la cote de midi. Si la cote a baissé après midi (CLV positive), le pari a été pris au bon moment : c'est le
meilleur signe rapide qu'on prend de bonnes cotes.

Coût : UNE requête OddsPapi par jour au maximum (les 5 compétitions qui ont le plus de paris pas encore commencés).
Lancé par .github/workflows/cloture.yml ; écrit cote_cloture et clv dans suivi/paris/<date>.json.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
from collections import Counter
from pathlib import Path

import cotes_winamax

HERE = Path(__file__).resolve().parent
PARIS = HERE / "suivi" / "paris"


def _t(s):
    try:
        return dt.datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def relever(day: dt.date, now: dt.datetime | None = None) -> int:
    f = PARIS / f"{day.isoformat()}.json"
    if not f.exists():
        print(f"CLV : pas de paris le {day}")
        return 0
    data = json.loads(f.read_text(encoding="utf-8"))
    now = now or dt.datetime.now(dt.timezone.utc)
    todo = [p for p in data.get("paris", []) if p.get("cote_winamax") and p.get("cote_cloture") is None
            and (_t(p.get("time_utc")) or now) > now and p["league"] in cotes_winamax.TOURNAMENTS]
    if not todo:
        print("CLV : aucun pari à relever (déjà commencés ou sans cote de midi)")
        return 0
    leagues = [lg for lg, _ in Counter(p["league"] for p in todo).most_common(5)]   # 5 compétitions = 1 requête
    todo = [p for p in todo if p["league"] in leagues]
    pseudo = []
    for p in todo:
        pseudo.append({"league": p["league"], "market": p["market"], "subject": p["subject"], "team": p.get("team"),
                       "detail": p["detail"], "check": p.get("check"), "player_id": p.get("player_id"),
                       "fixture": {"id": p["fixture_id"], "home": p["home"], "away": p["away"], "time_utc": p.get("time_utc", ""),
                                   "home_name": p.get("home_name"), "away_name": p.get("away_name")}, "_p": p})
    noms = {v: k for k, v in cotes_winamax.BOOKS.items()}   # même bookmaker que le matin
    top = Counter(p.get("bookmaker") or "Winamax" for p in todo).most_common(1)[0][0]
    todo = [p for p in todo if (p.get("bookmaker") or "Winamax") == top]
    pseudo = [q for q in pseudo if q["_p"] in todo]
    cotes_winamax.ajouter_cotes(pseudo, [noms[top]])
    n = 0
    for q in pseudo:
        p = q["_p"]
        if q.get("cote"):
            p["cote_cloture"] = q["cote"]
            p["clv"] = round(p["cote_winamax"] / q["cote"] - 1, 4)
            p["cloture_releve"] = now.strftime("%Y-%m-%dT%H:%MZ")
            n += 1
    f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    clvs = [p["clv"] for p in data["paris"] if p.get("clv") is not None]
    print(f"CLV : {n} cotes relevées ({cotes_winamax.STATS['requests']} requête(s) OddsPapi), "
          f"CLV moyenne du jour {sum(clvs) / len(clvs) * 100:+.1f} %" if clvs else f"CLV : {n} cotes relevées")
    return n


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    a = ap.parse_args()
    # le rapport du jour J (midi Paris) porte la date J
    relever(dt.date.fromisoformat(a.date) if a.date else dt.datetime.now(dt.timezone.utc).date())
