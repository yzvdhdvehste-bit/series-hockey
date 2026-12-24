"""Analyse du jour avec le modèle de proba (modele.py) : candidats de paris pour tous les matchs,
avec les arguments pour et les contre-indications, puis sélection (voir selection()). Les marchés sont dans marches.py.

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

import marches
import modele

SEL = {"cote_min": 1.30, "cote_max": 2.00, "par_sport": 5, "proba_min": 0.50, "par_marche": 2,
       "fun_min": 1.70, "fun_max": 4.00, "fun_sport": 3, "fun_proba": 0.27, "fun_value": 0.90,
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


def contexte_equipe(sport, team, opp, ct, co, ab, b2b, n_out, goal, dom: bool):
    """Arguments (pour, contre) communs à tous les marchés favorables à une équipe."""
    pour, contre = [], []
    pour.append(f"Forme {ab[team]} (5 derniers) : {bilan(ct['forme'])} · {ab[opp]} : {bilan(co['forme'])}")
    rec, lieu = (ct["dom"], "à domicile") if dom else (ct["ext"], "à l'extérieur")
    if rec:
        (pour if (taux_v(rec) or 0) >= 0.5 else contre).append(f"{ab[team]} {lieu} cette saison : {bilan(rec)}")
    if ct["h2h"]:
        hv = [r[0] for r in ct["h2h"]]
        (pour if hv.count("V") >= hv.count("D") else contre).append(f"Face-à-face cette saison : {bilan(hv)}")
    if b2b[team] and not b2b[opp]:
        contre.append(f"{ab[team]} joue son 2e match en 2 soirs (fatigue)")
    if b2b[opp] and not b2b[team]:
        pour.append(f"{ab[opp]} joue son 2e match en 2 soirs (fatigue)")
    if ct["serie_d"] >= 3:
        contre.append(f"{ab[team]} reste sur {ct['serie_d']} défaites de suite")
    if co["serie_v"] >= 4:
        contre.append(f"{ab[opp]} reste sur {co['serie_v']} victoires de suite")
    if len(n_out[team]) >= 2:
        contre.append(f"Absents {ab[team]} : " + ", ".join(n_out[team][:4]))
    if len(n_out[opp]) >= 2:
        pour.append(f"Absents {ab[opp]} : " + ", ".join(n_out[opp][:4]))
    go = goal.get(ab[opp])
    if go and go.get("sv"):
        faible = go["sv"] < 0.895 or go["matchs"] < 5
        if faible or go["sv"] >= 0.915:
            (pour if faible else contre).append(f"Gardien {ab[opp]} : " + gardien_txt(go))
    return pour, contre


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
    brut = adapter.history(day) if sport != "hockey" else games   # format complet (tirs, mi-temps, quarts-temps)
    tirs = {c: marches.Tirs(brut, day, c) for c in ("shots", "sot")} if sport == "foot" else {}
    mt = marches.part_mi_temps(brut) if sport == "foot" else None
    periodes = marches.stats_periodes(brut) if sport == "basket" else {}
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

        def add(market, subject, detail, p, check, pour, contre, team=None, player_id=None, kind="team",
                suite=None, suite_ext=None):
            p = marches.calibre(sport_of(label), market, p)
            out.append({**base, "market": market, "subject": subject, "detail": detail, "real": p, "check": check,
                        "team": team, "player_id": player_id, "suite": suite, "suite_ext": suite_ext, "pour": pour, "contre": contre, "kind": kind,
                        "k": 0, "n": 0, "window": "modèle", "rate": p, "season": p, "streak": 0, "all": []})

        n_out = {}
        for k in (kh, ka):
            n_out[k] = [full for _, full, st in inj.get(espn_ab[k], []) if absent(st)]
        base["fiche"] = fiche(games, kh, ka, ab, ch, ca, (lh, la), "pts" if sport == "basket" else "buts", b2b,
                              {k: [f"{full} ({st})" for _, full, st in inj.get(espn_ab[k], [])] for k in (kh, ka)},
                              {k: goal[ab[k]]["nom"] for k in (kh, ka) if ab[k] in goal})

        cotes_eq = {kh: contexte_equipe(sport, kh, ka, ch, ca, ab, b2b, n_out, goal, True),
                    ka: contexte_equipe(sport, ka, kh, ca, ch, ab, b2b, n_out, goal, False)}

        def ajoute(market, subject, detail, p, check, pour, contre, equipe=None, **kw):
            """Ajoute le contexte de l'équipe (forme, lieu, face-à-face, fatigue, absents) aux arguments du marché."""
            po, co = cotes_eq.get(equipe, ([], [])) if kw.get("kind") != "player" else ([], [])
            add(market, subject, detail, p, check, pour + po, contre + co, **kw)

        if sport == "foot":
            marches.foot(ajoute, brut, fx, eq, mk, tirs, mt)
        elif sport == "hockey":
            marches.hockey(ajoute, games, fx, eq, mk)
        else:
            def statut(k, name):
                st = statut_joueur(inj, espn_ab[k], name)
                return "absent" if absent(st) else st
            marches.basket(ajoute, brut, fx, eq, mk, periodes, statut)
            for side, team in (("H", kh), ("A", ka)):
                v = [int(((g["hs"] > g["as"]) == (g["home"] == team))) for g in games if team in (g["home"], g["away"])]
                ajoute("Vainqueur", ab[team], f"{ab[team]} gagne (prolongation incluse)", marches.modele_seul(mk["win"][side], v),
                       {"type": "team_win", "team": ab[team]}, [f"Score attendu {lh:.0f}–{la:.0f}", marches.texte(v, "Victoires")], [], equipe=team,
                       suite=marches.suite10([g for g in brut if team in (g["home_id"], g["away_id"])], team,
                                             lambda g, t=team: (g["hs"] - g["as"]) * (1 if g["home_id"] == t else -1), lambda x: x > 0))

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
                          (("Buteur", "g", ["g"], "marque"),)
                for market, stat, stats, verb in markets:
                    suite = [int(sum(x[q] for q in stats) >= 1) for x in seq]
                    p = marches.corrige(J.proba(pid, stat, fac), suite)
                    if p < 0.25:
                        continue
                    pour = [marches.texte(suite), f"Saison : {gs} buts, {as_} passes en {len(seq)} matchs", f"5 derniers : {g5} buts, {a5} passes",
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
                        pour, contre, team=ab[team], player_id=pid, kind="player",
                        suite=marches.suite10([g for g in brut if g.get("players")], team, lambda g, pid=pid, stats=stats: next(
                            (sum(q[x] for x in stats) for q in g["players"] if q["id"] == pid), None), lambda v: v >= 1))
    return out, {"games": len(fixtures), "patterns_tested": len(out), "history": len(games)}


