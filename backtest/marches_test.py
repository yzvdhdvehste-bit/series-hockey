"""Test des marchés du rapport (marches.py) sur les matchs passés, jour par jour, sans fuite du futur.

Chaque jour, le vrai code du rapport (analyse_modele.candidats) reçoit seulement les matchs déjà joués de la saison ;
ses probas sont comparées aux vrais résultats. Saison passée = réglage de la correction, saison en cours = contrôle.

  python backtest/marches_test.py collecte foot|NHL|AHL|KHL|NBA   -> backtest/data/marches_<X>.jsonl.gz
  python backtest/marches_test.py analyse                         -> resultats/marches_detail.json + calibration.json proposé

Vraies cotes disponibles gratuitement : foot 1X2 (football-data.co.uk, d'où « gagnant ou nul » et « remboursé si nul »)
et vainqueur NBA (ESPN). Pour les autres marchés, on mesure seulement si la proba annoncée se réalise.
Limites : pas de blessures ni de gardiens passés ; joueurs absents = pari annulé, comme chez un bookmaker.
"""
import contextlib
import csv
import datetime as dt
import difflib
import gzip
import io
import json
import math
import re
import sys
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import analyse_modele as AM  # noqa: E402
import marches  # noqa: E402
import series_hockey as SH  # noqa: E402
import sports_espn as E  # noqa: E402
import suivi  # noqa: E402

DATA = HERE / "data"
FINS = [("2025-26", dt.date(2026, 6, 30)), ("2026-27", dt.date.today())]


class P(float):
    """Proba finale qui garde en mémoire la proba du modèle avant la correction par la série."""
    p0 = None


def _corrige(p, suite, n=20, _f=marches.corrige):
    r = P(_f(p, suite, n))
    r.p0 = float(p)
    return r


def famille(f) -> str:
    m = f["market"]
    if "quart-temps" in m:
        return "Points quart-temps"
    if m.startswith("Points") and "mi-temps" in m:
        return "Points mi-temps"
    return m


class Passe:
    """Adaptateur qui rejoue une saison déjà téléchargée."""

    def __init__(self, sport, label, games, jouables):
        if sport:
            self.sport = sport
        self.label, self.games, self.jouables = label, games, jouables

    def fixtures(self, d):
        return [{"id": g["id"], "date": g["date"], "time_utc": g["date"] + "T18:00:00Z", "home": g["home"], "away": g["away"],
                 "home_id": g.get("home_id"), "away_id": g.get("away_id")} for g in self.jouables if g["date"] == d.isoformat()]

    def history(self, d):
        return [g for g in self.games if g["date"] < d.isoformat()]


# --------------------------------------------------------------------------- #
# Vraies cotes
# --------------------------------------------------------------------------- #
FD = {"Premier League": "E0", "Bundesliga": "D1", "Ligue 1": "F1", "Liga": "SP1", "Serie A": "I1"}
ML = {}


def cotes_foot(label, saison, games):
    """{id: (cote 1, N, 2)} : même date (± 1 jour), même score, noms les plus proches."""
    s = saison[2:4] + saison[5:7]
    try:
        raw = urllib.request.urlopen(urllib.request.Request(f"https://www.football-data.co.uk/mmz4281/{s}/{FD[label]}.csv",
                                                            headers={"User-Agent": "Mozilla/5.0"}), timeout=60).read()
    except Exception as ex:  # noqa: BLE001
        print(f"Cotes {label} {saison} indisponibles : {ex}")
        return {}
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig", "replace"))))
    par_jour = defaultdict(list)
    for r in rows:
        try:
            d = dt.datetime.strptime(r["Date"], "%d/%m/%Y").date()
            o = tuple(float(r[k]) for k in ("B365H", "B365D", "B365A"))
            par_jour[d].append((r["HomeTeam"], r["AwayTeam"], int(r["FTHG"]), int(r["FTAG"]), o))
        except (KeyError, ValueError, TypeError):
            continue
    out = {}
    sim = lambda a, b: difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()
    for g in games:
        d = dt.date.fromisoformat(g["date"])
        c = [r for k in (-1, 0, 1) for r in par_jour.get(d + dt.timedelta(days=k), []) if (r[2], r[3]) == (g["hs"], g["as"])]
        if c:
            nh, na = g.get("nom_h", g["home"]), g.get("nom_a", g["away"])
            b = max(c, key=lambda r: sim(r[0], nh) + sim(r[1], na))
            if sim(b[0], nh) + sim(b[1], na) >= 0.8:
                out[g["id"]] = b[4]
    print(f"Cotes {label} {saison} : {len(out)}/{len(games)} matchs")
    return out


