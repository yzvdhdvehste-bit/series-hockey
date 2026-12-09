import urllib.request, urllib.parse, json, os, datetime as dt
K=os.environ.get("ODDSPAPI_KEY","").strip(); print("KHLKEY", bool(K))
def g(path, **q):
    q["apiKey"]=K; u=f"https://api.oddspapi.io/v4/{path}?{urllib.parse.urlencode(q)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0"}), timeout=60) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"err": e.code, "body": e.read()[:300].decode()}
now=dt.datetime.utcnow()
d=g("fixtures", tournamentId=268, **{"from": now.strftime("%Y-%m-%dT00:00:00Z"), "to": (now+dt.timedelta(days=2)).strftime("%Y-%m-%dT12:00:00Z")})
print("KHLFX", json.dumps(d)[:2500])
