"""Sonde : flux live AHL (HockeyTech) et Liiga."""
import json, urllib.request
UA = {"User-Agent": "Mozilla/5.0"}
def g(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as r:
        t = r.read().decode("utf-8", "replace")
    return t
for u in ["https://lscluster.hockeytech.com/feed/index.php?feed=modulekit&view=scorebar&key=50c2cd9b5e18e390&client_code=ahl&numberofdaysahead=1&numberofdaysback=1&fmt=json",
          "https://liiga.fi/api/v2/games?tournament=runkosarja&season=2027"]:
    try:
        t = g(u); print("=====", u[:60], len(t)); print(t[:2500])
    except Exception as e:
        print("ERR", u, e)
