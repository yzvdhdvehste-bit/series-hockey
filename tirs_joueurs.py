"""Tirs cadrés par joueur en NHL (Hugo, 1/1/2027) : paris et petit combiné de deux.

Cotes : bet365.fr (OddsPapi), seul bookmaker français du flux qui a ce marché. Réglage et contrôle : backtest/tirs_test.py.
Étiquettes : « cible » (cote bet365 jusqu'à 1,45, à jouer à 1,30 ou plus), « moins safe » (1,46 à 1,70), « value du jour » (une seule : le meilleur pari dont la
cote dépasse la cote mini, aucune certains jours). Un pari sans cote lue n'est jamais proposé.
Le matin, series_hockey.py met les paris étudiés de côté (garder) ; live.py lit les cotes à 10 h 40 (lecture).
Combiné : deux joueurs de deux matchs différents. La marge du bookmaker y compte deux fois, donc il reste dans « tous les paris ».
"""
from __future__ import annotations

import datetime as dt
import json
import math
from pathlib import Path

FICHIER = Path(__file__).resolve().parent / "suivi" / "tirs.json"   # paris étudiés le matin, en attente de leur cote
HEURES = ((10, 40), (12, 30), (15, 0))   # Paris. bet365 a ouvert ce marché entre 7 h 45 et 10 h 05 sur les 5 matchs relevés

MARCHE = "Tirs cadrés d'un joueur"
COMBI = "Petit combiné de tirs cadrés"
# bornes lues chez bet365, qui sert de repère : d'autres sites paient plus (relevé du 1/1/2027 : 1,36 et 1,39 pour 1,23 et 1,21).
# Sous 1,17, la cote sera trop basse partout. Hugo ne joue qu'à partir de 1,30 sur son site.
CIBLE, MOINS_SAFE = (1.17, 1.45), (1.45, 1.70)
COTE_HUGO = 1.30
CIBLE_MAX, MOINS_MAX, PAR_MATCH = 4, 2, 2
CHANCES_MIN = {"cible": 0.58, "moins_safe": 0.52}
LIGNES, CHANCES_CANDIDAT = (2, 3, 4), (0.45, 0.90)
TITRES = {"value": "💎 Value du jour", "cible": "🎯 Cible", "moins_safe": "⚠️ Un peu moins safe", "combine": "🔗 Petit combiné"}


def est_tirs(f: dict) -> bool:
    return f["market"].startswith(MARCHE)


def fr(x: float, n: int = 2) -> str:
    return f"{x:.{n}f}".replace(".", ",")


def _h2h() -> dict:
    """Tirs cadrés par joueur et par adversaire sur les deux saisons passées (fichier figé, à refaire chaque été)."""
    global _H2H
    if _H2H is None:
        _H2H = json.loads((FICHIER.parent.parent / "tirs_h2h.json").read_text(encoding="utf-8"))["joueurs"]
    return _H2H


_H2H = None


def resume(games: list, pid, adv: str, nom_adv: str, dom: bool, mini: int) -> list:
    """Petit résumé affiché à côté du pari (Hugo, 1/1/2027) : [{"t": titre, "v": valeur}]. Une donnée absente n'a pas de ligne."""
    tous = [sum(q.get("sog") or 0 for q in g["players"]) / 2 for g in games if g.get("players")]
    V, contre = [], []   # (à domicile ?, adversaire, tirs cadrés) du plus ancien au plus récent ; tirs concédés par l'adversaire
    for g in games:
        J = g.get("players") or []
        p = next((q for q in J if q["id"] == pid), None)
        if p and p.get("sog") is not None:
            d = p["team"] == g["home"]
            V.append((d, g["away"] if d else g["home"], p["sog"]))
        if J and adv in (g["home"], g["away"]):
            contre.append(sum(q.get("sog") or 0 for q in J if q["team"] != adv))
    moy, ok = lambda v: fr(sum(v) / len(v), 1), lambda v: f"{sum(x >= mini for x in v)} sur {len(v)}"
    v, lieu, c = [x[2] for x in V], [x[2] for x in V if x[0] == dom][-5:], contre[-10:]
    face = (_h2h().get(str(pid), {}).get(adv, []) + [x[2] for x in V if x[1] == adv])[-5:]
    L = []
    # ses cinq critères : moyenne et réussite sur 10 matchs, même lieu, adversaire qui concède plus que la moyenne, confrontations
    n = [bool(v) and sum(v[-10:]) / len(v[-10:]) >= mini + 0.5, bool(v) and sum(x >= mini for x in v[-10:]) >= 0.7 * len(v[-10:]),
         bool(lieu) and sum(x >= mini for x in lieu) >= 0.8 * len(lieu), bool(c) and sum(c) / len(c) >= sum(tous) / len(tous),
         bool(face) and sum(face) / len(face) >= mini]
    if v:
        L.append({"t": "Tes critères", "v": f"{sum(n)} sur 5", "n": sum(n)})
        L.append({"t": f"{len(v[-10:])} derniers matchs", "v": f"{ok(v[-10:])}, {moy(v[-10:])} tirs cadrés en moyenne (saison : {moy(v)})"})
    if lieu:
        L.append({"t": f"{len(lieu)} derniers à {'domicile' if dom else chr(39).join(('l', 'extérieur'))}", "v": f"{ok(lieu)}, {moy(lieu)} en moyenne"})
    if c:
        L.append({"t": f"Tirs concédés par {nom_adv}", "v": f"{moy(c)} cadrés par match sur {len(c)} matchs"})
    if face:
        L.append({"t": f"Contre {nom_adv}", "v": f"{moy(face)} en moyenne ({', '.join(map(str, face))})" if len(face) > 1 else f"{face[0]} la seule fois depuis 2024"})
    return L


