import os, json, time, urllib.request, urllib.parse
K=(os.environ.get("ODDSPAPI_KEY") or "").strip()
B="https://api.oddspapi.io/v4"
def get(path, **q):
    time.sleep(1.3); q["apiKey"]=K
    with urllib.request.urlopen(urllib.request.Request(f"{B}/{path}?{urllib.parse.urlencode(q)}", headers={"User-Agent":"Mozilla/5.0"}), timeout=60) as r:
        return json.loads(r.read().decode())
for sid in (15, 10, 11):
    for m in get("markets", sportId=sid):
        print("M", sid, m["marketId"], "|", m["marketName"], "|", m.get("period"), m.get("marketType"), m.get("statType"), m.get("handicap"), "P" if m.get("playerProp") else "", [(o["outcomeId"], o["outcomeName"]) for o in m.get("outcomes", [])][:4])
p=get("participants", sportId=15); print("PART15", len(p), [p.get(k) for k in ("3696","794340","3840","3835","53017","3851","923167","45162")])