def cote_reelle(f, g, cotes):
    t = f["check"]["type"]
    dom = f["check"].get("team") == g["home"]
    c = cotes.get(g["id"])
    if not c:
        return None
    if f["league"] == "NBA":
        return c[0 if dom else 1] if t == "team_win" else None
    w, n = c[0] if dom else c[2], c[1]
    if t == "dnb":
        return w * (n - 1) / n
    if t == "team_not_lose":
        return 1 / (1 / w + 1 / n)
    return None


# --------------------------------------------------------------------------- #
# Collecte
# --------------------------------------------------------------------------- #
def saisons(quoi):
    """[(saison, sport, label, historique complet, matchs jouables, cotes)]"""
    for nom, fin in FINS:
        if quoi == "foot":
            E.SoccerPool._games = None
            noms = {}
            parse = E.SoccerAdapter.parse

            def parse2(self, e):
                g = parse(self, e)
                if g:
                    for x in e["competitions"][0]["competitors"]:
                        noms[(g["id"], x["homeAway"])] = x["team"].get("displayName", "")
                return g
            E.SoccerAdapter.parse = parse2
            pool = E.SoccerPool.games(fin)
            E.SoccerAdapter.parse = parse
            for g in pool:
                g["nom_h"], g["nom_a"] = noms.get((g["id"], "home"), ""), noms.get((g["id"], "away"), "")
            for lab in FD:
                L = [g for g in pool if g["comp"] == lab]
                yield nom, "soccer", lab, pool, L, cotes_foot(lab, nom, L)
        elif quoi == "NBA":
            h = E.NBAAdapter().history(fin)
            yield nom, "basketball", "NBA", h, h, ML
        elif quoi == "KHL":
            if nom == "2025-26":
                continue
            from khl import KHLAdapter
            h = KHLAdapter().history(fin)
            yield nom, None, "KHL", h, h, {}
        elif quoi == "NHL":
            h = SH.NHLAdapter().history(fin)
            yield nom, None, "NHL", h, h, {}
        else:
            a = SH.AHLAdapter()
            if nom == "2025-26":   # la saison régulière précédente
                S = SH.get_json(f"{a.base}?feed=modulekit&view=seasons&{a.keyq}&fmt=json")["SiteKit"]["Seasons"]
                R = [s["season_id"] for s in S if s.get("career") == "1" and s.get("playoff") == "0" and "Regular" in s.get("season_name", "")]
                a._sched = SH.get_json(f"{a.base}?feed=modulekit&view=schedule&season_id={R[1]}&{a.keyq}&fmt=json")["SiteKit"]["Schedule"]
            h = sorted(a.history(fin), key=lambda g: g["date"])
            yield nom, None, "AHL", h, h, {}


