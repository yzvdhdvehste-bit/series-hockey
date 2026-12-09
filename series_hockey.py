#!/usr/bin/env python3
"""
Détection de séries statistiques (>= 90 %) pour les matchs de hockey du jour.

Marchés : vainqueur du match (prolongation et tirs au but inclus), buteur,
passeur, point (but ou passe) d'un joueur.

Pour chaque équipe et chaque joueur qui joue aujourd'hui, le script mesure le
taux de réussite sur plusieurs fenêtres (5, 10, 15, 20 derniers matchs, saison,
domicile ou extérieur selon le match du jour, face à l'adversaire du jour) et
garde les séries >= seuil. Chaque série est affichée avec :
  - le taux brut (ex. 9/10),
  - la taille d'échantillon,
  - une "proba réaliste" qui ramène la série vers la moyenne de saison du
    joueur/de l'équipe (régression vers la moyenne, prior de 20 matchs).

Ligues branchées : NHL (API officielle gratuite api-web.nhle.com).
Les autres ligues s'ajoutent via une classe "Adapter" (voir plus bas).

Aucune dépendance (Python 3.9+). Usage :
    python series_hockey.py                 # matchs du jour
    python series_hockey.py --date 2026-12-10
"""
from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import os
import time
import uuid
import urllib.parse
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
REPORTS = HERE / "reports"

CFG = {
    "threshold": 0.90,      # taux minimum de la série
    "min_n": 5,             # taille d'échantillon minimale
    "windows": [5, 10, 15, 20],
    "prior_games": 20,      # force de la régression vers la moyenne de saison
    "tz_offset_hours": 1,   # heure de Paris (hiver)
}

UA = {"User-Agent": "Mozilla/5.0 (series-hockey personal script)"}


def get_json(url: str, cache_file: Path | None = None, retries: int = 3):
    if cache_file and cache_file.exists():
        return json.loads(cache_file.read_text(encoding="utf-8"))
    last = None
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                data = json.loads(r.read().decode("utf-8"))
            if cache_file:
                cache_file.parent.mkdir(parents=True, exist_ok=True)
                cache_file.write_text(json.dumps(data), encoding="utf-8")
            return data
        except Exception as e:  # réseau capricieux : on réessaie
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"Échec {url} : {last}")


# --------------------------------------------------------------------------- #
# Format commun
#   game = {"id", "date", "home", "away", "hs", "as", "players": [
#              {"id", "name", "team", "g", "a"} ...]}   (patineurs uniquement)
#   fixture = {"id", "date", "time_utc", "home", "away"}
# --------------------------------------------------------------------------- #
class NHLAdapter:
    label = "NHL"
    base = "https://api-web.nhle.com/v1"

    def __init__(self):
        self.cache = CACHE / "nhl"

    def season_start(self, day: dt.date) -> dt.date:
        y = day.year if day.month >= 9 else day.year - 1
        return dt.date(y, 10, 1)

    def fixtures(self, day: dt.date) -> list:
        data = get_json(f"{self.base}/schedule/{day.isoformat()}")
        out = []
        for wk in data.get("gameWeek", []):
            if wk.get("date") != day.isoformat():
                continue
            for g in wk.get("games", []):
                if g.get("gameType") != 2:
                    continue
                out.append({"id": g["id"], "date": day.isoformat(), "time_utc": g.get("startTimeUTC", ""),
                            "home": g["homeTeam"]["abbrev"], "away": g["awayTeam"]["abbrev"],
                            "home_name": g["homeTeam"].get("commonName", {}).get("default", g["homeTeam"]["abbrev"]),
                            "away_name": g["awayTeam"].get("commonName", {}).get("default", g["awayTeam"]["abbrev"])})
        return out

    def history(self, day: dt.date) -> list:
        ids = []
        d = self.season_start(day)
        while d < day:
            # les journées passées ne changent plus : cache permanent (sauf la veille)
            cf = self.cache / "score" / f"{d.isoformat()}.json" if d < day - dt.timedelta(days=1) else None
            sc = get_json(f"{self.base}/score/{d.isoformat()}", cf)
            for g in sc.get("games", []):
                if g.get("gameType") == 2 and g.get("gameState") in ("OFF", "FINAL"):
                    ids.append(g["id"])
            d += dt.timedelta(days=1)
        games = []
        for gid in dict.fromkeys(ids):
            b = get_json(f"{self.base}/gamecenter/{gid}/boxscore", self.cache / "box" / f"{gid}.json")
            players = []
            for side, team in (("homeTeam", b["homeTeam"]["abbrev"]), ("awayTeam", b["awayTeam"]["abbrev"])):
                st = (b.get("playerByGameStats") or {}).get(side) or {}
                for grp in ("forwards", "defense"):
                    for p in st.get(grp, []):
                        players.append({"id": p["playerId"], "name": p["name"]["default"], "team": team,
                                        "g": p.get("goals", 0), "a": p.get("assists", 0)})
            games.append({"id": gid, "date": b["gameDate"], "home": b["homeTeam"]["abbrev"],
                          "away": b["awayTeam"]["abbrev"], "hs": b["homeTeam"].get("score", 0),
                          "as": b["awayTeam"].get("score", 0), "players": players})
        games.sort(key=lambda g: (g["date"], g["id"]))
        return games


