"""Tirs cadrés par joueur NHL : réglage sur la saison passée, contrôle sur la saison en cours, jour par jour, sans fuite du futur.

  python backtest/tirs_test.py dossier   (même dossier que joueurs_test.py : NHL.jsonl.gz)  -> met à jour joueurs_plus.json
Demande numpy et scikit-learn. Ne dit rien de la rentabilité : aucune cote passée n'existe sur ce marché.
"""
import datetime as dt
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
from sklearn.linear_model import PoissonRegressor

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import joueurs_plus as JP  # noqa: E402
import modele  # noqa: E402
from joueurs_test import lire  # noqa: E402

LIGNES = (2, 3, 4, 5)


def lignes(dossier):
    R, avant = [], {}
    for s, J in sorted(lire("NHL", dossier).items()):
        E, past, d0, seq = JP.NHL(avant), [], modele._d(min(J)), defaultdict(list)
        for d, td in sorted(J.items()):
            if (modele._d(d) - d0).days >= 25:
                eq = modele.Equipes(past, d, "hockey")
                for g in td:
                    h, a = g["home"], g["away"]
                    lam = dict(zip((h, a), eq.lambdas(h, a, d)))
                    for p in g["players"]:
                        x, t = E.P.get(p["id"]), p["team"]
                        if not x or x["n"] < 8:
                            continue
                        o = a if t == h else h
                        c = E.criteres_tirs(p["id"], t, o, lam[t] / eq.mu, t == h, eq.b2b(t, d), eq.b2b(o, d))
                        q = seq[p["id"]]
                        R.append((s, g["id"], c, p.get("sog") or 0, [sum(v >= k for v in q) / len(q) for k in LIGNES],
                                  [sum(v >= k for v in q[-10:]) / len(q[-10:]) for k in LIGNES], p["id"], d))
            for g in td:
                E.ajoute(g)
                for p in g["players"]:
                    seq[p["id"]].append(p.get("sog") or 0)
            past += td
        avant = {str(i): {"w": round(x["w"], 1), **{z: round(x[z] / x["w"], 4) for z in JP.ZN}} for i, x in E.P.items()}
    return R


def ajuste(X, y):
    m, e = X.mean(0), X.std(0) + 1e-9
    M = PoissonRegressor(alpha=1e-4, max_iter=500).fit((X - m) / e, y)
    mu = M.predict((X - m) / e)
    r = float((mu ** 2).sum() / max(1e-9, ((y - mu) ** 2 - mu).sum()))   # dispersion (méthode des moments)
    f = lambda v: [round(float(t), 5) for t in v]
    return {"b": round(float(M.intercept_), 5), "k": f(M.coef_), "m": f(m), "s": f(e), "r": round(r, 2)}


def prevoir(c, X):
    return np.exp(c["b"] + ((X - np.array(c["m"])) / np.array(c["s"])) @ np.array(c["k"]))


def main(dossier):
    R = lignes(dossier)
    S, X, y = np.array([r[0] for r in R]), np.array([r[2] for r in R], float), np.array([r[3] for r in R], float)
    fin = S.max()
    te, tr = S == fin, S == fin - 1
    c = ajuste(X[tr], y[tr])
    JP.REG["nhl_tirs"] = c
    mu = prevoir(c, X)
    perte = lambda p, v: float(-np.mean(v * np.log(p) + (1 - v) * np.log(1 - p)))
    ctl = {"coefs": dict(zip("tirs,def,toi,toi5,t10,t5,adv,equipe,buts,dom,b2b,b2b_adv,pp,pim".split(","), c["k"])), "r": c["r"]}
    for i, k in enumerate(LIGNES):
        p = np.array([JP.au_moins(v, k) for v in mu[te]])
        v = (y[te] >= k).astype(float)
        base = np.clip(np.array([r[4][i] for r in R])[te], .02, .98)
        b10 = np.clip(np.array([r[5][i] for r in R])[te], .02, .98)
        ctl[f"{k} ou plus"] = {"n": int(te.sum()), "serie saison": round(perte(base, v), 4), "serie 10": round(perte(b10, v), 4), "modele": round(perte(p, v), 4),
                               "tranches": [[lo, int(z.sum()), round(float(p[z].mean()), 3), round(float(v[z].mean()), 3)]
                                            for lo in np.round(np.arange(.3, .95, .05), 2) for z in [(p >= lo) & (p < lo + .05)] if z.sum() > 30]}
    final = ajuste(X[S >= fin - 1], y[S >= fin - 1])
    REG = json.loads(JP.FICHIER.read_text(encoding="utf-8"))
    REG["nhl_tirs"] = final | {"genere": dt.date.today().isoformat()}
    REG["controle"]["Tirs cadrés NHL"] = ctl
    JP.FICHIER.write_text(json.dumps(REG, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    for k, v in ctl.items():
        print(k, json.dumps(v, ensure_ascii=False, default=float))
    return R, te, mu


if __name__ == "__main__":
    main(sys.argv[1])
