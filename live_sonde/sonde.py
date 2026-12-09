"""Sonde : fraîcheur des tableaux ESPN (soccer/all vs ligue, avec/sans anti-cache)."""
import json, time, urllib.request
UA = {"User-Agent": "Mozilla/5.0"}
def g(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as r:
        return json.loads(r.read()), dict(r.headers)
E = "https://site.api.espn.com/apis/site/v2/sports/soccer"
for u in [f"{E}/all/scoreboard", f"{E}/all/scoreboard?_={int(time.time())}", f"{E}/eng.2/scoreboard", f"{E}/esp.2/scoreboard",
          f"{E}/ita.2/scoreboard", f"{E}/uefa.champions/scoreboard"]:
    d, h = g(u)
    print("==", u, {k: v for k, v in h.items() if k.lower() in ("age", "cache-control", "date", "last-modified", "x-cache")})
    for e in d["events"]:
        if e["status"]["type"]["state"] == "in" or "Arsenal" in e["name"] or "Burnley" in e["name"]:
            c = e["competitions"][0]["competitors"]
            print("  ", e["name"], e["status"]["displayClock"], e["status"]["type"]["name"], [t["score"] for t in c])
