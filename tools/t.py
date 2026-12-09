import datetime as dt, sports_espn as se
from series_hockey import CFG
for ad in [se.SoccerAdapter("eng.1","Premier League"), se.NBAAdapter()]:
    h=ad.history(dt.date(2026,12,9))
    last=h[-1]; print(ad.label, last["home"], last["away"], last["hs"], last["as"], last["stats"])
    res,_=ad.analyse(dt.date(2026,12,13), CFG)
    for f in res[:6]:
        g=ad.result(last["id"])
        fake={**f,"fixture":{**f["fixture"],"id":last["id"]}}
        print(f["detail"], f["check"], "->", ad.settle(fake), "| settle(game)", ad.settle(fake, last))
    print("result keys", sorted(ad.result(last["id"]).keys()))
