import os, json, time, urllib.request, urllib.parse
K=(os.environ.get("ODDSPAPI_KEY") or "").strip()
B="https://api.oddspapi.io/v4"
def get(path, **q):
    time.sleep(1.2); q["apiKey"]=K
    u=f"{B}/{path}?{urllib.parse.urlencode(q)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0"}), timeout=60) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, path, e.read()[:300]); return None
acc=get("account"); print("WMX", {k:v for k,v in acc["subscriptions"][0]["bookmakers"].items() if "winamax" in k})
t=get("tournaments", sportId=11); print("NBA", [ (x["tournamentId"],x["categoryName"],x["tournamentName"],x.get("upcomingFixtures")) for x in t if x["tournamentName"] in ("NBA",) or "NBA" in x["tournamentName"]][:5])
t=get("tournaments", sportId=10); print("FOOT", [(x["tournamentId"],x["categoryName"],x["tournamentName"],x.get("upcomingFixtures"),x.get("futureFixtures")) for x in t if any(w in x["tournamentName"] for w in ("Europa","Conference","Champions League","Premier League","Ligue 1","Bundesliga","LaLiga")) and x["categoryName"] in ("International Clubs","England","France","Germany","Spain")])
o=get("odds-by-tournaments", bookmaker="winamax.fr", tournamentIds="234,844,134,225,268")
print("NFIX", len(o or []))
for f in (o or [])[:40]:
    mk=f.get("bookmakerOdds",{}).get("winamax.fr",{}).get("markets",{})
    print("FIX", {k:v for k,v in f.items() if k!="bookmakerOdds"}, "NMARK", len(mk))
if o:
    f=max(o, key=lambda f: len(f.get("bookmakerOdds",{}).get("winamax.fr",{}).get("markets",{})))
    mk=f["bookmakerOdds"]["winamax.fr"]["markets"]
    for mid,m in list(mk.items())[:60]:
        outs={oid:{pid:(p.get("price"),p.get("playerName") or p.get("name")) for pid,p in list(oo.get("players",{}).items())[:3]} for oid,oo in list(m.get("outcomes",{}).items())[:4]}
        print("MK", mid, {k:v for k,v in m.items() if k!="outcomes"}, json.dumps(outs, ensure_ascii=False)[:400])
    print("RAWMARKET", json.dumps(list(mk.values())[0])[:1500])
mk=get("markets", sportId=15)
print("MARKETS15", json.dumps(mk)[:6000] if mk else None)
