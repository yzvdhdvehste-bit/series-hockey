import json, glob, collections
fs=glob.glob("cache/espn/summary/*.json"); print("summaries en cache", len(fs))
if fs:
    s=json.load(open(fs[-1]))
    print("BOX STATS", [x.get("name") for x in s["boxscore"]["teams"][0]["statistics"]])
    print("PLAYER STATS", [x.get("name") for x in s["rosters"][0]["roster"][0].get("stats",[])])
import sports_espn as se, datetime as dt
g=se.SoccerPool.games(dt.date(2026,12,9)); print("pool", len(g), collections.Counter(x["comp"] for x in g))
print("sans tirs", sum(1 for x in g if x["shots"].get("h") is None), "sans joueurs", sum(1 for x in g if not x["players"]))
print("buts joueurs total", sum(p["g"] for x in g for p in x["players"]), "buts score", sum(x["hs"]+x["as"] for x in g))
from series_hockey import CFG, telegram_summary
allr=[]; st={}
for ad in [se.NBAAdapter(), se.SoccerAdapter("eng.1","Premier League")]:
    for d in ["2026-12-09","2026-12-13"]:
        r,s=ad.analyse(dt.date.fromisoformat(d), CFG); print(ad.label,d,s,len(r)); allr+=r; st[ad.label+d]=s
allr.sort(key=lambda f:-f["real"])
for m in telegram_summary(allr, st, dt.date(2026,12,9), CFG): print(m); print("=====", len(m))
mk=collections.Counter(f["market"] for f in allr); print(mk)
