import urllib.request, http.cookiejar, re, io, json
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36","Accept-Language":"en"}
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def get(u):
    r = op.open(urllib.request.Request(u, headers=UA), timeout=30); return r.read()
from pypdf import PdfReader
b = get("https://www.khl.ru/pdf/1436/901978/game-901978-en.pdf")
rd = PdfReader(io.BytesIO(b)); print("KHLPAGES", len(rd.pages))
for i,p in enumerate(rd.pages):
    t = p.extract_text(extraction_mode="layout")
    for line in t.splitlines():
        if line.strip(): print("KHLL%d|%s" % (i, line.rstrip()[:230]))
for u in ["https://www.thesportsdb.com/api/v1/json/3/search_all_leagues.php?c=Russia&s=Ice_Hockey",
          "https://www.thesportsdb.com/api/v1/json/3/eventsday.php?d=2026-12-10&s=Ice_Hockey"]:
    try:
        d = json.loads(get(u)); print("KHLTSDB", json.dumps(d)[:1500])
    except Exception as e: print("KHLTSDB ERR", str(e)[:150])
