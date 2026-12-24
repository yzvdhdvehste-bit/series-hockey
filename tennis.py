"""Tennis (ATP et WTA) : suivi des cotes du vainqueur, sans aucun pari conseillé (Hugo, 24/12/2026).

Le test sur 2022-2026 (backtest/tennis_test.py) dit que les chances annoncées sont justes, mais aucune cote passée gratuite
ne dit si les paris rapportent. Chaque matin, les cotes Winamax des matchs des 24 prochaines heures vont donc dans le carnet
de cotes avec nos chances, et sont réglées le lendemain : on saura au bout d'une centaine de paris.

Modèle : niveau Elo général et sur la surface, face-à-face, fatigue, longue absence, format 3 ou 5 sets. Résultats : ESPN,
gardés dans cache/tennis.json et complétés chaque jour (première lecture : 2 à 3 minutes).
Cotes : 1 requête OddsPapi par jour de tennis, plus la liste des tournois tous les 3 jours.
"""
from __future__ import annotations

import concurrent.futures as cf
import datetime as dt
import json
import math
import re
import unicodedata
import urllib.request
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
BRUT = HERE / "cache" / "tennis.json"
SPORT_ID, CIRCUITS = 12, ("ATP", "WTA", "United Cup")
MATCHS_MIN = 20   # moins de 20 matchs connus : niveau trop incertain, joueur ignoré
# poids réglés sur 2024-2025, contrôlés sur 2026 : elo, elo + surface, forme sur 10, face-à-face, fatigue, absence, puis les deux
# premiers encore une fois en 5 sets
POIDS = {"ATP": [0.53, 1.13, 0.09, 0.22, 0.13, -0.4, 0.65, 0.21], "WTA": [1.3, 1.0, -0.81, 0.05, 0.29, -0.2, 0.0, 0.0]}
URL = "https://site.api.espn.com/apis/site/v2/sports/tennis/{}/scoreboard?dates={:%Y%m%d}"
GAZON = ("wimbledon", "halle", "hertogenbosch", "rosmalen", "eastbourne", "mallorca", "nottingham", "birmingham", "bad homburg", "newport", "queen")
TERRE = ("buenos aires", "rio de janeiro", "santiago", "cordoba", "houston", "marrakech", "charleston", "bogota", "monte", "barcelona", "madrid",
         "rome", "geneva", "hamburg", "bastad", "gstaad", "umag", "kitzbuhel", "estoril", "bucharest", "munich", "belgrade", "rabat", "strasbourg",
         "palermo", "lausanne", "budapest", "iasi", "contrexeville", "florianopolis", "parma", "rouen", "istanbul", "cagliari", "roland garros",
         "banja luka", "saint-malo", "makarska", "la bisbal", "oeiras", "antalya", "valencia", "bol", "reus")


def net(s):
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


def surface(nom, lieu, d):
    t = net(nom + " " + lieu)
    m = d.month
    if any(x in t for x in GAZON) or (m == 6 and any(x in t for x in ("london", "stuttgart", "berlin"))):
        return "gazon"
    if any(x in t for x in TERRE) or (m in (4, 5) and "miami" not in t) or (m == 5 and "paris" in t) or ("lyon" in t and m == 5):
        return "terre"
    return "dur"


def lire(tour, d):
    for _ in range(3):
        try:
            with urllib.request.urlopen(URL.format(tour, d), timeout=60) as r:
                return json.loads(r.read())
        except Exception as ex:  # noqa: BLE001
            err = ex
    print("illisible", tour, d, err)
    return {}


def termines(s: dict) -> dict:
    """{id: match terminé en simple} d'un tableau ESPN."""
    M = {}
    for e in s.get("events", []):
        for g in e.get("groupings") or []:
            sl = g["grouping"]["slug"]
            if "singles" not in sl:
                continue
            for c in g["competitions"]:
                J = c.get("competitors") or []
                if not c["status"]["type"].get("completed") or len(J) != 2 or not any(j.get("winner") for j in J):
                    continue
                if any(not (j.get("athlete") or {}).get("displayName") or str(j.get("id", "-")).startswith("-") for j in J):
                    continue
                w, l = (J if J[0].get("winner") else J[::-1])
                M[c["id"]] = {"id": c["id"], "d": c["date"][:16], "t": "ATP" if sl.startswith("mens") else "WTA", "nom": e["name"],
                              "lieu": (c.get("venue") or {}).get("fullName") or "", "gc": bool(e.get("major")),
                              "tour": (c.get("round") or {}).get("displayName") or "",
                              "w": w["id"], "l": l["id"], "wn": w["athlete"]["displayName"], "ln": l["athlete"]["displayName"],
                              "sw": [int(x["value"]) for x in w.get("linescores") or []], "sl": [int(x["value"]) for x in l.get("linescores") or []],
                              "note": ((c.get("notes") or [{}])[0].get("text") or "")}
    return M


