"""Chances des joueurs NHL (but, passe, point, 2 points) et points attendus des joueurs NBA.

Ne garde que ce qui améliore les prévisions sur les matchs passés (backtest/joueurs_test.py, réglé sur la saison passée,
contrôlé sur la saison en cours) :
- NHL : production de la saison passée et de la saison en cours, force d'attaque attendue de l'équipe, temps de jeu et son
  évolution, tirs, points en avantage numérique et pénalités de l'adversaire. Gardien adverse, absents et fatigue n'ajoutent
  presque rien une fois le reste connu : ils restent affichés comme arguments, sans changer les chances.
- NBA : points et tirs tentés (paniers, 3 points, lancers), saison passée, adversaire et rythme, coéquipiers absents,
  titulaire ou remplaçant, domicile et fatigue.
Réglages : joueurs_plus.json (coefficients et moyennes de la saison passée par joueur).
"""
from __future__ import annotations

import datetime as dt
import json
import math
from collections import defaultdict, deque
from pathlib import Path

FICHIER = Path(__file__).resolve().parent / "joueurs_plus.json"
REG = json.loads(FICHIER.read_text(encoding="utf-8")) if FICHIER.exists() else {}
ZN = ("g", "a", "p", "s", "t", "pp", "ppg")
ZB = ("pts", "min", "fga", "tpa", "fta", "tit")
STAT = {"Point": "p", "Buteur": "g", "Passeur": "a", "2 points ou plus": "p"}


def _l(x, mini=1e-3):
    return math.log(max(x, mini))


def _j(x) -> dt.date:
    return x if isinstance(x, dt.date) else dt.date.fromisoformat(str(x)[:10])


def _lineaire(c: dict, x: list) -> float:
    return c["b"] + sum(k * (v - m) / s for k, v, m, s in zip(c["k"], x, c["m"], c["s"]))


def au_moins(mu: float, k: int) -> float:
    """Chances de faire k tirs cadrés ou plus (loi binomiale négative : un peu plus étalée que Poisson)."""
    r = (REG.get("nhl_tirs") or {}).get("r") or 1e6
    p0, tot = math.exp(-r * math.log(1 + mu / r)), 0.0
    for i in range(k):
        tot += p0
        p0 *= (r + i) / (i + 1) * mu / (r + mu)
    return min(0.99, max(0.01, 1 - tot))