ADAPTERS = [NHLAdapter]  # AHL, NL, DEL, Liiga, KHL : à ajouter


# --------------------------------------------------------------------------- #
# Moteur de séries
# --------------------------------------------------------------------------- #
def realistic(k: int, n: int, base: float, prior: int) -> float:
    """Régression vers la moyenne de saison : (k + prior*base) / (n + prior)."""
    return (k + prior * base) / (n + prior)


def scan_series(outcomes: list, venue_flags: list, opp_list: list, today_venue: str, today_opp: str,
                cfg: dict, league_base: float) -> list:
    """outcomes : liste chronologique de 0/1. Retourne les séries >= seuil.
    La moyenne de référence = taux de saison du sujet, lui-même ramené vers la moyenne de la ligue."""
    n_all = len(outcomes)
    if n_all == 0:
        return []
    base = realistic(sum(outcomes), n_all, league_base, cfg["prior_games"])
    cands = []
    for w in cfg["windows"]:
        if n_all >= w:
            cands.append((f"{w} derniers matchs", outcomes[-w:]))
    cands.append(("saison", outcomes))
    ven = [o for o, v in zip(outcomes, venue_flags) if v == today_venue]
    cands.append(("saison à domicile" if today_venue == "H" else "saison à l'extérieur", ven))
    ven_last = ven[-10:]
    if len(ven) > 10:
        cands.append(("10 derniers " + ("à domicile" if today_venue == "H" else "à l'extérieur"), ven_last))
    h2h = [o for o, op in zip(outcomes, opp_list) if op == today_opp]
    cands.append((f"contre {today_opp} cette saison", h2h))
    # série en cours (consécutive)
    streak = 0
    for o in reversed(outcomes):
        if o:
            streak += 1
        else:
            break
    out, seen = [], set()
    for name, seq in cands:
        n = len(seq)
        k = sum(seq)
        if n < cfg["min_n"] or k / n < cfg["threshold"]:
            continue
        key = (k, n)
        if key in seen:
            continue
        seen.add(key)
        out.append({"window": name, "k": k, "n": n, "rate": k / n,
                    "real": realistic(k, n, base, cfg["prior_games"]), "season": sum(outcomes) / n_all, "streak": streak})
    return out


