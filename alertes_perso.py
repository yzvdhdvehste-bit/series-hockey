"""Alertes sur mesure (Hugo, 24/12/2026) : ses équipes et ses joueurs, prévenus quand une belle série arrive.

La liste reste PRIVÉE : c'est un message « Alertes : nom ; nom ; nom » épinglé dans la conversation du bot Telegram. Elle n'est ni
dans le dépôt, ni dans le journal (public) des exécutions : ne jamais imprimer ces noms.
  - live.py et suivi.py lisent les messages reçus ; un message « Alertes : … » est épinglé, « Alertes : aucune » vide la liste ;
  - le matin, series_hockey.py cherche les belles séries (8 sur 10 récents au moins, 60 % de chances au moins) ;
  - suivi.py envoie le résultat après le rapport.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

RECENTS_MIN, PROBA_MIN, PROBA_MAX = 8, 0.60, 0.77   # au-dessus de 77 %, la cote normale passe sous 1,30
FICHIER = Path(tempfile.gettempdir()) / "alertes_perso.json"   # hors du dépôt et du cache, effacé avec la machine


def net(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


def lire_message(txt: str) -> list | None:
    """Liste des noms d'un message « Alertes : … », [] pour « aucune », None si ce n'est pas un message d'alertes."""
    m = re.match(r"\s*alertes?\s*:\s*(.*)", txt or "", re.I | re.S)
    if not m:
        return None
    L = [x.strip() for x in re.split(r"[;\n]", m.group(1)) if len(net(x)) >= 2]
    return [] if [net(x) for x in L] in (["aucune"], ["aucun"], ["rien"]) else L[:40]


class Bot:
    def __init__(self):
        self.tok = (os.environ.get("TELEGRAM_TOKEN") or "").strip()
        self.chat = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()

    def appel(self, methode: str, **p):
        data = urllib.parse.urlencode(p).encode()
        with urllib.request.urlopen(urllib.request.Request(f"https://api.telegram.org/bot{self.tok}/{methode}", data=data), timeout=20) as r:
            return json.loads(r.read().decode("utf-8")).get("result")


def enregistrer(message: dict, bot: Bot | None = None) -> str | None:
    """Traite un message reçu. Retourne la réponse à envoyer, ou None si ce n'est pas un message d'alertes."""
    L = lire_message(message.get("text") or "")
    if L is None:
        return None
    bot = bot or Bot()
    if not L:
        bot.appel("unpinAllChatMessages", chat_id=bot.chat)
        return "🔕 Alertes sur mesure coupées."
    bot.appel("pinChatMessage", chat_id=bot.chat, message_id=message["message_id"], disable_notification="true")
    return (f"🔔 C'est noté : {len(L)} nom{'s' if len(L) > 1 else ''} suivi{'s' if len(L) > 1 else ''}. Je te préviens le matin quand une belle série arrive. "
            "Garde le message épinglé, c'est ta liste. Pour tout couper : « Alertes : aucune ».")


def ma_liste(bot: Bot | None = None) -> list:
    """La liste en cours : le dernier message d'alertes pas encore traité, sinon le message épinglé."""
    bot = bot or Bot()
    if not (bot.tok and bot.chat):
        return []
    try:   # sans avancer la file de lecture : live.py confirmera la réception
        recus = [u.get("message") or {} for u in bot.appel("getUpdates", timeout=0, allowed_updates=json.dumps(["message"])) or []]
        for m in reversed(recus):
            if str((m.get("chat") or {}).get("id")) == bot.chat and lire_message(m.get("text") or "") is not None:
                return lire_message(m["text"])
        return lire_message(((bot.appel("getChat", chat_id=bot.chat) or {}).get("pinned_message") or {}).get("text") or "") or []
    except Exception as ex:  # noqa: BLE001
        print(f"Alertes sur mesure : liste illisible ({type(ex).__name__})")
        return []


def _correspond(nom: str, f: dict) -> bool:
    n = net(nom)
    if f["kind"] == "player":
        s = net(f["subject"])
        mots, sujet = n.split(), s.split()
        if not sujet:
            return False
        if len(mots) == 1:
            return mots[0] == sujet[-1] or n == s
        # « Victor Wembanyama » ou « V. Wembanyama »
        return n == s or (mots[-1] == sujet[-1] and mots[0][:1] == sujet[0][:1])
    fx, eq = f["fixture"], (f.get("check") or {}).get("team")
    if not eq:
        return False
    noms = {net(eq), net(fx.get("home_name") if eq == fx["home"] else fx.get("away_name"))}
    return any(x and (n == x or (len(n) >= 4 and re.search(rf"\b{re.escape(n)}\b", x))) for x in noms)


def chercher(noms: list, cands: list) -> list:
    """Une alerte au plus par nom et par match : la meilleure série, puis la ligne la mieux payée."""
    out = []
    for nom in noms:
        par = {}
        for f in cands:
            s = f.get("suite") or []
            k = sum(bool(x.get("ok")) for x in s)
            p = f.get("real_modele", f["real"])
            if len(s) < 8 or k < RECENTS_MIN or not (PROBA_MIN <= p <= PROBA_MAX) or not _correspond(nom, f):
                continue
            cle, note = (f["league"], str(f["fixture"]["id"])), (f.get("statut_conseil") in ("conseil", "si_cote"), k, -p)
            if cle not in par or note > par[cle][0]:
                par[cle] = (note, f, k, len(s), p)
        for _, f, k, n, p in par.values():
            out.append({"t": f["fixture"].get("time_utc") or "", "match": f"{f['fixture']['home']}–{f['fixture']['away']}", "detail": f["detail"].replace("🎲 ", ""),
                        "k": k, "n": n, "p": p, "cote": f.get("cote"), "mini": f.get("cote_mini"), "info": f.get("statut_conseil") == "info"})
    return sorted({(a["match"], a["detail"]): a for a in out}.values(), key=lambda a: a["t"])


def preparer(cands: list):
    """Le matin, après la sélection : garde les alertes dans un fichier temporaire pour suivi.py."""
    FICHIER.unlink(missing_ok=True)
    noms = ma_liste()
    A = chercher(noms, cands) if noms else []
    if A:
        FICHIER.write_text(json.dumps(A, ensure_ascii=False), encoding="utf-8")
    print(f"Alertes sur mesure : {'liste active' if noms else 'pas de liste'}, {len(A)} série(s) trouvée(s)")


def texte(heure) -> str | None:
    """Message Telegram (à ne jamais imprimer). heure(pari) -> « 21:00 »."""
    if not FICHIER.exists():
        return None
    fr = lambda x: f"{x:.2f}".replace(".", ",")
    L = ["🔔 TES ALERTES : belles séries du jour", ""]
    for a in json.loads(FICHIER.read_text(encoding="utf-8"))[:15]:
        L.append(f"⭐ {a['detail']} ({a['match']}, {heure({'time_utc': a['t']})})")
        L.append(f"   {a['k']} sur {a['n']} récemment · {a['p'] * 100:.0f} % de chances" + (f" · cote {fr(a['cote'])} Winamax" if a["cote"] else "")
                 + (" · pour info, marché perdant sur la durée" if a["info"] else f" · joue à {fr(a['mini'])} ou plus" if a["mini"] else ""))
    L += ["", "Une série ne garantit rien : elle est déjà comptée dans les chances affichées."]
    return "\n".join(L)
