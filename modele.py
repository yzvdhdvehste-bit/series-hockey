"""Modèle de probabilité (remplace les séries) : force d'attaque et de défense de chaque équipe,
pondérée par la forme récente, corrigée par l'adversaire, le domicile et la fatigue (back-to-back).

Équipes : chaque équipe a une attaque et une défense (1,0 = moyenne de la ligue), estimées sur les matchs
de la saison avec un poids qui diminue de moitié tous les `demi_vie` jours (la forme récente compte plus),
et ramenées vers la moyenne par `prior` matchs fictifs (évite qu'un début de saison fou fasse tout exploser).
Buts attendus : lambda_dom = moyenne x domicile x attaque_dom x défense_ext x fatigue, idem pour l'extérieur.
  Hockey et foot : buts ~ loi de Poisson. Basket : points ~ loi normale.
Joueurs : buts / passes / points par match du joueur (récents pondérés, ramenés vers la moyenne de la ligue),
multipliés par la défense adverse et le domicile. P(au moins 1) = 1 - exp(-lambda).

Les paramètres par sport (PARAMS) ont été réglés sur les saisons passées (backtest/modele_reglage.py).
"""
from __future__ import annotations

import datetime as dt
import math
from collections import defaultdict

PARAMS = {
    # demi_vie (jours), prior (matchs fictifs), b2b (facteur de buts marqués / encaissés la 2e soirée)
    # lieu : force propre à domicile / à l'extérieur de chaque équipe (prior_lieu = matchs fictifs). En NHL, elle
    # dégrade la précision sur les saisons passées (bruit) : affichée dans l'analyse mais pas utilisée dans le calcul.
    "hockey": {"demi_vie": 120, "prior": 10, "b2b_pour": 0.93, "b2b_contre": 1.07, "ot_dom": 0.52, "lieu": False},
    "foot": {"demi_vie": 120, "prior": 6, "b2b_pour": 1.0, "b2b_contre": 1.0, "rho": -0.08, "lieu": True, "prior_lieu": 40},
    "basket": {"demi_vie": 45, "prior": 8, "b2b_pour": 0.99, "b2b_contre": 1.01, "sd_ecart": 12.5, "sd_total": 18.0,
               "lieu": True, "prior_lieu": 40},
}


# Calibration (réglée sur les saisons passées, backtest/modele_reglage.py) : les écarts entre équipes sont en
# partie du hasard, donc chaque proba est ramenée vers la fréquence de la ligue : logit(p') = s.logit(p) + (1-s).logit(base)
CALIB = {"hockey": {"win": 0.85, "total": 0.55, "team_total": 0.55},
         "foot": {"win": 1.0, "total": 0.5, "btts": 0.4, "team_total": 0.5},
         "basket": {"win": 1.0, "total": 1.0, "team_total": 0.8}}


def _logit(p):
    p = min(0.999, max(0.001, p))
    return math.log(p / (1 - p))


def _shrink(p, base, s):
    return 1 / (1 + math.exp(-(s * _logit(p) + (1 - s) * _logit(base))))


def _d(x) -> dt.date:
    return x if isinstance(x, dt.date) else dt.date.fromisoformat(str(x)[:10])


