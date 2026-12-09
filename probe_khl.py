import datetime as dt, json, time, collections
import khl, series_hockey as sh
t=time.time(); A=khl.KHLAdapter(); day=dt.date(2026,12,9)
h=A.history(day); print("KHLT", round(time.time()-t), "s", len(h), "games")
bad=[g for g in h if sum(p["g"] for p in g["players"]) not in (g["hs"]+g["as"], g["hs"]+g["as"]-1)]
print("KHLGOALMISMATCH", len(bad), [(g["id"],g["hs"],g["as"],sum(p["g"] for p in g["players"])) for g in bad[:8]])
print("KHLTEAMS", len(A._teams()), A._teams())
cal=A.calendar(day)
print("KHLDATES", sorted(collections.Counter(c["startTime"][:10] for c in cal if "2026-12-01"<=c["startTime"][:10]<="2027-01-05").items()))
nxt=min(dt.date.fromisoformat(c["startTime"][:10]) for c in cal if c["startTime"][:10]>"2026-12-09")
d=nxt-dt.timedelta(days=1) if True else nxt
for dd in (nxt-dt.timedelta(days=1), nxt):
    fx=A.fixtures(dd); print("KHLFIX", dd, fx[:3], len(fx))
    if fx:
        res, st = sh.analyse(A, dd, sh.CFG); print("KHLRES", st, len(res))
        for f in res[:12]: print("KHLBET", f["market"], f["detail"], f["k"], f["n"], f["window"], round(f["real"],2))
        break
print("KHLADAPTERS", [a.__name__ for a in sh.ADAPTERS])