def analyse(adapter, day: dt.date, cfg: dict):
    fixtures = adapter.fixtures(day)
    if not fixtures:
        return [], {"games": 0, "patterns_tested": 0}
    hist = adapter.history(day)
    team_games = defaultdict(list)
    for g in hist:
        team_games[g["home"]].append(g)
        team_games[g["away"]].append(g)
    # taux moyens de la ligue par marché (référence de la régression vers la moyenne)
    rows = [p for g in hist for p in g["players"]]
    lb = {"Vainqueur": 0.5,
          "Buteur": sum(p["g"] >= 1 for p in rows) / max(1, len(rows)),
          "Passeur": sum(p["a"] >= 1 for p in rows) / max(1, len(rows)),
          "Point": sum(p["g"] + p["a"] >= 1 for p in rows) / max(1, len(rows))}
    findings, tested = [], 0
    for fx in fixtures:
        for team, opp, venue in ((fx["home"], fx["away"], "H"), (fx["away"], fx["home"], "A")):
            tg = team_games.get(team, [])
            if not tg:
                continue
            # ---- vainqueur
            wins = [1 if ((g["hs"] > g["as"]) == (g["home"] == team)) else 0 for g in tg]
            vflags = ["H" if g["home"] == team else "A" for g in tg]
            opps = [g["away"] if g["home"] == team else g["home"] for g in tg]
            tested += len(cfg["windows"]) + 4
            for s in scan_series(wins, vflags, opps, venue, opp, cfg, lb["Vainqueur"]):
                findings.append({"league": adapter.label, "fixture": fx, "subject": team, "market": "Vainqueur",
                                 "detail": f"{team} gagne", **s})
            # ---- joueurs : ceux qui ont joué le dernier match de l'équipe (proxy de l'alignement)
            last = tg[-1]
            roster = {p["id"]: p["name"] for p in last["players"] if p["team"] == team}
            for pid, pname in roster.items():
                seq = []  # (g, a, venue, opp) pour les matchs joués par le joueur
                for g in tg:
                    for p in g["players"]:
                        if p["id"] == pid and p["team"] == team:
                            seq.append((p["g"], p["a"], "H" if g["home"] == team else "A",
                                        g["away"] if g["home"] == team else g["home"]))
                            break
                if len(seq) < cfg["min_n"]:
                    continue
                vf = [x[2] for x in seq]
                op = [x[3] for x in seq]
                for market, fn, verb in (("Buteur", lambda x: x[0] >= 1, "marque"),
                                         ("Passeur", lambda x: x[1] >= 1, "fait au moins 1 passe"),
                                         ("Point", lambda x: x[0] + x[1] >= 1, "fait au moins 1 point")):
                    oc = [1 if fn(x) else 0 for x in seq]
                    tested += len(cfg["windows"]) + 4
                    for s in scan_series(oc, vf, op, venue, opp, cfg, lb[market]):
                        findings.append({"league": adapter.label, "fixture": fx, "subject": pname, "team": team,
                                         "market": market, "detail": f"{pname} ({team}) {verb}", **s})
    # une ligne par sujet/marché : on garde la fenêtre la plus solide (plus grand n, puis taux)
    best = {}
    for f in findings:
        key = (f["fixture"]["id"], f["subject"], f["market"])
        if key not in best or (f["real"], f["n"]) > (best[key]["real"], best[key]["n"]):
            others = best.get(key, {}).get("all", [])
            best[key] = {**f, "all": others}
        best[key]["all"].append(f"{f['k']}/{f['n']} ({f['window']})")
    res = sorted(best.values(), key=lambda f: -f["real"])
    return res, {"games": len(fixtures), "patterns_tested": tested, "history": len(hist)}


# --------------------------------------------------------------------------- #
# Rapport
# --------------------------------------------------------------------------- #
def fmt_time(iso: str, tzh: int) -> str:
    try:
        t = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return t.astimezone(dt.timezone(dt.timedelta(hours=tzh))).strftime("%H:%M")
    except ValueError:
        return ""


