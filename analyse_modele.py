"""Analyse du jour avec le modèle de proba (modele.py) : candidats de paris pour tous les matchs,
avec les arguments pour et les contre-indications, puis sélection de 3 à 5 paris par sport.

Ce qui est pris en compte, pour chaque match :
- force d'attaque et de défense de chaque équipe sur toute la saison, la forme récente pesant plus ;
- l'adversaire (sa défense, son attaque) ;
- l'avantage du terrain : moyenne de la ligue + avantage propre à l'équipe à domicile / à l'extérieur (public,
  patinoire, déplacement) quand il est mesurable (foot, NBA) ;
- la fatigue : deuxième match en deux soirs (back-to-back). En NHL c'est souvent le gardien remplaçant ;
- la forme des joueurs (buts, passes, points par match, récents pondérés) et la défense adverse ;
- les blessures (ESPN, NHL et NBA : joueur absent retiré, incertain signalé) ;
- face-à-face de la saison, série en cours, bilan domicile / extérieur, forme dans la compétition (foot).
Tout ce qui contredit un pari est listé en « contre » et le fait reculer dans le classement.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import unicodedata
from collections import defaultdict

import modele

SEL = {"cote_min": 1.35, "cote_max": 2.00, "par_sport": 5, "min_sport": 3, "proba_min": 0.50, "par_marche": 2,
       "penalite_contre": 0.03, "marge_estimee": 0.07}
SPORT_OF = {"NHL": "Hockey", "AHL": "Hockey", "Liiga": "Hockey", "DEL": "Hockey", "KHL": "Hockey", "NBA": "Basket"}
ESPN = "https://site.api.espn.com/apis/site/v2/sports"
# abréviations NHL (api-web.nhle.com) -> ESPN
NHL_TO_ESPN = {"TBL": "TB", "NJD": "NJ", "LAK": "LA", "SJS": "SJ", "UTA": "UTAH", "WSH": "WSH", "VGK": "VGK",
               "CBJ": "CBJ", "NSH": "NSH", "MTL": "MTL"}


def sport_of(league: str) -> str:
    return SPORT_OF.get(league, "Foot")


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", "", s).strip()


def pct(p: float) -> str:
    return f"{p * 100:.0f} %"


# --------------------------------------------------------------------------- #
# Blessures (ESPN, gratuit, non officiel)
# --------------------------------------------------------------------------- #
_INJ = {}


def blessures(path: str) -> dict:
    """{abréviation ESPN de l'équipe: [(nom normalisé, nom, statut)]}. path : 'hockey/nhl' ou 'basketball/nba'."""
    if path in _INJ:
        return _INJ[path]
    from series_hockey import get_json
    out = defaultdict(list)
    try:
        data = get_json(f"{ESPN}/{path}/injuries")
        for team in data.get("injuries", []):
            ab = None
            for inj in team.get("injuries", []):
                ath = inj.get("athlete") or {}
                ab = ab or ((ath.get("team") or {}).get("abbreviation"))
                st = inj.get("status") or (inj.get("type") or {}).get("description") or "?"
                out[ab or team.get("displayName", "?")].append((norm(ath.get("displayName", "")), ath.get("displayName", "?"), st))
        print(f"Blessures {path} : {sum(len(v) for v in out.values())} joueurs")
    except Exception as ex:  # noqa: BLE001
        print(f"Blessures {path} indisponibles : {ex}")
    _INJ[path] = out
    return out


def statut_joueur(inj: dict, team_espn: str, name: str):
    n = norm(name)
    last = n.split()[-1] if n else ""
    for nn, full, st in inj.get(team_espn, []):
        if nn == n or (last and nn.split()[-1:] == [last] and nn[:1] == n[:1]):
            return st
    return None


def absent(st) -> bool:
    return bool(st) and any(w in st.lower() for w in ("out", "injured reserve", "ir", "suspen"))


# --------------------------------------------------------------------------- #
# Gardiens partants NHL (DailyFaceoff, page publique : confirmé / probable / non confirmé)
# --------------------------------------------------------------------------- #
_GOAL = {}


def gardiens() -> dict:
    """{abréviation NHL: {nom, statut, sv, matchs}} pour les matchs du jour (date américaine)."""
    if "nhl" in _GOAL:
        return _GOAL["nhl"]
    out = {}
    try:
        import urllib.request
        req = urllib.request.Request("https://www.dailyfaceoff.com/starting-goalies/", headers={"User-Agent": "Mozilla/5.0"})
        h = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "replace")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
        for g in json.loads(m.group(1))["props"]["pageProps"]["data"]:
            for side in ("home", "away"):
                ab = g.get(f"{side}TeamAbbreviation")
                if not ab or not g.get(f"{side}GoalieName"):
                    continue
                try:
                    sv = float(g.get(f"{side}GoalieSavePercentage") or 0) or None
                except ValueError:
                    sv = None
                n = sum(int(g.get(f"{side}Goalie{k}") or 0) for k in ("Wins", "Losses", "OvertimeLosses"))
                out[ab] = {"nom": g[f"{side}GoalieName"], "statut": g.get(f"{side}NewsStrengthName") or "non confirmé",
                           "sv": sv, "matchs": n}
        print(f"Gardiens partants NHL : {len(out)} équipes")
    except Exception as ex:  # noqa: BLE001
        print(f"Gardiens partants indisponibles : {ex}")
    _GOAL["nhl"] = out
    return out


