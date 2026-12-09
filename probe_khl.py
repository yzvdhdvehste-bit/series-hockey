import datetime as dt, json, re, io, khl
from concurrent.futures import ThreadPoolExecutor
from pypdf import PdfReader
A=khl.KHLAdapter()
def one(gid):
    d=A._pdf(1436,gid)
    if not d: return gid,"404",None
    g=khl.parse_pdf(d)
    if g:
        s=sum(p["g"] for p in g["players"])
        return gid,("ok" if s in (g["hs"]+g["as"],g["hs"]+g["as"]-1) else "mis"), (d if s not in (g["hs"]+g["as"],g["hs"]+g["as"]-1) else None)
    return gid,"fail",d
with ThreadPoolExecutor(6) as ex: res=list(ex.map(one, range(901977, 902380)))
from collections import Counter
print("KHLC", Counter(r[1] for r in res))
fails=[r for r in res if r[1]=="fail"]; mis=[r for r in res if r[1]=="mis"]
print("KHLFAILIDS", [r[0] for r in fails][:100])
for gid,_,d in fails[:2]+mis[:2]:
    pages=[p.extract_text(extraction_mode="layout") for p in PdfReader(io.BytesIO(d)).pages]
    print("KHLDUMP", gid, _ )
    for l in pages[0].splitlines()[:14]+[x for x in pages[0].splitlines() if re.search(r"G\s+A\s+PTS",x)]:
        if l.strip(): print("KHLL0|"+l.rstrip()[:200])
    sec=("\n".join(pages[1:])).split("SCORING SUMMARY",1)[-1].split("PENALTY SUMMARY",1)[0]
    for l in sec.splitlines()[:14]:
        if l.strip(): print("KHLL1|"+l.rstrip()[:230])
import cotes_winamax as cw
cal=json.loads(open(sorted(__import__("glob").glob("cache/odds/khl_fixtures_*"))[-1]).read()) if __import__("glob").glob("cache/odds/khl_fixtures_*") else cw._get("fixtures", tournamentId=268)
print("KHLCAL", [(c["startTime"],c["participant1Name"],c["participant2Name"],c.get("statusName")) for c in sorted(cal,key=lambda c:c["startTime"]) if "2026-12-08"<=c["startTime"][:10]<="2026-12-12"])
