"""Les petits championnats sont-ils plus faciles à battre ? (choix de Hugo du 24/12/2026 : viser les petits marchés)

Vraies cotes passées gratuites : football-data.co.uk seulement (foot, vainqueur 1/N/2). On compare les 5 grands championnats
aux petits (2e à 5e divisions, Écosse, Pays-Bas, Belgique, Portugal, Turquie, Grèce), avec le même modèle (modele.Equipes) :
  1. la marge du bookmaker ;
  2. ce que le modèle ajoute à la cote : mélange log(p) = a.log(cote) + b.log(modèle), réglé sur les premières saisons, contrôlé sur
     les dernières. b proche de 0 = le bookmaker sait déjà tout ;
  3. le rendement des paris que ce mélange juge rentables, à la cote réelle.

  python backtest/petits_marches.py   -> resultats/petits_marches.json
"""
import csv
import datetime as dt
import io
import json
import math
import sys
import urllib.request
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import modele  # noqa: E402

GRANDS = ["E0", "D1", "F1", "SP1", "I1"]
PETITS = ["E1", "E2", "E3", "EC", "D2", "F2", "SP2", "I2", "SC0", "SC1", "SC2", "SC3", "N1", "B1", "P1", "T1", "G1"]
REGLAGE, CONTROLE = ["2122", "2223", "2324"], ["2425", "2526", "2627"]


def lire(div, s):
    try:
        raw = urllib.request.urlopen(urllib.request.Request(f"https://www.football-data.co.uk/mmz4281/{s}/{div}.csv",
                                                            headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read()
    except Exception as ex:  # noqa: BLE001
        print(f"{div} {s} : {ex}")
        return []
    out = []
    for r in csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))):
        try:
            d = next(dt.datetime.strptime(r["Date"], f).date() for f in ("%d/%m/%Y",) if r["Date"])
            g = {"date": d.isoformat(), "home": r["HomeTeam"], "away": r["AwayTeam"], "hs": int(r["FTHG"]), "as": int(r["FTAG"])}
        except (KeyError, ValueError, TypeError, StopIteration):
            continue
        for nom, k in (("b", ("B365H", "B365D", "B365A")), ("c", ("PSCH", "PSCD", "PSCA")), ("c2", ("B365CH", "B365CD", "B365CA"))):
            try:
                o = tuple(float(r[x]) for x in k)
                g[nom] = o if min(o) > 1 else None
            except (KeyError, ValueError, TypeError):
                g[nom] = None
        out.append(g)
    return sorted(out, key=lambda g: g["date"])


def sans_marge(o):
    s = sum(1 / x for x in o)
    return [1 / x / s for x in o]


def championnat(a):
    div, s = a
    G, L = lire(div, s), []
    for j in sorted({g["date"] for g in G}):
        passe = [g for g in G if g["date"] < j]
        if len(passe) < 60:
            continue
        eq = modele.Equipes(passe, j, "foot")
        for g in (x for x in G if x["date"] == j):
            if not g["b"] or not all(sum(t in (p["home"], p["away"]) for p in passe) >= 5 for t in (g["home"], g["away"])):
                continue
            w = eq.marches(g["home"], g["away"])["win"]
            n = max(0.02, 1 - w["H"] - w["A"])
            f = g["c"] or g["c2"]
            L.append({"div": div, "s": s, "m": [w["H"], n, w["A"]], "o": g["b"], "f": sans_marge(f) if f else None,
                      "y": 0 if g["hs"] > g["as"] else 1 if g["hs"] == g["as"] else 2})
    return L


def melange(x, a, b):
    q = [math.exp(a * math.log(p) + b * math.log(max(m, 1e-4))) for p, m in zip(sans_marge(x["o"]), x["m"])]
    t = sum(q)
    return [v / t for v in q]


def perte(L, a, b):
    return -sum(math.log(melange(x, a, b)[x["y"]]) for x in L) / len(L)


def regle(L):
    """(a, b) qui minimisent la perte, par recherche locale."""
    a, b, pas = 1.0, 0.0, 0.2
    best = perte(L, a, b)
    while pas > 0.005:
        voisins = [(a + i * pas, b + k * pas) for i in (-1, 0, 1) for k in (-1, 0, 1) if (i, k) != (0, 0)]
        v, (na, nb) = min((perte(L, *c), c) for c in voisins)
        if v < best - 1e-9:
            best, a, b = v, na, nb
        else:
            pas /= 2
    return a, b


def rendement(paris):
    """(nombre, réussite, cote moyenne, rendement, erreur type) d'une liste de (cote, gagné)."""
    n = len(paris)
    if n < 20:
        return {"n": n}
    g = [o - 1 if y else -1 for o, y in paris]
    m = sum(g) / n
    return {"n": n, "reussite": round(sum(y for _, y in paris) / n, 3), "cote": round(sum(o for o, _ in paris) / n, 2),
            "rendement": round(m, 4), "erreur": round((sum((x - m) ** 2 for x in g) / n) ** 0.5 / n ** 0.5, 4)}


def groupe(nom, L):
    R, C = [x for x in L if x["s"] in REGLAGE], [x for x in L if x["s"] in CONTROLE]
    if len(R) < 200 or len(C) < 200:
        return None
    a, b = regle(R)
    tous = [(x["o"][i], x["y"] == i) for x in C for i in range(3)]
    zone = [(x["o"][i], x["y"] == i) for x in C for i in range(3) if 1.30 <= x["o"][i] <= 2.0]
    val = lambda seuil, zone=False: [(x["o"][i], x["y"] == i) for x in C for i, p in enumerate(melange(x, a, b))
                                     if p * x["o"][i] >= seuil and (not zone or 1.30 <= x["o"][i] <= 2.0)]
    F = [x for x in C if x["f"]]
    return {"groupe": nom, "matchs_reglage": len(R), "matchs_controle": len(C),
            "marge": round(sum(sum(1 / o for o in x["o"]) - 1 for x in C) / len(C), 4),
            "poids_cote": round(a, 3), "poids_modele": round(b, 3),
            "perte_cote": round(perte(C, 1, 0), 4), "perte_modele": round(perte(C, 0, 1), 4), "perte_melange": round(perte(C, a, b), 4),
            "ecart_a_la_cloture": round(sum(abs(p - q) for x in F for p, q in zip(sans_marge(x["o"]), x["f"])) / (3 * len(F)), 4) if F else None,
            "au_hasard": rendement(tous), "au_hasard_1.30_2.00": rendement(zone),
            "value_3": rendement(val(1.03)), "value_1.30_2.00": rendement(val(1.0, True)),
            "modele_seul_5": rendement([(x["o"][i], x["y"] == i) for x in C for i in range(3) if x["m"][i] * x["o"][i] >= 1.05])}


def main():
    T = [(d, s) for d in GRANDS + PETITS for s in REGLAGE + CONTROLE]
    par = defaultdict(list)
    with ProcessPoolExecutor() as ex:
        for (d, _), L in zip(T, ex.map(championnat, T)):
            par[d] += L
    tout = lambda D: [x for d in D for x in par[d]]
    res = [groupe("5 grands championnats", tout(GRANDS)), groupe("Petits championnats", tout(PETITS)),
           groupe("dont 3e à 5e divisions", tout(["E2", "E3", "EC", "SC1", "SC2", "SC3"]))] + [groupe(d, par[d]) for d in GRANDS + PETITS]
    res = [r for r in res if r]
    (HERE / "resultats" / "petits_marches.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in res:
        print("PM", json.dumps(r, ensure_ascii=False))


if __name__ == "__main__":
    main()
