import json, urllib.request
UA = {"User-Agent": "Mozilla/5.0"}
def g(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as r:
        return json.loads(r.read())
E = "https://site.api.espn.com/apis/site/v2/sports"
sb = g(f"{E}/soccer/all/scoreboard")
print("TOP keys", list(sb.keys()), json.dumps(sb.get("leagues", [])[:1])[:600])
for e in sb["events"]:
    c = e["competitions"][0]
    if e["status"]["type"]["state"] != "in": continue
    print("EV keys", list(e.keys()), "COMP keys", list(c.keys()))
    print(e["name"], e["uid"], c.get("altGameNote"), e.get("league"), e["status"])
    for t in c["competitors"]:
        print("  ", t["team"]["displayName"], t["score"], [(s["name"], s.get("displayValue")) for s in t.get("statistics", [])])
    print("  details", [(d["type"]["text"], d["clock"]["displayValue"], d.get("team", {}).get("id"), d.get("redCard")) for d in c.get("details", [])])
    print("  odds", json.dumps(c.get("odds"))[:800])
    break
print("live count", sum(e["status"]["type"]["state"] == "in" for e in sb["events"]), "total", len(sb["events"]))
import collections
print(collections.Counter(e["uid"].split("~")[1] for e in sb["events"]).most_common(60))
nb = g(f"{E}/basketball/nba/scoreboard?dates=20261208")
e = nb["events"][0]; c = e["competitions"][0]
print("NBA", e["name"], e["status"], json.dumps(c.get("odds"))[:600])
for t in c["competitors"]:
    print("  ", t["team"]["displayName"], t["score"], t.get("linescores"), [(s["name"], s.get("displayValue")) for s in t.get("statistics", [])], t.get("records"))
