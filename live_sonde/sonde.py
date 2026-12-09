"""Sonde temporaire : affiche la structure des flux live (ESPN, NHL)."""
import json, urllib.request
UA = {"User-Agent": "Mozilla/5.0"}
def g(u):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as r:
        return json.loads(r.read())
def short(o, d=0, maxd=4):
    if d > maxd: return "…"
    if isinstance(o, dict): return {k: short(v, d+1, maxd) for k, v in list(o.items())[:40]}
    if isinstance(o, list): return [short(x, d+1, maxd) for x in o[:2]] + ([f"+{len(o)-2}"] if len(o) > 2 else [])
    return o
E = "https://site.api.espn.com/apis/site/v2/sports"
for sl in ["soccer/uefa.champions", "soccer/all", "basketball/nba"]:
    print("=====", sl)
    try:
        sb = g(f"{E}/{sl}/scoreboard")
        evs = sb.get("events", [])
        print("events", len(evs), [ (e["name"], e["status"]["type"]["state"], e["status"].get("displayClock")) for e in evs[:20]])
        live = [e for e in evs if e["status"]["type"]["state"] == "in"] or evs
        if live:
            e = live[0]
            print(json.dumps(short(e, maxd=6), ensure_ascii=False)[:6000])
            s = g(f"{E}/{sl}/summary?event={e['id']}")
            print("SUMMARY keys", list(s.keys()))
            print(json.dumps(short(s.get("boxscore"), maxd=6), ensure_ascii=False)[:4000])
            for k in ("keyEvents", "plays", "commentary", "odds", "predictor", "winprobability"):
                if k in s: print(k, json.dumps(short(s[k], maxd=4), ensure_ascii=False)[:1500])
    except Exception as ex:
        print("ERR", ex)
print("===== NHL")
for u in ["https://api-web.nhle.com/v1/score/now"]:
    s = g(u); gm = s.get("games", [])
    print(json.dumps(short({k: v for k, v in s.items() if k != "games"}), ensure_ascii=False)[:800])
    if gm:
        print(json.dumps(short(gm[0], maxd=5), ensure_ascii=False)[:3000])
        gid = gm[0]["id"]
        p = g(f"https://api-web.nhle.com/v1/gamecenter/{gid}/play-by-play")
        print("PBP keys", list(p.keys()))
        pl = p.get("plays", [])
        print("nplays", len(pl), json.dumps(pl[-3:], ensure_ascii=False)[:2000] if pl else "")
s = g("https://api-web.nhle.com/v1/score/2026-12-08")
if s.get("games"):
    print(json.dumps(short(s["games"][0], maxd=5), ensure_ascii=False)[:3000])
