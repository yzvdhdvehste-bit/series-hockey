"""Rapport quotidien « Paris pour le goat » : un seul fichier HTML, envoyé sur Telegram à midi.

- Aujourd'hui : bilan, pari vedette, les paris du jour par sport ; chaque match ouvre sa fiche
  (proba du modèle face à la cote, forme, domicile/extérieur, face-à-face, gardiens, joueurs clés,
  blessés, fatigue, arguments pour et contre).
- Bilan : réussite, courbe, gagnés/perdus Total › Sport › Ligue et par type de pari (filtre par sport).
- Historique : jour par jour, chaque pari avec son résultat et sa fiche.

Aucun script : l'aperçu Telegram sur iPhone n'exécute pas le JavaScript. Navigation par ancres
(:target), animations en CSS seul. Tout est pré-calculé ici.

Lancer seul (aperçu local) :  python rapport_or.py [--date AAAA-MM-JJ] [--sortie fichier.html]
Envoi de test sur Telegram :   python rapport_or.py --telegram   (ne modifie pas le suivi)
"""
from __future__ import annotations

import tirs_joueurs
import argparse
import datetime as dt
import html
import json
import math
import os
from collections import defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
PARIS = HERE / "suivi" / "paris"
HIST = HERE / "suivi" / "historique.json"
CSS = HERE / "rapport_or.css"
TZ = ZoneInfo("Europe/Paris")
SP = {"Hockey": "🏒", "Foot": "⚽", "Basket": "🏀", "Tennis": "🎾", "Live": "⚡"}
LIVE = HERE / "suivi" / "live" / "alertes.json"
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre",
        "novembre", "décembre"]
MOIS_C = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
HIST_JOURS_FICHES = 10  # fiches gardées pour les paris passés (taille du fichier)


# --------------------------------------------------------------------------- #
# Petits outils
# --------------------------------------------------------------------------- #
def e(s) -> str:
    return html.escape("" if s is None else str(s), quote=True)


def vir(x, n=2) -> str:
    return "–" if x is None else f"{x:.{n}f}".replace(".", ",")


def pc(x, n=0, signe=False) -> str:
    if x is None:
        return "–"
    s = f"{x * 100:+.{n}f}" if signe else f"{x * 100:.{n}f}"
    return s.replace(".", ",") + "\u00a0%"