def collecte(quoi):
    DATA.mkdir(parents=True, exist_ok=True)
    AM.blessures = lambda p: {}
    AM.gardiens = lambda: {}
    AM.fiche = lambda *a, **k: {"joueurs": {"home": [], "away": []}}   # pas de fiche à dessiner ici
    marches.corrige = _corrige
    marches.modele_seul = lambda p, s: _corrige(p, s)   # on garde les deux versions : avec et sans série
    if hasattr(marches, "CALIB"):   # on mesure le modèle brut
        marches.CALIB = {}
    gj = E.get_json

    def espion(url, *a, **k):   # NBA : la cote du vainqueur est dans la feuille de match
        s = gj(url, *a, **k)
        m = re.search(r"nba/summary\?event=(\d+)", url)
        if m:
            for o in s.get("pickcenter") or []:
                x = [(o.get(t) or {}).get("moneyLine") for t in ("homeTeamOdds", "awayTeamOdds")]
                if all(x):
                    ML[m.group(1)] = tuple(1 + (v / 100 if v > 0 else 100 / -v) for v in map(float, x))
                    break
        return s
    E.get_json = espion
    n = 0
    with gzip.open(DATA / f"marches_{quoi}.jsonl.gz", "wt", encoding="utf-8") as out:
        par_saison = defaultdict(list)
        for s in saisons(quoi):
            par_saison[s[0]].append(s)
        for nom, L in par_saison.items():
            jours = sorted({g["date"] for s in L for g in s[4]})
            if not jours:
                print(f"{quoi} {nom} : aucun match")
                continue
            debut = (dt.date.fromisoformat(jours[0]) + dt.timedelta(days=30)).isoformat()
            print(f"{quoi} {nom} : {sum(len(s[4]) for s in L)} matchs, {jours[0]} à {jours[-1]}", flush=True)
            for j in jours:
                if j < debut:
                    continue
                d, du_jour = dt.date.fromisoformat(j), []
                for _, sport, lab, tous, L2, cotes in L:
                    if not any(g["date"] == j for g in L2):
                        continue
                    cands, _st = AM.candidats(Passe(sport, lab, tous, L2), d)
                    par_id = {g["id"]: g for g in L2}
                    for f in cands:
                        g = par_id[f["fixture"]["id"]]
                        y = E.settle_check(f["check"], g) if sport else suivi.evaluate({"check": f["check"], "home": g["home"], "away": g["away"]}, g)
                        f["_y"], f["_c"], f["_p0"] = y, cote_reelle(f, g, cotes), getattr(f["real"], "p0", None)
                        f["cote"] = None
                    du_jour += cands
                with contextlib.redirect_stdout(io.StringIO()):
                    pris = AM.selection(du_jour) if du_jour else []
                for f in pris:
                    f["_pris"] = 2 if f["fun"] else 1
                ok = [f for f in pris if not f["fun"] and f["real"] >= 0.60 and f["cote_est"] <= 1.60]
                if ok:
                    max(ok, key=lambda f: (f["real"], -len(f["contre"])))["_pris"] = 3   # palier de la montante
                for f in du_jour:
                    if f["_y"] in (True, False):
                        out.write(json.dumps([nom, f["league"], j, str(f["fixture"]["id"]), famille(f), round(float(f["real"]), 4),
                                              round(f["_p0"], 4) if f["_p0"] is not None else None, int(f["_y"]),
                                              round(f["_c"], 3) if f["_c"] else None, f.get("_pris", 0)]) + "\n")
                        n += 1
    print(f"{quoi} : {n} paris simulés")


# --------------------------------------------------------------------------- #
# Analyse
# --------------------------------------------------------------------------- #
lg = lambda p: math.log(min(.995, max(.005, p)) / (1 - min(.995, max(.005, p))))
sg = lambda z: 1 / (1 + math.exp(-z))


def regle(D):
    """(a, b) : logit(p corrigée) = a + b.logit(p), maximum de vraisemblance (b ramené vers 1 par 200 paris fictifs)."""
    a, b = 0.0, 1.0
    for _ in range(40):
        g0 = g1 = h00 = h01 = h11 = 0.0
        for p, y in D:
            x = lg(p)
            q = sg(a + b * x)
            w = q * (1 - q)
            g0 += y - q; g1 += (y - q) * x
            h00 += w; h01 += w * x; h11 += w * x * x
        g1 -= 50 * (b - 1); h11 += 50; h00 += 1e-6; g0 -= 0
        det = h00 * h11 - h01 * h01
        da, db = (h11 * g0 - h01 * g1) / det, (h00 * g1 - h01 * g0) / det
        a, b = a + da, b + db
        if abs(da) + abs(db) < 1e-6:
            break
    return round(a, 4), round(b, 4)


def ll(D):
    return -sum(math.log(min(.999, max(.001, p if y else 1 - p))) for p, y in D) / max(1, len(D))


def moy(L):
    return sum(L) / len(L) if L else None


