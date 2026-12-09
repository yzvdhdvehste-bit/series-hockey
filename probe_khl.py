import urllib.request, http.cookiejar, re, io, json
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36","Accept-Language":"en"}
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def get(u, h=UA):
    r = op.open(urllib.request.Request(u, headers=h), timeout=30); return r.read()
get("https://en.khl.ru/calendar/1436/")
for js in ["/local/templates/2025/js/khl/Api.js","/local/templates/2025/js/khl/Actions_new.js"]:
    t = get("https://en.khl.ru"+js).decode("utf-8","replace")
    eps = sorted(set(re.findall(r"""['"`]([a-z_/]*(?:event|calendar|game|match|schedule)[a-z_/]*)['"`]""", t, re.I)))
    print("KHLJS", js, len(t), eps[:60])
    for m in list(re.finditer(r"apiUrl|khl_site|sessid", t))[:6]:
        print("KHLCTX", re.sub(r"\s+"," ",t[max(0,m.start()-200):m.start()+250]))
