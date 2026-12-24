"""Tennis (ATP et WTA) : le modèle prévoit-il bien les saisons passées ? Test demandé par Hugo le 24/12/2026.

  python backtest/tennis_test.py collecte   lit les tableaux ESPN de 2022 à 2026 (cache/tennis.json)
  python backtest/tennis_test.py analyse    test jour après jour, sans jamais regarder l'avenir

Critères de son document (prompt Tennis) testables avec des données gratuites : niveau général et sur la surface (Elo), forme sur
10 matchs, face-à-face, fatigue (matchs des 14 derniers jours), longue absence, format 3 ou 5 sets. Statistiques de service,
vitesse du court, blessures et conférences de presse : pas de source gratuite et propre sur plusieurs saisons.
2022-2023 : le modèle se chauffe. 2024-2025 : réglage. 2026 : contrôle, jamais utilisé pour régler.
Pas de cotes gratuites ici : ce test dit si les chances annoncées sont justes, pas si les paris rapportent.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import math
import re
import sys
import unicodedata
import urllib.request
from collections import defaultdict
from pathlib import Path

ICI = Path(__file__).resolve().parent
BRUT = ICI.parent / "cache" / "tennis.json"
SORTIE = ICI / "resultats" / "tennis.json"
URL = "https://site.api.espn.com/apis/site/v2/sports/tennis/{}/scoreboard?dates={:%Y%m%d}"
GAZON = ("wimbledon", "halle", "hertogenbosch", "rosmalen", "eastbourne", "mallorca", "nottingham", "birmingham", "bad homburg", "newport", "queen")
TERRE = ("buenos aires", "rio de janeiro", "santiago", "cordoba", "houston", "marrakech", "charleston", "bogota", "monte", "barcelona", "madrid",
         "rome", "geneva", "hamburg", "bastad", "gstaad", "umag", "kitzbuhel", "estoril", "bucharest", "munich", "belgrade", "rabat", "strasbourg",
         "palermo", "lausanne", "budapest", "iasi", "contrexeville", "florianopolis", "parma", "rouen", "istanbul", "cagliari", "roland garros",
         "banja luka", "saint-malo", "makarska", "la bisbal", "oeiras", "antalya", "valencia", "bol", "reus")


def net(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def surface(nom, lieu, d):
    t = net(nom + " " + lieu)
    m = d.month
    if any(x in t for x in GAZON) or (m == 6 and any(x in t for x in ("london", "stuttgart", "berlin"))):
        return "gazon"
    if any(x in t for x in TERRE) or (m in (4, 5) and "miami" not in t) or (m == 5 and "paris" in t) or ("lyon" in t and m == 5):
        return "terre"
    return "dur"


def lire(tour, d):
    for _ in range(3):
        try:
            with urllib.request.urlopen(URL.format(tour, d), timeout=60) as r:
                return json.loads(r.read())
        except Exception as ex:  # noqa: BLE001
            err = ex
    print("illisible", tour, d, err)
    return {}


def collecte():
    M, jours, d = {}, [], dt.date(2022, 1, 3)
    while d <= dt.date(2026, 12, 20):
        jours += [("atp", d), ("wta", d)]
        d += dt.timedelta(days=4)
    with cf.ThreadPoolExecutor(8) as ex:
        for s in ex.map(lambda x: lire(*x), jours):
            for e in s.get("events", []):
                for g in e.get("groupings") or []:
                    sl = g["grouping"]["slug"]
                    if "singles" not in sl:
                        continue
                    for c in g["competitions"]:
                        J = c.get("competitors") or []
                        if not c["status"]["type"].get("completed") or len(J) != 2 or not any(j.get("winner") for j in J):
                            continue
                        if any(not (j.get("athlete") or {}).get("displayName") or str(j.get("id", "-")).startswith("-") for j in J):
                            continue
                        w, l = (J if J[0].get("winner") else J[::-1])
                        M[c["id"]] = {"id": c["id"], "d": c["date"][:16], "t": "ATP" if sl.startswith("mens") else "WTA", "nom": e["name"],
                                      "lieu": (c.get("venue") or {}).get("fullName") or "", "gc": bool(e.get("major")),
                                      "tour": (c.get("round") or {}).get("displayName") or "",
                                      "w": w["id"], "l": l["id"], "wn": w["athlete"]["displayName"], "ln": l["athlete"]["displayName"],
                                      "sw": [int(x["value"]) for x in w.get("linescores") or []], "sl": [int(x["value"]) for x in l.get("linescores") or []],
                                      "note": ((c.get("notes") or [{}])[0].get("text") or "")}
    BRUT.parent.mkdir(exist_ok=True)
    BRUT.write_text(json.dumps(sorted(M.values(), key=lambda m: m["d"])))
    print("COLLECTE", len(M), "matchs")


# --------------------------------------------------------------------------- #
def sig(x):
    return 1 / (1 + math.exp(-x))


def ajuste(X, y, l2=1.0):
    import numpy as np
    X, y = np.array(X, float), np.array(y, float)
    b = np.zeros(X.shape[1])
    for _ in range(30):
        p = 1 / (1 + np.exp(-X @ b))
        H = (X * (p * (1 - p))[:, None]).T @ X + l2 * np.eye(len(b))
        b = b + np.linalg.solve(H, X.T @ (y - p) - l2 * b)
    return b


def mesure(P, Y):
    n = len(P)
    ll = -sum(math.log(max(1e-9, p if y else 1 - p)) for p, y in zip(P, Y)) / n
    return {"n": n, "logloss": round(ll, 4), "brier": round(sum((p - y) ** 2 for p, y in zip(P, Y)) / n, 4),
            "annonce": round(sum(P) / n, 4), "reussite": round(sum(Y) / n, 4)}


def tranches(P, Y, bornes=(.5, .55, .6, .65, .7, .75, .8, .9, 1.01)):
    out = []
    for a, b in zip(bornes, bornes[1:]):
        S = [(p, y) for p, y in zip(P, Y) if a <= p < b]
        if len(S) >= 30:
            out.append([f"{a:.2f}-{min(b, 1):.2f}", len(S), round(sum(p for p, _ in S) / len(S), 3), round(sum(y for _, y in S) / len(S), 3)])
    return out


def set_prob(p, cinq):
    """Chance de gagner un set, déduite de la chance de gagner le match."""
    f = (lambda s: s ** 3 * (10 - 15 * s + 6 * s * s)) if cinq else (lambda s: s * s * (3 - 2 * s))
    lo, hi = 0.0, 1.0
    for _ in range(40):
        m = (lo + hi) / 2
        lo, hi = (m, hi) if f(m) < p else (lo, m)
    return (lo + hi) / 2


def analyse():
    M = json.loads(BRUT.read_text())
    R, n_ab = [], 0
    E, S, N, NS = defaultdict(lambda: 1500.0), defaultdict(lambda: 1500.0), defaultdict(int), defaultdict(int)
    H, F, D = defaultdict(int), defaultdict(list), defaultdict(list)
    surf = defaultdict(int)
    for m in M:
        d = dt.datetime.fromisoformat(m["d"].replace("Z", ""))
        cinq = m["t"] == "ATP" and m["gc"] and "qualif" not in m["tour"].lower()
        besoin = 3 if cinq else 2
        gagnes = sum(a > b for a, b in zip(m["sw"], m["sl"]))
        abandon = gagnes < besoin or not m["sw"] or bool(re.search(r"\bret|walk|w/o|def\.", m["note"].lower()))
        s = surface(m["nom"], m["lieu"], d.date())
        a, b = sorted((m["w"], m["l"]))
        if not abandon:
            f = {}
            for j in (a, b):
                rec = [x for x in D[j] if (d - x).days <= 14]
                f[j] = {"e": E[j], "s": 0.5 * E[j] + 0.5 * S[(j, s)], "forme": sum(F[j][-10:]) / max(1, len(F[j][-10:])), "fat": len(rec),
                        "abs": int(bool(D[j]) and (d - D[j][-1]).days > 45), "n": N[j]}
            x = [(f[a]["e"] - f[b]["e"]) / 400, (f[a]["s"] - f[b]["s"]) / 400, f[a]["forme"] - f[b]["forme"],
                 math.tanh((H[(a, b)] - H[(b, a)]) / 2), (f[a]["fat"] - f[b]["fat"]) / 5, f[a]["abs"] - f[b]["abs"]]
            tot = sum(m["sw"]) + sum(m["sl"])
            R.append({"an": d.year, "t": m["t"], "s": s, "cinq": cinq, "x": x, "y": int(m["w"] == a), "nmin": min(f[a]["n"], f[b]["n"]),
                      "s1": int((m["sw"][0] > m["sl"][0]) == (m["w"] == a)), "sets": len(m["sw"]), "jeux": tot,
                      "tb": int(any({p, q} == {6, 7} for p, q in zip(m["sw"], m["sl"])))})
            surf[(d.year, s)] += 1
        else:
            n_ab += 1
        if not m["sw"] or (gagnes == 0 and abandon):
            continue   # forfait avant le match : aucune information
        for T, C, kw, kl in ((E, N, m["w"], m["l"]), (S, NS, (m["w"], s), (m["l"], s))):
            p = 1 / (1 + 10 ** ((T[kl] - T[kw]) / 400))
            T[kw] += 250 / (C[kw] + 5) ** 0.4 * (1 - p)
            T[kl] -= 250 / (C[kl] + 5) ** 0.4 * (1 - p)
            C[kw] += 1
            C[kl] += 1
        H[(m["w"], m["l"])] += 1
        F[m["w"]].append(1)
        F[m["l"]].append(0)
        D[m["w"]].append(d)
        D[m["l"]].append(d)
    print("MATCHS", len(M), "abandons", n_ab, "surfaces", dict(surf))
    out = {"maj": dt.date.today().isoformat(), "matchs": len(R), "marches": []}
    NOMS = ["elo", "elo_surface", "forme10", "face_a_face", "fatigue", "absence45"]
    for tour in ("ATP", "WTA"):
        L = [r for r in R if r["t"] == tour and r["nmin"] >= 20]
        reg, ctl = [r for r in L if r["an"] in (2024, 2025)], [r for r in L if r["an"] == 2026]
        print("==", tour, "réglage", len(reg), "contrôle", len(ctl))
        modeles = {}
        for nom, cols in (("elo", [0]), ("elo+surface", [0, 1]), ("+forme", [0, 1, 2]), ("+h2h", [0, 1, 3]), ("+fatigue", [0, 1, 4]), ("+absence", [0, 1, 5]), ("tout", [0, 1, 2, 3, 4, 5])):
            X = lambda Q: [[r["x"][c] for c in cols] + [r["x"][c] * r["cinq"] for c in cols[:2]] for r in Q]
            b = ajuste(X(reg), [r["y"] for r in reg])
            P = [sig(sum(u * v for u, v in zip(b, x))) for x in X(ctl)]
            modeles[nom] = (P, b)
            print("MODELE", tour, nom, mesure(P, [r["y"] for r in ctl]), [round(float(z), 2) for z in b])
        P, b = min(modeles.values(), key=lambda z: mesure(z[0], [r["y"] for r in ctl])["logloss"])
        P, _ = modeles["tout"]
        fav = [(p, r["y"], r) if p >= .5 else (1 - p, 1 - r["y"], r) for p, r in zip(P, ctl)]
        test = {"Vainqueur du match": ([p for p, _, _ in fav], [y for _, y, _ in fav])}
        sp = [(set_prob(p, r["cinq"]), y, r, p) for p, y, r in fav]
        s1 = lambda r, y: r["s1"] if y == r["y"] else 1 - r["s1"]
        test["Vainqueur du 1er set"] = ([s for s, *_ in sp], [s1(r, y) for _, y, r, _ in sp])
        b3 = [(s, y, r) for s, y, r, _ in sp if not r["cinq"]]
        test["Le favori gagne au moins un set"] = ([1 - (1 - s) ** 2 for s, *_ in b3], [int(y == 1 or r["sets"] == 3) for _, y, r in b3])
        test["Les deux joueurs gagnent un set"] = ([2 * s * (1 - s) for s, *_ in b3], [int(r["sets"] == 3) for _, _, r in b3])
        for nom, (p, y) in test.items():
            k = mesure(p, y)
            print("MARCHE", tour, nom, k, tranches(p, y, (0, .3, .35, .4, .45, .5, .55, .6, .65, .7, .75, .8, .85, .9, .95, 1.01)))
            jouable = [(a, b) for a, b in zip(p, y) if .5 <= a <= 1 / 1.3 / 1.0]
            out["marches"].append({"circuit": tour, "marche": nom, **k, "tranches": tranches(p, y, (0, .3, .35, .4, .45, .5, .55, .6, .65, .7, .75, .8, .85, .9, .95, 1.01)),
                                   "jouables_1_30_a_2": len(jouable)})
        # jeux au total (3 sets) : dépend-il vraiment de l'écart de niveau ?
        for nm, lo, hi in (("serré", .5, .6), ("moyen", .6, .75), ("déséquilibré", .75, 1.01)):
            J = [r["jeux"] for p, y, r in fav if lo <= p < hi and not r["cinq"]]
            if J:
                print("JEUX", tour, nm, len(J), "moyenne", round(sum(J) / len(J), 1), "plus de 21,5 :", round(sum(j > 21.5 for j in J) / len(J), 3), "tie-break :",
                      round(sum(r["tb"] for p, y, r in fav if lo <= p < hi and not r["cinq"]) / len(J), 3))
        for s in ("dur", "terre", "gazon"):
            Q = [(p, y) for p, y, r in fav if r["s"] == s]
            if Q:
                print("SURFACE", tour, s, mesure([p for p, _ in Q], [y for _, y in Q]))
    SORTIE.parent.mkdir(exist_ok=True)
    SORTIE.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("JSON", json.dumps(out, ensure_ascii=False, separators=(",", ":")))


if __name__ == "__main__":
    for a in sys.argv[1:]:
        {"collecte": collecte, "analyse": analyse}[a]()