def d_long(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{JOURS[d.weekday()]} {d.day} {MOIS[d.month - 1]}"


def d_court(iso: str) -> str:
    d = dt.date.fromisoformat(iso[:10])
    return f"{d.day} {MOIS_C[d.month - 1]}"


def _t(p: dict):
    try:
        return dt.datetime.fromisoformat(str(p.get("time_utc") or "").replace("Z", "+00:00")).astimezone(TZ)
    except ValueError:
        return None


def heure(p: dict) -> str:
    t = _t(p)
    return t.strftime("%H:%M") if t else ""


def jour_match(p: dict) -> str:
    t = _t(p)
    return f"{JOURS[t.weekday()]} {t.day} {MOIS[t.month - 1]}" if t else ""


def cote(p: dict):
    return p.get("cote_winamax") or p.get("cote_repere") or p.get("cote") or None


def statut(p: dict) -> str:
    """conseil / si_cote / info ; les paris d'avant le 24/12/2026 n'ont pas de statut : tous conseillés."""
    return p.get("statut_conseil") or "conseil"


def estimee(p: dict) -> bool:
    return p.get("cote_source") == "estimée" or (not p.get("cote_winamax") and bool(p.get("cote")))


def score(p: dict) -> float:
    return p.get("real", 0) - 0.03 * len(p.get("contre") or [])


def agg(rows: list) -> dict:
    j = [r for r in rows if r.get("statut") in ("gagné", "perdu")]
    w = sum(r["statut"] == "gagné" for r in j)
    pr = sum(r.get("profit") or 0 for r in j)
    mises = sum(float(r.get("mise") or 1.0) for r in j)
    n = len(j)
    return {"n": n, "w": w, "l": n - w, "hit": w / n if n else None, "roi": pr / mises if mises else None, "profit": pr}


def grp(rows, key) -> dict:
    g = defaultdict(list)
    for r in rows:
        g[key(r)].append(r)
    return g


def serie(rows) -> tuple[int, str | None]:
    j = sorted((r for r in rows if r.get("statut") in ("gagné", "perdu")),
               key=lambda r: (r.get("date", ""), r.get("time_utc") or ""))
    n, t = 0, None
    for r in reversed(j):
        t = t or r["statut"]
        if r["statut"] != t:
            break
        n += 1
    return n, t


def cle_match(p: dict) -> str:
    return f"{p.get('league')}|{p.get('fixture_id')}"


# --------------------------------------------------------------------------- #
# Composants
# --------------------------------------------------------------------------- #
def anneau_grand(v, sous="réussite") -> str:
    r, s = 48, 112
    c = 2 * math.pi * r
    v = max(0.0, min(1.0, v or 0))
    return (f'<div class="anneau"><svg viewBox="0 0 {s} {s}"><circle cx="56" cy="56" r="{r}" fill="none" '
            f'stroke="rgba(212,175,55,.12)" stroke-width="7"/><circle class="val" cx="56" cy="56" r="{r}" fill="none" '
            f'stroke-width="7" stroke-dasharray="{c:.1f}" style="--c:{c:.1f};stroke-dashoffset:{c * (1 - v):.1f}"/></svg>'
            f'<div class="cent"><div><b class="num cpt" style="--n:{round(v * 100)}"></b><b> %</b>'
            f'<span>{e(sous)}</span></div></div></div>')


def anneau_mini(v, i=0) -> str:
    r = 26
    c = 2 * math.pi * r
    v = max(0.0, min(1.0, v or 0))
    return (f'<div class="mini" style="--i:{i}"><svg viewBox="0 0 62 62"><circle cx="31" cy="31" r="{r}" fill="none" '
            f'stroke="rgba(212,175,55,.12)" stroke-width="5"/><circle class="val" cx="31" cy="31" r="{r}" fill="none" '
            f'stroke-width="5" stroke-dasharray="{c:.1f}" style="--c:{c:.1f};stroke-dashoffset:{c * (1 - v):.1f}"/></svg>'
            f'<b class="num">{round(v * 100)}%</b></div>')


def puces(p: dict) -> str:
    c = cote(p)
    ev = p["real"] * c - 1 if c else None
    h = f'<span class="puce c num">{"@ " + vir(c) if c else "cote ?"}</span>'
    if p.get("retire"):
        h += '<span class="puce n">❌ retiré avant le match</span>'
    if p.get("etiquette"):
        h += f'<span class="puce">{e(tirs_joueurs.TITRES[p["etiquette"]])}</span>'
    if statut(p) == "si_cote":
        h += '<span class="puce">' + ("repère Unibet" if p.get("cote_repere") else "cote inconnue") + "</span>"
    if statut(p) in ("conseil", "si_cote") and p.get("cote_mini"):
        h += f'<span class="puce c num">joue à {vir(p["cote_mini"])} ou plus</span>'
    if c and estimee(p):
        h += '<span class="puce">estimée</span>'
    if ev is not None:
        h += f'<span class="puce {"p" if ev >= 0 else "n"} num">value {pc(ev, 1, True)}</span>'
    if p.get("mise") and p.get("partie", "safe") == "safe":
        h += f'<span class="puce">mise {vir(p["mise"], 1)} u</span>'
    np_, nc = len(p.get("pour") or []), len(p.get("contre") or [])
    if np_:
        h += f'<span class="puce">✦ {np_} pour</span>'
    if nc:
        h += f'<span class="puce w">⚠ {nc} contre</span>'
    return h


def tete(jour: str) -> str:
    return (f'<header class="tete rev"><div class="logo"><div class="mono"><svg viewBox="0 0 24 24"><path d="M18.5 8.2A7.5 7.5 0 1 0 19.5 13H13" '
            f'fill="none" stroke="url(#gOr)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg></div>'
            f'<div class="marque or">Paris pour le goat</div></div><div class="date"><b>Rapport du</b>{e(d_court(jour))}</div></header>')


ICONES_NAV = {
    "accueil": ("Aujourd'hui", '<path d="M12 3l2.6 5.6 6.1.7-4.5 4.2 1.2 6L12 16.6 6.6 19.5l1.2-6L3.3 9.3l6.1-.7z"/>'),
    "bilan": ("Bilan", '<path d="M3 20h18M6 16l4-5 3 3 6-8"/>'),
    "historique": ("Historique", '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/>'),
}


def nav(actif: str | None) -> str:
    ordre = list(ICONES_NAV)
    k = ordre.index(actif) if actif in ordre else -1
    cur = (f'<span class="curseur" style="transform:translateX({k * 100}%);--de:{(k - 1) * 100 if k > 0 else 0}%"></span>'
           if k >= 0 else "")
    liens = "".join(f'<a href="#{v}" class="{"on" if v == actif else ""}"><svg viewBox="0 0 24 24">{ic}</svg>{e(nom)}</a>'
                    for v, (nom, ic) in ICONES_NAV.items())
    return f'<nav class="barre-nav">{cur}{liens}</nav>'


def section_titre(titre_html: str, cnt: str = "", i: int = 0) -> str:
    return (f'<div class="section rev" style="--i:{i}"><h2>{titre_html}</h2><span class="ligne"></span>'
            + (f'<span class="cnt">{e(cnt)}</span>' if cnt else "") + "</div>")


def heros(rows) -> str:
    a = agg(rows)
    n, t = serie(rows)
    ic = "✅" if t == "gagné" else ("❌" if t == "perdu" else "")
    return (f'<div class="carte or-bord lux rev heros" style="--i:2">{anneau_grand(a["hit"])}<div class="kpis">'
            f'<div class="kpi"><small>Gagnés</small><b class="pos num cpt" style="--n:{a["w"]}"></b></div>'
            f'<div class="kpi"><small>Perdus</small><b class="neg num cpt" style="--n:{a["l"]}"></b></div>'
            f'<div class="kpi"><small>Bénéfice</small><b class="{"pos" if (a["roi"] or 0) >= 0 else "neg"} num">{pc(a["roi"], 1, True)}</b></div>'
            f'<div class="kpi"><small>Série en cours</small><b class="num">{n} {ic}</b></div></div></div>')


def jauges(p: dict) -> str:
    c = cote(p)
    h = (f'<div class="jauge"><div class="l"><span>Proba du modèle</span><b class="num">{pc(p["real"])}</b></div>'
         f'<div class="barre"><i style="width:{p["real"] * 100:.1f}%"></i></div></div>')
    if c:
        imp = 1 / c
        h += (f'<div class="jauge"><div class="l"><span>Proba donnée par la cote {vir(c)}'
              f'{" (estimée)" if estimee(p) else ""}</span><b class="num">{pc(imp)}</b></div>'
              f'<div class="barre gris"><i style="width:{min(100, imp * 100):.1f}%"></i></div></div>')
    return h


# --------------------------------------------------------------------------- #
# Vues
# --------------------------------------------------------------------------- #
def carte_pari(p: dict, ancre: str, i: int) -> str:
    return (f'<a class="carte tap rev pc" style="--i:{i}" href="#{ancre}"><div>'
            f'<div class="meta">{SP.get(p.get("sport"), "•")} {e(p.get("league"))} · {e(heure(p))}</div>'
            f'<div class="mt">{e(p.get("home"))} <span class="or">vs</span> {e(p.get("away"))}</div>'
            f'<div class="pr">{e(p.get("detail"))}</div><div class="puces">{puces(p)}</div></div>'
            f'<div style="display:flex;align-items:center">{anneau_mini(p["real"], i)}<span class="fleche">›</span></div></a>')


def v_accueil(jour: str, paris: list, hist: list, ancres: dict, genere: str, montante: list | None = None) -> str:
    h = tete(jour)
    G = grp(paris, lambda p: "safe" if p.get("partie", "safe") == "safe" else "tirs" if p.get("etiquette") else "info" if statut(p) == "info" else "fun" if p.get("fun") else "large")
    n = len(G.get("safe", []))
    h += (f'<h1 class="titre rev" style="--i:1">Les paris <span class="or">du jour</span></h1><p class="sous rev" style="--i:2">'
          + (f"{n} pari{'s' if n > 1 else ''} safe, matchs de 8 h à 8 h le lendemain. Touche un match pour sa fiche complète."
             if n else "Rien d'assez bon pour le safe aujourd'hui : aucune cote connue ne paie plus que ce que les chances justifient. Ne rien jouer est aussi une bonne décision.") + "</p>")
    if hist:
        h += heros(hist)
    if montante:
        h += section_titre('La <span class="or">montante</span>', i=2)
        h += '<div class="carte or-bord rev" style="--i:3">' + "".join(
            f'<div class="pr" style="margin:4px 0">{e(x)}</div>' for x in montante) + "</div>"
    i = 3
    if n:
        top = max(G["safe"], key=score)
        h += section_titre('Le pari <span class="or">vedette</span>', i=i)
        h += (f'<a class="carte or-bord lux tap rev vedette" style="--i:4" href="#{ancres[cle_match(top)]}">'
              f'<span class="etiq">★ Plus solide du jour</span><div class="affiche">{e(top["home"])} <span class="or">×</span> '
              f'{e(top["away"])}</div><div class="pari">{e(top["detail"])}</div>{jauges(top)}<div class="puces">{puces(top)}</div></a>')
        i += 2
    for st, titre, sous in (("safe", "Safe", "Ce qu'on joue vraiment."),
                            ("tirs", 'Tirs <span class="or">cadrés</span>', "Joueurs NHL, cotes bet365. Chances justes au test, avantage sur la cote pas encore prouvé."),
                            ("large", 'Tous les <span class="or">paris</span>', "La meilleure idée de chaque match. L'avantage n'est pas prouvé : ce n'est pas un conseil."),
                            ("fun", 'Paris <span class="or">fun</span>', "Buteurs et gros matchs de joueurs, pour le plaisir."),
                            ("info", 'Pour info, <span class="or">non conseillés</span>', "Ces marchés ont perdu sur les saisons passées, aux vraies cotes.")):
        if not G.get(st):
            continue
        if sous:
            h += section_titre(titre, i=i) + f'<p class="sous rev" style="--i:{i}">{sous}</p>'
        for sp, L in sorted(grp(G[st], lambda p: p.get("sport") or "Autre").items()):
            L = sorted(L, key=score, reverse=True)
            h += section_titre(f'{SP.get(sp, "")} {e(sp)}', f"{len(L)} pari{'s' if len(L) > 1 else ''}", i)
            i += 1
            h += '<div class="pile">' + "".join(carte_pari(p, ancres[cle_match(p)], i + k) for k, p in enumerate(L)) + "</div>"
            i += len(L)
    jours = sorted({r["date"] for r in hist})
    if jours:
        dj = jours[-1]
        R = [r for r in hist if r["date"] == dj]
        b = agg(R)
        h += section_titre('Derniers <span class="or">résultats</span>')
        h += (f'<a class="carte tap rev" href="#historique"><div style="display:flex;justify-content:space-between;align-items:center">'
              f'<div><div style="font:500 18px var(--serif)">{e(d_long(dj))}</div><div class="vide">{len(R)} paris</div></div>'
              f'<div class="num" style="text-align:right"><b class="pos">{b["w"]} ✅</b> · <b class="neg">{b["l"]} ❌</b>'
              f'<div class="{"pos" if (b["roi"] or 0) >= 0 else "neg"}" style="font-size:13px">{pc(b["roi"], 1, True)}</div></div></div></a>')
    return h + pied(genere)


def pied(genere: str) -> str:
    return f'<p class="pied">Généré le {e(genere)} · nouveau rapport chaque jour à 8 h<br>Pariez avec modération.</p>'


def pastilles(f) -> str:
    if not f:
        return '<span class="vide">–</span>'
    return '<div class="forme">' + "".join(f'<span class="pastille {e(x)}" style="--i:{i}">{e(x)}</span>'
                                           for i, x in enumerate(f)) + "</div>"


def bloc(titre: str, ic: str, corps: str) -> str:
    return f'<div class="carte bloc rev"><h3><span class="ic">{ic}</span>{titre}</h3>{corps}</div>'


def bloc_liste(titre, ic, items, cls) -> str:
    if not items:
        return ""
    li = "".join(f'<li style="--i:{i}"><span class="pt">{"✓" if cls == "pour" else "!"}</span><span>{e(x)}</span></li>'
                 for i, x in enumerate(items))
    return bloc(titre, ic, f'<ul class="liste {cls}">{li}</ul>')


def deux(p0, gauche, droite, lg="", ld="") -> str:
    return (f'<div class="deux"><div><div class="q">{e(p0["home"])}{lg}</div>{gauche}</div>'
            f'<div><div class="q">{e(p0["away"])}{ld}</div>{droite}</div></div>')


def v_match(M: list, retour: str) -> str:
    p0 = M[0]
    F: dict = {}
    for p in M:
        F.update(p.get("fiche") or {})
    noms = F.get("noms") or {}
    h = (f'<div class="rev" style="margin-top:4px"><a class="retour-btn" href="#{retour}" style="text-decoration:none">‹ Retour</a></div>'
         f'<div class="affrontement rev" style="--i:1"><div class="lg">{SP.get(p0.get("sport"), "")} {e(p0.get("league"))}</div>'
         f'<div class="equipes"><div class="eq g"><div class="blason">{e(str(p0["home"])[:4])}</div><b>{e(noms.get("home") or p0["home"])}</b>'
         f'<small>Domicile</small></div><div class="vs or">vs</div><div class="eq d"><div class="blason">{e(str(p0["away"])[:4])}</div>'
         f'<b>{e(noms.get("away") or p0["away"])}</b><small>Extérieur</small></div></div>'
         f'<span class="heure">{e(jour_match(p0))} · {e(heure(p0))}</span>'
         + (f'<div style="margin-top:10px;font:500 22px var(--serif)">Score final <span class="or">{e(p0["score"])}</span></div>'
            if p0.get("score") else "") + '</div><div class="pile">')
    for i, p in enumerate(M):
        c = cote(p)
        st = p.get("statut")
        badge = ""
        if st:
            badge = (f'<span class="puce {"p" if st == "gagné" else "n"}">'
                     f'{"✅ gagné" if st == "gagné" else ("❌ perdu" if st == "perdu" else e(st))}</span>')
        ecart = ""
        if c:
            imp, ev = 1 / c, p["real"] * c - 1
            ecart = (f'<p class="ecart">Le modèle voit <b class="pos">{pc(p["real"] - imp)} de plus</b> que la cote : '
                     f'pari bien payé (value {pc(ev, 1, True)}).</p>' if ev >= 0 else
                     f'<p class="ecart">La cote est plus confiante que le modèle (value {pc(ev, 1, True)}) : cote un peu juste.</p>')
        h += (f'<div class="carte or-bord lux rev" style="--i:{i + 2}"><div style="display:flex;justify-content:space-between;gap:10px;align-items:flex-start">'
              f'<div><div class="meta-f">{e(p.get("market"))}</div><div style="font:500 20px/1.25 var(--serif);margin-top:4px">{e(p.get("detail"))}</div></div>{badge}</div>'
              f'{jauges(p)}{ecart}{clv(p)}<div class="puces">{puces(p)}'
              + (f'<span class="puce">{e(p["serie"])}</span>' if p.get("serie") else "") + "</div></div>")
    if F.get("attendu"):
        x, y = F["attendu"][:2]
        h += bloc("Score attendu par le modèle", "◎",
                  f'<div class="attendu"><div class="h num" style="flex:{max(x, .3)}">{e(p0["home"])} {vir(x, 1)}</div>'
                  f'<div class="a num" style="flex:{max(y, .3)}">{vir(y, 1)} {e(p0["away"])}</div></div>'
                  f'<p class="vide" style="margin:8px 0 0">en {e(F.get("unite") or "buts")}, défense adverse et lieu du match compris</p>')
    fo = F.get("forme") or {}
    if fo.get("home") or fo.get("away"):
        h += bloc("Forme (5 derniers matchs)", "↗", deux(p0, pastilles(fo.get("home")), pastilles(fo.get("away"))))
    li = F.get("lieu") or {}
    if li.get("home") or li.get("away"):
        big = lambda s: f'<b class="num" style="font:500 20px var(--serif)">{e(s or "–")}</b>'  # noqa: E731
        h += bloc("Domicile / extérieur", "⌂", deux(p0, big(li.get("home")), big(li.get("away")), " à domicile", " à l'extérieur"))
    if F.get("h2h"):
        rows = "".join(f'<tr><td class="vide">{e(d_court(m["date"]) if m.get("date") else "")}</td><td>{e(m.get("home"))} – {e(m.get("away"))}</td>'
                       f'<td class="r num"><b>{e(m.get("score"))}</b></td></tr>' for m in F["h2h"])
        h += bloc("Face-à-face", "⚔", f'<table class="tab"><tbody>{rows}</tbody></table>')
    ga = F.get("gardiens") or {}
    if ga.get("home") or ga.get("away"):
        h += bloc("Gardiens", "⛨", deux(p0, e(ga.get("home") or "–"), e(ga.get("away") or "–")))
    jo = F.get("joueurs") or {}
    if jo.get("home") or jo.get("away"):
        def rows(side):
            return "".join(f'<tr><td>{e(j.get("nom"))} <span class="vide">{e(p0[side])}</span></td><td class="r num">{e(j.get("g5", "–"))}</td>'
                           f'<td class="r num">{e(j.get("a5", "–"))}</td><td class="r num vide">{e(j.get("g", "–"))}/{e(j.get("a", "–"))}</td></tr>'
                           for j in jo.get(side) or [])
        h += bloc("Joueurs clés", "★", '<table class="tab"><thead><tr><th>Joueur</th><th class="r">Buts 5 der.</th>'
                  f'<th class="r">Passes 5 der.</th><th class="r">Saison B/P</th></tr></thead><tbody>{rows("home")}{rows("away")}</tbody></table>')
    ab = F.get("absents") or {}
    if ab.get("home") or ab.get("away"):
        col = lambda L: "<br>".join(e(x) for x in L) if L else '<span class="vide">aucun</span>'  # noqa: E731
        h += bloc("Blessés et absents", "✚", deux(p0, col(ab.get("home")), col(ab.get("away"))))
    fa = F.get("fatigue") or {}
    if fa.get("home") or fa.get("away"):
        qui = " et ".join(e(p0[s]) for s in ("home", "away") if fa.get(s))
        h += bloc("Fatigue", "☾", f'<p style="margin:0">{qui} joue son 2e match en 2 soirs.</p>')
    pour = list(dict.fromkeys(x for p in M for x in (p.get("pour") or [])))
    contre = list(dict.fromkeys(x for p in M for x in (p.get("contre") or [])))
    h += bloc_liste("Arguments pour", "✦", pour, "pour") + bloc_liste("Ce qui joue contre", "⚠", contre, "contre")
    if not pour and not contre and not F:
        h += ('<div class="carte rev"><p class="vide" style="margin:0">Analyse détaillée indisponible pour ce match '
              "(pari enregistré avant le nouveau modèle).</p></div>")
    return h + "</div>"


def clv(p: dict) -> str:
    if p.get("cote_cloture") and p.get("clv") is not None:
        return (f'<p class="ecart">Cote à la clôture : <b>{vir(p["cote_cloture"])}</b> · CLV '
                f'<b class="{"pos" if p["clv"] >= 0 else "neg"}">{pc(p["clv"], 1, True)}</b>'
                f'{" : tu as pris une meilleure cote que le marché final." if p["clv"] >= 0 else ""}</p>')
    return ""


def courbe(rows) -> str:
    jours = sorted({r["date"] for r in rows})
    w = n = 0
    pts = []
    for d in jours:
        a = agg([r for r in rows if r["date"] == d])
        w += a["w"]
        n += a["n"]
        if n:
            pts.append((d, w / n))
    if not pts:
        return '<p class="vide">Pas encore de paris réglés.</p>'
    W, H, px, py = 340, 170, 30, 14
    X = lambda i: px + ((W - px * 2) / 2 if len(pts) == 1 else i * (W - px - 8) / (len(pts) - 1))  # noqa: E731
    Y = lambda v: py + (1 - v) * (H - py * 2)  # noqa: E731
    xy = [(X(i), Y(v)) for i, (_, v) in enumerate(pts)]
    lin = " ".join(f'{"L" if i else "M"}{x:.1f},{y:.1f}' for i, (x, y) in enumerate(xy))
    L = sum(math.dist(xy[i], xy[i + 1]) for i in range(len(xy) - 1)) + 1
    air = lin + f" L{xy[-1][0]:.1f},{H - py} L{xy[0][0]:.1f},{H - py} Z"
    g = "".join(f'<line class="grille" x1="{px}" x2="{W - 4}" y1="{Y(v):.1f}" y2="{Y(v):.1f}"/><text x="0" y="{Y(v) + 3:.1f}">{int(v * 100)}%</text>'
                for v in (0, .25, .5, .75, 1))
    pts_svg = "".join(f'<circle class="pt" cx="{x:.1f}" cy="{y:.1f}" r="3.5" style="opacity:0;animation:pop .4s var(--spring) forwards;'
                      f'animation-delay:{.5 + i * .12:.2f}s"/>' for i, (x, y) in enumerate(xy))
    lab = [0, len(pts) - 1] if len(pts) > 1 else [0]
    labs = "".join(f'<text x="{xy[i][0]:.1f}" y="{H + 12}" text-anchor="{"end" if i else "start"}">{e(d_court(pts[i][0]))}</text>' for i in lab)
    fin = f'<text x="{xy[-1][0]:.1f}" y="{xy[-1][1] - 9:.1f}" text-anchor="end" style="fill:var(--gold2);font-size:12px;font-weight:700;opacity:0;animation:monte .5s 2s forwards">{pc(pts[-1][1])}</text>'
    return (f'<svg viewBox="0 0 {W} {H + 16}">{g}<line class="ref" x1="{px}" x2="{W - 4}" y1="{Y(.65):.1f}" y2="{Y(.65):.1f}"/>'
            f'<path class="air" d="{air}" style="opacity:0;animation:monte 1s 1.2s forwards"/>'
            f'<path class="tr" d="{lin}" style="--L:{L:.0f}"/>{pts_svg}{fin}{labs}</svg>')


def ligne_arbre(nom_html, rows, cls, i) -> str:
    a = agg(rows)
    return (f'<div class="nv {cls} rev" style="--i:{i}"><span class="nm">{nom_html}</span><span class="wl num"><b class="pos">{a["w"]}</b> ✅ · '
            f'<b class="neg">{a["l"]}</b> ❌ · {pc(a["hit"])} <span class="{"pos" if (a["roi"] or 0) >= 0 else "neg"}">{pc(a["roi"], 1, True)}</span></span>'
            f'<div class="br"><i style="width:{(a["hit"] or 0) * 100:.1f}%;--i:{i}"></i></div></div>')


def v_bilan(jour: str, hist: list, filtre: str, sports: list, genere: str) -> str:
    if filtre == "Tout":
        rows = hist
    elif filtre == "Safe":
        rows = [r for r in hist if r.get("partie") == "safe"]
    elif filtre == "Tous les paris":
        rows = [r for r in hist if not r.get("live")]
    elif filtre == "Live":
        rows = [r for r in hist if r.get("live")]
    else:
        rows = [r for r in hist if r.get("sport") == filtre]
    a = agg(rows)
    h = tete(jour) + ('<h1 class="titre rev" style="--i:1">Le <span class="or">bilan</span></h1>'
                      '<p class="sous rev" style="--i:2">Bénéfice en % des mises (0,5 à 2 unités par pari, 1 pour les anciens), à la cote Winamax ou Betclic du jour ou estimée. Les alertes live (⚡) comptent dans le total : 1 unité, à la cote que tu as donnée, sinon à la cote minimale estimée.</p>')
    h += '<div class="chips-sp rev" style="--i:2">' + "".join(
        f'<a href="#{"bilan" if s == "Tout" else "bilan-" + s.replace(" ", "-")}" class="{"on" if s == filtre else ""}">{SP.get(s, "")} {e(s)}</a>'
        for s in ["Tout"] + sports) + "</div>"
    h += heros(rows).replace("Série en cours", "Unités").replace(
        h_serie(rows), f'<b class="{"pos" if a["profit"] >= 0 else "neg"} num">{"+" if a["profit"] >= 0 else ""}{vir(a["profit"])}</b>')
    h += section_titre('Courbe de <span class="or">réussite</span>')
    h += (f'<div class="carte courbe rev">{courbe(rows)}<div class="legende"><span><b class="or">━</b> réussite cumulée</span>'
          f'<span>┄ seuil 65 %</span></div></div>')
    h += section_titre('Gagnés et <span class="or">perdus</span>') + '<div class="carte arbre rev">'
    i = 0
    h += ligne_arbre("<b>Total</b>", rows, "l0", i)
    for sp, R in sorted(grp(rows, lambda r: r.get("sport")).items()):
        i += 1
        h += ligne_arbre(f'{SP.get(sp, "")} {e(sp)}', R, "l1", i)
        for lg, RL in sorted(grp(R, lambda r: r.get("league")).items(), key=lambda kv: -len(kv[1])):
            i += 1
            h += ligne_arbre(e(lg), RL, "l2", i)
    h += "</div>" + section_titre('Par type de <span class="or">pari</span>') + '<div class="carte arbre rev">'
    for m, R in sorted(grp(rows, lambda r: r.get("market_label") or r.get("market")).items(), key=lambda kv: -len(kv[1])):
        i += 1
        h += ligne_arbre(e(m), R, "l1", i)
    return h + "</div>" + pied(genere)


def h_serie(rows) -> str:
    n, t = serie(rows)
    ic = "✅" if t == "gagné" else ("❌" if t == "perdu" else "")
    return f'<b class="num">{n} {ic}</b>'


def v_histo(jour: str, hist: list, ancres_h: dict, genere: str) -> str:
    h = tete(jour) + ('<h1 class="titre rev" style="--i:1">Jour par <span class="or">jour</span></h1><p class="sous rev" style="--i:2">'
                      'Touche un jour pour voir chaque pari, puis un pari pour sa fiche.</p><div class="carte rev" style="--i:3;padding:4px 14px">')
    J = grp(hist, lambda r: r["date"])
    for k, d in enumerate(sorted(J, reverse=True)):
        R = sorted(J[d], key=lambda r: (r.get("sport") or "", r.get("league") or ""))
        a = agg(R)
        h += (f'<details class="jour"{" open" if k == 0 else ""}><summary><span class="d">{e(d_long(d))}<small>{len(R)} paris · '
              f'{pc(a["hit"])} réussis</small></span><span class="num" style="text-align:right"><b class="pos">{a["w"]}</b> ✅ · '
              f'<b class="neg">{a["l"]}</b> ❌<br><small class="{"pos" if (a["roi"] or 0) >= 0 else "neg"}">{pc(a["roi"], 1, True)}</small></span>'
              f'<span class="chev">›</span></summary><div class="contenu">')
        for r in R:
            st = r.get("statut")
            ic = "✅" if st == "gagné" else ("❌" if st == "perdu" else "↩️")
            pr = r.get("profit") or 0
            anc = ancres_h.get(cle_match(r))
            tag, attr = ("a", f' href="#{anc}"') if anc else ("div", "")
            h += (f'<{tag} class="ligne-pari tap"{attr}><span class="ic">{ic}</span><span class="t">{"⚡ " if r.get("live") else ""}{e(r.get("detail"))}'
                  f'<small>{SP.get(r.get("sport"), "")} {e(r.get("league"))} · {e(r.get("home"))}–{e(r.get("away"))}'
                  f'{" · " + e(r["score"]) if r.get("score") else ""}</small></span><span class="p num {"pos" if pr > 0 else ("neg" if pr < 0 else "")}">'
                  f'@ {vir(r.get("cote"))}<br>{"+" if pr > 0 else ""}{vir(pr)}</span></{tag}>')
        h += "</div></details>"
    if not J:
        h += '<p class="vide">Pas encore d\'historique.</p>'
    return h + "</div>" + pied(genere)


# --------------------------------------------------------------------------- #
# Page complète
# --------------------------------------------------------------------------- #
def charger_paris(jour: dt.date) -> list:
    f = PARIS / f"{jour.isoformat()}.json"
    return json.loads(f.read_text(encoding="utf-8")).get("paris", []) if f.exists() else []


def charger_hist() -> list:
    from suivi import depuis_debut
    return depuis_debut((json.loads(HIST.read_text(encoding="utf-8")) if HIST.exists() else []) + charger_live())


def charger_live() -> list:
    """Alertes live réglées (live.py), au format de l'historique. Celles que Hugo n'a pas jouées (« non ») sont exclues."""
    try:
        A = json.loads(LIVE.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return []
    return [a for a in A if a.get("statut") in ("gagné", "perdu") and a.get("joue") is not False]


def rendre(hist: list, paris: list, today: dt.date, genere: dt.datetime | None = None,
           montante: list | None = None) -> str:
    """Le rapport complet. hist : suivi/historique.json ; paris : les paris du jour (suivi/paris/<jour>.json)."""
    jour = today.isoformat()
    genere = genere or dt.datetime.now(TZ)
    gtxt = f"{genere.day} {MOIS[genere.month - 1]} à {genere.strftime('%H:%M')}"
    # enrichir l'historique avec les fiches enregistrées (pour / contre / fiche) des jours récents
    jours_h = sorted({r["date"] for r in hist})[-HIST_JOURS_FICHES:]
    extra = {}
    for d in jours_h:
        for p in charger_paris(dt.date.fromisoformat(d)):
            extra[p.get("uid")] = p
    hist = [dict({k: v for k, v in extra.get(r.get("uid"), {}).items() if k in ("pour", "contre", "fiche", "mise")}, **r)
            for r in hist]

    sections = []
    # fiches du jour
    ancres = {}
    for k, (cm, M) in enumerate(grp(paris, cle_match).items()):
        ancres[cm] = f"m{k}"
        sections.append(f'<section class="vue" id="m{k}">{v_match(M, "accueil")}{nav(None)}</section>')
    # fiches de l'historique récent
    ancres_h = {}
    recents = [r for r in hist if r["date"] in jours_h and not r.get("live")]
    for k, (cm, M) in enumerate(grp(recents, cle_match).items()):
        ancres_h[cm] = f"h{k}"
        sections.append(f'<section class="vue" id="h{k}">{v_match(M, "historique")}{nav("historique")}</section>')
    sports = ["Safe", "Tous les paris"] + sorted({r.get("sport") for r in hist if r.get("sport")}) + (["Live"] if any(r.get("live") for r in hist) else [])
    sections.append(f'<section class="vue" id="bilan">{v_bilan(jour, hist, "Tout", sports, gtxt)}{nav("bilan")}</section>')
    for s in sports:
        sections.append(f'<section class="vue" id="bilan-{e(s.replace(chr(32), chr(45)))}">{v_bilan(jour, hist, s, sports, gtxt)}{nav("bilan")}</section>')
    sections.append(f'<section class="vue" id="historique">{v_histo(jour, hist, ancres_h, gtxt)}{nav("historique")}</section>')
    sections.append(f'<section class="vue" id="accueil">{v_accueil(jour, paris, hist, ancres, gtxt, montante)}{nav("accueil")}</section>')

    grains = "".join(f'<span class="grain" style="left:{(k * 37) % 100}%;animation-duration:{14 + (k * 7) % 13}s;'
                     f'animation-delay:-{(k * 3.7) % 14:.1f}s;transform:scale({.6 + (k % 4) * .25})"></span>' for k in range(18))
    css = CSS.read_text(encoding="utf-8")
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="robots" content="noindex,nofollow">
<meta name="theme-color" content="#050505">
<meta name="format-detection" content="telephone=no">
<title>Paris pour le goat · paris du {e(d_court(jour))}</title>
<style>{css}</style></head>
<body>
<svg width="0" height="0" style="position:absolute" aria-hidden="true"><defs>
<linearGradient id="gOr" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff3c4"/><stop offset=".4" stop-color="#d4af37"/><stop offset="1" stop-color="#8f6d1f"/></linearGradient>
<linearGradient id="gOrH" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#8f6d1f"/><stop offset=".5" stop-color="#f3d98b"/><stop offset="1" stop-color="#d4af37"/></linearGradient>
<linearGradient id="gAir" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="rgba(212,175,55,.32)"/><stop offset="1" stop-color="rgba(212,175,55,0)"/></linearGradient>
</defs></svg>
<div id="fond"><div class="blob b1"></div><div class="blob b2"></div><div class="blob b3"></div>{grains}</div>
<div id="intro"><div><svg class="m" viewBox="0 0 64 64"><rect x="2" y="2" width="60" height="60" rx="16" fill="none" stroke="rgba(212,175,55,.25)"/><path d="M49 22.5A19 19 0 1 0 51 35H35" fill="none" stroke="url(#gOr)" stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/></svg><div class="t or">Paris pour le goat</div></div></div>
<main id="app">
{chr(10).join(sections)}
</main>
</body></html>"""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date")
    ap.add_argument("--sortie", default=str(HERE / "reports" / "paris_pour_le_goat.html"))
    ap.add_argument("--telegram", action="store_true", help="envoie le fichier sur Telegram (test, ne touche pas au suivi)")
    args = ap.parse_args()
    today = dt.date.fromisoformat(args.date) if args.date else dt.datetime.now(TZ).date()
    out = Path(args.sortie)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(rendre(charger_hist(), charger_paris(today), today), encoding="utf-8")
    print(f"Rapport Paris pour le goat : {out} ({out.stat().st_size // 1024} Ko)")
    if args.telegram:
        tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
        chat = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
        if not (tok and chat):
            raise SystemExit("TELEGRAM_TOKEN / TELEGRAM_CHAT_ID manquants")
        from suivi import telegram_send
        n = len(charger_paris(today))
        telegram_send(tok, chat, f"🖤✨ Aperçu du rapport Paris pour le goat ({n} paris du {today.strftime('%d/%m')}).\n"
                                 "Ouvre le fichier : accueil, fiche par match, bilan et historique. "
                                 "Envoi de test : rien n'est compté en double dans le suivi.", out)
        print("Aperçu envoyé sur Telegram.")


if __name__ == "__main__":
    main()