class NHL:
    """Lit les matchs dans l'ordre (ajoute), puis donne les chances d'un joueur (chances)."""

    def __init__(self, avant: dict | None = None):
        self.avant = (REG.get("nhl_avant") or {}) if avant is None else avant
        self.P, self.T, self.lg = {}, defaultdict(lambda: [0, 0.0, 0.0]), {"D": defaultdict(float), "F": defaultdict(float)}
        self.S = defaultdict(lambda: [0.0, 0.0, 0.0])   # tirs cadrés de l'équipe : poids, pour, contre (récents pondérés)

    def ajoute(self, g: dict):
        if not g.get("players") or g.get("ppb") is None:
            return
        for t, o in ((g["home"], g["away"]), (g["away"], g["home"])):
            x = self.T[t]
            x[0] += 1
            x[1] += g["ppb"].get(o, 0)   # buts encaissés en infériorité
            x[2] += sum(p.get("pim") or 0 for p in g["players"] if p["team"] == t)
            n = [sum(p.get("sog") or 0 for p in g["players"] if p["team"] == e) for e in (t, o)]
            self.S[t] = [v * 0.5 ** (1 / 25) + a for v, a in zip(self.S[t], (1, *n))]
        k = 0.5 ** (1 / 30)
        for p in g["players"]:
            x = self.P.setdefault(p["id"], {"n": 0, "w": 0.0, **{z: 0.0 for z in ZN}, "toi": deque(maxlen=5), "tirs": deque(maxlen=10)})
            v = {"g": p["g"], "a": p["a"], "p": p["g"] + p["a"], "s": p.get("sog") or 0, "t": p.get("toi") or 0, "pp": p.get("pp") or 0,
                 "ppg": p.get("ppg") or 0}
            x["pos"] = "D" if p.get("pos") == "D" else "F"
            x["w"], x["n"] = x["w"] * k + 1, x["n"] + 1
            for z in ZN:
                x[z] = x[z] * k + v[z]
                self.lg[x["pos"]][z] += v[z]
            self.lg[x["pos"]]["n"] += 1
            x["toi"].append(v["t"])
            x["tirs"].append(v["s"])

    def taux(self, pid, z: str) -> float:
        """Moyenne par match : saison en cours, complétée par la saison passée, puis par la moyenne du poste."""
        x, av = self.P[pid], self.avant.get(str(pid))
        r = self.lg[x["pos"]][z] / max(1, self.lg[x["pos"]]["n"])
        if av:
            n = min(av["w"], 40)
            r = (av[z] * n + r * 15) / (n + 15)
        return (x[z] + 12 * r) / (x["w"] + 12)

    def criteres(self, pid, adv: str, fac: float, market: str) -> list:
        x, T = self.P[pid], self.T[adv]
        t, s, pp = self.taux(pid, "t"), self.taux(pid, "s"), self.taux(pid, "pp")
        t5, t3 = sum(x["toi"]) / len(x["toi"]), sum(list(x["toi"])[-3:]) / min(3, len(x["toi"]))
        pim = T[2] / max(1, T[0]) / 10
        return [_l(self.taux(pid, STAT[market])), float(x["pos"] == "D"), _l(fac), _l(t), _l(t5 / t if t else 1), _l(t3 / t5 if t5 else 1),
                _l(s), _l((sum(x["tirs"]) / len(x["tirs"]) + 1) / (s + 1)), pp, self.taux(pid, "ppg"), T[1] / max(1, T[0]), pim, pp * pim]

    def chances(self, pid, adv: str, fac: float, market: str):
        c = (REG.get("nhl") or {}).get(market)
        if not c or pid not in self.P or self.P[pid]["n"] < 5:
            return None
        return 1 / (1 + math.exp(-_lineaire(c, self.criteres(pid, adv, fac, market))))

    # ---- tirs cadrés (Hugo, 1/1/2027) : combien de tirs attendus, puis chances d'en faire 2, 3, 4… ou plus
    def _tirs_equipe(self, t: str, i: int) -> float:
        """Tirs cadrés pour (1) ou contre (2) par match, ramenés vers la moyenne de la ligue (10 matchs fictifs)."""
        moy = sum(x[1] for x in self.S.values()) / max(1e-9, sum(x[0] for x in self.S.values()))
        x = self.S[t]
        return (x[i] + 10 * moy) / (x[0] + 10) / moy

    def criteres_tirs(self, pid, equipe: str, adv: str, fac: float, dom: bool, b2b: bool, b2b_adv: bool) -> list:
        x = self.P[pid]
        s, t, tirs = self.taux(pid, "s"), self.taux(pid, "t"), list(x["tirs"])
        t5 = sum(x["toi"]) / len(x["toi"])
        return [_l(s), float(x["pos"] == "D"), _l(t), _l(t5 / t if t else 1), _l((sum(tirs) / len(tirs) + 1) / (s + 1)),
                _l((sum(tirs[-5:]) / len(tirs[-5:]) + 1) / (s + 1)), _l(self._tirs_equipe(adv, 2)), _l(self._tirs_equipe(equipe, 1)),
                _l(fac), float(dom), float(b2b), float(b2b_adv), self.taux(pid, "pp"), self.T[adv][2] / max(1, self.T[adv][0]) / 10]

    def tirs(self, pid, *a):
        """Tirs cadrés attendus ce soir, ou None si le joueur est trop peu connu."""
        c = REG.get("nhl_tirs")
        if not c or pid not in self.P or self.P[pid]["n"] < 8:
            return None
        return math.exp(_lineaire(c, self.criteres_tirs(pid, *a)))

    def tirs_serres(self, adv) -> bool:
        return self._tirs_equipe(adv, 2) <= 0.94

    def texte_tirs(self, pid, nom: str, adv: str, mu: float) -> list:
        x, fr = self.P[pid], lambda v, n=1: f"{v:.{n}f}".replace(".", ",")
        t5, t, a = sum(x["toi"]) / len(x["toi"]), x["t"] / x["w"], self._tirs_equipe(adv, 2)
        L = [f"{fr(mu)} tirs cadrés attendus ce soir, {fr(x['s'] / x['w'])} d'habitude",
             f"Temps de jeu : {fr(t5)} min sur ses 5 derniers matchs, {fr(t)} d'habitude"]
        if abs(a - 1) >= 0.03:
            L.append(f"{nom} laisse {abs(a - 1) * 100:.0f} % de tirs de {'plus' if a > 1 else 'moins'} que la moyenne")
        return L

    def texte(self, pid, adv: str) -> list:
        """Les mêmes critères, en clair."""
        x, T, fr = self.P[pid], self.T[adv], lambda v, n=1: f"{v:.{n}f}".replace(".", ",")
        t5, t = sum(x["toi"]) / len(x["toi"]), x["t"] / x["w"]
        L = [f"Temps de jeu : {fr(t5)} min sur ses 5 derniers matchs, {fr(t)} d'habitude", f"{fr(x['s'] / x['w'])} tirs par match"]
        if x["pp"] / x["w"] >= 0.1:
            L.append(f"{fr(x['pp'] / x['w'], 2)} point par match en avantage numérique, {adv} prend {fr(T[2] / max(1, T[0]))} min de pénalité par match")
        av = self.avant.get(str(pid))
        if av:
            L.append(f"Saison passée : {fr(av['p'], 2)} point par match")
        return L


