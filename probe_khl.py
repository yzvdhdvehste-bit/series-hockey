import urllib.request, urllib.parse, json, os, datetime as dt
K=os.environ.get("ODDSPAPI_KEY","").strip(); print("KHLKEY", bool(K))
def g(path, **q):
    q["apiKey"]=K; u=f"https://api.oddspapi.io/v4/{path}?{urllib.parse.urlencode(q)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0"}), timeout=60) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"err": e.code, "body": e.read()[:300].decode()}
now=dt.datetime.utcnow()
d=g("fixtures", tournamentId=268, **{"from": now.strftime("%Y-%m-%dT00:00:00Z"), "to": (now+dt.timedelta(days=2)).strftime("%Y-%m-%dT12:00:00Z")})
print("KHLFX", json.dumps(d)[:300])
t=g("tournaments", sportId=15)
print("KHLT", [x for x in t if any(k in json.dumps(x).lower() for k in ["khl","kontinental","russia"])] if isinstance(t,list) else t)
d=g("fixtures", sportId=15, **{"from": now.strftime("%Y-%m-%dT10:00:00Z"), "to": (now+dt.timedelta(days=1)).strftime("%Y-%m-%dT06:00:00Z")})
print("KHLFX2", len(d) if isinstance(d,list) else d, json.dumps([x for x in d if x.get("tournamentId")==268][:3] if isinstance(d,list) else "")[:1500])
print("KHLTIDS", sorted({x.get("tournamentId") for x in d}) if isinstance(d,list) else "")