def collecter(debut: dt.date, fin: dt.date) -> dict:
    """Un tableau ESPN contient tout le tournoi en cours : une lecture tous les 4 jours, et le dernier jour, suffit."""
    jours = {fin}
    while debut < fin:
        jours.add(debut)
        debut += dt.timedelta(days=4)
    M = {}
    with cf.ThreadPoolExecutor(8) as ex:
        for s in ex.map(lambda x: lire(*x), [(t, d) for d in sorted(jours) for t in ("atp", "wta")]):
            M.update(termines(s))
    return M


def matchs(today: dt.date) -> list:
    """Tous les matchs terminés depuis 2022, du plus ancien au plus récent (cache complété jusqu'à aujourd'hui)."""
    M = {m["id"]: m for m in json.loads(BRUT.read_text())} if BRUT.exists() else {}
    debut = dt.date.fromisoformat(max(m["d"] for m in M.values())[:10]) - dt.timedelta(days=8) if M else dt.date(2022, 1, 3)
    M.update(collecter(min(debut, today), today))
    L = sorted(M.values(), key=lambda m: m["d"])
    BRUT.parent.mkdir(exist_ok=True)
    BRUT.write_text(json.dumps(L))
    return L


def cinq_sets(m) -> bool:
    return m["t"] == "ATP" and m["gc"] and "qualif" not in m["tour"].lower()


def abandon(m) -> bool:
    """Match non terminé (abandon, forfait) : le pari est considéré comme annulé."""
    gagnes = sum(a > b for a, b in zip(m["sw"], m["sl"]))
    return gagnes < (3 if cinq_sets(m) else 2) or bool(re.search(r"\bret|walk|w/o|def\.", m["note"].lower()))


class Niveaux:
    """Niveau de chaque joueur, mis à jour match après match."""

    def __init__(self):
        self.E, self.S = defaultdict(lambda: 1500.0), defaultdict(lambda: 1500.0)
        self.N, self.NS = defaultdict(int), defaultdict(int)
        self.H, self.F, self.D = defaultdict(int), defaultdict(list), defaultdict(list)

    def traits(self, a, b, s: str, d: dt.datetime) -> list:
        """Écarts entre a et b avant leur match, dans l'ordre de POIDS (sans les deux derniers)."""
        def f(j):
            rec = self.F[j][-10:]
            return (self.E[j] / 400, (0.5 * self.E[j] + 0.5 * self.S[(j, s)]) / 400, sum(rec) / max(1, len(rec)),
                    len([x for x in self.D[j][-20:] if (d - x).days <= 14]) / 5, int(bool(self.D[j]) and (d - self.D[j][-1]).days > 45))
        x, y = f(a), f(b)
        return [x[0] - y[0], x[1] - y[1], x[2] - y[2], math.tanh((self.H[(a, b)] - self.H[(b, a)]) / 2), x[3] - y[3], x[4] - y[4]]

    def ajoute(self, m: dict, s: str, d: dt.datetime):
        if not m["sw"] or (abandon(m) and not any(a > b for a, b in zip(m["sw"], m["sl"]))):
            return   # forfait avant le match : aucune information
        w, l = m["w"], m["l"]
        for T, C, kw, kl in ((self.E, self.N, w, l), (self.S, self.NS, (w, s), (l, s))):
            p = 1 / (1 + 10 ** ((T[kl] - T[kw]) / 400))
            T[kw] += 250 / (C[kw] + 5) ** 0.4 * (1 - p)
            T[kl] -= 250 / (C[kl] + 5) ** 0.4 * (1 - p)
            C[kw] += 1
            C[kl] += 1
        self.H[(w, l)] += 1
        for j, r in ((w, 1), (l, 0)):
            self.F[j].append(r)
            self.D[j].append(d)


def quand(m) -> dt.datetime:
    return dt.datetime.fromisoformat(m["d"].replace("Z", ""))


def proba(t: str, x: list, cinq: bool) -> float:
    return 1 / (1 + math.exp(-sum(u * v for u, v in zip(POIDS[t], x + [v * cinq for v in x[:2]]))))


# --------------------------------------------------------------------------- #
# Cotes du jour et règlement
# --------------------------------------------------------------------------- #
def cle(nom: str) -> tuple:
    """« Shevchenko, Aleksandr » et « Aleksandr Shevchenko » donnent la même clé."""
    return tuple(sorted(re.findall(r"[a-z]+", net(nom))))


