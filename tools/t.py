import datetime as dt, sports_espn as se
for d in ["2026-12-09","2026-12-10","2026-12-12"]:
    day=dt.date.fromisoformat(d)
    for ad in [se.NBAAdapter(), se.SoccerAdapter("eng.1","Premier League"), se.SoccerAdapter("uefa.champions","LDC")]:
        fx=ad.fixtures(day)
        print(d, ad.label, len(fx), [f"{f['away']}@{f['home']} {dt.datetime.fromisoformat(f['time_utc'].replace('Z','+00:00')).astimezone(se.PARIS):%d/%m %H:%M}" for f in fx][:14])
    h=se.NBAAdapter().history(day); print("  NBA dernier match historique", h[-1]["date"], h[-1]["home"], h[-1]["away"])
