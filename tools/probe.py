import json, urllib.request, pathlib
UA={"User-Agent":"Mozilla/5.0"}
out=pathlib.Path("probe"); out.mkdir(exist_ok=True)
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=30) as r: return json.loads(r.read())
    except Exception as e: return {"ERR":str(e)}
B="https://site.api.espn.com/apis/site/v2/sports"
for q in ["dates=20261101-20261130","dates=20261101-20261130&limit=500","dates=20261101-20261107","dates=20261201","dates=202611"]:
    sb=get(f"{B}/soccer/eng.1/scoreboard?{q}"); print("eng.1",q,len(sb.get("events",[])),sb.get("ERR",""))
    sb=get(f"{B}/basketball/nba/scoreboard?{q}"); print("nba",q,len(sb.get("events",[])),sb.get("ERR",""))
sb=get(f"{B}/soccer/eng.1/scoreboard?dates=20261201-20261208")
(out/"sb_soccer.json").write_text(json.dumps(sb))
fin=[e for e in sb.get("events",[]) if e.get("status",{}).get("type",{}).get("completed")]
if fin:
    s=get(f"{B}/soccer/eng.1/summary?event={fin[-1]['id']}"); (out/"sum_soccer.json").write_text(json.dumps(s)); print(list(s))
nb=get(f"{B}/basketball/nba/scoreboard?dates=20261207")
(out/"sb_nba.json").write_text(json.dumps(nb))
fin=[e for e in nb.get("events",[]) if e.get("status",{}).get("type",{}).get("completed")]
if fin:
    s=get(f"{B}/basketball/nba/summary?event={fin[-1]['id']}"); (out/"sum_nba.json").write_text(json.dumps(s)); print(list(s))
t=get(f"{B}/soccer/uefa.champions/scoreboard?dates=20261209"); (out/"sb_ucl_today.json").write_text(json.dumps(t))