class Equipes:
    """games : liste de dicts {date, home, away, hs, as} (matchs déjà joués). day : date du pari."""

    def __init__(self, games: list, day, sport: str, params: dict | None = None):
        self.p = dict(PARAMS[sport], **(params or {}))
        self.sport = sport
        day = _d(day)
        hl = self.p["demi_vie"]
        rows = []
        for g in games:
            if g.get("hs") is None or g.get("as") is None:
                continue
            age = (day - _d(g["date"])).days
            if age < 0:
                continue
            rows.append((g["home"], g["away"], float(g["hs"]), float(g["as"]), 0.5 ** (age / hl)))
        self.rows = rows
        self.last = {}
        for g in games:
            for t in (g["home"], g["away"]):
                dd = _d(g["date"])
                if dd < day and (t not in self.last or dd > self.last[t]):
                    self.last[t] = dd
        self.day = day
        sw = sum(r[4] for r in rows) or 1.0
        self.n = len(rows)
        mh = sum(r[2] * r[4] for r in rows) / sw if rows else 1.0
        ma = sum(r[3] * r[4] for r in rows) / sw if rows else 1.0
        self.mu = (mh + ma) / 2 or 1.0
        self.home = math.sqrt(mh / ma) if ma > 0 and mh > 0 else 1.0   # facteur appliqué +/- de chaque côté
        self.rows_raw = rows
        self.sw = sw
        att = defaultdict(lambda: 1.0)
        dfn = defaultdict(lambda: 1.0)
        prior = self.p["prior"]
        for _ in range(8):
            num_a, den_a, num_d, den_d = defaultdict(float), defaultdict(float), defaultdict(float), defaultdict(float)
            for h, a, hs, as_, w in rows:
                eh = self.mu * self.home
                ea = self.mu / self.home
                num_a[h] += w * hs; den_a[h] += w * eh * dfn[a]
                num_a[a] += w * as_; den_a[a] += w * ea * dfn[h]
                num_d[h] += w * as_; den_d[h] += w * ea * att[a]
                num_d[a] += w * hs; den_d[a] += w * eh * att[h]
            # prior : `prior` matchs fictifs à 1,0 (poids d'un match récent = 1)
            att = defaultdict(lambda: 1.0, {t: (num_a[t] + prior * self.mu) / (den_a[t] + prior * self.mu) for t in num_a})
            dfn = defaultdict(lambda: 1.0, {t: (num_d[t] + prior * self.mu) / (den_d[t] + prior * self.mu) for t in num_d})
        self.att, self.dfn = att, dfn
        # domicile / extérieur propres à chaque équipe (public, patinoire, voyage) : écart entre ce que l'équipe
        # produit à domicile (ou à l'extérieur) et ce que sa force globale prévoyait, ramené vers 1
        kv = self.p.get("prior_lieu", 15)
        acc = defaultdict(lambda: [0.0, 0.0, 0.0, 0.0])  # (team, lieu) -> pour réel, pour attendu, contre réel, contre attendu
        for h, a, hs, as_, w in rows:
            eh = self.mu * self.home * att[h] * dfn[a]
            ea = self.mu / self.home * att[a] * dfn[h]
            for key, gf, egf, ga, ega in (((h, "H"), hs, eh, as_, ea), ((a, "A"), as_, ea, hs, eh)):
                x = acc[key]
                x[0] += w * gf; x[1] += w * egf; x[2] += w * ga; x[3] += w * ega
        self.lieu = {k: ((x[0] + kv * self.mu) / (x[1] + kv * self.mu), (x[2] + kv * self.mu) / (x[3] + kv * self.mu))
                     for k, x in acc.items()}

    def b2b(self, team: str, match_day=None) -> bool:
        last = self.last.get(team)
        return last is not None and (_d(match_day or self.day) - last).days == 1

    def lambdas(self, home: str, away: str, match_day=None):
        fh = (self.p["b2b_pour"], self.p["b2b_contre"]) if self.b2b(home, match_day) else (1.0, 1.0)
        fa = (self.p["b2b_pour"], self.p["b2b_contre"]) if self.b2b(away, match_day) else (1.0, 1.0)
        vh = self.lieu.get((home, "H"), (1.0, 1.0)) if self.p.get("lieu", True) else (1.0, 1.0)
        va = self.lieu.get((away, "A"), (1.0, 1.0)) if self.p.get("lieu", True) else (1.0, 1.0)
        lh = self.mu * self.home * self.att[home] * self.dfn[away] * fh[0] * fa[1] * vh[0] * va[1]
        la = self.mu / self.home * self.att[away] * self.dfn[home] * fa[0] * fh[1] * va[0] * vh[1]
        return lh, la

    def freq(self, fn) -> float:
        """Fréquence (pondérée) d'un événement dans la ligue : fn(hs, as) -> bool."""
        if not self.rows_raw:
            return 0.5
        return min(0.97, max(0.03, sum(r[4] for r in self.rows_raw if fn(r[2], r[3])) / self.sw))

    # ---------------- probabilités de marchés ----------------
    def matrice(self, lh, la, nmax=12):
        ph = [math.exp(-lh) * lh ** i / math.factorial(i) for i in range(nmax)]
        pa = [math.exp(-la) * la ** j / math.factorial(j) for j in range(nmax)]
        m = [[ph[i] * pa[j] for j in range(nmax)] for i in range(nmax)]
        rho = self.p.get("rho")
        if rho:  # correction Dixon-Coles des petits scores (foot)
            m[0][0] *= 1 - lh * la * rho
            m[0][1] *= 1 + lh * rho
            m[1][0] *= 1 + la * rho
            m[1][1] *= 1 - rho
        s = sum(map(sum, m))
        return [[x / s for x in row] for row in m]

    def marches(self, home: str, away: str, match_day=None) -> dict:
        out = self.marches_bruts(home, away, match_day)
        cal = CALIB[self.sport]
        if self.p.get("brut"):
            return out
        fr = self.freq
        if "win" in out:
            bh = fr(lambda h, a: h > a)
            ba = fr(lambda h, a: a > h)
            if self.sport == "hockey" or self.sport == "basket":
                ph = _shrink(out["win"]["H"], bh / (bh + ba), cal["win"])
                out["win"] = {"H": ph, "A": 1 - ph}
            else:
                bd = 1 - bh - ba
                ph = _shrink(out["win"]["H"], bh, cal["win"])
                pa = _shrink(out["win"]["A"], ba, cal["win"])
                pa = min(pa, 0.97 - ph)
                out["win"] = {"H": ph, "A": pa}
                out["draw"] = 1 - ph - pa
                out["nolose"] = {"H": 1 - pa, "A": 1 - ph}
        out["total"] = {ln: _shrink(p, fr(lambda h, a, ln=ln: h + a > ln), cal["total"]) for ln, p in out["total"].items()}
        if "btts" in out:
            out["btts"] = _shrink(out["btts"], fr(lambda h, a: h > 0 and a > 0), cal.get("btts", 0.4))
        for side in ("H", "A"):
            tt = out.get("team_total", {}).get(side)
            if tt:
                out["team_total"][side] = {ln: _shrink(p, fr(lambda h, a, ln=ln, side=side: (h if side == "H" else a) > ln),
                                                       cal["team_total"]) for ln, p in tt.items()}
        return out

    def marches_bruts(self, home: str, away: str, match_day=None) -> dict:
        """Probabilités pour chaque marché d'équipe. Clés : (type, côté/ligne)."""
        lh, la = self.lambdas(home, away, match_day)
        out = {"lambda": (lh, la)}
        if self.sport == "basket":
            mean, sd = lh - la, self.p["sd_ecart"]
            ph = 0.5 * (1 + math.erf(mean / (sd * math.sqrt(2))))
            out["win"] = {"H": ph, "A": 1 - ph}
            tot, sdt = lh + la, self.p["sd_total"]
            out["total"] = {ln: 1 - 0.5 * (1 + math.erf((ln - tot) / (sdt * math.sqrt(2))))
                            for ln in [round(tot) + k + 0.5 for k in range(-12, 12)]}
            out["team_total"] = {}
            for side, lam in (("H", lh), ("A", la)):
                sdp = sdt / math.sqrt(2)
                out["team_total"][side] = {ln: 1 - 0.5 * (1 + math.erf((ln - lam) / (sdp * math.sqrt(2))))
                                           for ln in [round(lam) + k + 0.5 for k in range(-8, 8)]}
            return out
        m = self.matrice(lh, la)
        n = len(m)
        p_h = sum(m[i][j] for i in range(n) for j in range(n) if i > j)
        p_a = sum(m[i][j] for i in range(n) for j in range(n) if i < j)
        p_d = 1 - p_h - p_a
        tot = defaultdict(float)
        for i in range(n):
            for j in range(n):
                tot[i + j] += m[i][j]
        out["total"] = {ln: sum(v for k, v in tot.items() if k > ln) for ln in (0.5, 1.5, 2.5, 3.5, 4.5, 5.5, 6.5, 7.5)}
        out["btts"] = sum(m[i][j] for i in range(1, n) for j in range(1, n))
        out["team_total"] = {}
        for side, lam in (("H", lh), ("A", la)):
            out["team_total"][side] = {ln: 1 - sum(math.exp(-lam) * lam ** k / math.factorial(k) for k in range(int(ln) + 1))
                                       for ln in (0.5, 1.5, 2.5, 3.5, 4.5)}
        if self.sport == "hockey":
            ot = self.p["ot_dom"] * lh / (lh + la) * 2 if lh + la else 0.5
            ot = min(0.75, max(0.25, ot))
            out["win"] = {"H": p_h + p_d * ot, "A": p_a + p_d * (1 - ot)}      # prolongation incluse
            out["reg"] = {"H": p_h, "D": p_d, "A": p_a}                      # temps réglementaire
        else:
            out["win"] = {"H": p_h, "A": p_a}
            out["draw"] = p_d
            out["nolose"] = {"H": p_h + p_d, "A": p_a + p_d}
        return out


