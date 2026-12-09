import urllib.request, http.cookiejar, re, io
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36","Accept-Language":"en"}
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
def get(u):
    r = op.open(urllib.request.Request(u, headers=UA), timeout=30); return r.geturl(), r.read()
for u in ["https://en.khl.ru/calendar/1436/00/", "https://www.khl.ru/calendar/1436/00/", "https://en.khl.ru/game/1436/901978/protocol/"]:
    try:
        f, b = get(u); h = b.decode("utf-8","replace")
        print("KHLU", u, "->", f, len(h))
        print("KHLLINKS", sorted(set(re.findall(r'href="([^"]*(?:game|pdf)[^"]*)"', h)))[:15])
        print("KHLIDS", len(set(re.findall(r"(?:game|pdf)/1436/(\d{6})", h))))
        i = h.find("901978"); print("KHLCTX", re.sub(r"\s+"," ",h[max(0,i-800):i+400]) if i>=0 else "none")
    except Exception as e: print("KHLU", u, "ERR", str(e)[:150])
for gid in [901977, 901979, 902300, 902450]:
    try:
        f, b = get(f"https://www.khl.ru/pdf/1436/{gid}/game-{gid}-en.pdf"); print("KHLPDFID", gid, len(b), b[:5])
        if b[:4]==b"%PDF":
            from pypdf import PdfReader
            t = (PdfReader(io.BytesIO(b)).pages[0].extract_text() or "")[:300].replace("\n"," | "); print("KHLPDFT", t)
    except Exception as e: print("KHLPDFID", gid, "ERR", str(e)[:100])