def gardien_txt(gd: dict) -> str:
    sv = f", arrêts {gd['sv']:.3f}".replace("0.", ",") if gd.get("sv") else ""
    return f"{gd['nom']} ({gd['statut'].lower()}{sv}, {gd['matchs']} décisions)"


# --------------------------------------------------------------------------- #
# Historique au format commun
# --------------------------------------------------------------------------- #
def vue(adapter, day):
    """Retourne (sport, fixtures, games) avec des clés d'équipe uniformes (clé interne) et un nom affiché."""
    sp = getattr(adapter, "sport", None)
    fixtures = adapter.fixtures(day)
    if not fixtures:
        return None, [], []
    hist = adapter.history(day)
    if sp in ("soccer", "basketball"):
        games = []
        for g in hist:
            gg = {"id": g["id"], "date": g["date"], "home": g["home_id"], "away": g["away_id"], "hs": g["hs"],
                  "as": g["as"], "comp": g.get("comp"), "ab": {g["home_id"]: g["home"], g["away_id"]: g["away"]},
                  "players": [{"id": p["id"], "name": p["name"], "team": p["team_id"], "g": p["g"], "a": p["a"]}
                              for p in g.get("players", []) if not p.get("gk")]}
            games.append(gg)
        fx = [dict(f, kh=f["home_id"], ka=f["away_id"]) for f in fixtures]
        return ("foot" if sp == "soccer" else "basket"), fx, games
    fx = [dict(f, kh=f["home"], ka=f["away"]) for f in fixtures]
    return "hockey", fx, hist


# --------------------------------------------------------------------------- #
# Contexte d'une équipe (forme, bilan, face-à-face)
# --------------------------------------------------------------------------- #
def contexte(games, team, opp, comp=None):
    tg = [g for g in games if team in (g["home"], g["away"])]
    res = []
    for g in tg:
        mine, theirs = (g["hs"], g["as"]) if g["home"] == team else (g["as"], g["hs"])
        res.append(("V" if mine > theirs else ("N" if mine == theirs else "D"), g["home"] == team, g, mine, theirs))
    last5 = [r[0] for r in res[-5:]]
    home = [r[0] for r in res if r[1]]
    away = [r[0] for r in res if not r[1]]
    h2h = [r for r in res if opp in (r[2]["home"], r[2]["away"])]
    in_comp = [r[0] for r in res if comp and r[2].get("comp") == comp]
    streak = 0
    for r in reversed(res):
        if r[0] == "V":
            streak += 1
        else:
            break
    losing = 0
    for r in reversed(res):
        if r[0] == "D":
            losing += 1
        else:
            break
    return {"n": len(res), "forme": last5, "dom": home, "ext": away, "h2h": h2h, "comp": in_comp,
            "serie_v": streak, "serie_d": losing,
            "buts_pour5": sum(r[3] for r in res[-5:]) / max(1, len(res[-5:])),
            "buts_contre5": sum(r[4] for r in res[-5:]) / max(1, len(res[-5:]))}


