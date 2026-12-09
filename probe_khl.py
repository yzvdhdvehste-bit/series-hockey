import datetime as dt, khl, analyse_modele as AM, series_hockey as sh, cotes_winamax as cw
A=khl.KHLAdapter()
for d in (dt.date(2026,12,15), dt.date(2026,12,16)):
    res, st = AM.candidats(A, d); print("KHLST", d, st, len(res))
    cw.ajouter_cotes(res)
    for f in sorted(res, key=lambda f:-f["real"])[:15]:
        print("KHLBET", f["fixture"]["home"], "-", f["fixture"]["away"], "|", f["market"], "|", f["detail"], "| proba", round(f["real"],2), "| cote", f.get("cote"), f.get("cote_est"))
    sel = AM.selection(res); print("KHLSEL", len(sel), [(f["detail"], round(f["real"],2), f.get("cote") or f.get("cote_est")) for f in sel])
