"""Marchés demandés par Hugo (24/12/2026) : probabilités = modèle (modele.py) corrigé par les séries réelles.

Foot   : les deux équipes marquent, gagnant ou nul, gagnant remboursé si nul, plus de 1,5 but en 1re mi-temps,
         plus de X tirs / tirs cadrés par équipe, buteur (pari fun).
Hockey : point, passe, but d'un joueur ; équipe qui marque au 1er tiers-temps ; les deux équipes marquent au 1er
         tiers-temps (seul marché de ce type avec une cote Winamax en NHL et en AHL). Jamais le nombre de buts.
NBA    : total de points par quart-temps et par mi-temps, points d'un joueur, gagnant.

Correction par la série : proba = (réussites + PRIOR x proba du modèle) / (matchs + PRIOR), sur les 20 derniers matchs.
Une série de 9/10 fait donc monter la proba, sans la porter à 90 % (une série ne garantit rien).
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

import modele

PRIOR = 30


def ncdf(x: float) -> float:
    return 0.5 * (1 + math.erf(x / math.sqrt(2)))


def corrige(p: float, suite: list, n: int = 20) -> float:
    s = suite[-n:]
    return (sum(s) + PRIOR * p) / (len(s) + PRIOR)


def modele_seul(p: float, suite: list) -> float:
    """Marchés où la série n'aide pas à prévoir (test sur 2025-26 et 2026-27, backtest/marches_test.py) : foot par équipe,
    équipe qui marque au 1er tiers, vainqueur NBA. La série reste affichée, elle ne change plus la proba."""
    return p


# Correction des probas trop optimistes : logit(p') = a + b.logit(p), réglée sur 2025-26 et contrôlée sur 2026-27.
# Seuls les marchés où elle améliore le contrôle y sont.
_CAL = Path(__file__).resolve().parent / "calibration.json"
CALIB = json.loads(_CAL.read_text(encoding="utf-8")) if _CAL.exists() else {}


def calibre(sport: str, market: str, p: float) -> float:
    ab = CALIB.get(f"{sport}|{market}")
    if not ab:
        return p
    q = min(0.995, max(0.005, p))
    return 1 / (1 + math.exp(-(ab[0] + ab[1] * math.log(q / (1 - q)))))


# Quand la vraie cote est connue : le bookmaker en sait plus que le modèle (compositions, argent joué). Sur les matchs
# passés, les paris où le modèle voyait une « value » ont gagné au rythme annoncé par la cote, pas par le modèle.
POIDS_COTE = 0.9   # sur les deux saisons, la cote seule prévoit mieux que tout mélange
# Marge du bookmaker : somme des 1/cote d'un marché, moins 1. Lue dans les cotes du jour quand toutes les issues sont là ;
# sinon cette valeur, moyenne relevée le 24/12/2026 chez Winamax et Unibet (12 à 18 % selon le marché : NBA 16 %,
# hockey 15 %, foot 13 %). Les cotes du test sur les saisons passées (Bet365, ESPN) n'en avaient que 5 %.
MARGE_COTE = 0.15
# Marchés sans cotes passées (joueurs, tirs, périodes…) : on ne sait pas encore qui prévoit le mieux, moitié-moitié en
# attendant les relevés quotidiens (carnet.py).
POIDS_COTE_INCONNU = 0.5
# Marchés perdants aux vraies cotes sur les deux saisons testées : montrés, jamais conseillés (Hugo, 24/12/2026).
PERDANTS = {"Vainqueur", "Gagnant ou nul", "Gagnant, remboursé si nul"}


def est_total_nba(market: str) -> bool:
    """Plus ou moins de points dans un quart-temps ou une mi-temps."""
    return market.startswith("Points ") and ("quart-temps" in market or "mi-temps" in market)


def chances_cote(cote: float, marge: float | None = None) -> float:
    """Chances que le bookmaker donne vraiment au pari, une fois sa marge enlevée."""
    return min(0.97, 1 / (cote * (1 + (MARGE_COTE if marge is None else marge))))


def avec_cote(p: float, cote: float, poids: float = POIDS_COTE, marge: float | None = None) -> float:
    lg = lambda x: math.log(x / (1 - x))
    b = chances_cote(cote, marge)
    q = min(0.995, max(0.005, p))
    return 1 / (1 + math.exp(-((1 - poids) * lg(q) + poids * lg(b))))


def suite10(gs: list, k, val, ok) -> list:
    """Les 10 derniers matchs, du plus ancien au plus récent, pour l'appli : {"d", "adv", "v", "ok"}.
    gs : matchs ; k : équipe suivie ; val(g) : valeur obtenue (None = match ignoré) ; ok(v) : pari réussi ?"""
    out = []
    for g in reversed(gs):
        v = val(g)
        if v is None:
            continue
        dom = k in (g.get("home_id"), g["home"])
        out.append({"d": str(g["date"])[:10], "adv": g["away"] if dom else g["home"], "v": v, "ok": bool(ok(v))})
        if len(out) == 10:
            break
    return out[::-1]


def texte(suite: list, quoi: str = "Série") -> str:
    """« Série : 8/10 (10 derniers), 24/33 (saison), 4 de suite »."""
    if not suite:
        return f"{quoi} : pas d'historique"
    d, k = suite[-10:], 0
    for x in reversed(suite):
        if not x:
            break
        k += 1
    t = f"{quoi} : {sum(d)}/{len(d)} récents, {sum(suite)}/{len(suite)} saison"
    return t + (f", {k} de suite" if k >= 2 else "")


# --------------------------------------------------------------------------- #
# Foot
# --------------------------------------------------------------------------- #
class Tirs:
    """Tirs (ou tirs cadrés) attendus par équipe : même modèle attaque / défense que les buts, loi normale."""

    def __init__(self, hist: list, day, cle: str):
        gs = [{"date": g["date"], "home": g["home_id"], "away": g["away_id"], "hs": g[cle].get("h"), "as": g[cle].get("a")}
              for g in hist if g.get(cle)]
        self.eq = modele.Equipes(gs, day, "foot")
        res = []
        for h, a, x, y, _ in self.eq.rows:
            lh, la = self.eq.lambdas(h, a)
            res += [(x - lh) ** 2, (y - la) ** 2]
        self.sd = math.sqrt(sum(res) / len(res)) * 1.08 if len(res) > 50 else None   # + 8 % : erreur hors échantillon

    def lam(self, h, a):
        return self.eq.lambdas(h, a)


def part_mi_temps(hist: list) -> tuple:
    """(part des buts marqués en 1re mi-temps, fréquence de plus de 1,5 but à la mi-temps)."""
    m = [g for g in hist if g.get("mt")]
    if len(m) < 40:
        return 0.45, 0.35
    return (sum(sum(g["mt"]) for g in m) / max(1, sum(g["hs"] + g["as"] for g in m)),
            sum(sum(g["mt"]) > 1.5 for g in m) / len(m))


def foot(add, hist, fx, eq, mk, tirs: dict, mt: tuple):
    kh, ka = fx["home_id"], fx["away_id"]
    nom = {kh: fx["home"], ka: fx["away"]}
    lh, la = mk["lambda"]
    vus = {k: [g for g in hist if k in (g["home_id"], g["away_id"])] for k in (kh, ka)}
    diff = lambda g, k: (g["hs"] - g["as"]) * (1 if g["home_id"] == k else -1)
    aff = f"{fx['home']}–{fx['away']}"
    duo = lambda val, ok: {"suite": suite10(vus[kh], kh, val, ok), "suite_ext": suite10(vus[ka], ka, val, ok)}
    attendu = f"Buts attendus {lh:.1f}–{la:.1f}"

    s = {k: [int(g["hs"] > 0 and g["as"] > 0) for g in vus[k]] for k in (kh, ka)}
    add("Les deux équipes marquent", f"LDEM {aff}", f"{aff} : les deux équipes marquent",
        modele_seul(mk["btts"], s[kh][-10:] + s[ka][-10:]), {"type": "btts"},
        [attendu] + [texte(s[k], f"Matchs de {nom[k]}") for k in (kh, ka)], [],
        **duo(lambda g: min(g["hs"], g["as"]), lambda v: v > 0))

    part, base = mt
    lam = (lh + la) * part
    p = modele._shrink(1 - math.exp(-lam) * (1 + lam), base, 0.5)
    s = {k: [int(sum(g["mt"]) > 1.5) for g in vus[k] if g.get("mt")] for k in (kh, ka)}
    add("+1,5 but en 1re mi-temps", f"MT {aff}", f"{aff} : plus de 1,5 but en 1re mi-temps",
        modele_seul(p, s[kh][-10:] + s[ka][-10:]), {"type": "mt_total", "line": 1.5, "op": "over"},
        [f"{lam:.1f} but attendu avant la pause"] + [texte(s[k], f"Matchs de {nom[k]}") for k in (kh, ka)], [],
        **duo(lambda g: sum(g["mt"]) if g.get("mt") else None, lambda v: v > 1.5))

    for side, k, adv in (("H", kh, ka), ("A", ka, kh)):
        nn = [int(diff(g, k) >= 0) for g in vus[k]]
        add("Gagnant ou nul", nom[k], f"{nom[k]} gagne ou nul (90 min)", modele_seul(mk["nolose"][side], nn),
            {"type": "team_not_lose", "team": nom[k]}, [attendu, texte(nn, "Sans défaite")], [], equipe=k,
            suite=suite10(vus[k], k, lambda g, k=k: diff(g, k), lambda v: v >= 0))
        w, l = mk["win"][side], mk["win"]["A" if side == "H" else "H"]
        sn = [int(diff(g, k) > 0) for g in vus[k] if diff(g, k) != 0]
        add("Gagnant, remboursé si nul", nom[k], f"{nom[k]} gagne, remboursé si nul (90 min)", modele_seul(w / max(0.01, w + l), sn),
            {"type": "dnb", "team": nom[k]}, [attendu, texte(sn, "Victoires hors nuls")], [], equipe=k,
            suite=suite10(vus[k], k, lambda g, k=k: diff(g, k) or None, lambda v: v > 0))
        for cle, t in tirs.items():
            if not t.sd:
                continue
            mu = t.lam(kh, ka)[0 if side == "H" else 1]
            val = [g[cle].get("h" if g["home_id"] == k else "a") for g in vus[k]]
            val = [v for v in val if v is not None]
            lib = "tirs" if cle == "shots" else "tirs cadrés"
            for ln in [x + 0.5 for x in range(max(1, int(mu - 1.3 * t.sd)), int(mu + 0.3 * t.sd) + 1)]:
                su = [int(v > ln) for v in val]
                add(f"{lib.capitalize()} de l'équipe", f"{lib} {nom[k]}", f"{nom[k]} : plus de {ln} {lib}".replace(".", ","),
                    modele_seul(1 - ncdf((ln - mu) / t.sd), su), {"type": "team_stat", "team": nom[k], "stat": cle, "op": "over", "line": ln},
                    [f"{mu:.1f} {lib} attendus".replace(".", ","), texte(su)], [], equipe=k,
                    suite=suite10(vus[k], k, lambda g, k=k, cle=cle: g[cle].get("h" if g["home_id"] == k else "a"), lambda v, ln=ln: v > ln))


# --------------------------------------------------------------------------- #
# Hockey : équipe qui marque au 1er tiers-temps
# --------------------------------------------------------------------------- #
def hockey(add, hist, fx, eq, mk):
    m = [g for g in hist if g.get("p1")]
    if len(m) < 40:
        return
    part = sum(sum(g["p1"].values()) for g in m) / max(1, sum(g["hs"] + g["as"] for g in m))
    lh, la = mk["lambda"]
    deux = (1 - math.exp(-lh * part)) * (1 - math.exp(-la * part))
    s = {k: [int(min(g["p1"].values()) >= 1) for g in m if k in (g["home"], g["away"])] for k in (fx["home"], fx["away"])}
    pour = [f"{lh + la:.1f} buts attendus dans le match", *(f"{k} : {texte(s[k], 'les deux ont marqué au 1er tiers')}" for k in s)]
    for oui, mot in ((True, "oui"), (False, "non")):
        add(f"Les deux équipes marquent au 1er tiers ({mot})", f"{fx['home']}–{fx['away']}",
            f"{fx['home']}–{fx['away']}, les deux équipes marquent au 1er tiers-temps : {mot}", deux if oui else 1 - deux,
            {"type": "btts_t1", "oui": oui}, pour, [])
    for k, lam in ((fx["home"], lh), (fx["away"], la)):
        s = [int(g["p1"].get(k, 0) >= 1) for g in m if k in (g["home"], g["away"])]
        add("Équipe marque au 1er tiers", k, f"{k} marque au 1er tiers-temps", modele_seul(1 - math.exp(-lam * part), s),
            {"type": "but_t1", "team": k}, [f"{lam:.1f} buts attendus dans le match", texte(s)], [], equipe=k,
            suite=suite10([g for g in m if k in (g["home"], g["away"])], k, lambda g, k=k: g["p1"].get(k, 0), lambda v: v >= 1))


# --------------------------------------------------------------------------- #
# NBA
# --------------------------------------------------------------------------- #
PERIODES = [("1er quart-temps", [1]), ("2e quart-temps", [2]), ("3e quart-temps", [3]), ("4e quart-temps", [4]),
            ("1re mi-temps", [1, 2]), ("2e mi-temps", [3, 4])]


def total_q(g, quarts):
    q = g.get("q") or [[], []]
    if min(len(q[0]), len(q[1])) < 4:
        return None
    return sum(c[i - 1] or 0 for c in q for i in quarts)


def stats_periodes(hist: list) -> dict:
    """Pour chaque période : (part du total du match, écart-type de la période)."""
    out = {}
    for nom, qs in PERIODES:
        v = [(total_q(g, qs), g["hs"] + g["as"]) for g in hist]
        v = [x for x in v if x[0] is not None]
        if len(v) < 60:
            continue
        m = sum(x[0] for x in v) / len(v)
        out[nom] = (m / (sum(x[1] for x in v) / len(v)), math.sqrt(sum((x[0] - m) ** 2 for x in v) / len(v)))
    return out


def basket(add, hist, fx, eq, mk, per: dict, statut, JP=None):
    kh, ka = fx["home_id"], fx["away_id"]
    nom = {kh: fx["home"], ka: fx["away"]}
    lh, la = mk["lambda"]
    aff = f"{fx['home']}–{fx['away']}"
    vus = {k: [g for g in hist if k in (g["home_id"], g["away_id"])] for k in (kh, ka)}
    for lib, qs in PERIODES:
        if lib not in per:
            continue
        part, sd = per[lib]
        mu = (lh + la) * part
        val = {k: [v for v in (total_q(g, qs) for g in vus[k]) if v is not None] for k in (kh, ka)}
        for ln in [round(mu) + d + 0.5 for d in range(-int(sd), int(sd) + 1)]:
            for op, mot in (("over", "plus de"), ("under", "moins de")):
                p = 1 - ncdf((ln - mu) / sd) if op == "over" else ncdf((ln - mu) / sd)
                if p < 0.5:
                    continue
                s = {k: [int(v > ln) if op == "over" else int(v < ln) for v in val[k]] for k in (kh, ka)}
                add(f"Points {lib} ({mot})", f"{lib} {aff}", f"{aff}, {lib} : {mot} {ln} points".replace(".", ","),
                    corrige(p, s[kh][-10:] + s[ka][-10:]), {"type": "periode_total", "quarts": qs, "op": op, "line": ln},
                    [f"{mu:.0f} points attendus"] + [texte(s[k], f"Matchs de {nom[k]}") for k in (kh, ka)], [],
                    suite=suite10(vus[kh], kh, lambda g, qs=qs: total_q(g, qs), lambda v, ln=ln, op=op: v > ln if op == "over" else v < ln),
                    suite_ext=suite10(vus[ka], ka, lambda g, qs=qs: total_q(g, qs), lambda v, ln=ln, op=op: v > ln if op == "over" else v < ln))
    # points d'un joueur
    noms = {p["id"]: (p["team_id"], p["name"]) for g in hist for p in g.get("players") or []}
    jour = str(fx.get("time_utc") or "")
    jour = (dt.datetime.fromisoformat(jour.replace("Z", "+00:00")) - dt.timedelta(hours=5)).date().isoformat() if len(jour) > 10 else str(fx.get("date"))[:10]
    # habitués annoncés absents ce soir (partis dans une autre équipe compris) : leurs points vont aux autres
    mq = {k: JP.manque(k, lambda i, k=k: noms[i][0] != k or statut(k, noms[i][1]) == "absent") for k in (kh, ka)} if JP else {}
    for k, adv, lam in ((kh, ka, lh), (ka, kh, la)):
        tg = [g for g in vus[k] if g.get("players")]
        if len(tg) < 5:
            continue
        fac = (lam / eq.mu) ** 0.5 if eq.mu else 1.0
        actifs = {p["id"]: p["name"] for g in tg[-2:] for p in g["players"] if p["team_id"] == k}
        for pid, name in actifs.items():
            st = statut(k, name)
            if st == "absent":
                continue
            seq = [p["pts"] for g in tg for p in g["players"] if p["id"] == pid]
            if len(seq) < 10:
                continue
            w = [0.5 ** ((len(seq) - 1 - i) / 12) for i in range(len(seq))]
            m = sum(a * b for a, b in zip(seq, w)) / sum(w)
            if m < 10:
                continue
            moy = sum(seq) / len(seq)
            mu = (0.6 * m + 0.4 * moy) * fac
            sd = max(5.0, 1.05 * math.sqrt(sum((x - moy) ** 2 for x in seq) / (len(seq) - 1)))
            pr = JP.prevision(pid, sd, k, adv, k == kh, jour, lam, lh + la - lam, eq.mu, mq[k], mq[adv]) if JP else None
            if pr:
                mu, sd = pr
            plus = []
            if pr:
                x, f1 = JP.P[pid], lambda v: f"{v:.1f}".replace(".", ",")
                plus = [f"{f1(mu)} points attendus ce soir", f"{f1(x['min'] / x['w'])} minutes et {f1(x['fga'] / x['w'])} tirs par match"]
                if mq[k][0] >= 5:
                    plus.append(f"Coéquipiers absents : {f1(mq[k][0])} points par match à compenser")
            for ln in [x + 0.5 for x in range(max(5, int(mu - 1.2 * sd)), int(mu + 1) + 1)]:
                s = [int(x > ln) for x in seq]
                add("Points d'un joueur", name, f"{name} ({nom[k]}) : plus de {ln} points".replace(".", ","),
                    1 - ncdf((ln - mu) / sd) if pr else corrige(1 - ncdf((ln - mu) / sd), s),
                    {"type": "player", "player_id": pid, "name": name, "team": nom[k], "stats": ["pts"], "min": int(ln + 0.5), "line": ln},
                    [f"Moyenne {moy:.1f} points, {sum(seq[-5:]) / 5:.1f} sur les 5 derniers".replace(".", ","), texte(s), *plus],
                    [f"Statut blessure : {st}"] if st else [], equipe=k, team=nom[k], player_id=pid, kind="player",
                    suite=suite10(tg, k, lambda g, pid=pid: next((p["pts"] for p in g["players"] if p["id"] == pid), None), lambda v, ln=ln: v > ln))