def relever(today: dt.date, heures: int = 24, books=("winamax.fr",)) -> tuple:
    """(lignes pour le carnet, requêtes OddsPapi) : vainqueur des matchs des prochaines heures, avec la vraie cote."""
    import cotes_winamax as C
    import marches
    if not C._key() or not C.quota_ok(today):
        return [], 0
    n0 = C.STATS["requests"]
    T = C._cached("tournaments_12.json", 3, lambda: C._get("tournaments", sportId=SPORT_ID))
    T = {t["tournamentId"]: t for t in T if t.get("categoryName") in CIRCUITS and "double" not in t["tournamentName"].lower()
         and (t.get("futureFixtures") or 0) + (t.get("upcomingFixtures") or 0) > 0}
    if not T:
        return [], C.STATS["requests"] - n0
    noms = C._cached("participants_12.json", 14, lambda: C._get("participants", sportId=SPORT_ID))
    idx = C._index_markets(C._cached("markets_12.json", 30, lambda: C._get("markets", sportId=SPORT_ID)))
    vainqueur = {o: ids for ((typ, per, h), o), ids in idx.items() if typ == "moneyline" and per in ("result", "fulltime") and not h}
    # les tournois les plus chargés d'abord : 5 par requête, une seule requête
    ids = sorted(T, key=lambda i: -(T[i].get("upcomingFixtures") or 0) - (T[i].get("futureFixtures") or 0))[:5]
    N, joueurs = Niveaux(), {}
    for m in matchs(today):
        d = quand(m)
        N.ajoute(m, surface(m["nom"], m["lieu"], d.date()), d)
        joueurs[cle(m["wn"])], joueurs[cle(m["ln"])] = (m["w"], m["t"], m["wn"]), (m["l"], m["t"], m["ln"])
    now = dt.datetime.now(dt.timezone.utc)
    L, vus, inconnus = [], 0, 0
    for book in books:
        for fx in C._get("odds-by-tournaments", bookmaker=book, tournamentIds=",".join(map(str, ids))) or []:
            t0 = C._parse_t(fx.get("startTime", ""))
            n = [noms.get(str(fx.get(f"participant{i}Id"))) or "" for i in (1, 2)]
            if not t0 or not now < t0 < now + dt.timedelta(hours=heures) or "/" in "".join(n):
                continue
            vus += 1
            J = [joueurs.get(cle(x)) for x in n]
            if None in J or J[0][1] != J[1][1] or min(N.N[j[0]] for j in J) < MATCHS_MIN:
                inconnus += 1
                continue
            tour, d = T[fx["tournamentId"]], t0.replace(tzinfo=None)
            s, circuit = surface(tour["tournamentName"], "", d.date()), J[0][1]
            gc = tour.get("tournamentSlug") in ("australian-open", "french-open", "roland-garros", "wimbledon", "us-open")
            p = proba(circuit, N.traits(J[0][0], J[1][0], s, d), circuit == "ATP" and gc)
            M = ((fx.get("bookmakerOdds") or {}).get(book) or {}).get("markets") or {}
            prix = [((((M.get(vainqueur[o][0]) or {}).get("outcomes") or {}).get(vainqueur[o][1]) or {}).get("players") or {}).get("0") or {}
                    if o in vainqueur else {} for o in ("1", "2")]
            c = [float(x["price"]) if x.get("active", True) and (x.get("price") or 0) > 1 else None for x in prix]
            if None in c:
                continue
            marge = round(1 / c[0] + 1 / c[1] - 1, 3)
            for i, pi in ((0, p), (1, 1 - p)):
                q = marches.avec_cote(pi, c[i], marches.POIDS_COTE_INCONNU, marge)
                L.append({"league": circuit, "sport": "Tennis", "fixture_id": fx["fixtureId"], "fixture_date": d.date().isoformat(),
                          "home": J[0][2], "away": J[1][2], "time_utc": t0.strftime("%Y-%m-%dT%H:%M:%SZ"), "market": "Vainqueur du match",
                          "subject": J[i][2], "detail": f"{J[i][2]} bat {J[1 - i][2]} ({tour['tournamentName']}, {s})",
                          "check": {"type": "tennis", "joueur": J[i][0], "contre": J[1 - i][0]}, "cote": round(c[i], 2),
                          "book": C.BOOKS.get(book, book), "marge": marge, "p_modele": round(pi, 4), "p": round(q, 4),
                          "regle": q >= 1 / c[i] + 0.03, "res": None})
    print(f"Tennis : {vus} matchs avec cotes dans les {heures} h, {inconnus} joueurs trop peu connus, {len(L)} cotes suivies (aucun pari conseillé)")
    return L, C.STATS["requests"] - n0


class Resultats:
    """Règle une ligne du carnet : True, False, "void" (abandon, forfait) ou None (pas encore joué)."""

    def __init__(self, today: dt.date):
        self.today, self.L = today, None

    def __call__(self, c: dict):
        if self.L is None:
            self.L = matchs(self.today)
        d, k = dt.date.fromisoformat(c["fixture_date"]), c["check"]
        for m in reversed(self.L):
            e = (dt.date.fromisoformat(m["d"][:10]) - d).days
            if e < -2:
                return None
            if e <= 3 and {m["w"], m["l"]} == {k["joueur"], k["contre"]}:
                return "void" if abandon(m) else m["w"] == k["joueur"]
        return None