def criteres(f: dict) -> int:
    """Nombre de critères de Hugo remplis, 0 à 5."""
    return next((x["n"] for x in f.get("resume") or [] if "n" in x), 0)


def resume_telegram(L: list) -> str:
    return "\n".join(f"   {x['t']} : {x['v']}" for x in L)


def garder(day: dt.date, T: list):
    """Le matin : met de côté les paris étudiés, le marché n'est pas encore ouvert."""
    FICHIER.parent.mkdir(parents=True, exist_ok=True)
    sans = ("fiche", "suite_ext", "lambda")
    FICHIER.write_text(json.dumps({"date": day.isoformat(), "paris": [{k: v for k, v in f.items() if k not in sans} for f in T]},
                                  ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")
    print(f"Tirs cadrés : {len(T)} paris étudiés gardés pour la lecture des cotes de 10 h 40")


def lire(jour: str) -> list:
    d = json.loads(FICHIER.read_text(encoding="utf-8")) if FICHIER.exists() else {}
    return d.get("paris") or [] if d.get("date") == jour else []


def heure_suivante(data: dict, tz) -> dt.datetime | None:
    """Prochaine lecture à faire pour le rapport « data », ou None si c'est fait ou s'il n'y a pas de match NHL."""
    etat = data.get("tirs") or {}
    if etat.get("fait") or etat.get("essais", 0) >= len(HEURES) or not lire(data["date"]):
        return None
    return dt.datetime.combine(dt.date.fromisoformat(data["date"]), dt.time(*HEURES[etat.get("essais", 0)]), tz)


def lecture(data: dict, now: dt.datetime, tz, essai: bool = False) -> str | None:
    """Lit les cotes, choisit, ajoute les paris à data. Rend le message Telegram, ou None (trop tôt, pas de cote, rien à dire)."""
    h = heure_suivante(data, tz)
    if not h or now < h:
        return None
    import analyse_modele as AM
    import carnet
    import cotes_winamax as C
    import suivi
    day, etat = dt.date.fromisoformat(data["date"]), data.setdefault("tirs", {})
    etat["essais"] = etat.get("essais", 0) + 1
    T = [f for f in lire(data["date"]) if dt.datetime.fromisoformat(f["fixture"]["time_utc"].replace("Z", "+00:00")) > now]
    n0 = C.STATS["requests"]
    C.ajouter_tirs(T)
    n, C.STATS["requests"] = C.STATS["requests"] - n0, n0
    ids = lambda L: {f["fixture"]["id"] for f in L}
    L = [f for f in T if f.get("cote")]
    attendre = T and len(ids(L)) < 0.75 * len(ids(T)) and etat["essais"] < len(HEURES)
    if not L or attendre:
        if n and not essai:
            carnet.compter_requetes(day, n)
        print(f"Tirs cadrés : cotes de {len(ids(L))} matchs sur {len(ids(T))}, " + ("nouvelle lecture plus tard" if attendre else "fin des lectures"))
        return None
    etat["fait"] = now.strftime("%Y-%m-%dT%H:%MZ")
    place = max(0, AM.SEL["par_jour"] - sum(p.get("partie") == "safe" for p in data["paris"]))
    fiches = {str(m["fixture_id"]): m.get("fiche") for m in data.get("carte") or []}
    picks = AM.selection(L, {"par_jour": place})
    for f in picks:
        f["fiche"] = fiches.get(str(f["fixture"]["id"]))
    neufs = [suivi.ligne_du_jour(day, f) for f in picks]
    data["paris"] += neufs
    if not essai:
        carnet.completer(day, [carnet.ligne(day, f) for f in L], n)
    if not neufs:
        return None
    bons = [p for p in neufs if p["cote_winamax"] >= p["cote_mini"]]
    ordre = list(TITRES)
    return "\n".join([f"🎯 TIRS CADRÉS NHL du {day:%d/%m}, bet365 en repère",
                      f"{len(bons)} pari{'s' if len(bons) > 1 else ''} au-dessus de la cote mini." if bons else
                      "Chez bet365, aucun n'atteint sa cote mini.", "Compare avec ton site : joue seulement à 1,30 ou plus, et à partir de la cote d'équilibre.", "",
                      *(suivi.ligne_pari(p) + ("\n" + resume_telegram(p["resume"]) + "\n" if p.get("resume") else "") for p in sorted(neufs, key=lambda p: ordre.index(p["etiquette"])))])


def choisir(cands: list, safe: list, s: dict) -> list:
    """Paris de tirs de la partie « tous les paris », déjà étiquetés, combiné compris."""
    T = [f for f in cands if est_tirs(f) and f.get("cote") and f["real_modele"] - 1 / f["cote"] <= s["ecart_max"]
         and not any(x.startswith("Statut blessure") for x in f["contre"])]
    note = lambda f: f["real"] * f["cote"] - 0.01 * len(f["contre"])
    ordre = lambda f: (criteres(f), note(f))   # ses critères d'abord, puis la cote : les chances, elles, restent celles du calcul testé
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
    surs = sorted((f for f in safe if est_tirs(f)), key=note, reverse=True)
    for i, f in enumerate(surs):
        f["etiquette"] = "value" if not i else "cible" if f["cote"] <= CIBLE[1] else "moins_safe"
    if not surs:
        prendre([f for f in T if bon(f) and s["cote_min"] <= f["cote"] <= s["cote_max"] and f["real"] >= s["proba_min"]], 1, "value")
    T.sort(key=ordre, reverse=True)
    cible = [f for f in T if CIBLE[0] <= f["cote"] <= CIBLE[1] and f["real"] >= CHANCES_MIN["cible"]]
    prendre(cible, CIBLE_MAX, "cible")
    prendre([f for f in T if MOINS_SAFE[0] < f["cote"] <= MOINS_SAFE[1] and f["real"] >= CHANCES_MIN["moins_safe"]], MOINS_MAX, "moins_safe")
    for f in out:
        f["fun"], f["partie"], f["statut_conseil"] = False, "large", "avis"
        if not bon(f):
            f["contre"] = [*f["contre"], courte(f)]
    # deux jambes dans la cible, deux matchs différents : le produit est juste (testé), sans lien entre les joueurs
    J = [f for f in safe + out if est_tirs(f) and CIBLE[0] <= f["cote"] <= CIBLE[1]]
    J.sort(key=ordre, reverse=True)
    b = next((g for g in J[1:] if g["fixture"]["id"] != J[0]["fixture"]["id"]), None) if J else None
    return out + ([combine(J[0], b, s)] if b else [])


def equilibre(p: float) -> float:
    """Plus petite cote à laquelle le pari ne perd pas d'argent à long terme."""
    return math.ceil(100 / p - 1e-6) / 100


def courte(f: dict) -> str:
    return f"La cote bet365 est trop courte. Équilibre à partir de {fr(equilibre(f['real']))}, bon pari à partir de {fr(f['cote_mini'])}"


def combine(a: dict, b: dict, s: dict) -> dict:
    a, b = sorted((a, b), key=lambda f: f["fixture"].get("time_utc", ""))
    p, c = a["real"] * b["real"], round(a["cote"] * b["cote"], 2)
    mini = math.ceil(100 / (p - s["avantage_min"]) - 1e-6) / 100
    jambe = lambda f: {"league": f["league"], "fixture_id": f["fixture"]["id"], "fixture_date": f["fixture"].get("date", ""),
                       "home": f["fixture"]["home"], "away": f["fixture"]["away"], "time_utc": f["fixture"].get("time_utc", ""),
                       "subject": f["subject"], "team": f["team"], "cote": f["cote"], "real": round(f["real"], 4), "check": f["check"], "resume": f.get("resume")}
    juste = [] if c >= mini else [courte({"real": p, "cote_mini": mini})]
    return {**{k: a.get(k) for k in ("league", "fixture", "lambda", "fiche")}, "market": COMBI, "subject": f"{a['subject']} + {b['subject']}",
            "detail": f"{a['detail']} + {b['detail']}", "real": p, "real_modele": a["real_modele"] * b["real_modele"],
            "check": {"type": "combo", "jambes": [jambe(a), jambe(b)]}, "team": None, "player_id": None, "kind": "combo",
            "suite": None, "suite_ext": None, "k": 0, "n": 0, "window": "modèle", "rate": p, "season": p, "streak": 0, "all": [],
            "pour": [f"{f['detail']} : {f['real'] * 100:.0f} % de chances, cote {fr(f['cote'])}" for f in (a, b)]
            + ["Deux matchs différents : les deux paris ne dépendent pas l'un de l'autre"],
            "contre": ["Si un seul des deux rate, tout est perdu, et la marge du bookmaker compte deux fois", *juste],
            "cote": c, "bookmaker": a.get("bookmaker"), "cote_source": a.get("bookmaker"), "marge_cote": None, "value": round(p * c, 3), "cote_mini": mini,
            "score": p, "fun": False, "partie": "large", "statut_conseil": "avis", "etiquette": "combine"}