# --------------------------------------------------------------------------- #
# Sélection (Hugo, 24/12/2026) : par sport, au plus 5 paris entre 1,30 et 2,00 (un par match), puis 3 paris fun
# entre 1,70 et 4,00 (buteurs au foot, joueurs au hockey) même si la série est moins forte.
# --------------------------------------------------------------------------- #
def est_fun(f) -> bool:
    return f["kind"] == "player" and sport_of(f["league"]) != "Basket"


def selection(cands: list, sel: dict | None = None) -> list:
    s = dict(SEL, **(sel or {}))
    for f in cands:
        cote = f.get("cote")
        f["cote_source"] = (f.get("bookmaker") or "Winamax") if cote else "estimée"
        if not cote:
            f["cote_est"] = round(1 / (f["real"] * (1 + s["marge_estimee"])), 2)
        if cote and "real_modele" not in f:   # vraie cote connue : elle pèse plus que le modèle
            f["real_modele"] = f["real"]
            f["real"] = marches.avec_cote(f["real"], cote)
        c = cote or f["cote_est"]
        f["value"] = round(f["real"] * c, 3)
        # une vraie cote passe devant une cote estimée ; à proba proche, la value départage
        f["score"] = f["real"] - s["penalite_contre"] * len(f["contre"]) + 0.25 * min(0.15, max(-0.15, f["value"] - 1)) \
            - (0 if cote else 0.10)
    cov = defaultdict(lambda: [0, 0])
    for f in cands:
        c = cov[(f["league"], f["market"])]
        c[0] += 1
        c[1] += bool(f.get("cote"))
    print("Cotes trouvées par marché : " + " · ".join(f"{lg}/{m} {b}/{a}" for (lg, m), (a, b) in sorted(cov.items())))
    by_sport = defaultdict(list)
    for f in cands:
        by_sport[sport_of(f["league"])].append(f)
    picked = []
    for sp, fs in by_sport.items():
        for fun in (False, True):
            lo, hi, pmin, nmax = ((s["fun_min"], s["fun_max"], s["fun_proba"], s["fun_sport"]) if fun
                                  else (s["cote_min"], s["cote_max"], s["proba_min"], s["par_sport"]))
            pris = {(c["league"], c["fixture"]["id"], c["subject"]) for c in picked}
            chosen, used = [], set()
            for f in sorted(fs, key=lambda f: -(f["score"] + (0.6 * (f["value"] - 1) if fun else 0))):
                c = f.get("cote") or f["cote_est"]
                if not (lo <= c <= hi) or f["real"] < pmin or (fun and not est_fun(f)):
                    continue
                if fun and f["value"] < s["fun_value"]:
                    continue
                if sp == "Foot" and f["market"] == "Buteur" and not fun:   # les buteurs foot sont toujours des paris fun
                    continue
                key = (f["league"], f["fixture"]["id"])
                fam = f["market"].split(" (")[0]
                if key in used or key + (f["subject"],) in pris or len(chosen) >= nmax:
                    continue
                if not fun and sum(1 for x in chosen if x["market"].split(" (")[0] == fam) >= s["par_marche"]:
                    continue
                used.add(key)
                f["fun"] = fun
                chosen.append(f)
            picked += chosen
    return finir(picked)


