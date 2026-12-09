import urllib.request, urllib.parse, json, os, time, datetime as dt
K=os.environ.get("ODDSPAPI_KEY","").strip()
def g(path, **q):
    time.sleep(1.5); q["apiKey"]=K; u=f"https://api.oddspapi.io/v4/{path}?{urllib.parse.urlencode(q)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent":"Mozilla/5.0"}), timeout=60) as r: return json.loads(r.read())
    except urllib.error.HTTPError as e: return {"err": e.code, "body": e.read()[:300].decode()}
d=g("fixtures", tournamentId=268)
if isinstance(d,list):
    print("KHLN", len(d)); d.sort(key=lambda x:x.get("startTime","")); print("KHLFX", json.dumps(d[:2])[:1500]); print("KHLLAST", d[-1].get("startTime"))
else: print("KHLFX", d)