def bilan(lst):
    return f"{lst.count('V')}V {lst.count('N')}N {lst.count('D')}D" if "N" in lst else f"{lst.count('V')}V {lst.count('D')}D"


def taux_v(lst):
    return lst.count("V") / len(lst) if lst else None


def fiche(games, kh, ka, ab, ch, ca, lam, unite, b2b, absents, gard):
    """Résumé du match pour le site (tous les champs sont optionnels côté site)."""
    def meilleurs(team):
        tg = [g for g in games if team in (g["home"], g["away"])]
        if not tg or not tg[-1].get("players"):
            return []
        roster = {p["id"]: p["name"] for p in tg[-1]["players"] if p.get("team") == team}
        rows = []
        for pid, name in roster.items():
            seq = [p for g in tg for p in g.get("players", []) if p["id"] == pid]
            g5, a5 = sum(p["g"] for p in seq[-5:]), sum(p["a"] for p in seq[-5:])
            rows.append({"nom": name, "g5": g5, "a5": a5, "matchs": len(seq),
                         "g": sum(p["g"] for p in seq), "a": sum(p["a"] for p in seq)})
        return sorted(rows, key=lambda r: (-(r["g5"] + r["a5"]), -(r["g"] + r["a"])))[:3]
    h2h = [{"date": str(r[2]["date"])[:10], "home": ab.get(r[2]["home"], r[2].get("ab", {}).get(r[2]["home"], r[2]["home"])),
            "away": ab.get(r[2]["away"], r[2].get("ab", {}).get(r[2]["away"], r[2]["away"])),
            "score": f"{r[2]['hs']}-{r[2]['as']}"} for r in ch["h2h"]]
    return {"attendu": [round(lam[0], 2), round(lam[1], 2)], "unite": unite,
            "forme": {"home": ch["forme"], "away": ca["forme"]},
            "lieu": {"home": bilan(ch["dom"]), "away": bilan(ca["ext"])},
            "h2h": h2h, "absents": {"home": absents.get(kh, []), "away": absents.get(ka, [])},
            "fatigue": {"home": b2b[kh], "away": b2b[ka]},
            "joueurs": {"home": meilleurs(kh), "away": meilleurs(ka)},
            "gardiens": {"home": gard.get(kh), "away": gard.get(ka)}}


