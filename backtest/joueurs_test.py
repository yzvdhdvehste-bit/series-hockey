"""Réglage et contrôle de joueurs_plus.py sur des feuilles de match complètes, jour par jour, sans fuite du futur.

  python backtest/joueurs_test.py feuilles NHL|NBA dossier   -> dossier/<X>.jsonl.gz (à lancer dans GitHub Actions)
  python backtest/joueurs_test.py regle dossier              -> contrôle sur la saison en cours, puis joueurs_plus.json
Demande numpy et scikit-learn. À refaire en début de saison (moyennes de la saison passée).
"""
import datetime as dt
import gzip
import json
import math
import sys
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import joueurs_plus as JP  # noqa: E402
import marches  # noqa: E402
import modele  # noqa: E402

FINS = [dt.date(2025, 6, 30), dt.date(2026, 6, 30), dt.date.today()]


def feuilles(quoi, dossier):
    import series_hockey as SH
    import sports_espn as E
    Path(dossier).mkdir(parents=True, exist_ok=True)
    with gzip.open(Path(dossier) / f"{quoi}.jsonl.gz", "wt", encoding="utf-8") as f:
        for fin in FINS:
            H = (SH.NHLAdapter() if quoi == "NHL" else E.NBAAdapter()).history(fin)
            print(quoi, fin, len(H), flush=True)
            for g in H:
                f.write(json.dumps({"s": fin.year - (fin.month < 9), **g}, separators=(",", ":")) + "\n")


def lire(quoi, dossier):
    with gzip.open(Path(dossier) / f"{quoi}.jsonl.gz", "rt", encoding="utf-8") as f:
        G = [json.loads(x) for x in f]
    par = defaultdict(lambda: defaultdict(list))
    for g in G:
        par[g["s"]][g.get("jour") or g["date"]].append(g)
    return par


def nhl(dossier):
    R, avant = [], {}
    for s, J in sorted(lire("NHL", dossier).items()):
        E, past, d0, seq = JP.NHL(avant), [], modele._d(min(J)), defaultdict(list)
        for d, td in sorted(J.items()):
            if (modele._d(d) - d0).days >= 30:
                eq, jo = modele.Equipes(past, d, "hockey"), modele.Joueurs(past, d)
                for g in td:
                    lam = dict(zip((g["home"], g["away"]), eq.lambdas(g["home"], g["away"], d)))
                    for p in g["players"]:
                        x = E.P.get(p["id"])
                        if not x or x["n"] < 5:
                            continue
                        fac, adv = lam[p["team"]] / eq.mu, g["away"] if p["team"] == g["home"] else g["home"]
                        for m, z in JP.STAT.items():
                            mini, v = 2 if m[0] == "2" else 1, {"g": p["g"], "a": p["a"], "p": p["g"] + p["a"]}[z]
                            q = jo.proba(p["id"], z, fac)
                            q = q + (1 - q) * math.log(1 - min(q, .99)) if mini == 2 else q
                            su = [int({"g": u[0], "a": u[1], "p": u[0] + u[1]}[z] >= mini) for u in seq[p["id"]]]
                            R.append((s, m, g["id"], marches.calibre("Hockey", m, marches.corrige(q, su)), E.criteres(p["id"], adv, fac, m), int(v >= mini)))
            for g in td:
                E.ajoute(g)
                for p in g["players"]:
                    seq[p["id"]].append((p["g"], p["a"]))
            past += td
        avant = {str(i): {"w": round(x["w"], 1), **{z: round(x[z] / x["w"], 4) for z in JP.ZN}} for i, x in E.P.items()}
        AVANT[f"nhl{s}"] = avant
    return R


def nba(dossier):
    R, avant = [], {}
    for s, J in sorted(lire("NBA", dossier).items()):
        E, past, d0 = JP.NBA(avant), [], modele._d(min(J))
        for d, td in sorted(J.items()):
            if (modele._d(d) - d0).days >= 25:
                eq = modele.Equipes(past, d, "basket")
                for g in td:
                    h, a = g["home_id"], g["away_id"]
                    lam = dict(zip((h, a), eq.lambdas(h, a, d)))
                    la = {p["id"] for p in g["players"]}
                    mq = {t: E.manque(t, lambda i: i not in la) for t in (h, a)}
                    for p in g["players"]:
                        x, k = E.P.get(p["id"]), p["team_id"]
                        if not x or len(x["seq"]) < 10 or k not in lam:
                            continue
                        q, adv, moy = x["seq"], a if k == h else h, sum(x["seq"]) / len(x["seq"])
                        c = E.criteres(p["id"], k, adv, k == h, d, lam[k], lam[adv], eq.mu, mq[k], mq[adv])
                        if c[3] >= 10:
                            R.append((s, g["id"], c, max(5.0, 1.05 * math.sqrt(sum((v - moy) ** 2 for v in q) / (len(q) - 1))), q[-20:], p["pts"]))
            for g in td:
                E.ajoute(g)
                past.append({"date": d, "home": g["home_id"], "away": g["away_id"], "hs": g["hs"], "as": g["as"]})
        avant = {str(i): {"n": len(x["seq"]), "pts": round(x["pts"] / x["w"], 2)} for i, x in E.P.items()}
        AVANT[f"nba{s}"] = avant
    return R


