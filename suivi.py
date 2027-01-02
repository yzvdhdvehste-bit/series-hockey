#!/usr/bin/env python3
"""Suivi des paris : enregistre les paris du rapport, les règle le lendemain,
calcule réussite et bénéfice en %, produit un tableau de bord HTML et un récap Telegram.

Usage :
  - depuis le moteur : `import suivi; suivi.enregistrer_paris(day, all_res, cfg)`
  - chaque jour (après le moteur) : `python suivi.py` → règle les paris en attente,
    écrit suivi/historique.json + suivi/paris_pour_le_goat.html, envoie le récap Telegram.

Bénéfice en % : mise fixe de 1 par pari. Cote = cote saisie dans suivi/cotes.csv si elle
existe, sinon cote estimée = 1 / (proba réaliste × (1 + marge bookmaker)).
Rendement % = bénéfice total / total misé × 100 (les paris annulés sont remboursés).
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import os
import urllib.parse
import urllib.request
import uuid
from collections import defaultdict
from pathlib import Path

import tirs_joueurs

HERE = Path(__file__).resolve().parent
DIR = HERE / "suivi"
PARIS = DIR / "paris"
HIST = DIR / "historique.json"
COTES = DIR / "cotes.csv"
BOARD = DIR / "paris_pour_le_goat.html"

CFG_SUIVI = {
    "min_real": 0.65,       # seuls les paris à proba réaliste >= 65 % sont suivis
    "marge": 0.15,          # marge bookmaker supposée pour la cote estimée
    "cote_mode": "estimee",  # "estimee" (par pari) ou "fixe"
    "cote_fixe": 1.50,
    "jours_max_attente": 3,
    "min_cote": 1.35,
    "min_value": 1.05,  # au-delà, un pari sans résultat est classé "non réglé"
}

SPORT_OF = {"NHL": "Hockey", "AHL": "Hockey", "Liiga": "Hockey", "DEL": "Hockey", "KHL": "Hockey",
            "National League": "Hockey", "NBA": "Basket", "ATP": "Tennis", "WTA": "Tennis"}
HOCKEY_MARKETS = {"Buteur": ["g"], "Passeur": ["a"], "Point": ["g", "a"]}


def sport_of(league: str) -> str:
    return SPORT_OF.get(league, "Foot")


def cfg_suivi(cfg: dict | None = None) -> dict:
    c = dict(CFG_SUIVI)
    for k in CFG_SUIVI:
        if cfg and k in cfg:
            c[k] = cfg[k]
    return c


# --------------------------------------------------------------------------- #
# 1. Enregistrement des paris du jour
# --------------------------------------------------------------------------- #
def _check_for(f: dict):
    if f.get("check"):
        return f["check"]
    m = f.get("market")
    if m == "Vainqueur":
        return {"type": "team_win", "team": f["subject"]}
    if m in HOCKEY_MARKETS:
        return {"type": "player", "player_id": f.get("player_id"), "name": f["subject"], "team": f.get("team"),
                "stats": HOCKEY_MARKETS[m], "min": 1}
    return None


def ligne_du_jour(day: dt.date, f: dict) -> dict:
    """Un pari tel qu'il est gardé dans suivi/paris/<jour>.json."""
    fx = f["fixture"]
    uid = f"{day.isoformat()}|{f['league']}|{fx['id']}|{f['market']}|{f.get('player_id') or f['subject']}"
    return {"uid": uid, "date": day.isoformat(), "league": f["league"], "sport": sport_of(f["league"]),
            "fixture_id": fx["id"], "fixture_date": fx.get("date", day.isoformat()),
            "home_name": fx.get("home_name"), "away_name": fx.get("away_name"),
            "time_utc": fx.get("time_utc", ""), "home": fx["home"], "away": fx["away"],
            "market": f["market"], "subject": f["subject"], "team": f.get("team"),
            "player_id": f.get("player_id"), "detail": f["detail"], "real": round(f["real"], 4),
            "serie": f.get("serie") or f"{f['k']}/{f['n']} ({f['window']})", "check": _check_for(f),
            "cote_winamax": f.get("cote"), "pour": f.get("pour", []), "contre": f.get("contre", []),
            "value": f.get("value"), "fun": bool(f.get("fun")), "bookmaker": f.get("bookmaker"), "fiche": f.get("fiche"), "mise": f.get("mise"),
            "real_modele": f.get("real_modele"), "suite": f.get("suite"), "suite_ext": f.get("suite_ext"),
            "statut_conseil": f.get("statut_conseil"), "partie": f.get("partie") or "large", "cote_mini": f.get("cote_mini"),
            "cote_repere": f.get("cote_repere"), "repere": f.get("repere"), **{k: f[k] for k in ("etiquette", "resume") if f.get(k)}}


