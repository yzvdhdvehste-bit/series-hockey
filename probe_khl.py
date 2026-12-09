import urllib.request, re, io
UA={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"}
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=30) as r:
            return r.status, r.read()
    except Exception as e:
        return str(e)[:80], b""
for u in ["https://en.khl.ru/calendar/", "https://www.khl.ru/pdf/1436/901978/game-901978-en.pdf", "https://text.khl.ru/en/901978.html", "https://en.khl.ru/game/1436/901978/resume/"]:
    st, b = get(u)
    print("KHLP", u, st, len(b))
    if u.endswith(".pdf") and b[:4] == b"%PDF":
        from pypdf import PdfReader
        t = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(b)).pages)
        print("KHLPDF", t[:2500].replace("\n", " | "))
    elif u.endswith(".html") and b:
        t = re.sub(r"<script.*?</script>|<style.*?</style>", " ", b.decode("utf-8","replace"), flags=re.S)
        t = re.sub(r"<[^>]+>", " ", t); t = re.sub(r"\s+", " ", t)
        i = max(0, t.find("Goal"))
        print("KHLTXT", t[i:i+1500])
    elif "calendar" in u and b:
        h = b.decode("utf-8","replace")
        print("KHLCAL cards", h.count("match-card__name"), "ids", len(set(re.findall(r"/game/(\d+)/(\d+)/", h))))