AVANT = {}


def regle(dossier):
    import numpy as np
    from sklearn.linear_model import LogisticRegression, Ridge
    from scipy.stats import norm
    out, ctl = {"nhl": {}}, {}
    perte = lambda p, y: float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))

    def ajuste(M, X, y):
        m, e = X.mean(0), X.std(0) + 1e-9
        M.fit((X - m) / e, y)
        k, b = np.ravel(M.coef_), float(np.ravel(M.intercept_)[0])
        return {"b": round(b, 5), "k": [round(float(v), 5) for v in k], "m": [round(float(v), 5) for v in m], "s": [round(float(v), 5) for v in e]}
    val = lambda c, X: c["b"] + ((X - np.array(c["m"])) / np.array(c["s"])) @ np.array(c["k"])

    R = nhl(dossier)
    fin = max(r[0] for r in R)
    for m in JP.STAT:
        L = [r for r in R if r[1] == m]
        S, X, y, p0 = (np.array([r[i] for r in L], float) for i in (0, 4, 5, 3))
        te, tr = S == fin, S == fin - 1
        p = 1 / (1 + np.exp(-val(ajuste(LogisticRegression(C=.3, max_iter=500), X[tr], y[tr]), X)))
        h = te & (p0 >= np.quantile(p0[te], .7))
        ctl[m] = {"n": int(te.sum()), "avant": round(perte(p0[te], y[te]), 4), "apres": round(perte(p[te], y[te]), 4),
                  "tranches": [[lo, int(z.sum()), round(float(p[z].mean()), 3), round(float(y[z].mean()), 3)] for lo, hi in ((.15, .25), (.25, .35), (.35, .45), (.45, .55), (.55, .65), (.65, .75), (.75, .95))
                               for z in [te & (p >= lo) & (p < hi)] if z.sum() > 20], "haut": [round(perte(q[h], y[h]), 4) for q in (p0, p)]}
        out["nhl"][m] = ajuste(LogisticRegression(C=.3, max_iter=500), X[S >= fin - 1], y[S >= fin - 1])   # réglage final : deux saisons
    B = nba(dossier)
    S, X, sd, y = (np.array([r[i] for r in B], float) for i in (0, 2, 3, 5))
    te = S == fin

    def modele_nba(tr):
        c = ajuste(Ridge(10), X[tr], y[tr])
        mu = np.maximum(1, val(c, X))
        V = np.c_[mu, sd, np.sqrt(mu)]
        r = Ridge(10).fit(V[tr], np.abs(y - mu)[tr])
        c["sd"] = [round(float(v) * 1.2533, 5) for v in (r.intercept_, *r.coef_)]
        return c, mu, np.maximum(3.5, c["sd"][0] + V @ np.array(c["sd"][1:]))
    c, mu, e = modele_nba(S < fin)
    P0, P1, Y = [], [], []
    for i in np.where(te)[0]:
        for k in (-1, -.6, -.3, 0, .3):
            ln = math.floor(X[i][0] + k * sd[i]) + .5
            P0.append(marches.corrige(float(1 - norm.cdf((ln - X[i][0]) / sd[i])), [int(v > ln) for v in B[i][4]]))
            P1.append(float(1 - norm.cdf((ln - mu[i]) / e[i])))
            Y.append(y[i] > ln)
    P0, P1, Y = np.clip(P0, .005, .995), np.clip(P1, .005, .995), np.array(Y, float)
    ctl["Points d'un joueur NBA"] = {"n": int(te.sum()), "avant": round(perte(P0, Y), 4), "apres": round(perte(P1, Y), 4),
                                     "erreur moyenne en points": [round(float(np.abs(y - q)[te].mean()), 3) for q in (X[:, 0], mu)],
                                     "tranches": [[lo, int(z.sum()), round(float(P1[z].mean()), 3), round(float(Y[z].mean()), 3)] for lo in (.3, .4, .5, .6, .7, .8) for z in [(P1 >= lo) & (P1 < lo + .1)]]}
    out["nba"] = modele_nba(S <= fin)[0]
    out |= {"nhl_avant": AVANT[f"nhl{int(fin) - 1}"], "nba_avant": AVANT[f"nba{int(fin) - 1}"], "controle": ctl, "genere": dt.date.today().isoformat()}
    JP.FICHIER.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for k, v in ctl.items():
        print(k, json.dumps(v, ensure_ascii=False))


if __name__ == "__main__":
    feuilles(*sys.argv[2:4]) if sys.argv[1] == "feuilles" else regle(sys.argv[2])
