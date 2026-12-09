import urllib.request, http.cookiejar, re, io, json
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36","Accept-Language":"en"}
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def get(u, h=UA):
    r = op.open(urllib.request.Request(u, headers=h), timeout=30); return r.read()
h = get("https://en.khl.ru/calendar/1436/").decode("utf-8","replace")
for k in ["Lokomotiv","December","10.12","json","__","api","rest/","data-game","902"]:
    idx=[m.start() for m in re.finditer(re.escape(k), h)][:3]
    print("KHLK", k, len(re.findall(re.escape(k),h)), [re.sub(r"\s+"," ",h[max(0,i-150):i+150]) for i in idx[:2]])
print("KHLSCRIPTS", re.findall(r'<script[^>]+src="([^"]+)"', h)[:30])
for u in ["https://www.thesportsdb.com/api/v1/json/3/eventsday.php?d=2026-12-10&s=Ice_Hockey"]:
    for hh in [{"User-Agent":"python-requests/2.32"}, {}]:
        try: print("KHLTSDB", hh, get(u, hh)[:800])
        except Exception as e: print("KHLTSDB", hh, "ERR", str(e)[:100])
