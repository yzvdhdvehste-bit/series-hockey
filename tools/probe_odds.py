import os, json, urllib.request, urllib.parse
K=(os.environ.get("ODDSPAPI_KEY") or "").strip()
print("ODDSPAPI_KEY", "présent" if K else "ABSENT", len(K))
B="https://api.oddspapi.io/v4"
def get(path, **q):
    q["apiKey"]=K
    u=f"{B}/{path}?{urllib.parse.urlencode(q)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0"}), timeout=40) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        print("HTTP", e.code, path, e.read()[:300]); return None
if K:
    acc=get("account"); print("ACCOUNT", json.dumps(acc)[:1500])
    sp=get("sports"); print("SPORTS", json.dumps([s for s in (sp or []) if any(w in json.dumps(s).lower() for w in ("hockey","basket","soccer","football"))])[:800])
    for sid in [s["sportId"] for s in (sp or []) if any(w in json.dumps(s).lower() for w in ("ice hockey","basketball","soccer"))][:3]:
        t=get("tournaments", sportId=sid)
        keep=[x for x in (t or []) if any(w in (x.get("tournamentName","")+x.get("categoryName","")).lower() for w in
              ("nhl","ahl","liiga","del","khl","nba","premier league","bundesliga","ligue 1","laliga","la liga","champions","europa","conference","germany","finland","russia","usa","england","france","spain","international"))]
        print("TOURN", sid, json.dumps([{k:x.get(k) for k in ("tournamentId","categoryName","tournamentName","upcomingFixtures")} for x in keep])[:3000])
    bk=[b for b in json.dumps(acc or {}).replace('"',' ').split() if "winamax" in b.lower()]
    print("WINAMAX SLUGS", set(bk))