def enregistrer_paris(day: dt.date, all_res: list, cfg: dict | None = None, infos: dict | None = None) -> Path:
    """infos : clés de plus en tête du fichier (matchs étudiés…)."""
    c = cfg_suivi(cfg)
    picks = [ligne_du_jour(day, f) for f in all_res if f.get("real", 0) >= c["min_real"]]
    PARIS.mkdir(parents=True, exist_ok=True)
    out = PARIS / f"{day.isoformat()}.json"
    out.write_text(json.dumps({"date": day.isoformat(), "min_real": c["min_real"], **(infos or {}), "paris": picks},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    return out


# --------------------------------------------------------------------------- #
# 2. Règlement des paris de la veille
# --------------------------------------------------------------------------- #
# Bilan remis à zéro par Hugo : seuls les paris datés de ce jour ou après comptent (Telegram, rapport, montante, appli).
# Les paris d'avant restent dans historique.json. Garder cette ligne telle quelle : l'appli lit la date ici.
BILAN_DEPUIS = "2026-12-25"


def depuis_debut(hist: list) -> list:
    return [h for h in hist if h["date"] >= BILAN_DEPUIS]


def load_hist() -> list:
    return json.loads(HIST.read_text(encoding="utf-8")) if HIST.exists() else []


def load_cotes() -> dict:
    """suivi/cotes.csv : deux colonnes  uid;cote  (cote réelle jouée, optionnelle)."""
    out = {}
    if COTES.exists():
        for row in csv.reader(COTES.read_text(encoding="utf-8").splitlines(), delimiter=";"):
            if len(row) >= 2:
                try:
                    out[row[0].strip()] = float(row[1].replace(",", "."))
                except ValueError:
                    pass
    return out


def find_game(pick: dict, games: list):
    for g in games:
        if str(g.get("id")) == str(pick["fixture_id"]):
            return g
    try:
        d0 = dt.date.fromisoformat(pick["fixture_date"][:10])
    except ValueError:
        d0 = None
    for g in games:
        if g.get("home") == pick["home"] and g.get("away") == pick["away"]:
            try:
                if d0 is None or abs((dt.date.fromisoformat(str(g["date"])[:10]) - d0).days) <= 1:
                    return g
            except (KeyError, ValueError):
                pass
    return None


def _value(game: dict, team: str | None, stat: str):
    """Cherche une statistique d'équipe (team) ou de match (team=None) dans le dict du moteur."""
    side = None
    if team is not None:
        side = "home" if team == game.get("home") else ("away" if team == game.get("away") else None)
        if side is None:
            return None
    for key in ("stats", "team_stats"):
        blk = game.get(key)
        if isinstance(blk, dict):
            if team is not None and isinstance(blk.get(team), dict) and stat in blk[team]:
                return blk[team][stat]
            if side and isinstance(blk.get(side), dict) and stat in blk[side]:
                return blk[side][stat]
    if side:
        for k in (f"{side}_{stat}", f"{stat}_{side}"):
            if k in game:
                return game[k]
        if stat in ("score", "goals", "pts", "points"):
            return game.get("hs" if side == "home" else "as")
    else:
        if stat in ("score", "goals", "pts", "points", "total") and "hs" in game:
            return game["hs"] + game["as"]
        if f"home_{stat}" in game and f"away_{stat}" in game:
            return game[f"home_{stat}"] + game[f"away_{stat}"]
    return None


def evaluate(pick: dict, game: dict):
    """True = gagné, False = perdu, "void" = annulé (joueur absent), None = impossible à dire."""
    ck = pick.get("check") or {}
    t = ck.get("type")
    if t == "team_win":
        if "hs" not in game:
            return None
        home = ck["team"] == game["home"]
        if ck["team"] not in (game["home"], game["away"]):
            return None
        return (game["hs"] > game["as"]) if home else (game["as"] > game["hs"])
    if t == "player":
        pl = None
        for p in game.get("players", []):
            if ck.get("player_id") is not None and str(p.get("id")) == str(ck["player_id"]):
                pl = p
                break
        if pl is None and not ck.get("player_id"):
            pl = next((p for p in game.get("players", []) if p.get("name") == ck.get("name")
                       and (not ck.get("team") or p.get("team") == ck["team"])), None)
        if pl is None:
            return "void"  # n'a pas joué : un bookmaker rembourse
        return sum(pl.get(s, 0) or 0 for s in ck["stats"]) >= ck.get("min", 1)
    if t in ("team_not_lose", "team_win_q1"):
        if ck.get("team") not in (game.get("home"), game.get("away")):
            return None
        if t == "team_not_lose":
            if "hs" not in game:
                return None
            mine, theirs = (game["hs"], game["as"]) if ck["team"] == game["home"] else (game["as"], game["hs"])
            return mine >= theirs
        opp = game["away"] if ck["team"] == game["home"] else game["home"]
        a_, b_ = _value(game, ck["team"], "q1"), _value(game, opp, "q1")
        return None if a_ is None or b_ is None else a_ > b_
    if t == "but_t1":   # l'équipe marque au 1er tiers-temps
        p1 = game.get("p1")
        return None if not p1 or ck.get("team") not in p1 else p1[ck["team"]] >= 1
    if t == "btts_t1":   # les deux équipes marquent au 1er tiers-temps, oui ou non
        p1 = game.get("p1")
        return None if not p1 or len(p1) < 2 else (min(p1.values()) >= 1) == bool(ck.get("oui", True))
    if t == "btts_no":
        return None if "hs" not in game else not (game["hs"] > 0 and game["as"] > 0)
    if t == "btts":
        if "hs" not in game:
            return None
        return game["hs"] > 0 and game["as"] > 0
    if t in ("team_stat", "total"):
        v = _value(game, ck.get("team") if t == "team_stat" else None, ck["stat"])
        if v is None:
            return None
        return v > ck["line"] if ck.get("op", "over") == "over" else v < ck["line"]
    return None


def adapters_by_label() -> dict:
    out = {}
    try:
        import series_hockey as S
        for A in S.ADAPTERS:
            a = A()
            out[a.label] = a
    except Exception as ex:  # noqa: BLE001
        print(f"Suivi : moteur hockey indisponible ({ex})")
    try:
        import sports_espn as E
        for a in E.sport_adapters():
            out[a.label] = a
    except Exception:  # noqa: BLE001
        pass
    return out


def stake_odds(p: dict, c: dict, cotes: dict) -> tuple[float, str]:
    if p["uid"] in cotes:
        return cotes[p["uid"]], "saisie"
    if p.get("cote_winamax"):
        return float(p["cote_winamax"]), p.get("bookmaker") or "Winamax"
    if p.get("cote_repere"):
        return float(p["cote_repere"]), f"{p.get('repere') or 'Unibet'} (repère)"
    if c["cote_mode"] == "fixe":
        return c["cote_fixe"], "fixe"
    return max(1.01, round(1 / (p["real"] * (1 + c["marge"])), 2)), "estimée"


class Resultats:
    """Résultats des matchs finis, une seule lecture par compétition : sert au suivi des paris et au carnet de cotes."""

    def __init__(self, today: dt.date):
        self.today, self.ads, self.par_ligue, self.relus, self.tennis = today, None, {}, {}, None

    def __call__(self, p: dict):
        """(True / False / "void" / None si inconnu, match trouvé ou None)."""
        if (p.get("check") or {}).get("type") == "tennis":
            if self.tennis is None:
                import tennis
                self.tennis = tennis.Resultats(self.today)
            return self.tennis.match(p)
        if (p.get("check") or {}).get("type") == "combo":   # perdu dès qu'une jambe rate ; joueur absent : on annule tout
            R = [self(j) for j in p["check"]["jambes"]]
            r = [x[0] for x in R]
            return (False if False in r else None if None in r else "void" if "void" in r else True), R[0][1]
        if self.ads is None:
            self.ads = adapters_by_label()
        lg = p["league"]
        a = self.ads.get(lg)
        if lg not in self.par_ligue:
            try:
                self.par_ligue[lg] = a.history(self.today) if a else []
            except Exception as ex:  # noqa: BLE001
                print(f"Suivi : résultats {lg} indisponibles ({ex})")
                self.par_ligue[lg] = None
        games = self.par_ligue[lg]
        g = find_game(p, games) if games else None
        joueur = (p.get("check") or {}).get("type") == "player"
        if hasattr(a, "settle") and (g is None or (joueur and not g.get("players"))):   # match relu une seule fois
            k = (lg, str(p["fixture_id"]))
            if k not in self.relus:
                try:
                    self.relus[k] = a.result(p["fixture_id"])
                except Exception:  # noqa: BLE001
                    self.relus[k] = None
            g = self.relus[k] or g
            if g is None or (joueur and not g.get("players")):
                return None, g
        res = None
        if a is not None and hasattr(a, "settle"):
            pf = {**p, "fixture": {"id": p["fixture_id"], "date": p["fixture_date"], "home": p["home"], "away": p["away"]}}
            try:
                res = a.settle(pf, g)
            except Exception:  # noqa: BLE001
                res = None
        if res is None and g is not None:
            res = evaluate(p, g)
        return res, g


def regler(today: dt.date, cfg: dict | None = None, resultats: Resultats | None = None) -> list:
    """Règle tous les paris non réglés antérieurs à aujourd'hui. Retourne l'historique complet."""
    c = cfg_suivi(cfg)
    hist = load_hist()
    # un même match peut apparaître dans deux rapports (fenêtre midi → 5 h) : un seul pari compté
    key = lambda p: (p["league"], str(p["fixture_id"]), p["market"], str(p.get("player_id") or p["subject"]))
    done = {h["uid"] for h in hist}
    seen = {key(h) for h in hist}
    pending = []
    for f in sorted(PARIS.glob("*.json")) if PARIS.exists() else []:
        if f.stem >= today.isoformat():
            continue
        for p in json.loads(f.read_text(encoding="utf-8")).get("paris", []):
            if p.get("statut_conseil") == "info":   # montré, pas conseillé : hors bilan (le carnet de cotes le suit)
                continue
            if p["uid"] not in done and key(p) not in seen:
                seen.add(key(p))
                pending.append(p)
    if not pending:
        return hist
    resultats = resultats or Resultats(today)
    for p in pending:
        res, g = resultats(p)
        if p.get("retire") and res is not None:   # retiré avant le match (second contrôle) : hors bilan
            p["resultat_sans_retrait"], res = {True: "gagné", False: "perdu"}.get(res, "annulé"), "void"
        if g is not None and "hs" in g:
            p["score"] = f"{g['hs']}-{g['as']}"
        age = (today - dt.date.fromisoformat(p["date"])).days
        if res is None and age <= c["jours_max_attente"]:
            continue  # on réessaiera demain
        status = {True: "gagné", False: "perdu", "void": "annulé", None: "non réglé"}[res]
        cote, src = stake_odds(p, c, load_cotes())
        mise = float(p.get("mise") or 1.0)   # unités (1 u = 1 % de la bankroll) ; anciens paris : 1
        profit = mise * (cote - 1) if status == "gagné" else (-mise if status == "perdu" else 0.0)
        hist.append({**p, "mise": mise, "statut": status, "cote": cote, "cote_source": src, "profit": round(profit, 4),
                     "regle_le": today.isoformat()})
    hist.sort(key=lambda h: (h["date"], -h["real"]))
    DIR.mkdir(parents=True, exist_ok=True)
    HIST.write_text(json.dumps(hist, ensure_ascii=False, indent=1), encoding="utf-8")
    return hist


# --------------------------------------------------------------------------- #
# 3. Statistiques
# --------------------------------------------------------------------------- #
def agg(rows: list) -> dict:
    played = [r for r in rows if r["statut"] in ("gagné", "perdu")]
    w = sum(r["statut"] == "gagné" for r in played)
    n = len(played)
    profit = sum(r["profit"] for r in played)
    stake = sum(float(r.get("mise") or 1.0) for r in played)
    return {"n": n, "w": w, "l": n - w, "void": sum(r["statut"] in ("annulé", "non réglé") for r in rows),
            "hit": w / n if n else None, "roi": profit / stake if stake else None, "profit": profit, "stake": stake,
            "exp": sum(r["real"] for r in played) / n if n else None}


def pct(x, signed=False, nd=0):
    if x is None:
        return "–"
    s = f"{x*100:+.{nd}f}" if signed else f"{x*100:.{nd}f}"
    return s.replace(".", ",") + " %"


def tranche(r):
    p = r["real"]
    return "80 % et +" if p >= 0.8 else ("70 à 79 %" if p >= 0.7 else "65 à 69 %")


def by(rows, key):
    g = defaultdict(list)
    for r in rows:
        g[key(r)].append(r)
    return {k: agg(v) for k, v in g.items()}


def daily(hist: list) -> list:
    out, cum_p, cum_n = [], 0.0, 0
    for d, a in sorted(by(hist, lambda r: r["date"]).items()):
        cum_p += a["profit"]
        cum_n += a["stake"]
        out.append({"date": d, **a, "cum_roi": cum_p / cum_n if cum_n else 0.0})
    return out


# --------------------------------------------------------------------------- #
# 4. CRM : tableau de bord HTML autonome (sport → ligue → type de pari)
# --------------------------------------------------------------------------- #
ICON = {"gagné": "✅", "perdu": "❌", "annulé": "↩️", "non réglé": "❔"}


def fr_date(iso: str) -> str:
    y, m, d = iso[:10].split("-")
    return f"{d}/{m}"


BOARD_CSS = """
:root{--bg:#f4f4f5;--card:#fff;--ink:#191919;--ink2:#666;--grid:#e7e7e7;--line:#257de0;--pos:#006c10;--neg:#c42b2c;--chip:#eef4fd}
@media (prefers-color-scheme:dark){:root{--bg:#0b0b0b;--card:#191919;--ink:#efefef;--ink2:#9c9c9c;--grid:#303030;--line:#338ced;--pos:#3fc455;--neg:#eb6263;--chip:#1d2a3a}}
*{box-sizing:border-box}body{margin:0;font:15px/1.4 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
main{max-width:900px;margin:auto;padding:12px 12px 40px}h1{font-size:20px;margin:4px 0 0}h2{font-size:16px;margin:0 0 10px}
.muted,.sub,small{color:var(--ink2)}section{background:var(--card);border-radius:14px;padding:14px;margin:12px 0}
nav.tabs{display:flex;gap:6px;overflow-x:auto;padding:10px 0 2px;position:sticky;top:0;background:var(--bg);z-index:2}
nav.tabs a{flex:none;padding:8px 14px;border-radius:999px;background:var(--card);color:var(--ink);text-decoration:none;font-weight:600;font-size:14px}
nav.tabs a.on{background:var(--line);color:#fff}.crumb{font-size:13px;margin:8px 0 0}.crumb a{color:var(--line);text-decoration:none}
.tiles{display:grid;grid-template-columns:repeat(2,1fr);gap:10px;margin-top:10px}@media(min-width:700px){.tiles{grid-template-columns:repeat(4,1fr)}}
.tile{background:var(--card);border-radius:14px;padding:12px}.lbl{font-size:13px;color:var(--ink2)}.val{font-size:26px;font-weight:700;margin:2px 0;font-variant-numeric:tabular-nums}.sub{font-size:12px}
.pos{color:var(--pos)}.neg{color:var(--neg)}table{border-collapse:collapse;width:100%}th,td{padding:9px 6px;border-bottom:1px solid var(--grid);text-align:left;vertical-align:top}
th{font-size:12px;color:var(--ink2);font-weight:600}.num{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}.scroll{overflow-x:auto}
tr.go{cursor:pointer}tr.go:hover td{background:var(--chip)}.chev{color:var(--ink2);font-weight:400}
@media(max-width:560px){.wide{display:none}th,td{padding:9px 4px}}
.more{width:100%;padding:10px;border:0;border-radius:10px;background:var(--chip);color:var(--ink);font:inherit;font-weight:600;margin-top:10px}
.bar{height:6px;border-radius:3px;background:var(--grid);margin-top:5px;position:relative;min-width:60px}.bar i{position:absolute;top:0;bottom:0;border-radius:3px}
svg{width:100%;height:auto;display:block}.grid{stroke:var(--grid)}.zero{stroke:var(--ink2)}.tick{fill:var(--ink2);font-size:12px}
.ln{fill:none;stroke:var(--line);stroke-width:2;stroke-linejoin:round}.endlab{fill:var(--ink);font-size:13px;font-weight:700}
.hp rect{fill:transparent}.hp circle,.hp line{opacity:0}.hp circle{fill:var(--line);stroke:var(--card);stroke-width:2}.hp line{stroke:var(--ink2)}
.hp:hover circle,.hp:hover line{opacity:1}#tip{position:fixed;pointer-events:none;background:var(--ink);color:var(--bg);padding:6px 9px;border-radius:8px;font-size:12px;display:none;z-index:9}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:8px}select{font:inherit;padding:6px 8px;border-radius:8px;border:1px solid var(--grid);background:var(--card);color:var(--ink)}
.cards{display:grid;gap:10px}.bet{border:1px solid var(--grid);border-radius:12px;padding:10px 12px}.bt1,.bt2,.bt3{display:flex;justify-content:space-between;gap:10px;align-items:center}
.bt2{font-size:12px;color:var(--ink2);margin-top:2px}.bt3{margin-top:8px}.bt3 .bar{flex:1;margin:0}.why{font-size:12px;color:var(--ink2);margin-top:3px}.why.neg{color:var(--neg)}.big{font-size:20px;font-weight:700}
.tree td{padding:9px 6px}.tree .lv0 td{font-weight:700;font-size:16px}.tree .lv1 td:first-child{font-weight:600}.tree .lv2 td:first-child{padding-left:26px;color:var(--ink2)}
.day{border-bottom:1px solid var(--grid);padding:8px 0}.day summary{display:flex;justify-content:space-between;gap:8px;cursor:pointer;list-style:none}.day summary::-webkit-details-marker{display:none}
.dsp{margin:8px 0 2px;font-weight:600;display:flex;justify-content:space-between}.dlg{padding-left:22px;color:var(--ink2);display:flex;justify-content:space-between;font-size:14px}
#view.in{animation:fade .45s ease both}@keyframes fade{from{opacity:0;transform:translateY(8px)}}
section,.tile,.bet{animation:rise .6s cubic-bezier(.2,.8,.2,1) both;animation-delay:calc(var(--i,0)*70ms)}@keyframes rise{from{opacity:0;transform:translateY(18px) scale(.98)}}
.bar i{animation:grow 1.1s cubic-bezier(.2,.8,.2,1) both;animation-delay:.25s;transform-origin:left}@keyframes grow{from{transform:scaleX(0)}}
.ln{stroke-dasharray:1;stroke-dashoffset:1;animation:draw 1.6s .3s cubic-bezier(.4,0,.2,1) forwards;stroke-width:2.5}@keyframes draw{to{stroke-dashoffset:0}}
.area{opacity:0;animation:fadein .8s 1.2s forwards}.dot{fill:var(--line);opacity:0;animation:fadein .3s forwards;animation-delay:calc(.4s + var(--i)*80ms)}.endlab{opacity:0;animation:fadein .4s 1.8s forwards}@keyframes fadein{to{opacity:1}}
.hero{display:flex;gap:16px;align-items:center;background:linear-gradient(135deg,#1b64be,#257de0 45%,#00a888);background-size:200% 200%;animation:rise .6s both,shift 8s ease-in-out infinite alternate;color:#fff}
@keyframes shift{to{background-position:100% 100%}}.hero .pos,.hero .neg,.hero .hroi{color:#fff}
.ring{position:relative;width:118px;height:118px;flex:none}.ring svg{transform:rotate(-90deg)}.rbg{fill:none;stroke:rgba(255,255,255,.22);stroke-width:10}.rfg{fill:none;stroke:#fff;stroke-width:10;stroke-linecap:round;animation:ring 1.4s cubic-bezier(.2,.8,.2,1) .2s both}@keyframes ring{from{stroke-dashoffset:var(--c)}}
.rin{position:absolute;inset:0;display:flex;flex-direction:column;align-items:center;justify-content:center}.rin b{font-size:26px}.rin small,.hero small{color:rgba(255,255,255,.85)}
.ht{font-size:13px;opacity:.85;text-transform:uppercase;letter-spacing:.06em}.hwl{display:flex;flex-direction:column;gap:2px;margin:6px 0;font-size:16px}.hwl b{font-size:22px}.hroi b{font-size:20px}
.ch{display:flex;justify-content:space-between;align-items:flex-start;gap:8px}.seg{display:flex;background:var(--chip);border-radius:999px;padding:3px;flex:none}
.seg button{border:0;background:none;color:var(--ink2);font:inherit;font-size:13px;font-weight:600;padding:6px 10px;border-radius:999px;transition:all .25s}.seg button.on{background:var(--line);color:#fff}
nav.tabs a{transition:background .3s,color .3s,transform .15s}nav.tabs a:active,tr.go:active,.bet:active{transform:scale(.97)}tr.go td{transition:background .2s}.bet{transition:transform .15s}
@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}.ln{stroke-dashoffset:0}.area,.dot,.endlab{opacity:1}}
.lk{color:inherit;text-decoration:none}#st{display:flex;flex-direction:column}#r-today{order:-1}.pv{display:none}#r-today,#tout{display:block}.pv:target{display:block}.pv:target~#r-today,.pv:target~#tout{display:none}#tout>nav.tabs{display:none}#tout:target>nav.tabs{display:flex}.pv .seg{display:none}
.badge{font-size:11px;padding:1px 6px;border-radius:6px;background:var(--chip);color:var(--ink2);white-space:nowrap}"""

BOARD_JS = r"""
const D=window.DATA,M=window.META,$=s=>document.querySelector(s);if(!window.STATIC){const st=document.getElementById('st');if(st)st.remove();const ap=document.getElementById('app');if(ap)ap.hidden=false}
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const pct=(x,sg,nd=0)=>x==null?'–':((sg&&x>0?'+':'')+(x*100).toFixed(nd)).replace('.',',')+' %';
const cls=x=>x>0?'pos':(x<0?'neg':'');
const fd=s=>s.slice(8,10)+'/'+s.slice(5,7);
const ICON={'gagné':'✅','perdu':'❌','annulé':'↩️','non réglé':'❔'};
function agg(r){const p=r.filter(x=>x.statut==='gagné'||x.statut==='perdu'),w=p.filter(x=>x.statut==='gagné').length,n=p.length,
 pr=p.reduce((a,x)=>a+x.profit,0),sk=p.reduce((a,x)=>a+(x.mise||1),0);return{n,w,sk,hit:n?w/n:null,roi:sk?pr/sk:null,exp:n?p.reduce((a,x)=>a+x.real,0)/n:null,
 odds:n?p.reduce((a,x)=>a+x.cote,0)/n:null,wina:r.length?r.filter(x=>['Winamax','Betclic'].includes(x.cote_source)).length/r.length:null,all:r.length}}
function group(r,k){const g={};r.forEach(x=>{const v=typeof k==='function'?k(x):x[k];(g[v]=g[v]||[]).push(x)});return g}
const tr=x=>x.real>=.8?'80 % et +':(x.real>=.7?'70 à 79 %':'65 à 69 %');
function route(){const h=decodeURIComponent(location.hash.slice(1)).split('/').filter(Boolean);if(!h.length)return{today:1};if(h[0]==='tout')return{sport:null,league:null};return{sport:h[0]||null,league:h[1]||null}}
function link(s,l){return '#'+[s,l].filter(Boolean).map(encodeURIComponent).join('/')}
function tile(l,v,s,c=''){return `<div class="tile"><div class="lbl">${l}</div><div class="val cu ${c}">${v}</div><div class="sub">${s}</div></div>`}
let CM='roi';
function curve(rows,mode){mode=mode||CM;const days=Object.entries(group(rows,'date')).sort();let cp=0,cn=0,cw=0,cs=0;const pts=[];
 days.forEach(([d,r])=>{const a=agg(r);if(!a.n)return;cp+=a.roi*a.sk;cs+=a.sk;cn+=a.n;cw+=a.w;pts.push({d,y:mode==='hit'?cw/cn*100:cp/cs*100,a})});
 if(pts.length<2)return '<p class="muted">La courbe apparaît après deux jours de résultats.</p>';
 const W=420,H=230,L=46,R=12,T=14,B=26;let lo=mode==='hit'?Math.min(...pts.map(p=>p.y)):Math.min(0,...pts.map(p=>p.y)),hi=mode==='hit'?Math.max(...pts.map(p=>p.y)):Math.max(0,...pts.map(p=>p.y));
 if(hi-lo<10){const m=(hi+lo)/2;lo=m-5;hi=m+5}const pd=(hi-lo)*.12;lo-=pd;hi+=pd;if(mode==='hit'){lo=Math.max(0,lo);hi=Math.min(100,hi)}
 const X=i=>L+(W-L-R)*i/(pts.length-1),Y=v=>T+(H-T-B)*(hi-v)/(hi-lo);
 const st=[1,2,5,10,20,25,50,100].find(s=>(hi-lo)/s<=5)||200;let g='';
 for(let v=Math.ceil(lo/st)*st;v<hi;v+=st)g+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" class="${v===0&&mode!=='hit'?'zero':'grid'}"/><text x="${L-6}" y="${Y(v)+4}" text-anchor="end" class="tick">${mode!=='hit'&&v>0?'+':''}${v} %</text>`;
 const k=Math.max(1,Math.round(pts.length/5));pts.forEach((p,i)=>{if(i%k===0||i===pts.length-1)g+=`<text x="${X(i)}" y="${H-6}" text-anchor="middle" class="tick">${fd(p.d)}</text>`});
 const cwid=(W-L-R)/pts.length;let hp='';pts.forEach((p,i)=>{hp+=`<g class="hp" data-t="${fd(p.d)} · ${mode==='hit'?'réussite cumulée '+pct(p.y/100):'bénéfice cumulé '+pct(p.y/100,1,1)} · jour ${p.a.w} ✅ ${p.a.n-p.a.w} ❌ (${pct(p.a.roi,1,1)})"><rect x="${X(i)-cwid/2}" y="${T}" width="${cwid}" height="${H-T-B}"/><line x1="${X(i)}" x2="${X(i)}" y1="${T}" y2="${H-B}"/><circle cx="${X(i)}" cy="${Y(p.y)}" r="5"/></g>`});
 const ly=pts[pts.length-1].y,line=pts.map((p,i)=>X(i)+','+Y(p.y)).join(' L'),base=Y(mode==='hit'?lo:Math.max(lo,0));
 const dots=pts.map((p,i)=>`<circle class="dot" style="--i:${i}" cx="${X(i)}" cy="${Y(p.y)}" r="3"/>`).join('');
 return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${mode==='hit'?'Réussite cumulée':'Bénéfice cumulé'}"><defs><linearGradient id="ga" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="var(--line)" stop-opacity=".28"/><stop offset="1" stop-color="var(--line)" stop-opacity="0"/></linearGradient></defs>${g}<path class="area" d="M${X(0)},${base} L${line} L${X(pts.length-1)},${base} Z" fill="url(#ga)"/><path class="ln" pathLength="1" d="M${line}"/>${dots}<text class="endlab" x="${X(pts.length-1)-6}" y="${Y(ly)-10}" text-anchor="end">${mode==='hit'?pct(ly/100):pct(ly/100,1,1)}</text>${hp}</svg>`}
function curveBox(rows){window._cr=rows;return `<section><div class="ch"><h2 id="cht">${CM==='hit'?'Réussite cumulée (% de paris gagnés)':'Bénéfice cumulé, en % de la mise totale'}</h2><div class="seg"><button class="${CM==='roi'?'on':''}" onclick="setCM('roi')">Bénéfice</button><button class="${CM==='hit'?'on':''}" onclick="setCM('hit')">Réussite</button></div></div><div id="cv">${curve(rows)}</div></section>`}
function setCM(m){CM=m;document.querySelectorAll('.seg button').forEach(b=>b.classList.toggle('on',b.textContent===(m==='hit'?'Réussite':'Bénéfice')));$('#cht').textContent=m==='hit'?'Réussite cumulée (% de paris gagnés)':'Bénéfice cumulé, en % de la mise totale';$('#cv').innerHTML=curve(window._cr,m)}
function hero(a,title){const C=2*Math.PI*52,h=a.hit||0;return `<section class="hero"><div class="ring"><svg viewBox="0 0 120 120"><circle cx="60" cy="60" r="52" class="rbg"/><circle cx="60" cy="60" r="52" class="rfg" style="--c:${C}" stroke-dasharray="${C}" stroke-dashoffset="${C*(1-h)}"/></svg><div class="rin"><b class="cu">${pct(a.hit)}</b><small>réussite</small></div></div>
 <div class="hk"><div class="ht">${title}</div><div class="hwl"><span class="pos"><b class="cu">${a.w}</b> ✅ gagnés</span><span class="neg"><b class="cu">${a.n-a.w}</b> ❌ perdus</span></div><div class="hroi ${cls(a.roi)}"><b class="cu">${pct(a.roi,1,1)}</b> <small>de bénéfice</small></div></div></section>`}
function rank(title,g,hrefOf,first){const ks=Object.keys(g).map(k=>[k,agg(g[k])]).sort((a,b)=>(b[1].n?b[1].roi:-9)-(a[1].n?a[1].roi:-9));
 if(!ks.length)return '';const mx=Math.max(.05,...ks.map(([,a])=>Math.abs(a.roi||0)));
 return `<section><h2>${title}</h2><div class="scroll"><table><thead><tr><th>${first}</th><th class="num">✅ Gagnés</th><th class="num">❌ Perdus</th><th class="num">Réussite</th><th class="num wide">Attendu</th><th class="num wide">Cote moy.</th><th class="num">Bénéfice</th></tr></thead><tbody>${
 ks.map(([k,a])=>{const w=Math.abs(a.roi||0)/mx*50,col=a.roi>=0?'var(--pos)':'var(--neg)',pos=a.roi>=0?`left:50%;width:${w}%;transform-origin:left`:`right:50%;width:${w}%;transform-origin:right`;
 const h=hrefOf?hrefOf(k):null;return `<tr class="${h?'go':''}" ${h?`onclick="location.hash='${h}'"`:''}><td><b>${h?`<a class="lk" href="${h}">${esc(k)}</a>`:esc(k)}</b>${h?' <span class="chev">›</span>':''}<div class="bar"><i style="${pos};background:${col}"></i></div></td><td class="num"><b>${a.w}</b></td><td class="num"><b>${a.n-a.w}</b></td><td class="num">${pct(a.hit)}</td><td class="num muted wide">${pct(a.exp)}</td><td class="num wide">${a.odds?a.odds.toFixed(2).replace('.',','):'–'}</td><td class="num ${cls(a.roi)}"><b>${pct(a.roi,1,1)}</b></td></tr>`}).join('')}</tbody></table></div></section>`}
function bets(rows,title,id){if(!rows.length)return '';const s=rows.slice().sort((a,b)=>b.date.localeCompare(a.date)||b.real-a.real).slice(0,window.STATIC&&id?40:1e9);if(window.STATIC)id=null;
 return `<section><h2>${title}</h2>${id?`<div class="filters"><select id="${id}"><option value="">Tous</option><option>gagné</option><option>perdu</option><option>annulé</option></select></div>`:''}<div class="scroll"><table class="bt"><thead><tr><th></th><th>Pari</th><th class="num">Proba</th><th class="num">Cote</th><th class="num">Résultat</th></tr></thead><tbody>${
 s.map((r,i)=>`<tr data-st="${r.statut}" ${id&&i>=40?'hidden':''}><td title="${r.statut}">${ICON[r.statut]}</td><td><b>${esc(r.detail)}</b><br><small>${fd(r.date)} · ${esc(r.league)} · ${esc(r.home)}–${esc(r.away)} ${esc(r.score||'')} · ${esc(r.market)}</small></td><td class="num">${pct(r.real)}</td><td class="num">${r.cote.toFixed(2).replace('.',',')}${['Winamax','Betclic'].includes(r.cote_source)?'':' <span class="badge">'+esc(r.cote_source)+'</span>'}</td><td class="num ${cls(r.profit)}">${r.statut==='gagné'||r.statut==='perdu'?pct(r.profit/(r.mise||1),1):'–'}</td></tr>`).join('')}</tbody></table></div>${id&&s.length>40?`<button class="more" onclick="this.closest('section').querySelectorAll('tr[hidden]').forEach(t=>t.hidden=false);this.remove()">Voir les ${s.length-40} autres</button>`:''}</section>`}
function today(){const T=(M.bets||[]).slice().sort((a,b)=>b.real-a.real);
 if(!T.length)return '<section><p>Aucun pari assez sûr et assez bien payé aujourd\'hui.</p></section>';
 const g=group(T,'sport');let h='';Object.keys(g).sort().forEach(sp=>{h+=`<section><h2>${esc(sp)} · ${g[sp].length} paris</h2><div class="cards">`+g[sp].map(p=>{
  const ev=p.cote?p.real*p.cote-1:null;return `<div class="bet"><div class="bt1"><b>${esc(p.detail)}</b><span class="num big">${p.cote?p.cote.toFixed(2).replace('.',','):'–'}</span></div>
  <div class="bt2"><span>${esc(p.league)} · ${esc(p.home)}–${esc(p.away)} · ${esc(p.hour)}</span><span class="muted">${p.cote?'cote relevée':'pas de cote'}</span></div>
  <div class="bt3"><div class="bar"><i style="left:0;width:${p.real*100}%;background:var(--line)"></i></div><span class="num">${pct(p.real)}</span>${ev==null?'':`<span class="badge ${cls(ev)}">valeur ${pct(ev,1)}</span>`}</div>${(p.pour||[]).map(x=>`<div class="why">✅ ${esc(x)}</div>`).join('')}${(p.contre||[]).map(x=>`<div class="why neg">⚠️ ${esc(x)}</div>`).join('')}</div>`}).join('')+'</div></section>'});
 return `<p class="muted" style="margin:10px 2px 0">${T.length} paris du jour, du plus sûr au moins sûr. « Valeur » = proba × cote − 1 (indicatif) : positive, le pari est mieux payé que ce que le modèle estime. ⚠️ = ce qui contredit le pari.</p>`+h}
const SPI={'Hockey':'🏒','Foot':'⚽','Basket':'🏀'};
function wl(a){return `<span class="num"><b class="pos"><span class="cu">${a.w}</span> ✅</b> · <b class="neg"><span class="cu">${a.n-a.w}</span> ❌</b></span>`}
function tree(rows){const a=agg(rows);let h=`<section><h2>Bilan exact : gagnés et perdus</h2><table class="tree"><tbody><tr class="lv0"><td>Total</td><td class="num">${wl(a)}</td><td class="num">${pct(a.hit)}</td></tr>`;
 const gs=group(rows,'sport');Object.keys(gs).sort().forEach(sp=>{const as=agg(gs[sp]);h+=`<tr class="lv1 go" onclick="location.hash='${link(sp)}'"><td><a class="lk" href="${link(sp)}">${SPI[sp]||''} ${esc(sp)}</a></td><td class="num">${wl(as)}</td><td class="num">${pct(as.hit)}</td></tr>`;
  const gl=group(gs[sp],'league');Object.keys(gl).sort((x,y)=>gl[y].length-gl[x].length).forEach(l=>{const al=agg(gl[l]);h+=`<tr class="lv2 go" onclick="location.hash='${link(sp,l)}'"><td><a class="lk" href="${link(sp,l)}">${esc(l)}</a></td><td class="num">${wl(al)}</td><td class="num">${pct(al.hit)}</td></tr>`})});
 return h+'</tbody></table></section>'}
function perDay(rows){const g=group(rows,'date'),ds=Object.keys(g).sort().reverse();if(!ds.length)return '';
 return `<section><h2>Jour par jour</h2>`+ds.map(d=>{const a=agg(g[d]);if(!a.n)return '';const gs=group(g[d].filter(x=>x.statut==='gagné'||x.statut==='perdu'),'sport');
  const inner=Object.keys(gs).sort().map(sp=>{const gl=group(gs[sp],'league');return `<div class="dsp">${SPI[sp]||''} ${esc(sp)} ${wl(agg(gs[sp]))}</div>`+Object.keys(gl).sort().map(l=>`<div class="dlg">${esc(l)} ${wl(agg(gl[l]))}</div>`).join('')}).join('');
  return `<details class="day"><summary><span>${fd(d)}</span>${wl(a)}<span class="num ${cls(a.roi)}">${pct(a.roi,1,1)}</span></summary>${inner}</details>`}).join('')+'</section>'}
function render(){const r=route(),{sport,league}=r;let rows=D;if(sport)rows=rows.filter(x=>x.sport===sport);if(league)rows=rows.filter(x=>x.league===league);
 const sports=Object.keys(group(D,'sport')).sort();
 $('#tabs').innerHTML=`<a href="#" class="${r.today?'on':''}">Aujourd'hui</a><a href="#tout" class="${!r.today&&!sport?'on':''}">Bilan</a>`+sports.map(s=>`<a href="${link(s)}" class="${sport===s?'on':''}">${esc(s)}</a>`).join('');
 if(r.today){$('#crumb').innerHTML='';$('#view').innerHTML=today();window.scrollTo(0,0);animate();return}
 $('#crumb').innerHTML=!sport?'':`<a href="#tout">Bilan</a>`+(sport?` › <a href="${link(sport)}">${esc(sport)}</a>`:'')+(league?` › ${esc(league)}`:'');
 const a=agg(rows),since=n=>{const d=new Date(M.today);d.setDate(d.getDate()-n);const iso=d.toISOString().slice(0,10);return agg(rows.filter(x=>x.date>=iso))},a7=since(7),a30=since(30);
 const days=[...new Set(rows.map(x=>x.date))].sort(),ld=days[days.length-1],yr=rows.filter(x=>x.date===ld),ya=agg(yr);
 let h=hero(a,league||sport||'Depuis le début')+tree(rows)+`<div class="tiles">${tile('Bénéfice',pct(a.roi,1,1),`de la mise totale · ${a.n} paris`,cls(a.roi))}${tile('Réussite',pct(a.hit),`${a.w} gagnés / ${a.n} · attendu ${pct(a.exp)}`)}${tile('7 derniers jours',pct(a7.roi,1,1),`réussite ${pct(a7.hit)} · ${a7.n} paris`,cls(a7.roi))}${tile('30 derniers jours',pct(a30.roi,1,1),`réussite ${pct(a30.hit)} · ${a30.n} paris`,cls(a30.roi))}</div>`;
 if(!sport)h+=rank('Rentabilité par sport',group(rows,'sport'),k=>link(k),'Sport')+rank('Classement des ligues',group(rows,'league'),k=>link(rows.find(x=>x.league===k).sport,k),'Ligue');
 else if(!league)h+=rank(`Ligues · ${esc(sport)}`,group(rows,'league'),k=>link(sport,k),'Ligue')+rank('Par type de pari',group(rows,'market'),null,'Type');
 else h+=rank('Par type de pari',group(rows,'market'),null,'Type');
 h+=curveBox(rows);
 h+=perDay(rows);h+=rank('Par niveau de confiance',group(rows,tr),null,'Proba réaliste');
 if(ld)h+=bets(yr,`Derniers résultats (${fd(ld)}) : ${ya.w}/${ya.n} gagnés · <span class="${cls(ya.roi)}">${pct(ya.roi,1,1)}</span>`);
 h+=bets(rows,`Historique (${rows.length} paris)`,'fs');
 if(!D.length)h=`<section><p>Aucun pari réglé pour l'instant. Les premiers résultats arrivent demain à midi.</p></section>`;
 $('#view').innerHTML=h;const fs=$('#fs');if(fs)fs.onchange=()=>{const sc=fs.closest('section');sc.querySelectorAll('tbody tr').forEach(t=>{t.hidden=false;t.style.display=!fs.value||t.dataset.st===fs.value?'':'none'});const b=sc.querySelector('.more');if(b)b.remove()};window.scrollTo(0,0);animate()}
const RM=matchMedia('(prefers-reduced-motion: reduce)').matches;
function countUp(el){const t=el.textContent,m=t.match(/([+-]?)(\d+)(?:,(\d+))?/);if(!m)return;const sign=m[1],dec=(m[3]||'').length,v=parseFloat(m[2]+'.'+(m[3]||'0')),pre=t.slice(0,m.index),post=t.slice(m.index+m[0].length);
 const t0=performance.now(),D=900;const f=n=>pre+sign+n.toFixed(dec).replace('.',',')+post;el.textContent=f(0);
 const step=now=>{const k=Math.min(1,(now-t0)/D),e=1-Math.pow(1-k,3);el.textContent=f(v*e);if(k<1)requestAnimationFrame(step);else el.textContent=t};requestAnimationFrame(step)}
function animate(){const v=$('#view');v.classList.remove('in');void v.offsetWidth;v.classList.add('in');
 v.querySelectorAll('section,.tile,.bet').forEach((e,i)=>e.style.setProperty('--i',Math.min(i,12)));
 if(RM)return;const io=new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting){e.target.querySelectorAll('.cu').forEach(countUp);e.target.classList.add('vis');io.unobserve(e.target)}}),{threshold:.15});
 v.querySelectorAll('section,.tiles').forEach(s=>io.observe(s))}
addEventListener('hashchange',render);render();
const tip=$('#tip');document.addEventListener('pointermove',e=>{const g=e.target.closest&&e.target.closest('.hp');if(!g){tip.style.display='none';return}
 tip.textContent=g.dataset.t;tip.style.display='block';tip.style.left=Math.min(e.clientX+12,innerWidth-230)+'px';tip.style.top=(e.clientY-36)+'px'});"""


PRERENDER_JS = r"""
const el=()=>({innerHTML:'',hidden:true,classList:{add(){},remove(){},toggle(){}},offsetWidth:0,style:{setProperty(){}},querySelectorAll:()=>[],onchange:null,closest:()=>null,remove(){}});
const E={};global.window=global;global.STATIC=1;global.location={hash:''};global.addEventListener=()=>{};global.scrollTo=()=>{};
global.matchMedia=()=>({matches:true});global.requestAnimationFrame=()=>{};global.IntersectionObserver=class{observe(){}unobserve(){}};
global.document={querySelector:s=>E[s]||(E[s]=el()),getElementById:()=>null,addEventListener:()=>{},querySelectorAll:()=>[]};
const fs=require('fs');const inp=JSON.parse(fs.readFileSync(0,'utf8'));window.DATA=inp.data;window.META=inp.meta;
eval(inp.js);
const routes=[['',  'r-today'],['tout','tout']];const sp={};DATA.forEach(x=>{(sp[x.sport]=sp[x.sport]||new Set()).add(x.league)});
Object.keys(sp).sort().forEach(s=>{routes.push([encodeURIComponent(s),s]);[...sp[s]].sort().forEach(l=>routes.push([encodeURIComponent(s)+'/'+encodeURIComponent(l),s+'/'+l]))});
let out='';routes.slice(2).concat([routes[1],routes[0]]).forEach(([h,id])=>{location.hash='#'+h;render();
 out+=`<div class="pv" id="${id.replace(/"/g,'&quot;')}"><nav class="tabs">${E['#tabs'].innerHTML}</nav><div class="crumb">${E['#crumb'].innerHTML}</div><div>${E['#view'].innerHTML}</div></div>`});
process.stdout.write(out);
"""


def prerender(data: str, meta: str) -> str:
    """Rend toutes les vues en HTML statique (affichage sans JavaScript, ex. aperçu Telegram sur téléphone)."""
    import subprocess
    try:
        inp = json.dumps({"data": json.loads(data.replace("<\\/", "</")), "meta": json.loads(meta.replace("<\\/", "</")),
                          "js": BOARD_JS})
        r = subprocess.run(["node", "-e", PRERENDER_JS], input=inp, capture_output=True, text=True, timeout=120)
        if r.returncode != 0:
            print("Pré-rendu statique impossible :", r.stderr[-500:])
            return ""
        return r.stdout
    except Exception as ex:  # noqa: BLE001
        print("Pré-rendu statique impossible :", ex)
        return ""


def render_board(hist: list, today: dt.date, c: dict) -> str:
    keep = ("date", "sport", "league", "market", "detail", "home", "away", "score", "real", "cote", "cote_source",
            "statut", "profit", "mise")
    data = json.dumps([{k: h.get(k) for k in keep} for h in hist], ensure_ascii=False).replace("</", "<\\/")
    bets = [{"detail": p["detail"], "league": p["league"], "sport": p["sport"], "market": p["market"], "home": p["home"],
             "away": p["away"], "real": p["real"], "cote": p.get("cote_winamax"), "hour": paris_hour(p),
             "pour": p.get("pour", [])[:4], "contre": p.get("contre", []), "mise": p.get("mise")}
            for p in load_today(today)]
    meta = json.dumps({"today": today.isoformat(), "bets": bets}, ensure_ascii=False).replace("</", "<\\/")
    marge = f"{1 + c['marge']:.2f}".replace(".", ",")
    static = prerender(data, meta)
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Suivi des paris – {today.strftime('%d/%m/%Y')}</title>
<style>{BOARD_CSS}</style></head><body><main>
<h1>Paris & suivi</h1><div class="muted">Mis à jour le {today.strftime('%d/%m/%Y')} à midi · paris à {c['min_real']*100:.0f} % de proba et plus, cote ≥ {str(c['min_cote']).replace('.', ',')}, value ≥ {str(c['min_value']).replace('.', ',')}</div>
<div id="st">{static}</div><div id="app" hidden><nav class="tabs" id="tabs"></nav><div class="crumb" id="crumb"></div><div id="view"></div></div>
<p class="muted"><small>Mise identique sur chaque pari, à la meilleure cote Winamax ou Betclic relevée le jour du rapport. Sans cote disponible,
la cote est estimée (1 ÷ (proba réaliste × {marge})) et marquée « estimée ». « Bénéfice » = gain net ÷ total misé.
« Attendu » = proba réaliste moyenne annoncée : une réussite au-dessus veut dire que le modèle est prudent.
Un pari joueur dont le joueur n'a pas joué est annulé (remboursé). Aucun résultat passé ne garantit les suivants.</small></p>
</main><div id="tip"></div><script>window.DATA={data};window.META={meta};</script><script>{BOARD_JS}</script></body></html>"""


# --------------------------------------------------------------------------- #
# 5. Récap Telegram
# --------------------------------------------------------------------------- #
def load_today(today: dt.date) -> list:
    f = PARIS / f"{today.isoformat()}.json"
    return json.loads(f.read_text(encoding="utf-8")).get("paris", []) if f.exists() else []


def paris_hour(p: dict, tzh: int = 1) -> str:
    try:
        t = dt.datetime.fromisoformat(str(p.get("time_utc", "")).replace("Z", "+00:00"))
        return t.astimezone(dt.timezone(dt.timedelta(hours=tzh))).strftime("%H:%M")
    except ValueError:
        return ""


def by_sport_picks(picks: list) -> dict:
    out = {}
    for p in picks:
        out.setdefault(p.get("sport") or sport_of(p["league"]), []).append(p)
    return out


# --------------------------------------------------------------------------- #
# Montante (Hugo, 24/12/2026) : un palier par jour, la mise du palier suivant = mise + gains du palier gagné.
# Départ 5 € (5 % de la bankroll), encaissement après 5 paliers gagnés ; un palier perdu fait repartir au départ. L'état
# est recalculé à chaque fois à partir des paris marqués "montante" dans l'historique. Un palier retiré avant le match
# (second contrôle) est annulé : même palier et même mise le lendemain. Les marchés perdants n'y entrent jamais.
# --------------------------------------------------------------------------- #
BANKROLL = 100.0   # € ; 1 unité = 1 % de la bankroll
MONTANTE = {"depart": 5.0, "paliers": 5, "cote_min": 1.30, "cote_max": 1.60, "proba_min": 0.60}


def euros(x: float) -> str:
    return (f"{x:.0f}" if x == int(x) else f"{x:.2f}").replace(".", ",") + " €"


def montante_etat(hist: list) -> dict:
    """{"palier", "mise"} du prochain palier + bilan des montantes passées (net en €)."""
    m, palier, mise, finies, cassees, dernier = MONTANTE, 1, MONTANTE["depart"], 0, 0, None
    net = 0.0
    for h in sorted((h for h in hist if h.get("montante")), key=lambda h: h["date"]):
        if h["statut"] == "gagné":
            mise, palier = round(mise * h["cote"], 2), palier + 1
            if palier > m["paliers"]:
                net, finies = net + mise - m["depart"], finies + 1
                palier, mise = 1, m["depart"]
        elif h["statut"] == "perdu":
            net, cassees = net - m["depart"], cassees + 1
            palier, mise = 1, m["depart"]
        dernier = h
    return {"palier": palier, "mise": mise, "finies": finies, "cassees": cassees, "net": round(net, 2), "dernier": dernier}


def montante_du_jour(hist: list, today: dt.date) -> dict:
    """État + "pari" du jour (choisi une seule fois, puis marqué dans suivi/paris/), ou "attente" / aucun pari."""
    et = {**montante_etat(depuis_debut(hist)), "pari": None, "attente": False}
    regles = {h["uid"] for h in hist}
    for f in PARIS.glob("*.json") if PARIS.exists() else []:
        if f.stem < today.isoformat():
            et["attente"] |= any(p.get("montante") and p["uid"] not in regles
                                 for p in json.loads(f.read_text(encoding="utf-8")).get("paris", []))
    f = PARIS / f"{today.isoformat()}.json"
    if et["attente"] or not f.exists():
        return et
    data = json.loads(f.read_text(encoding="utf-8"))
    paris = data.get("paris", [])
    et["pari"] = next((p for p in paris if p.get("montante")), None)
    if et["pari"] is None:
        c = cfg_suivi({})
        ok = [p for p in paris if not p.get("fun") and p["real"] >= MONTANTE["proba_min"]
              and (p.get("cote_winamax") or p.get("cote_repere")) and p.get("statut_conseil") in (None, "conseil", "si_cote")
              and MONTANTE["cote_min"] <= stake_odds(p, c, {})[0] <= MONTANTE["cote_max"]]
        if ok:   # une vraie cote d'abord, puis la plus forte proba, puis le moins d'arguments contre
            et["pari"] = max(ok, key=lambda p: (bool(p.get("cote_winamax")), p["real"], -len(p.get("contre") or [])))
            et["pari"]["montante"], et["pari"]["partie"] = True, "safe"
            f.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return et


def montante_lignes(et: dict) -> list:
    eur = lambda x: f"{x:.2f} €".replace(".", ",")
    p, d = et["pari"], et["dernier"]
    L = []
    if d:
        L.append(f"Dernier palier : {ICON[d['statut']]} {d['detail']}")
    if et["attente"]:
        L.append("Le palier précédent n'est pas encore réglé : pas de nouveau palier aujourd'hui.")
    elif not p:
        L.append("Pas de palier aujourd'hui : aucun pari assez sûr à une cote correcte, on ne joue pas.")
        L.append(f"Prochain palier : {et['palier']}/{MONTANTE['paliers']}, mise {eur(et['mise'])}")
    else:
        cote, src = stake_odds(p, cfg_suivi({}), {})
        L.append(f"Palier {et['palier']}/{MONTANTE['paliers']} : {p['detail']}")
        L.append(f"{p['home']}–{p['away']} · {paris_hour(p)} · proba {pct(p['real'])} · cote {cote:.2f}".replace(".", ",") + f" ({src})")
        if p.get("retire"):
            L.append(f"❌ Retiré avant le match : {p['retire']}. Ne joue pas, le palier est gardé pour demain.")
        else:
            mini = f", à jouer seulement à {p['cote_mini']:.2f} ou plus".replace(".", ",") if p.get("cote_mini") else ""
            L.append(f"Mise {eur(et['mise'])} → {eur(et['mise'] * cote)} si gagné{mini}")
    if et["finies"] or et["cassees"]:
        L.append(f"Montantes : {et['finies']} réussie(s), {et['cassees']} perdue(s), net {eur(et['net'])}")
    return L


ICONE_SPORT = {"Hockey": "🏒", "Foot": "⚽", "Basket": "🏀", "Tennis": "🎾"}


def ligne_pari(p: dict) -> str:
    fr = lambda x: f"{x:.2f}".replace(".", ",")
    st, L = p.get("statut_conseil"), [f"• {p['detail']} – {pct(p['real'])}"]
    if p.get("cote_winamax"):
        L.append(f"cote {fr(p['cote_winamax'])} {p.get('bookmaker') or ''}".strip())
    elif p.get("cote_repere"):
        L.append(f"repère {p.get('repere')} {fr(p['cote_repere'])}")
    else:
        L.append(f"cote estimée {fr(1 / (p['real'] * 1.15))}")
    if p.get("etiquette"):
        L[0] = "• " + tirs_joueurs.TITRES[p["etiquette"]] + " : " + L[0][2:]
        if st == "avis":
            L.append(f"équilibre à partir de {fr(tirs_joueurs.equilibre(p['real']))}")
    if p.get("sport") == "Tennis":
        L.append(f"équilibre à partir de {fr(tirs_joueurs.equilibre(p['real']))}")
    if st in ("conseil", "si_cote") and p.get("cote_mini"):
        L.append(f"joue à {fr(p['cote_mini'])} ou plus")
    if p.get("mise") and p.get("partie") == "safe":
        L.append(f"mise {p['mise']:g} u".replace(".", ",") + f" ({euros(p['mise'] * BANKROLL / 100)})")
    return " · ".join(L + [paris_hour(p)]) + (f" · ⚠️{len(p['contre'])}" if p.get("contre") else "")


def telegram_recap(hist: list, today: dt.date, c: dict, top: int = 8, montante: dict | None = None, bilan_veille: dict | None = None) -> str | None:
    f = PARIS / f"{today.isoformat()}.json"
    infos = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    picks = sorted(infos.get("paris", []), key=lambda p: (bool(p.get("fun")), -p["real"]))
    if not hist and not picks and not infos and not bilan_veille:
        return None
    G = defaultdict(list)
    for p in picks:
        st = p.get("statut_conseil") or "conseil"
        G["safe" if p.get("partie") == "safe" else "tirs" if p.get("etiquette") else st if st == "info" else "fun" if p.get("fun") else "large"].append(p)
    vus = f" (sur {infos['matchs']} matchs étudiés)" if infos.get("matchs") else ""
    n = len(G["safe"])
    L = [f"📊 Paris du {today.strftime('%d/%m')} : " + (f"{n} safe" if n else "aucun safe") + f", {len(G['large']) + len(G['fun']) + len(G['tirs'])} idées{vus}"]
    if not n:
        L.append("Safe : rien d'assez bon aujourd'hui, aucune cote connue ne paie plus que ce que les chances justifient.")
    if montante:
        L += ["", "📈 MONTANTE", *montante_lignes(montante)]
    for st, titre in (("safe", "🛡 SAFE : la cote paie plus que les chances ne le justifient"),
                      ("tirs", "🎯 TIRS CADRÉS NHL, cotes bet365 : chances justes au test, avantage sur la cote pas encore prouvé"),
                      ("large", "📋 TOUS LES PARIS : ma meilleure idée par match. Avantage non prouvé, ce n'est pas un conseil"),
                      ("fun", "🎲 FUN : buteurs et gros matchs de joueurs. Pour le plaisir"),
                      ("info", "👀 POUR INFO, NON CONSEILLÉS : ces marchés ont perdu sur les saisons passées")):
        if not G[st]:
            continue
        L += ["", titre]
        for sp, ps in sorted(by_sport_picks(G[st]).items()):
            L.append(f"{ICONE_SPORT.get(sp, '•')} {sp}")
            complet = len(ps) > top   # carte complète : on groupe par match
            if complet:
                ps = sorted(ps, key=lambda p: (p.get("time_utc", ""), str(p["fixture_id"]), -p["real"]))
            match = None
            if st == "tirs":
                complet, ps = False, sorted(ps, key=lambda p: list(tirs_joueurs.TITRES).index(p["etiquette"]))
            for p in ps:
                if complet and p["fixture_id"] != match:
                    match = p["fixture_id"]
                    L.append(f"\n{p['home']}–{p['away']} · {paris_hour(p)}")
                L.append(ligne_pari(p))
                if p.get("sport") == "Tennis" and p.get("resume"):
                    L.append(tirs_joueurs.resume_telegram(p["resume"]))
    if not G["tirs"] and tirs_joueurs.lire(today.isoformat()):
        L += ["", "🎯 Tirs cadrés NHL : bet365 n'ouvre ce marché qu'en cours de matinée. Je t'envoie les joueurs et les cotes vers 10 h 40."]
    if G["safe"] or G["large"]:
        L += ["", "🔎 Second contrôle avant les matchs : je te préviens ici si un joueur est absent ou si la cote est tombée trop bas."]
        if any(p["league"] in ("AHL", "KHL") for p in G["safe"] + G["large"]):
            L.append("(AHL et KHL : pas de source gratuite pour les absents, regarde la compo avant de jouer.)")
    if bilan_veille:
        import debrief
        L += ["", *debrief.lignes_telegram(bilan_veille)]
    if not hist:
        L += ["", f"📋 Bilan remis à zéro : il compte les paris à partir du {fr_date(BILAN_DEPUIS)}. Rien de réglé pour l'instant."]
    else:
        last_day = daily(hist)[-1]["date"]
        ya, tot = agg([r for r in hist if r["date"] == last_day]), agg(hist)
        L.append("")
        L.append(f"🗓 Bénéfice du {fr_date(last_day)} : {pct(ya['roi'], True, 1)} ({ya['w']} ✅ · {ya['l']} ❌)")
        L.append("")
        for nom, R in (("🛡 Safe", [r for r in hist if r.get("partie") == "safe"]), ("📋 Tous les paris, safe compris", [r for r in hist if not r.get("live")])):
            b = agg(R)
            L.append(f"{nom} : {b['w']} ✅ · {b['l']} ❌ · {pct(b['roi'], True, 1)} des mises" if b["n"] else f"{nom} : rien de réglé")
        L.append(f"📋 Bilan complet, live compris, depuis le {fr_date(BILAN_DEPUIS)} : {tot['w']} ✅ · {tot['l']} ❌ ({pct(tot['hit'])}) · bénéfice {pct(tot['roi'], True, 1)}"
                 + (" (trop peu de paris pour conclure)" if tot["n"] < 50 else ""))
        lv = [r for r in hist if r.get("live")]
        if lv:
            la, lt = agg([r for r in lv if r["date"] == last_day]), agg(lv)
            L.append(f"⚡ Live : hier {la['w']} ✅ · {la['l']} ❌ · depuis le {fr_date(BILAN_DEPUIS)} {lt['w']} ✅ · {lt['l']} ❌ ({pct(lt['hit'])})"
                     f" · bénéfice {pct(lt['roi'], True, 1)}")
        clv = [r["clv"] for r in hist if r.get("clv") is not None]
        if clv:
            L.append(f"📈 Qualité des cotes (CLV) : {pct(sum(clv) / len(clv), True, 1)} sur {len(clv)} paris"
                     " (positif = la cote a baissé après ton pari : bon signe)")
        played = [r for r in hist if r["statut"] in ("gagné", "perdu")]
        for sp, a in sorted(by(played, lambda r: r["sport"]).items()):
            L.append(f"{ICONE_SPORT.get(sp, '•')} {sp} : {a['w']} ✅ · {a['l']} ❌")
            for lg, b in sorted(by([r for r in played if r["sport"] == sp], lambda r: r["league"]).items(), key=lambda kv: -kv[1]["n"]):
                L.append(f"   {lg} : {b['w']} ✅ · {b['l']} ❌")
    import carnet
    L += ["", *carnet.lignes_bilan()] if carnet.lignes_bilan() else []
    L.append("")
    L.append("👉 Fichier joint « Paris pour le goat » : paris du jour avec une fiche par match, bilan, historique jour par jour.")
    return "\n".join(L)


def telegram_send(token: str, chat_id: str, text: str, file_path: Path | None = None):
    base = f"https://api.telegram.org/bot{token}"
    morceaux = [""]   # Telegram limite un message à 4096 caractères : on coupe entre deux lignes
    for ligne in text.split("\n"):
        if len(morceaux[-1]) + len(ligne) > 3800:
            morceaux.append("")
        morceaux[-1] += ligne + "\n"
    for m in morceaux:
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": m, "disable_web_page_preview": "true"}).encode()
        urllib.request.urlopen(urllib.request.Request(f"{base}/sendMessage", data=data), timeout=30).read()
    if file_path:
        boundary = uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n{chat_id}\r\n"
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"document\"; filename=\"{file_path.name}\"\r\n"
                f"Content-Type: text/html\r\n\r\n").encode() + file_path.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        req = urllib.request.Request(f"{base}/sendDocument", data=body,
                                     headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        urllib.request.urlopen(req, timeout=60).read()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--config", default=str(HERE / "series_config.json"))
    ap.add_argument("--no-telegram", action="store_true")
    args = ap.parse_args()
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8")) if Path(args.config).exists() else {}
    c = cfg_suivi(cfg)
    today = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    resultats = Resultats(today)
    hist = regler(today, cfg, resultats)
    try:   # carnet de cotes : toutes les vraies cotes des jours passés
        import carnet
        import tennis
        res_tennis = tennis.Resultats(today)
        carnet.regler(today, lambda c: res_tennis(c) if c["sport"] == "Tennis" else resultats(c)[0])
    except Exception as ex:  # noqa: BLE001
        print(f"Carnet de cotes non réglé ({ex!r})")
    try:   # débrief : ce qui est passé, ce qui a raté, et pourquoi
        import debrief
        bilan_veille = debrief.ecrire(today, hist, resultats)
    except Exception as ex:  # noqa: BLE001
        print(f"Débrief indisponible ({ex!r})")
        bilan_veille = None
    montante = montante_du_jour(hist, today)
    print("MONTANTE | " + " | ".join(montante_lignes(montante)))
    try:  # alertes live réglées (live.py) : rubrique Live + bilan global
        import rapport_or
        hist = hist + rapport_or.charger_live()
    except Exception as ex:  # noqa: BLE001
        print(f"Alertes live non chargées ({ex!r})")
    hist = depuis_debut(hist)   # l'affichage repart de zéro, historique.json garde tout
    DIR.mkdir(parents=True, exist_ok=True)
    try:  # rapport « Paris pour le goat » (rapport_or.py) ; en cas de pépin, l'ancien tableau de bord part à la place
        import rapport_or
        page = rapport_or.rendre(hist, load_today(today), today, montante=montante_lignes(montante))
    except Exception as ex:  # noqa: BLE001
        print(f"Rapport Paris pour le goat indisponible ({ex!r}) : ancien tableau de bord envoyé.")
        page = render_board(hist, today, c)
    BOARD.write_text(page, encoding="utf-8")
    a = agg(hist)
    print(f"Suivi : {len(hist)} paris réglés, réussite {pct(a['hit'])}, bénéfice {pct(a['roi'], True, 1)} → {BOARD}")
    msg = telegram_recap(hist, today, c, montante=montante, bilan_veille=bilan_veille)
    tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    chat = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if msg and tok and chat and not args.no_telegram:
        telegram_send(tok, chat, msg, BOARD)
        print("Récap envoyé sur Telegram.")
        try:   # alertes sur mesure : message à part, jamais imprimé (liste privée)
            import alertes_perso
            perso = alertes_perso.texte(paris_hour)
            if perso:
                telegram_send(tok, chat, perso)
                print("Alertes sur mesure envoyées.")
        except Exception as ex:  # noqa: BLE001
            print(f"Alertes sur mesure non envoyées ({type(ex).__name__})")
    elif msg:
        print(msg)


if __name__ == "__main__":
    main()