def carte_nba(cands: list, picked: list) -> list:
    """Rapport exceptionnel : tous les matchs NBA, avec pour chacun le gagnant, un quart-temps, une mi-temps
    et 3 marqueurs (cote 1,30 à 2,00). Les autres sports gardent leur sélection."""
    s, out = SEL, [f for f in picked if sport_of(f["league"]) != "Basket"]
    matchs = defaultdict(list)
    for f in cands:
        if f["league"] == "NBA" and f["real"] >= s["proba_min"] and s["cote_min"] <= (f.get("cote") or f["cote_est"]) <= s["cote_max"]:
            matchs[f["fixture"]["id"]].append(f)
    for fs in matchs.values():
        reste, sujets = {"gagnant": 1, "quart": 1, "mi-temps": 1, "joueur": 3}, set()
        for f in sorted(fs, key=lambda f: -f["score"]):
            m = f["market"]
            fam = "joueur" if f["kind"] == "player" else "quart" if "quart" in m else "mi-temps" if "mi-temps" in m else "gagnant"
            if reste[fam] and f["subject"] not in sujets:
                reste[fam] -= 1
                sujets.add(f["subject"])
                f["fun"] = False
                out.append(f)
    return finir(out)


def finir(picked: list) -> list:
    """Mise, libellé et ordre d'affichage."""
    for f in picked:
        c = f.get("cote") or f["cote_est"]
        kelly = (f["real"] * c - 1) / (c - 1) if c > 1 else 0
        u = min(2.0, max(0.5, 25 * kelly)) - 0.25 * len(f["contre"])
        f["mise"] = 0.5 if f["fun"] or not f.get("cote") else max(0.5, round(u * 2) / 2)
        f["serie"] = "modèle · " + (f"{len(f['contre'])} contre" if f["contre"] else "rien contre")
        if f["fun"] and not f["detail"].startswith("🎲"):
            f["detail"] = "🎲 " + f["detail"]
    return sorted(picked, key=lambda f: (sport_of(f["league"]), f["fun"], -f["score"]))
