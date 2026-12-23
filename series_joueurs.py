#!/usr/bin/env python3
"""Séries des joueurs NHL du jour (point, passe, but), affichées en JSON dans le journal du run.

Moteur : series_hockey.analyse (fenêtres 5/10/15/20/saison, domicile ou extérieur, face à l'adversaire),
avec un seuil de 80 % au lieu de 90 % pour ne pas rater un 8/10 régulier. Contexte ajouté : buts encaissés
par match par l'adversaire et rang de sa défense. Rien n'est envoyé ni enregistré.
"""
import argparse
import datetime as dt
import json
from collections import defaultdict

from series_hockey import CFG, NHLAdapter, analyse, fmt_time


def defenses(hist: list) -> dict:
    ga = defaultdict(list)
    for g in hist:
        ga[g["home"]].append(g["as"])
        ga[g["away"]].append(g["hs"])
    moy = {t: sum(v) / len(v) for t, v in ga.items()}
    return {t: (round(moy[t], 2), i + 1) for i, t in enumerate(sorted(moy, key=moy.get, reverse=True))}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--max", type=int, default=20)
    a = ap.parse_args()
    day = dt.date.fromisoformat(a.date) if a.date else dt.date.today()
    ad = NHLAdapter()
    res, st = analyse(ad, day, {**CFG, "threshold": 0.80, "min_real": 0.0})
    deff = defenses(ad.history(day)) if res else {}
    out = []
    for f in [f for f in res if f["market"] != "Vainqueur"][:a.max]:
        fx = f["fixture"]
        opp = fx["away"] if f["team"] == fx["home"] else fx["home"]
        ga, rang = deff.get(opp, (None, None))
        out.append({"joueur": f["subject"], "equipe": f["team"], "marche": f["market"], "contre": opp,
                    "heure_paris": fmt_time(fx["time_utc"], CFG["tz_offset_hours"]), "series": f["all"],
                    "suite_en_cours": f["streak"], "saison_pct": round(f["season"] * 100),
                    "proba_prudente_pct": round(f["real"] * 100),
                    "adv_buts_encaisses": ga, "adv_rang_pire_defense": rang})
    print(f"=== SERIES NHL {day} : {st['games']} matchs ===")
    for o in out:
        print("SERIE " + json.dumps(o, ensure_ascii=False))
    print("=== FIN SERIES ===")


if __name__ == "__main__":
    main()