class Joueurs:
    """Taux par match des joueurs (buts g, passes a), récents pondérés, ramenés vers la moyenne de la ligue.
    games : liste de dicts du moteur avec g["players"] = [{id, name, team, g, a}]."""

    def __init__(self, games: list, day, demi_vie: float = 60, prior: float = 8):
        day = _d(day)
        self.w = defaultdict(float)
        self.sum = defaultdict(lambda: defaultdict(float))
        self.n = defaultdict(int)
        self.info = {}
        tot = defaultdict(float)
        totw = 0.0
        for g in games:
            age = (day - _d(g["date"])).days
            if age < 0:
                continue
            w = 0.5 ** (age / demi_vie)
            for p in g.get("players", []):
                pid = p["id"]
                self.w[pid] += w
                self.n[pid] += 1
                self.info[pid] = (p.get("name"), p.get("team"))
                for k in ("g", "a"):
                    v = p.get(k, 0) or 0
                    self.sum[pid][k] += w * v
                    tot[k] += w * v
                self.sum[pid]["p"] += w * ((p.get("g", 0) or 0) + (p.get("a", 0) or 0))
                tot["p"] += w * ((p.get("g", 0) or 0) + (p.get("a", 0) or 0))
                totw += w
        self.mean = {k: tot[k] / totw if totw else 0.0 for k in ("g", "a", "p")}
        self.prior = prior

    def rate(self, pid, stat: str) -> float:
        """Taux par match ramené vers la moyenne de la ligue (prior = matchs fictifs)."""
        base = self.mean[stat]
        return (self.sum[pid][stat] + self.prior * base) / (self.w[pid] + self.prior)

    def proba(self, pid, stat: str, facteur: float) -> float:
        lam = self.rate(pid, stat) * facteur
        if stat == "p":
            pass
        return 1 - math.exp(-lam)