def render(all_res: list, stats: dict, day: dt.date, cfg: dict) -> str:
    e = html.escape
    rows = ""
    for f in all_res:
        fx = f["fixture"]
        cls = "hi" if f["real"] >= 0.8 else ("mid" if f["real"] >= 0.6 else "lo")
        rows += (f"<tr><td>{e(f['league'])}</td><td>{fmt_time(fx['time_utc'], cfg['tz_offset_hours'])}</td>"
                 f"<td>{e(fx['home'])} – {e(fx['away'])}</td><td>{e(f['market'])}</td><td><b>{e(f['detail'])}</b></td>"
                 f"<td>{f['k']}/{f['n']} ({e(f['window'])})</td><td>{f['rate']*100:.0f} %</td>"
                 f"<td>{f['season']*100:.0f} %</td><td class='{cls}'>{f['real']*100:.0f} %</td>"
                 f"<td>{f['streak']}</td><td><small>{e(' · '.join(dict.fromkeys(f['all'])))}</small></td></tr>")
    if not rows:
        rows = "<tr><td colspan='11'>Aucune série au-dessus du seuil aujourd'hui.</td></tr>"
    st = "".join(f"<li>{e(k)} : {v['games']} matchs aujourd'hui, {v.get('history', 0)} matchs de saison analysés, "
                 f"{v['patterns_tested']} séries testées, {v.get('found', 0)} retenues"
                 + (f" — erreur : {e(v['error'])}" if v.get("error") else "") + "</li>" for k, v in stats.items())
    return f"""<!DOCTYPE html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Séries sport – {day}</title>
<style>body{{font-family:system-ui,sans-serif;margin:24px;background:#fafafa;color:#1d1d1f}}
table{{border-collapse:collapse;width:100%;background:#fff}}th,td{{border-bottom:1px solid #e5e5e5;padding:6px 8px;
text-align:left;font-size:14px;vertical-align:top}}th{{background:#f0f0f3}}.hi{{color:#0a7d32;font-weight:700}}
.mid{{color:#b26b00;font-weight:700}}.lo{{color:#b00020;font-weight:700}}small{{color:#666}}
.box{{background:#fff3cd;padding:10px 14px;border-radius:6px;font-size:14px}}</style></head><body>
<h1>Séries ≥ {cfg['threshold']*100:.0f} % – {day.strftime('%d.%m.%Y')}</h1>
<p class="box"><b>Comment lire :</b> « Série » = ce qui s'est passé (ex. 9/10). « Saison » = taux sur toute la saison.
« Proba réaliste » = la série ramenée vers la moyenne de saison (prior de {cfg['prior_games']} matchs) : c'est
l'estimation la plus honnête pour le match du jour (elle tient compte de la saison du joueur ou de l'équipe, elle-même ramenée vers la moyenne de la ligue). Plus on teste de séries, plus certaines atteignent 90 % par pur hasard :
une série courte (5/5) pèse peu.</p>
<table><tr><th>Ligue</th><th>Heure</th><th>Match</th><th>Marché</th><th>Prédiction</th><th>Série</th><th>Taux</th>
<th>Saison</th><th>Proba réaliste</th><th>Série en cours</th><th>Autres fenêtres ≥ seuil</th></tr>{rows}</table>
<h3>Couverture</h3><ul>{st}</ul>
<p><small>Données : API publique NHL (hockey), API publique ESPN non officielle (football, NBA). Alignements non confirmés : un joueur blessé ou laissé de côté peut apparaître.
Vérifie avant de jouer. Aucune série passée ne garantit le résultat.</small></p></body></html>"""


