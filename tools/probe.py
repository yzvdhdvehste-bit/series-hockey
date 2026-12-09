import json, urllib.request
UA={"User-Agent":"Mozilla/5.0"}
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=30) as r: return json.loads(r.read())
    except Exception as e: return {"ERR":str(e)}
def short(o,d=0,maxd=5):
    if d>maxd: return "…"
    if isinstance(o,dict): return {k:short(v,d+1,maxd) for k,v in list(o.items())[:40]}
    if isinstance(o,list): return [short(x,d+1,maxd) for x in o[:2]]+([f"+{len(o)-2}"] if len(o)>2 else [])
    if isinstance(o,str): return o[:60]
    return o
B="https://site.api.espn.com/apis/site/v2/sports"
for q in ["dates=202611&limit=400","dates=202610&limit=1000"]:
    print("nba",q,len(get(f"{B}/basketball/nba/scoreboard?{q}").get("events",[])))
for lg in ["eng.1","ger.1","fra.1","esp.1","uefa.champions","uefa.europa","uefa.europa.conf"]:
    print(lg, [len(get(f"{B}/soccer/{lg}/scoreboard?dates={m}&limit=200").get("events",[])) for m in ["202608","202609","202610","202611","202612"]])
sb=get(f"{B}/soccer/eng.1/scoreboard?dates=202611&limit=200")
ev=[e for e in sb["events"] if e["status"]["type"]["completed"]][-1]
print("SOCCER_EVENT", json.dumps(short(ev,0,7))[:9000])
s=get(f"{B}/soccer/eng.1/summary?event={ev['id']}")
print("SUM KEYS", list(s))
print("BOX", json.dumps(short(s.get("boxscore"),0,6))[:5000])
print("ROSTERS", json.dumps(short(s.get("rosters"),0,7))[:6000])
nb=get(f"{B}/basketball/nba/scoreboard?dates=20261207")
print("NBA_EVENT", json.dumps(short(nb["events"][0],0,6))[:6000])
t=get(f"{B}/soccer/uefa.champions/scoreboard?dates=20261209")
print("UCL_TODAY", [(e["date"],e["name"],e["status"]["type"]["name"]) for e in t.get("events",[])])
