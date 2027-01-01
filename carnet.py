"""Carnet de cotes (Hugo, 24/12/2026) : chaque jour, toutes les vraies cotes lues le matin sont gardées avec les chances
estimées, puis réglées le lendemain. Au bout de quelques semaines, on sait quels marchés rapportent vraiment.

  suivi/cotes/<jour>.json : {"date", "releve", "requetes", "cotes": [...]}, une ligne par pari étudié qui avait une cote.
  suivi/cotes/bilan.json  : par marché, réussite, chances annoncées, réussite attendue par la cote et rendement.

Aucune requête de plus : la réponse OddsPapi du matin contient déjà tous les marchés des matchs.
Rendement « tout » = 1 unité sur chaque cote relevée. Rendement « règle » = seulement les paris au-dessus de la cote mini,
un seul par match et par marché (les lignes voisines d'un même match gagnent ou perdent ensemble).
"""
from __future__ import annotations

import datetime as dt
import json
from collections import defaultdict
from pathlib import Path

import marches

HERE = Path(__file__).resolve().parent
DIR = HERE / "suivi" / "cotes"
BILAN = DIR / "bilan.json"
JOURS_MAX = 4            # sans résultat au bout de 4 jours : ligne abandonnée
PREUVE_N = 100           # il faut au moins 100 paris réglés, et un rendement positif, pour dire qu'un marché rapporte


def _famille(market: str) -> str:
    return market.split(" (")[0]


def ligne(day: dt.date, f: dict) -> dict:
    from suivi import _check_for, sport_of
    fx = f["fixture"]
    return {"league": f["league"], "sport": sport_of(f["league"]), "fixture_id": fx["id"], "fixture_date": fx.get("date", day.isoformat()),
            "home": fx["home"], "away": fx["away"], "time_utc": fx.get("time_utc", ""), "market": f["market"],
            "subject": f["subject"], "detail": f["detail"].replace("🎲 ", ""), "check": _check_for(f), "cote": f.get("cote") or f.get("cote_repere"),
            "book": f.get("bookmaker") if f.get("cote") else f.get("repere"), "marge": f.get("marge_cote"),
            "p_modele": round(f.get("real_modele", f["real"]), 4), "p": round(f["real"], 4),
            "regle": f.get("statut_conseil") in ("conseil", "si_cote"), "res": None}


def enregistrer(day: dt.date, cands: list, requetes: int) -> Path:
    L = [ligne(day, f) for f in cands if f.get("cote") or f.get("cote_repere")]
    DIR.mkdir(parents=True, exist_ok=True)
    out = DIR / f"{day.isoformat()}.json"
    ancien = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    data = {"date": day.isoformat(), "releve": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
            "requetes": int(ancien.get("requetes") or 0) + requetes, "cotes": L or ancien.get("cotes") or []}
    _ecrire(out, data)
    print(f"Carnet de cotes : {len(L)} cotes gardées ({requetes} requêtes OddsPapi)")
    return out


def _ecrire(path: Path, data: dict):
    """Une cote par ligne : lisible, et les changements restent petits dans l'historique du dépôt."""
    tete = {k: v for k, v in data.items() if k != "cotes"}
    lignes = ",\n".join(json.dumps(c, ensure_ascii=False, separators=(",", ":")) for c in data["cotes"])
    path.write_text(json.dumps(tete, ensure_ascii=False)[:-1] + ', "cotes": [\n' + lignes + "\n]}\n", encoding="utf-8")


def ajouter(day: dt.date, lignes: list, requetes: int):
    """Ajoute des lignes déjà prêtes au carnet du jour (tennis : suivi seulement, aucun pari conseillé)."""
    f = DIR / f"{day.isoformat()}.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"date": day.isoformat(), "requetes": 0, "cotes": []}
    neufs = {c["sport"] for c in lignes}
    data["cotes"] = [c for c in data["cotes"] if c["sport"] not in neufs] + lignes
    data["requetes"] = int(data.get("requetes") or 0) + requetes
    DIR.mkdir(parents=True, exist_ok=True)
    _ecrire(f, data)


def completer(day: dt.date, lignes: list, requetes: int):
    """Ajoute les cotes lues plus tard dans la journée (tirs cadrés NHL), sans toucher à celles du matin."""
    f = DIR / f"{day.isoformat()}.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"date": day.isoformat(), "requetes": 0, "cotes": []}
    neufs = {c["market"] for c in lignes}
    data["cotes"] = [c for c in data["cotes"] if c["market"] not in neufs] + lignes
    data["requetes"] = int(data.get("requetes") or 0) + requetes
    DIR.mkdir(parents=True, exist_ok=True)
    _ecrire(f, data)