# --------------------------------------------------------------------------- #
# Candidats
# --------------------------------------------------------------------------- #
def candidats(adapter, day: dt.date):
    sport, fixtures, games = vue(adapter, day)
    if not fixtures:
        return [], {"games": 0, "patterns_tested": 0}
    if not games:
        raise RuntimeError("aucun historique")
    label = adapter.label
    eq = modele.Equipes(games, day, sport)
    J = modele.Joueurs(games, day) if sport != "basket" else None
    inj, goal = {}, {}
    if label == "NHL":
        inj = blessures("hockey/nhl")
        goal = gardiens()
    elif label == "NBA":
        inj = blessures("basketball/nba")
    out = []
    for fx in fixtures:
        kh, ka = fx["kh"], fx["ka"]
        if sport == "foot":
            # le match doit concerner des équipes connues (au moins 3 matchs chacune)
            pass
        ch = contexte(games, kh, ka, label if sport == "foot" else None)
        ca = contexte(games, ka, kh, label if sport == "foot" else None)
        if ch["n"] < 3 or ca["n"] < 3:
            continue
        mk = eq.marches(kh, ka, fx.get("date"))
        lh, la = mk["lambda"]
        ab = {kh: fx["home"], ka: fx["away"]}
        espn_ab = {kh: NHL_TO_ESPN.get(fx["home"], fx["home"]), ka: NHL_TO_ESPN.get(fx["away"], fx["away"])}
        b2b = {kh: eq.b2b(kh, fx.get("date")), ka: eq.b2b(ka, fx.get("date"))}
        unit = "pts" if sport == "basket" else "buts"
        base = {"league": label, "fixture": fx, "lambda": (round(lh, 2), round(la, 2))}

        def add(market, subject, detail, p, check, pour, contre, team=None, player_id=None, kind="team"):
            out.append({**base, "market": market, "subject": subject, "detail": detail, "real": p, "check": check,
                        "team": team, "player_id": player_id, "pour": pour, "contre": contre, "kind": kind,
                        "k": 0, "n": 0, "window": "modèle", "rate": p, "season": p, "streak": 0, "all": []})

        n_out = {}
        for k in (kh, ka):
            n_out[k] = [full for _, full, st in inj.get(espn_ab[k], []) if absent(st)]
        base["fiche"] = fiche(games, kh, ka, ab, ch, ca, (lh, la), "pts" if sport == "basket" else "buts", b2b,
                              {k: [f"{full} ({st})" for _, full, st in inj.get(espn_ab[k], [])] for k in (kh, ka)},
                              {k: goal[ab[k]]["nom"] for k in (kh, ka) if ab[k] in goal})

        # ---- vainqueur (et vainqueur ou nul au foot)
        for side, team, opp, ct, co in (("H", kh, ka, ch, ca), ("A", ka, kh, ca, ch)):
            p = mk["win"][side]
            lieu = "à domicile" if side == "H" else "à l'extérieur"
            rec = ct["dom"] if side == "H" else ct["ext"]
            pour, contre = [], []
            pour.append(f"Buts attendus {lh:.1f}–{la:.1f}" if sport != "basket" else f"Score attendu {lh:.0f}–{la:.0f}")
            pour.append(f"Forme {ab[team]} (5 derniers) : {bilan(ct['forme'])} · {ab[opp]} : {bilan(co['forme'])}")
            if rec:
                (pour if (taux_v(rec) or 0) >= 0.5 else contre).append(f"{ab[team]} {lieu} cette saison : {bilan(rec)}")
            if ct["h2h"]:
                hv = [r[0] for r in ct["h2h"]]
                (pour if hv.count("V") >= hv.count("D") else contre).append(f"Face-à-face cette saison : {bilan(hv)}")
            if b2b[team] and not b2b[opp]:
                contre.append(f"{ab[team]} joue son 2e match en 2 soirs (fatigue" + (", gardien remplaçant probable)" if sport == "hockey" else ")"))
            if b2b[opp] and not b2b[team]:
                pour.append(f"{ab[opp]} joue son 2e match en 2 soirs (fatigue)")
            if co["serie_v"] >= 4:
                contre.append(f"{ab[opp]} reste sur {co['serie_v']} victoires de suite")
            if ct["serie_d"] >= 3:
                contre.append(f"{ab[team]} reste sur {ct['serie_d']} défaites de suite")
            if ct["serie_v"] >= 3:
                pour.append(f"{ab[team]} reste sur {ct['serie_v']} victoires de suite")
            if len(n_out[team]) >= 2:
                contre.append(f"Absents {ab[team]} : " + ", ".join(n_out[team][:4]))
            if len(n_out[opp]) >= 2:
                pour.append(f"Absents {ab[opp]} : " + ", ".join(n_out[opp][:4]))
            gt, go = goal.get(ab[team]), goal.get(ab[opp])
            if gt:
                faible = (gt.get("sv") and gt["sv"] < 0.895) or gt["matchs"] < 5
                (contre if faible else pour).append(f"Gardien {ab[team]} : " + gardien_txt(gt))
            if go:
                faible = (go.get("sv") and go["sv"] < 0.895) or go["matchs"] < 5
                (pour if faible else contre if go.get("sv") and go["sv"] >= 0.915 else pour).append(f"Gardien {ab[opp]} : " + gardien_txt(go))
            if sport == "foot" and ct["comp"]:
                pour.append(f"{ab[team]} dans cette compétition : {bilan(ct['comp'])}")
            if sport == "foot":
                add("Vainqueur", ab[team], f"{ab[team]} gagne (90 min)", p, {"type": "team_win", "team": ab[team]}, pour, contre)
                add("Vainqueur ou nul", ab[team], f"{ab[team]} ne perd pas (90 min)", mk["nolose"][side],
                    {"type": "team_not_lose", "team": ab[team]}, pour, contre)
            else:
                txt = "prolongation incluse"
                add("Vainqueur", ab[team], f"{ab[team]} gagne ({txt})", p, {"type": "team_win", "team": ab[team]}, pour, contre)

        # ---- total du match
        h2h_tot = [r[3] + r[4] for r in ch["h2h"]]
        recent_tot = (ch["buts_pour5"] + ch["buts_contre5"] + ca["buts_pour5"] + ca["buts_contre5"]) / 2
        for ln, p_over in mk["total"].items():
            for op, p, word in (("over", p_over, "plus de"), ("under", 1 - p_over, "moins de")):
                pour = [f"Total attendu {lh + la:.1f} {unit}", f"Total moyen des 5 derniers matchs des deux équipes : {recent_tot:.1f}"]
                contre = []
                if h2h_tot:
                    m = sum(h2h_tot) / len(h2h_tot)
                    ok = m > ln if op == "over" else m < ln
                    (pour if ok else contre).append(f"Face-à-face cette saison : {m:.1f} {unit} en moyenne")
                if (recent_tot > ln) != (op == "over"):
                    contre.append(f"Les 5 derniers matchs vont dans l'autre sens ({recent_tot:.1f})")
                add(f"Total {unit} ({word})", f"Total {ab[kh]}-{ab[ka]}", f"{ab[kh]}–{ab[ka]} : {word} {ln} {unit}", p,
                    {"type": "total", "stat": "points" if sport == "basket" else "goals", "op": op, "line": ln}, pour, contre)
        # ---- les deux équipes marquent (foot)
        if sport == "foot":
            for yes, p, txt in ((True, mk["btts"], "Les deux équipes marquent"), (False, 1 - mk["btts"], "Au moins une équipe ne marque pas")):
                add("Les deux équipes marquent" + ("" if yes else " : non"), f"LDEM {ab[kh]}-{ab[ka]}", f"{ab[kh]}–{ab[ka]} : {txt.lower()}",
                    p, {"type": "btts" if yes else "btts_no"}, [f"Buts attendus {lh:.1f}–{la:.1f}"], [])
        # ---- équipe : total de l'équipe (NBA)
        if sport == "basket":
            for side, team in (("H", kh), ("A", ka)):
                for ln, p_over in mk["team_total"][side].items():
                    for op, p, word in (("over", p_over, "plus de"), ("under", 1 - p_over, "moins de")):
                        add(f"Points de l'équipe ({word})", f"Points {ab[team]}", f"{ab[team]} : {word} {ln} points", p,
                            {"type": "team_stat", "team": ab[team], "stat": "points", "op": op, "line": ln},
                            [f"Score attendu {lh:.0f}–{la:.0f}"], [])

        # ---- joueurs (hockey : buteur, passeur, point ; foot : buteur, décisif)
        if J is None:
            continue
        for team, opp, lam in ((kh, ka, lh), (ka, kh, la)):
            tg = [g for g in games if team in (g["home"], g["away"])]
            if not tg:
                continue
            last = tg[-1]
            roster = {p["id"]: p["name"] for p in last.get("players", []) if p.get("team") == team}
            fac = lam / eq.mu if eq.mu else 1.0
            for pid, name in roster.items():
                if J.n[pid] < 5:
                    continue
                st = statut_joueur(inj, espn_ab[team], name) if inj else None
                if absent(st):
                    continue
                seq = [next(p for p in g["players"] if p["id"] == pid) for g in tg if any(p["id"] == pid for p in g.get("players", []))]
                g5 = sum(p["g"] for p in seq[-5:])
                a5 = sum(p["a"] for p in seq[-5:])
                gs, as_ = sum(p["g"] for p in seq), sum(p["a"] for p in seq)
                markets = (("Buteur", "g", ["g"], "marque"), ("Passeur", "a", ["a"], "fait au moins 1 passe"),
                           ("Point", "p", ["g", "a"], "fait au moins 1 point")) if sport == "hockey" else \
                          (("Buteur", "g", ["g"], "marque"), ("Joueur décisif", "p", ["g", "a"], "marque ou fait une passe décisive"))
                for market, stat, stats, verb in markets:
                    p = J.proba(pid, stat, fac)
                    if p < 0.3:
                        continue
                    pour = [f"Saison : {gs} buts, {as_} passes en {len(seq)} matchs", f"5 derniers : {g5} buts, {a5} passes",
                            f"{ab[team]} attendu à {lam:.1f} buts (défense adverse et lieu compris)"]
                    contre = []
                    hit5 = sum(1 for x in seq[-5:] if sum(x[s] for s in stats) >= 1)
                    if hit5 <= 1:
                        contre.append(f"Seulement {hit5} match réussi sur ses 5 derniers")
                    if eq.dfn[opp] < 0.9:
                        contre.append(f"{ab[opp]} a une des meilleures défenses ({eq.dfn[opp]:.2f}× la moyenne)")
                    if b2b[team]:
                        contre.append(f"{ab[team]} joue son 2e match en 2 soirs")
                    if st:
                        contre.append(f"Statut blessure : {st}")
                    go = goal.get(ab[opp])
                    if go and go.get("sv"):
                        if go["sv"] >= 0.915:
                            contre.append(f"Gardien adverse en forme : " + gardien_txt(go))
                        elif go["sv"] < 0.895 or go["matchs"] < 5:
                            pour.append(f"Gardien adverse fragile : " + gardien_txt(go))
                    add(market, name, f"{name} ({ab[team]}) {verb}", p,
                        {"type": "player", "player_id": pid, "name": name, "team": ab[team], "stats": stats, "min": 1},
                        pour, contre, team=ab[team], player_id=pid, kind="player")
    return out, {"games": len(fixtures), "patterns_tested": len(out), "history": len(games)}


