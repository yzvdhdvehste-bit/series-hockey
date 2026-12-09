import datetime as dt, json, time, collections
import khl, cotes_winamax as cw
t=time.time(); A=khl.KHLAdapter(); day=dt.date(2026,12,9)
h=A.history(day); print("KHLT", round(time.time()-t), "s", len(h), "games")
bad=[g for g in h if sum(p["g"] for p in g["players"]) not in (g["hs"]+g["as"], g["hs"]+g["as"]-1)]
print("KHLGOALMISMATCH", len(bad), [(g["id"],g["hs"],g["as"],sum(p["g"] for p in g["players"])) for g in bad[:8]])
print("KHLAST", sum(p["a"] for g in h for p in g["players"]), "assists;", collections.Counter(len(g["players"]) for g in h).most_common(4))
print("KHLTEAMS", A._teams())
print("KHLSAMPLE", json.dumps(h[-1])[:600])
cal=A.calendar(day); names=sorted({c["participant1Name"] for c in cal}|{c["participant2Name"] for c in cal})
print("KHLMAP", {n:A._map(n,A._teams()) for n in names})
# orientation domicile : comparer les matchs passés
idx={(g["date"],g["home"],g["away"]) for g in h}; ok=rev=0
for c in cal:
    if c.get("startTime","")[:4]!="2026": continue
    a,b=A._map(c["participant1Name"],A._teams()),A._map(c["participant2Name"],A._teams())
    for dd in (0,1,-1):
        d=(dt.date.fromisoformat(c["startTime"][:10])+dt.timedelta(days=dd)).isoformat()
        if (d,a,b) in idx: ok+=1; break
        if (d,b,a) in idx: rev+=1; break
print("KHLORIENT ok", ok, "reversed", rev)
for d in (day, day+dt.timedelta(1)):
    print("KHLFIX", d, A.fixtures(d))
