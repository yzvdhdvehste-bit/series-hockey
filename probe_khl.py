import urllib.request, http.cookiejar, re, io
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36","Accept-Language":"en"}
class NoRedir(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
raw = urllib.request.build_opener(NoRedir)
try:
    raw.open(urllib.request.Request("https://www.khl.ru/pdf/1436/901978/game-901978-en.pdf", headers=UA), timeout=20)
except urllib.error.HTTPError as e:
    print("KHLHDR", e.code, dict(e.headers))
    print("KHLBODY", e.read()[:400])
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
for u in ["https://www.khl.ru/pdf/1436/901978/game-901978-en.pdf", "https://text.khl.ru/en/901978.html", "https://en.khl.ru/calendar/"]:
    try:
        r = op.open(urllib.request.Request(u, headers=UA), timeout=30); b = r.read()
        print("KHLP", u, r.status, len(b), b[:8])
        if b[:4] == b"%PDF":
            from pypdf import PdfReader
            t = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(b)).pages)
            print("KHLPDF", t[:2500].replace("\n", " | "))
        elif u.endswith(".html"):
            t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", b.decode("utf-8","replace"), flags=re.S)
            t = re.sub(r"<[^>]+>", " ", t); t = re.sub(r"\s+", " ", t); print("KHLTXT", t[:1500])
        else:
            h = b.decode("utf-8","replace"); print("KHLCAL", h.count("match-card__name"), len(set(re.findall(r"/game/(\d+)/(\d+)/", h))))
    except Exception as e:
        print("KHLP", u, "ERR", str(e)[:150])
print("KHLCOOK", [c.name for c in cj])