def compter_requetes(day: dt.date, n: int):
    """Ajoute n requêtes au compte du jour (second contrôle)."""
    f = DIR / f"{day.isoformat()}.json"
    data = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {"date": day.isoformat(), "requetes": 0, "cotes": []}
    data["requetes"] = int(data.get("requetes") or 0) + n
    DIR.mkdir(parents=True, exist_ok=True)
    _ecrire(f, data)


def regler(today: dt.date, resultat) -> dict:
    """resultat(pari, league) -> True / False / "void" / None. Règle les jours passés, puis refait le bilan."""
    n = 0
    for f in sorted(DIR.glob("20*.json")) if DIR.exists() else []:
        if f.stem >= today.isoformat():
            continue
        data = json.loads(f.read_text(encoding="utf-8"))
        attente = [c for c in data["cotes"] if c["res"] is None]
        if not attente or (today - dt.date.fromisoformat(data["date"])).days > JOURS_MAX:
            continue
        for c in attente:
            r = resultat(c)
            if r is not None:
                c["res"] = "nul" if r == "void" else int(bool(r))
                n += 1
        _ecrire(f, data)
    if n:
        print(f"Carnet de cotes : {n} cotes réglées")
    return bilan(today)


def _resume(L: list) -> dict:
    k = len(L)
    return {"n": k, "reussite": round(sum(c["res"] for c in L) / k, 4), "chances": round(sum(c["p_modele"] for c in L) / k, 4),
            "attendu_cote": round(sum(marches.chances_cote(c["cote"], c.get("marge")) for c in L) / k, 4),
            "rendement": round(sum(c["cote"] * c["res"] - 1 for c in L) / k, 4)}


def bilan(today: dt.date) -> dict:
    par, ligues, jours = defaultdict(list), defaultdict(list), 0
    for f in sorted(DIR.glob("20*.json")) if DIR.exists() else []:
        data = json.loads(f.read_text(encoding="utf-8"))
        ok = [c for c in data["cotes"] if c["res"] in (0, 1)]
        jours += bool(ok)
        for c in ok:
            par[(c["sport"], _famille(c["market"]), c["book"])].append(c)
            ligues[(c["sport"], c["league"], _famille(c["market"]), c["book"])].append(c)
    lignes = []
    for (sp, m, book), L in sorted(par.items()):
        un = {}   # la règle joue un seul pari par match et par marché : le meilleur écart
        for c in L:
            k = (c["fixture_id"], c["subject"])
            if c["regle"] and (k not in un or c["p"] - 1 / c["cote"] > un[k]["p"] - 1 / un[k]["cote"]):
                un[k] = c
        lignes.append({"sport": sp, "marche": m, "bookmaker": book, "tout": _resume(L), "regle": _resume(list(un.values())) if un else None})
    # par championnat : c'est là qu'on verra si les petits (AHL, KHL) rapportent plus que les grands
    par_ligue = [{"sport": sp, "league": lg, "marche": m, "bookmaker": book, "tout": _resume(L)} for (sp, lg, m, book), L in sorted(ligues.items())]
    data = {"maj": today.isoformat(), "jours": jours, "preuve_n": PREUVE_N, "marches": lignes, "ligues": par_ligue}
    if DIR.exists():
        BILAN.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return data


def marches_prouves() -> set:
    """{"Sport|Marché"} qui rapportent sur au moins PREUVE_N paris choisis par la règle. Vide au début."""
    try:
        M = json.loads(BILAN.read_text(encoding="utf-8"))["marches"]
    except (OSError, ValueError, KeyError):
        return set()
    return {f"{m['sport']}|{m['marche']}" for m in M if m["regle"] and m["regle"]["n"] >= PREUVE_N and m["regle"]["rendement"] > 0}


def lignes_bilan(top: int = 6) -> list:
    """Résumé court pour Telegram : les marchés qui ont le plus de paris réglés."""
    try:
        d = json.loads(BILAN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    M = sorted((m for m in d["marches"] if m["regle"] and m["regle"]["n"] >= 20), key=lambda m: -m["regle"]["n"])[:top]
    if not M:
        return []
    fr = lambda x: f"{x * 100:+.0f} %"
    return [f"📒 Carnet de cotes ({d['jours']} jours, il faut {PREUVE_N} paris par marché pour conclure)"] + [
        f"   {m['sport']}, {m['marche']} : {m['regle']['n']} paris, {fr(m['regle']['rendement'])}" for m in M]
