"""Débrief du matin (Hugo, 24/12/2026) : ce qui est passé, ce qui a raté, et pourquoi (malchance ou mauvaise analyse).

Écrit suivi/debrief/<jour des paris>.json. Le verdict vient de l'écart entre le résultat et la ligne du pari, comparé à
l'écart normal de ce marché, et de ce qui s'est passé (temps de jeu, tirs, occasions). Une règle simple, pas un avis d'IA :
  solide            gagné avec de la marge
  de justesse       gagné, mais ça aurait pu basculer
  malchance         perdu de peu, ou le scénario attendu était là sans la réussite
  mauvaise analyse  perdu nettement : le match n'a pas ressemblé à ce qui était prévu
  retiré / annulé   ne compte pas
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

DOSSIER = Path(__file__).resolve().parent / "suivi" / "debrief"
SERRE = {"quart": 4, "mi-temps": 7, "pts": 3, "shots": 2, "sot": 1}   # écart à la ligne qui reste dans le bruit normal


def _n(x) -> str:
    return f"{x:g}".replace(".", ",")


def _joueur(g: dict, ck: dict):
    return next((p for p in g.get("players") or [] if str(p.get("id")) == str(ck.get("player_id"))), None)


def _minutes_habituelles(p: dict, games: list) -> float | None:
    pid = str((p.get("check") or {}).get("player_id"))
    v = [q["min"] for g in games or [] if str(g.get("id")) != str(p["fixture_id"])
         for q in g.get("players") or [] if str(q.get("id")) == pid and q.get("min")][-10:]
    return sum(v) / len(v) if len(v) >= 4 else None


def valeur(ck: dict, g: dict | None):
    """Valeur obtenue, à comparer à la ligne : points, tirs, buts… None si le marché n'a pas de valeur simple."""
    t = ck.get("type")
    try:
        if t == "periode_total":
            return sum(c[i - 1] for c in g["q"] for i in ck["quarts"])
        if t == "player":
            j = _joueur(g, ck)
            return None if j is None else sum(j.get(s) or 0 for s in ck["stats"])
        if t == "team_stat":
            return g["stats"][ck["team"]][ck["stat"]]
        if t == "mt_total":
            return sum(g["mt"])
        if t == "but_t1":
            return g["p1"][ck["team"]]
    except (KeyError, IndexError, TypeError):
        pass
    return None


