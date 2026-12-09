import json, urllib.request, pathlib
UA={"User-Agent":"Mozilla/5.0"}
out=pathlib.Path("probe"); out.mkdir(exist_ok=True)
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=30) as r: return json.loads(r.read())
    except Exception as e: return {"ERR":str(e)}
B="https://site.api.espn.com/apis/site/v2/sports"
for lg in ["eng.1","ger.1","fra.1","esp.1","uefa.champions","uefa.europa","uefa.europa.conf"]:
    sb=get(f"{B}/soccer/{lg}/scoreboard?dates=20260801-20261208&limit=1000")
    ev=sb.get("events",[])
    fin=[e for e in ev if e.get("status",{}).get("type",{}).get("completed")]
    print(lg, "events", len(ev), "completed", len(fin), sb.get("ERR",""))
    if lg=="eng.1":
        (out/"sb_soccer.json").write_text(json.dumps(sb)[:400000])
        if fin:
            s=get(f"{B}/soccer/{lg}/summary?event={fin[-1]['id']}")
            (out/"sum_soccer.json").write_text(json.dumps(s))
            print("summary keys", list(s.keys()))
nb=get(f"{B}/basketball/nba/scoreboard?dates=20261001-20261208&limit=1000")
ev=nb.get("events",[]); fin=[e for e in ev if e.get("status",{}).get("type",{}).get("completed")]
print("nba events",len(ev),"completed",len(fin), nb.get("ERR",""))
(out/"sb_nba.json").write_text(json.dumps(nb)[:300000])
if fin:
    s=get(f"{B}/basketball/nba/summary?event={fin[-1]['id']}")
    (out/"sum_nba.json").write_text(json.dumps(s)); print("nba summary keys", list(s.keys()))
for lg in ["eng.1","uefa.champions"]:
    t=get(f"{B}/soccer/{lg}/scoreboard?dates=20261209"); print("today",lg,len(t.get("events",[])))