def analyse():
    R = []
    for f in sorted(DATA.glob("marches_*.jsonl.gz")):
        with gzip.open(f, "rt", encoding="utf-8") as fh:
            R += [json.loads(x) for x in fh]
    print(f"{len(R)} paris simulés")
    grp = defaultdict(list)
    for r in R:
        grp[(AM.sport_of(r[1]), r[4])].append(r)
    res, calib = [], {}
    for (sp, m), L in sorted(grp.items()):
        A, B = [r for r in L if r[0] == "2025-26"], [r for r in L if r[0] == "2026-27"]
        ab = regle([(r[5], r[7]) for r in A]) if len(A) >= 1000 else None
        c = (lambda p, ab=ab: sg(ab[0] + ab[1] * lg(p))) if ab else (lambda p: p)
        e = {"sport": sp, "marche": m, "n_reglage": len(A), "n_controle": len(B), "ab": ab,
             "matchs_controle": len({r[3] for r in B})}
        if ab:
            calib[f"{sp}|{m}"] = ab
        if B:
            hb = [r for r in B if r[5] >= .5]
            e |= {"annonce": moy([r[5] for r in B]), "corrige": moy([c(r[5]) for r in B]), "reel": moy([r[7] for r in B]),
                  "ll_brut": ll([(r[5], r[7]) for r in B]), "ll_corrige": ll([(c(r[5]), r[7]) for r in B]),
                  "ll_sans_serie": ll([(r[6] if r[6] is not None else r[5], r[7]) for r in B]),
                  "ll_base": ll([(moy([r[7] for r in A]) or .5, r[7]) for r in B]),
                  "tranches": [(lo, len(T), round(moy([r[5] for r in T]), 3), round(moy([c(r[5]) for r in T]), 3), round(moy([r[7] for r in T]), 3))
                               for lo in (.25, .4, .5, .6, .7, .8) for T in [[r for r in B if lo <= r[5] < (lo + .1 if lo > .25 else .4)]] if T],
                  "tranches_passe": [(lo, len(T), round(moy([r[5] for r in T]), 3), round(moy([r[7] for r in T]), 3))
                                     for lo in (.25, .4, .5, .6, .7, .8) for T in [[r for r in A if lo <= r[5] < (lo + .1 if lo > .25 else .4)]] if T]}
        for nom, S in (("pris", [r for r in L if r[9] in (1, 3)]), ("fun", [r for r in L if r[9] == 2])):
            if S:
                e[nom] = {"n": len(S), "annonce": moy([r[5] for r in S]), "corrige": moy([c(r[5]) for r in S]), "reel": moy([r[7] for r in S])}
        co = [r for r in L if r[8]]
        for nom, cond in (("roi_tous", lambda r: 1.3 <= r[8] <= 2 and r[5] >= .5), ("roi_value_brut", lambda r: 1.3 <= r[8] <= 2 and r[5] * r[8] >= 1.03),
                          ("roi_value_corrige", lambda r: 1.3 <= r[8] <= 2 and c(r[5]) * r[8] >= 1.03)):
            S = [r for r in co if cond(r)]
            if S:
                g = [r[8] - 1 if r[7] else -1 for r in S]
                m_ = moy(g)
                e[nom] = {"n": len(S), "roi": m_, "erreur": math.sqrt(moy([(x - m_) ** 2 for x in g]) / len(S)), "taux": moy([r[7] for r in S]),
                          "annonce": moy([r[5] for r in S]), "cote": moy([r[8] for r in S])}
        res.append(e)
    # poids à donner à la cote : réglé sur la saison passée, contrôlé sur la saison en cours
    poids = {}
    for m in ("Gagnant ou nul", "Gagnant, remboursé si nul", "Vainqueur"):
        for nom in ("2025-26", "2026-27"):
            L = [r for r in R if r[4] == m and r[8] and r[0] == nom]
            if L:
                x = lambda r, w: sg((1 - w) * lg(r[6] or r[5]) + w * lg(min(.97, .95 / r[8])))
                poids[f"{m}|{nom}"] = {str(w): round(ll([(x(r, w), r[7]) for r in L]), 4) for w in (0, .3, .5, .7, .85, 1)}
    print("POIDS " + json.dumps(poids, ensure_ascii=False))
    print("SANS_SERIE " + json.dumps({f"{k[0]}|{k[1]}": regle([(r[6] if r[6] is not None else r[5], r[7]) for r in L if r[0] == "2025-26"]) for k, L in grp.items()}, ensure_ascii=False))
    sc = {}
    for k, L in grp.items():   # contrôle de la correction appliquée au modèle sans série
        A = [(r[6] if r[6] is not None else r[5], r[7]) for r in L if r[0] == "2025-26"]
        B = [(r[6] if r[6] is not None else r[5], r[7]) for r in L if r[0] == "2026-27"]
        if len(A) >= 1000 and B:
            a, b = regle(A)
            sc[f"{k[0]}|{k[1]}"] = [round(ll(B), 4), round(ll([(sg(a + b * lg(p)), y) for p, y in B]), 4)]
    print("CONTROLE_SANS_SERIE " + json.dumps(sc, ensure_ascii=False))
    pal = [r for r in R if r[9] == 3]
    out = {"genere": dt.date.today().isoformat(), "paris": len(R), "marches": res,
           "palier": {"n": len(pal), "annonce": moy([r[5] for r in pal]), "reel": moy([r[7] for r in pal])}}
    (HERE / "resultats" / "marches_detail.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    (HERE / "resultats" / "calibration.json").write_text(json.dumps(calib, ensure_ascii=False, indent=1), encoding="utf-8")
    print("RESULTAT " + json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    collecte(sys.argv[2]) if sys.argv[1] == "collecte" else analyse()