# --------------------------------------------------------------------------- #
# Telegram
# --------------------------------------------------------------------------- #
def telegram_summary(all_res: list, stats: dict, day: dt.date, cfg: dict, per_league: int = 5) -> list:
    """Résumé Telegram : les meilleures séries de chaque ligue (sinon une ligue chargée noie les autres).
    Retourne une liste de messages de moins de 4000 caractères."""
    lines = [f"📊 Séries ≥ {cfg['threshold']*100:.0f} % – {day.strftime('%d.%m.%Y')}"]
    if not all_res:
        lines.append("Aucune série au-dessus du seuil aujourd'hui.")
    by_league = defaultdict(list)
    for f in all_res:
        by_league[f["league"]].append(f)
    for league, fs in by_league.items():
        lines.append(f"\n━━ {league} ({len(fs)} séries) ━━")
        for f in fs[:per_league]:
            fx = f["fixture"]
            lines.append(f"• {f['detail']}\n  {fx['home']}–{fx['away']} {fmt_time(fx['time_utc'], cfg['tz_offset_hours'])} | "
                         f"série {f['k']}/{f['n']} ({f['window']}) | saison {f['season']*100:.0f} % | "
                         f"réaliste {f['real']*100:.0f} %")
        if len(fs) > per_league:
            lines.append(f"  … et {len(fs) - per_league} autres dans le rapport joint.")
    cov = ", ".join(f"{k} {v['games']} matchs" + (" (erreur)" if v.get("error") else "")
                    for k, v in stats.items() if v.get("games") or v.get("error"))
    lines.append(f"\nCouverture : {cov or 'aucun match aujourd hui'}")
    lines.append("Proba réaliste = série corrigée par la saison. Aucune série ne garantit le résultat.")
    msgs, cur = [], ""
    for ln in lines:
        if len(cur) + len(ln) + 1 > 3900:
            msgs.append(cur)
            cur = ""
        cur += ln + "\n"
    return msgs + [cur]


def telegram_send(token: str, chat_id: str, texts: list, file_path: Path):
    base = f"https://api.telegram.org/bot{token}"
    for text in texts:
        data = urllib.parse.urlencode({"chat_id": chat_id, "text": text, "disable_web_page_preview": "true"}).encode()
        urllib.request.urlopen(urllib.request.Request(f"{base}/sendMessage", data=data), timeout=30).read()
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
    args = ap.parse_args()
    cfg = dict(CFG)
    if Path(args.config).exists():
        cfg.update(json.loads(Path(args.config).read_text(encoding="utf-8")))
    # Les matchs NHL de "ce soir" en Europe ont lieu à la date américaine du jour
    day = dt.date.fromisoformat(args.date) if args.date else dt.date.today()
    all_res, stats = [], {}
    adapters = [A() for A in ADAPTERS]
    try:  # football + NBA (fichier séparé)
        from sports_espn import sport_adapters
        adapters += sport_adapters()
    except Exception as ex:
        stats["Football/NBA"] = {"games": 0, "patterns_tested": 0, "error": f"module : {ex}"}
    for ad in adapters:
        try:
            # un adaptateur peut fournir son propre moteur (marchés propres à son sport)
            res, st = ad.analyse(day, cfg) if hasattr(ad, "analyse") else analyse(ad, day, cfg)
            st["found"] = len(res)
        except Exception as ex:
            res, st = [], {"games": 0, "patterns_tested": 0, "error": str(ex)}
        all_res += res
        stats[ad.label] = st
    all_res.sort(key=lambda f: -f["real"])
    REPORTS.mkdir(parents=True, exist_ok=True)
    out = REPORTS / f"series_{day.isoformat()}.html"
    out.write_text(render(all_res, stats, day, cfg), encoding="utf-8")
    print(f"Rapport : {out}")
    tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
    chat = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if tok and chat:
        telegram_send(tok, chat, telegram_summary(all_res, stats, day, cfg), out)
        print("Envoyé sur Telegram.")
    else:
        print(f"Telegram non configuré : TELEGRAM_TOKEN {'présent' if tok else 'ABSENT'}, "
              f"TELEGRAM_CHAT_ID {'présent' if chat else 'ABSENT'}")
    for k, v in stats.items():
        print(f"  [{k}] matchs du jour {v['games']}, historique {v.get('history', 0)}, testées {v['patterns_tested']}, "
              f"retenues {v.get('found', 0)}" + (f", ERREUR {v['error']}" if v.get("error") else ""))
    for f in all_res[:40]:
        print(f"  {f['league']} | {f['fixture']['home']}-{f['fixture']['away']} | {f['market']:9} | {f['detail']} | "
              f"{f['k']}/{f['n']} {f['window']} | saison {f['season']*100:.0f}% | réaliste {f['real']*100:.0f}%")
    return out


if __name__ == "__main__":
    main()
