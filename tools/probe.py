import json, glob
fs=sorted(glob.glob("cache/espn/soccer/summary/*.json") if False else glob.glob("cache/espn/*/summary/*.json"))
print("summaries en cache", len(fs))
if fs:
    s=json.load(open(fs[-1]))
    print("BOX STATS", [x.get("name") for x in s["boxscore"]["teams"][0]["statistics"]])
    print("PLAYER STATS", [x.get("name") for x in s["rosters"][0]["roster"][0].get("stats",[])])