def expliquer(p: dict, g: dict | None, games: list | None = None) -> tuple[str, str]:
    """(verdict, explication) d'un pari gagné ou perdu."""
    ck, ok = p.get("check") or {}, p["statut"] == "gagné"
    t = ck.get("type")
    dur = "solide" if ok else "mauvaise analyse"
    court = "de justesse" if ok else "malchance"
    if not g:
        return dur, "Détail du match indisponible."
    if t == "tennis":
        serre = abs(g["hs"] - g["as"]) <= 1
        return (court if serre else dur), f"{g['gagnant']} gagne {g['sets']}."
    score = f"{g['home']} {g.get('hs')}-{g.get('as')} {g['away']}"
    if t == "periode_total":
        v = sum(c[i - 1] for c in g["q"] for i in ck["quarts"])
        e = abs(v - ck["line"])
        return (court if e <= SERRE["quart" if len(ck["quarts"]) == 1 else "mi-temps"] else dur,
                f"{_n(v)} points pour une ligne à {_n(ck['line'])} : {_n(e)} points d'écart.")
    if t == "player" and ck.get("stats") == ["sog"]:
        j = _joueur(g, ck)
        if not j:
            return dur, "Le joueur n'apparaît pas sur la feuille de match."
        v = j.get("sog") or 0
        return (court if (v <= ck["min"] if ok else v == ck["min"] - 1) else dur), f"{v} tir{'s' if v > 1 else ''} cadré{'s' if v > 1 else ''}, il en fallait {ck['min']}."
    if t == "player" and ck.get("stats") == ["pts"]:
        j = _joueur(g, ck)
        if not j:
            return dur, "Le joueur n'apparaît pas sur la feuille de match."
        hab, e = _minutes_habituelles(p, games), abs(j["pts"] - ck["line"])
        txt = f"{_n(j['pts'])} points pour une ligne à {_n(ck['line'])}, en {_n(j['min'])} minutes"
        if not ok and hab and j["min"] < 0.75 * hab:
            return "malchance", txt + f" contre {hab:.0f} d'habitude : il a trop peu joué."
        return (court if e <= SERRE["pts"] else dur), txt + "."
    if t == "player":
        j = _joueur(g, ck)
        buts = g.get("hs") if ck.get("team") == g["home"] else g.get("as")
        txt = f"{ck.get('team')} a marqué {buts} but{'s' if (buts or 0) > 1 else ''}"
        if ck.get("min", 1) == 2:
            k = sum((j or {}).get(s, 0) for s in ck["stats"])
            return ("solide" if k > 2 else "de justesse") if ok else (court if k == 1 else dur), txt + f", il a participé à {k}."
        if ok:
            k = sum((j or {}).get(s, 0) for s in ck["stats"])
            return ("solide" if k >= 2 or (buts or 0) <= 2 else "de justesse"), txt + (", il a participé." if k < 2 else f", il a participé à {k} d'entre eux.")
        if j and j.get("sog") is not None and j["sog"] >= 3:
            return "malchance", txt + f". Il a tiré {j['sog']} fois au but sans réussite."
        if (buts or 0) >= 3:
            return "malchance", txt + " : les buts sont venus, sans lui."
        return "mauvaise analyse", txt + " : son équipe n'a pas assez marqué."
    if t == "team_stat":
        v = (g.get("stats", {}).get(ck["team"]) or {}).get(ck["stat"])
        if v is None:
            return dur, score
        e, quoi = abs(v - ck["line"]), "tirs" if ck["stat"] == "shots" else "tirs cadrés"
        return (court if e <= SERRE.get(ck["stat"], 1) else dur), f"{_n(v)} {quoi} pour une ligne à {_n(ck['line'])}."
    if t in ("btts", "mt_total"):
        sot = g.get("sot") or {}
        cadres = f" Tirs cadrés : {_n(sot['h'])}-{_n(sot['a'])}." if sot.get("h") is not None and sot.get("a") is not None else ""
        if t == "mt_total":
            v = sum(g["mt"])
            return ("solide" if v >= 3 else "de justesse") if ok else ("malchance" if v == 1 else "mauvaise analyse"), f"{_n(v)} but{'s' if v > 1 else ''} à la pause.{cadres}"
        if ok:
            return ("solide" if min(g["hs"], g["as"]) >= 2 or min(sot.get("h") or 0, sot.get("a") or 0) >= 4 else "de justesse"), f"{score}.{cadres}"
        muets = [s for s, b in (("h", g["hs"]), ("a", g["as"])) if not b]
        return ("malchance" if cadres and all((sot.get(s) or 0) >= 4 for s in muets) else "mauvaise analyse"), f"{score}.{cadres}"
    if t == "btts_t1":
        a, b = ((g.get("p1") or {}).get(g[k], 0) for k in ("home", "away"))
        muet = (g.get("hs") if a < b else g.get("as")) or 0   # buts dans le match de l'équipe qui n'a pas marqué au 1er tiers
        if ck.get("oui", True):
            v = ("solide" if min(a, b) >= 2 else "de justesse") if ok else ("malchance" if max(a, b) and muet >= 3 else "mauvaise analyse")
        else:
            v = ("solide" if not max(a, b) else "de justesse") if ok else ("malchance" if min(a, b) == 1 and (g.get("hs") or 0) + (g.get("as") or 0) <= 4 else "mauvaise analyse")
        return v, f"{a}-{b} après le 1er tiers."
    if t == "but_t1":
        b = (g.get("p1") or {}).get(ck["team"])
        total = g.get("hs") if ck["team"] == g["home"] else g.get("as")
        if ok:
            return ("solide" if (b or 0) >= 2 else "de justesse"), f"{b} but{'s' if (b or 0) > 1 else ''} au 1er tiers."
        return ("malchance" if (total or 0) >= 3 else "mauvaise analyse"), f"Aucun but au 1er tiers, {total} dans le match."
    e = abs((g.get("hs") or 0) - (g.get("as") or 0))
    seuil = 5 if p.get("sport") == "Basket" else 1
    return (court if e <= seuil else dur), score + "."


def combo(h: dict, resultats) -> tuple[str, str]:
    """Combiné : chaque jambe expliquée. Une seule jambe ratée, et de peu : malchance."""
    V, T = [], []
    for j in h["check"]["jambes"]:
        r, g = resultats(j)
        v, txt = expliquer({**j, "statut": "gagné" if r is True else "perdu"}, g)
        V.append((r, v))
        T.append(f"{j['subject']} : {txt}")
    rates = [v for r, v in V if r is not True]
    return ("mauvaise analyse" if len(rates) > 1 or "mauvaise analyse" in rates else "malchance") if rates \
        else ("de justesse" if any(v == "de justesse" for _, v in V) else "solide"), " ".join(T)