class NBA:
    def __init__(self, avant: dict | None = None):
        self.avant = (REG.get("nba_avant") or {}) if avant is None else avant
        self.P, self.jeu, self.dernier = {}, defaultdict(lambda: deque(maxlen=10)), {}

    def ajoute(self, g: dict):
        d, k = _j(g.get("jour") or g["date"]), 0.5 ** (1 / 15)
        for t in (g["home_id"], g["away_id"]):
            self.jeu[t].append([p["id"] for p in g.get("players") or [] if p["team_id"] == t])
            self.dernier[t] = d
        for p in g.get("players") or []:
            x = self.P.setdefault(p["id"], {"w": 0.0, **{z: 0.0 for z in ZB}, "seq": []})
            x["w"] = x["w"] * k + 1
            for z in ZB:
                x[z] = x[z] * k + float(p.get(z) or 0)
            x["seq"].append(p["pts"])
            x["jour"], x["fin_tit"] = d, float(bool(p.get("tit")))

    def manque(self, t, absents) -> tuple:
        """(points, minutes) par match des habitués absents. absents(id) -> bool."""
        n = defaultdict(int)
        for m in self.jeu[t]:
            for i in m:
                n[i] += 1
        L = [self.P[i] for i, k in n.items() if k >= 4 and absents(i)]
        return sum(x["pts"] / x["w"] for x in L), sum(x["min"] / x["w"] for x in L)

    def b2b(self, t, jour) -> float:
        return float(t in self.dernier and (_j(jour) - self.dernier[t]).days == 1)

    def criteres(self, pid, k, adv, dom: bool, jour, lam: float, lam_adv: float, mu: float, manque: tuple, manque_adv: tuple) -> list:
        x, av = self.P[pid], self.avant.get(str(pid))
        q, f = x["seq"], {z: x[z] / x["w"] for z in ZB}
        w = [0.5 ** ((len(q) - 1 - i) / 12) for i in range(len(q))]
        m, moy = sum(a * b for a, b in zip(q, w)) / sum(w), sum(q) / len(q)
        fac = lam / mu
        return [(0.6 * m + 0.4 * moy) * math.sqrt(fac), f["pts"], moy, m, (av["pts"] - f["pts"]) * 10 / (10 + len(q)) if av and av["n"] >= 15 else 0.0,
                f["fga"], f["tpa"], f["fta"], f["pts"] * (fac - 1), f["pts"] * ((lam + lam_adv) / 2 / mu - 1),
                manque[0] / 10, manque[1] / 48, f["pts"] * manque[0] / 100, manque_adv[0] / 10,
                f["tit"], x["fin_tit"], x["fin_tit"] - f["tit"],
                self.b2b(k, jour), self.b2b(adv, jour), float(dom), min((_j(jour) - x["jour"]).days, 10) / 10]

    def prevision(self, pid, sd: float, *a):
        """(points attendus, écart-type), ou None si le joueur est trop peu connu. sd : écart-type de ses matchs."""
        c = REG.get("nba")
        if not c or pid not in self.P or len(self.P[pid]["seq"]) < 10:
            return None
        mu = max(1.0, _lineaire(c, self.criteres(pid, *a)))
        e = c["sd"]
        return mu, max(3.5, e[0] + e[1] * mu + e[2] * sd + e[3] * math.sqrt(mu))
