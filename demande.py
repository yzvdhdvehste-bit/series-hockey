"""« Demande au goat » (appli de Hugo) : toutes les probas du jour, pas seulement les paris retenus.

Appel, dans series_hockey.main(), juste après AM.selection(cands) (les probas tiennent alors compte des vraies cotes) :

    try:
        import demande
        demande.ecrire(day, cands, adapters)
    except Exception as ex:
        print(f"Demande au goat : erreur {ex}")

Écrit suivi/demande/jour.json (un seul fichier, remplacé chaque jour). Que des statistiques sportives publiques.
N'influence aucun pari. Les suites alignées par match servent à l'appli à mesurer ce qui lie deux joueurs d'un même match.
"""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

import analyse_modele as AM
import marches
import modele

SORTIE = Path(__file__).resolve().parent / "suivi" / "demande" / "jour.json"
MATCHS = 40        # derniers matchs gardés par équipe pour mesurer les liens
STATS = {"Points d'un joueur": "pts", "Buteur": "g", "Passeur": "a", "Point": "p", "2 points ou plus": "p2"}


def _ligne(f):
    c = f["check"]
    x = [c.get("line"), round(f["real"], 3)]
    return x + [f["cote"]] if f.get("cote") else x


def ecrire(day: dt.date, cands: list, adapters: list, sortie: Path = SORTIE) -> Path:
    par = defaultdict(list)
    for f in cands:
        par[(f["league"], str(f["fixture"]["id"]))].append(f)
    out = []
    for ad in adapters:
        if not any(lg == ad.label for lg, _ in par):
            continue
        try:
            sport, fixtures, games = AM.vue(ad, day)
            eq = modele.Equipes(games, day, sport)
            brut = ad.history(day) if sport == "basket" else games      # points des joueurs : format complet
        except Exception as ex:  # noqa: BLE001   (une compétition en panne n'arrête pas les autres)
            print(f"Demande au goat : {ad.label} ignoré ({ex})")
            continue
        for fx in fixtures:
            fs = par.get((ad.label, str(fx["id"])))
            if not fs:
                continue
            kh, ka = fx["kh"], fx["ka"]
            mk = eq.marches(kh, ka, fx.get("date"))
            m = {"id": str(fx["id"]), "ligue": ad.label, "sport": AM.sport_of(ad.label), "t": fx.get("time_utc"),
                 "h": fx["home"], "a": fx["away"], "hn": fx.get("home_name") or fx["home"], "an": fx.get("away_name") or fx["away"],
                 "win": [round(mk["win"]["H"], 3), round(mk["win"]["A"], 3)], "eq": [], "joueurs": [], "autres": []}
            # vraie cote du vainqueur connue : la proba du moteur en tient déjà compte
            for f in fs:
                if f["check"]["type"] == "team_win":
                    i = 0 if f["check"]["team"] == fx["home"] else 1
                    m["win"][i] = round(f["real"], 3)
                    if f.get("cote"):
                        m.setdefault("cwin", [None, None])[i] = f["cote"]
            if "draw" in mk:
                m["nul"] = round(mk["draw"], 3)
            suivis = {kh: [], ka: []}
            for k in (kh, ka):
                H, A = ("home_id", "away_id") if sport == "basket" else ("home", "away")
                suivis[k] = [g for g in brut if k in (g[H], g[A])][-MATCHS:]
                e = [(g["hs"] - g["as"]) * (1 if g[H] == k else -1) for g in suivis[k]]
                m["eq"].append({"e": e, "t": [g["hs"] + g["as"] for g in suivis[k]]})
            J, L = {}, {}
            for f in fs:
                c = f["check"]
                if f["kind"] == "player":
                    pid, st = f["player_id"], STATS.get(f["market"])
                    if not st:
                        continue
                    i = 0 if f["team"] == fx["home"] else 1
                    j = J.setdefault(pid, {"id": str(pid), "nom": f["subject"], "eq": i, "p": {}})
                    if st == "pts":
                        j["p"].setdefault("pts", []).append(_ligne(f))
                    else:
                        j["p"][st] = [_ligne(f)]
                    alerte = next((x for x in f.get("contre") or [] if x.startswith("Statut blessure")), None)
                    if alerte:
                        j["alerte"] = alerte
                elif c["type"] != "team_win":
                    cle = (f["market"], c.get("team"), c.get("op"))
                    x = L.setdefault(cle, {"marche": f["market"], "type": c["type"], "sujet": f["subject"], "L": []})
                    for q in ("quarts", "op", "team", "stat"):
                        if c.get(q) is not None:
                            x[q] = c[q]
                    x["L"].append(_ligne(f))
            for pid, j in J.items():
                k = (kh, ka)[j["eq"]]
                s = []
                for g in suivis[k]:
                    p = next((p for p in g.get("players", []) if p["id"] == pid), None)
                    s.append(None if p is None else p["pts"] if "pts" in j["p"] else [p["g"], p["a"]])
                j["s"] = s
                if "pts" in j["p"]:
                    j["p"]["pts"].sort(key=lambda x: x[0])
                m["joueurs"].append(j)
            for x in L.values():
                x["L"].sort(key=lambda y: y[0] or 0)
                m["autres"].append(x)
            out.append(m)
    sortie.parent.mkdir(parents=True, exist_ok=True)
    sortie.write_text(json.dumps({"date": day.isoformat(), "matchs": out}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Demande au goat : {len(out)} matchs, {sum(len(m['joueurs']) for m in out)} joueurs, {sortie.stat().st_size // 1024} Ko")
    return sortie