def ecrire(today: dt.date, hist: list, resultats) -> dict | None:
    """Débrief des paris réglés aujourd'hui (ceux du dernier jour réglé). resultats : suivi.Resultats, déjà chargé."""
    R = [h for h in hist if h.get("regle_le") == today.isoformat() and not h.get("live")]
    if not R:
        return None
    jour = max(h["date"] for h in R)
    lignes = []
    for h in (h for h in R if h["date"] == jour):
        x = {k: h.get(k) for k in ("uid", "sport", "league", "home", "away", "score", "market", "detail", "real", "cote", "cote_source",
                                   "statut", "fun", "montante", "statut_conseil")}
        if h["statut"] in ("gagné", "perdu"):
            try:
                if (h.get("check") or {}).get("type") == "combo":
                    x["verdict"], x["explication"] = combo(h, resultats)
                    lignes.append(x)
                    continue
                _, g = resultats(h)
                x["verdict"], x["explication"] = expliquer(h, g, resultats.par_ligue.get(h["league"]))
                ck = h.get("check") or {}
                x["valeur"] = valeur(ck, g)
                x["ligne"] = ck.get("line", ck["min"] - 0.5 if ck.get("type") == "player" else 0.5 if ck.get("type") == "but_t1" else None)
            except Exception as ex:  # noqa: BLE001  (un détail manquant ne bloque pas le débrief)
                print(f"Débrief : {h['uid']} non expliqué ({ex!r})")
                x["verdict"], x["explication"] = ("solide" if h["statut"] == "gagné" else "mauvaise analyse"), ""
        else:
            x["verdict"] = "retiré" if h.get("retire") else "annulé"
            x["explication"] = f"Retiré avant le match : {h['retire']}." if h.get("retire") else "Pari annulé, mise remboursée."
        lignes.append(x)
    J = [x for x in lignes if x["statut"] in ("gagné", "perdu")]
    n = {v: sum(x["verdict"] == v for x in J) for v in ("solide", "de justesse", "malchance", "mauvaise analyse")}
    g, att = sum(x["statut"] == "gagné" for x in J), sum(x["real"] for x in J)
    ecart = g - att
    # hasard normal : écart-type du nombre de paris gagnés
    sd = sum(x["real"] * (1 - x["real"]) for x in J) ** 0.5
    avis = ("dans la normale" if not J or abs(ecart) <= max(1, sd) else "mieux que prévu" if ecart > 0 else "moins bien que prévu")
    d = {"date": jour, "maj": today.isoformat(), "gagnes": g, "perdus": len(J) - g, "attendus": round(att, 1), "avis": avis,
         "verdicts": n, "paris": lignes}
    DOSSIER.mkdir(parents=True, exist_ok=True)
    (DOSSIER / f"{jour}.json").write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"Débrief du {jour} : {g} gagnés sur {len(J)}, {att:.1f} attendus")
    return d


ICONE = {"solide": "✅", "de justesse": "✅", "malchance": "🍀", "mauvaise analyse": "❌", "retiré": "🚫", "annulé": "↩️"}


def lignes_telegram(d: dict, top: int = 10) -> list:
    if not d or not d["paris"]:
        return []
    L = [f"🗓 DÉBRIEF DU {d['date'][8:10]}/{d['date'][5:7]}",
         f"{d['gagnes']} gagné{'s' if d['gagnes'] > 1 else ''}, {d['perdus']} perdu{'s' if d['perdus'] > 1 else ''}. "
         f"J'en attendais {str(d['attendus']).replace('.', ',')} : {d['avis']}."]
    ordre = {"mauvaise analyse": 0, "malchance": 1, "de justesse": 2, "solide": 3, "retiré": 4, "annulé": 5}
    P = sorted(d["paris"], key=lambda x: (not x.get("montante"), x.get("statut_conseil") == "si_cote", ordre[x["verdict"]]))
    for x in P[:top]:
        L.append(f"{ICONE[x['verdict']]} {x['detail']} : {x['verdict']}. {x['explication']}".strip())
    if len(P) > top:
        L.append(f"… et {len(P) - top} autres dans l'appli.")
    return L
