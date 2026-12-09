import json, urllib.request
for d in ["20261209","20261210","20261211"]:
    u=f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d}"
    j=json.loads(urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":"Mozilla/5.0"})).read())
    print(d,[(e["shortName"],e.get("season",{}).get("type"),e["status"]["type"]["state"]) for e in j.get("events",[])])