# --------------------------------------------------------------------------- #
# Sélection : 3 à 5 paris par sport, un seul par match
# --------------------------------------------------------------------------- #
def selection(cands: list, sel: dict | None = None) -> list:
    s = dict(SEL, **(sel or {}))
    for f in cands:
        cote = f.get("cote")
        f["cote_source"] = "Winamax" if cote else "estimée"
        if not cote:
            f["cote_est"] = round(1 / (f["real"] * (1 + s["marge_estimee"])), 2)
        c = cote or f["cote_est"]
        f["value"] = round(f["real"] * c, 3)
        f["score"] = f["real"] - s["penalite_contre"] * len(f["contre"])
    def ok(f, real_only):
        c = f.get("cote") if real_only else (f.get("cote") or f["cote_est"])
        return bool(c) and s["cote_min"] <= c <= s["cote_max"] and f["real"] >= s["proba_min"]

    cov = defaultdict(lambda: [0, 0])
    for f in cands:
        c = cov[(f["league"], f["market"])]
        c[0] += 1
        c[1] += bool(f.get("cote"))
    print("Cotes Winamax trouvées par marché : " + " · ".join(f"{lg}/{m} {b}/{a}" for (lg, m), (a, b) in sorted(cov.items()) if b))
    picked = []
    by_sport = defaultdict(list)
    for f in cands:
        by_sport[sport_of(f["league"])].append(f)
    for sp, fs in by_sport.items():
        chosen, used = [], set()
        # d'abord les paris avec une vraie cote Winamax, puis (si moins de 3) les cotes estimées
        for real_only in (True, False):
            for f in sorted((f for f in fs if ok(f, real_only)), key=lambda f: -f["score"]):
                key = (f["league"], f["fixture"]["id"])
                fam = f["market"].split(" (")[0]
                if key in used or len(chosen) >= s["par_sport"]:
                    continue
                # pas plus de 2 paris du même type par sport (ex. 5 « moins de 6,5 buts ») : on varie les sources d'avantage
                if sum(1 for c in chosen if c["market"].split(" (")[0] == fam) >= s["par_marche"]:
                    continue
                if not real_only and len(chosen) >= s["min_sport"]:
                    break
                used.add(key)
                chosen.append(f)
        picked += chosen
    for f in picked:
        # mise selon la confiance : quart de Kelly (1 u = 1 % de la bankroll), entre 0,5 et 2 u,
        # 0,25 u de moins par contre-indication, arrondi au demi
        c = f.get("cote") or f["cote_est"]
        kelly = (f["real"] * c - 1) / (c - 1) if c > 1 else 0
        u = min(2.0, max(0.5, 25 * kelly)) - 0.25 * len(f["contre"])
        f["mise"] = max(0.5, round(u * 2) / 2)
        f["serie"] = "modèle · " + (f"{len(f['contre'])} contre" if f["contre"] else "rien contre")
    return sorted(picked, key=lambda f: (sport_of(f["league"]), -f["score"]))
