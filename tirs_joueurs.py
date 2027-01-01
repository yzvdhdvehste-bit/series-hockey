"""Tirs cadrés par joueur en NHL (Hugo, 1/1/2027) : paris et petit combiné de deux.

Cotes : bet365.fr (OddsPapi), seul bookmaker français du flux qui a ce marché. Réglage et contrôle : backtest/tirs_test.py.
Étiquettes : « cible » (cote 1,30 à 1,45), « moins safe » (1,46 à 1,70), « value du jour » (une seule : le meilleur pari dont la
cote dépasse la cote mini, aucune certains jours). Un pari sans cote lue n'est jamais proposé.
Combiné : deux joueurs de deux matchs différents. La marge du bookmaker y compte deux fois, donc il reste dans « tous les paris ».
"""
from __future__ import annotations

import math

MARCHE = "Tirs cadrés d'un joueur"
COMBI = "Petit combiné de tirs cadrés"
CIBLE, MOINS_SAFE = (1.30, 1.45), (1.45, 1.70)
CIBLE_MAX, MOINS_MAX, PAR_MATCH = 4, 2, 2
CHANCES_MIN = {"cible": 0.62, "moins_safe": 0.52}
LIGNES, CHANCES_CANDIDAT = (2, 3, 4), (0.45, 0.90)
TITRES = {"value": "💎 Value du jour", "cible": "🎯 Cible 1,30 à 1,45", "moins_safe": "⚠️ Un peu moins safe", "combine": "🔗 Petit combiné"}


def est_tirs(f: dict) -> bool:
    return f["market"].startswith(MARCHE)


def fr(x: float, n: int = 2) -> str:
    return f"{x:.{n}f}".replace(".", ",")


def choisir(cands: list, safe: list, s: dict) -> list:
    """Paris de tirs de la partie « tous les paris », déjà étiquetés, combiné compris."""
    T = [f for f in cands if est_tirs(f) and f.get("cote") and f["real_modele"] - 1 / f["cote"] <= s["ecart_max"]
         and not any(x.startswith("Statut blessure") for x in f["contre"])]
    note = lambda f: f["real"] * f["cote"] - 0.01 * len(f["contre"])
    T.sort(key=note, reverse=True)
    out, joueurs, matchs = [], {f["player_id"] for f in safe if est_tirs(f)}, {}

    def prendre(L, n, etiquette):
        for f in L:
            k = f["fixture"]["id"]
            if n <= 0 or f["player_id"] in joueurs or matchs.get(k, 0) >= PAR_MATCH:
                continue
            joueurs.add(f["player_id"])
            matchs[k] = matchs.get(k, 0) + 1
            f["etiquette"] = etiquette
            out.append(f)
            n -= 1

    bon = lambda f: f["cote"] >= f["cote_mini"]
    for f in safe:
        if est_tirs(f):
            f["etiquette"] = "value"
    if not any(est_tirs(f) for f in safe):
        prendre([f for f in T if bon(f) and s["cote_min"] <= f["cote"] <= s["cote_max"] and f["real"] >= s["proba_min"]], 1, "value")
    cible = [f for f in T if CIBLE[0] <= f["cote"] <= CIBLE[1] and f["real"] >= CHANCES_MIN["cible"]]
    prendre(cible, CIBLE_MAX, "cible")
    prendre([f for f in T if MOINS_SAFE[0] < f["cote"] <= MOINS_SAFE[1] and f["real"] >= CHANCES_MIN["moins_safe"]], MOINS_MAX, "moins_safe")
    for f in out:
        f["fun"], f["partie"], f["statut_conseil"] = False, "large", "avis"
        if not bon(f):
            f["contre"] = [*f["contre"], f"Cote un peu courte : pour être rentable il faudrait {fr(f['cote_mini'])} ou plus"]
    # deux jambes dans la cible, deux matchs différents : le produit est juste (testé), sans lien entre les joueurs
    J = [f for f in safe + out if est_tirs(f) and CIBLE[0] <= f["cote"] <= CIBLE[1]]
    J.sort(key=note, reverse=True)
    b = next((g for g in J[1:] if g["fixture"]["id"] != J[0]["fixture"]["id"]), None) if J else None
    return out + ([combine(J[0], b, s)] if b else [])


def combine(a: dict, b: dict, s: dict) -> dict:
    a, b = sorted((a, b), key=lambda f: f["fixture"].get("time_utc", ""))
    p, c = a["real"] * b["real"], round(a["cote"] * b["cote"], 2)
    mini = math.ceil(100 / (p - s["avantage_min"]) - 1e-6) / 100
    jambe = lambda f: {"league": f["league"], "fixture_id": f["fixture"]["id"], "fixture_date": f["fixture"].get("date", ""),
                       "home": f["fixture"]["home"], "away": f["fixture"]["away"], "time_utc": f["fixture"].get("time_utc", ""),
                       "subject": f["subject"], "team": f["team"], "cote": f["cote"], "real": round(f["real"], 4), "check": f["check"]}
    juste = [] if c >= mini else [f"Cote un peu courte : pour être rentable il faudrait {fr(mini)} ou plus"]
    return {**{k: a.get(k) for k in ("league", "fixture", "lambda", "fiche")}, "market": COMBI, "subject": f"{a['subject']} + {b['subject']}",
            "detail": f"{a['detail']} + {b['detail']}", "real": p, "real_modele": a["real_modele"] * b["real_modele"],
            "check": {"type": "combo", "jambes": [jambe(a), jambe(b)]}, "team": None, "player_id": None, "kind": "combo",
            "suite": None, "suite_ext": None, "k": 0, "n": 0, "window": "modèle", "rate": p, "season": p, "streak": 0, "all": [],
            "pour": [f"{f['detail']} : {f['real'] * 100:.0f} % de chances, cote {fr(f['cote'])}" for f in (a, b)]
            + ["Deux matchs différents : les deux paris ne dépendent pas l'un de l'autre"],
            "contre": ["Si un seul des deux rate, tout est perdu, et la marge du bookmaker compte deux fois", *juste],
            "cote": c, "bookmaker": a.get("bookmaker"), "cote_source": a.get("bookmaker"), "marge_cote": None, "value": round(p * c, 3), "cote_mini": mini,
            "score": p, "fun": False, "partie": "large", "statut_conseil": "avis", "etiquette": "combine"}
