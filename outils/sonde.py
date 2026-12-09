"""Sonde temporaire : structure des sources gratuites (blessures ESPN, gardiens partants)."""
import json, re, sys, urllib.request
UA = {"User-Agent": "Mozilla/5.0"}
def get(u):
    return urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30).read().decode("utf-8", "replace")
for u in ["https://site.api.espn.com/apis/site/v2/sports/hockey/nhl/injuries",
          "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
          "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/injuries"]:
    try:
        d = json.loads(get(u)); inj = d.get("injuries", [])
        print("OK", u, len(inj))
        if inj:
            t = inj[0]; print(" team keys", list(t.keys()), t.get("displayName"))
            if t.get("injuries"): print(" inj", json.dumps(t["injuries"][0])[:900])
    except Exception as ex:
        print("ERR", u, ex)
for u in ["https://www.dailyfaceoff.com/starting-goalies/"]:
    try:
        h = get(u); m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', h, re.S)
        print("OK", u, len(h), bool(m))
        if m:
            d = json.loads(m.group(1)); pp = d.get("props", {}).get("pageProps", {})
            print(" pageProps keys", list(pp.keys()))
            for k, v in pp.items():
                if isinstance(v, list) and v:
                    print(" list", k, len(v))
                    for kk, vv in v[0].items():
                        if "Logo" not in kk and "Color" not in kk:
                            print("   ", kk, "=", json.dumps(vv)[:150])
                    break
                if isinstance(v, dict):
                    print(" dict", k, list(v.keys())[:20])
    except Exception as ex:
        print("ERR", u, ex)
