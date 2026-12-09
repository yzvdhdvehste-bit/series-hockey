"""Graphique du verdict (pip install matplotlib) : python backtest/graphique.py"""
import json
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
d = json.load(open(Path(__file__).resolve().parent / "resultats" / "resume.json", encoding="utf-8"))
S = d["sports"]
rows = [("NHL vainqueur", S["nhl"]["Vainqueur"]), ("NBA vainqueur", S["nba"]["Vainqueur"]),
        ("Foot PL vainqueur", S["epl"]["Vainqueur"]), ("Foot PL vainqueur ou nul", S["epl"]["Vainqueur ou nul"])]
fig, axes = plt.subplots(2, 1, figsize=(6.4, 9.4), dpi=200)
ax = axes[0]
labels = [r[0] for r in rows]
ann = [r[1]["strategie_cloture"]["proba_annoncee"] * 100 for r in rows]
real = [r[1]["strategie_cloture"]["taux"] * 100 for r in rows]
book = [r[1]["strategie_cloture"]["proba_bookmaker"] * 100 for r in rows]
y = range(len(rows))
ax.barh([i + 0.27 for i in y], ann, 0.26, color="#9aa7b8", label="Proba annoncée par le rapport")
ax.barh(list(y), book, 0.26, color="#4a7bd0", label="Proba du bookmaker (cote)")
ax.barh([i - 0.27 for i in y], real, 0.26, color="#e0563b", label="Taux réellement gagné")
for i in y:
    ax.text(ann[i] + 1, i + 0.27, f"{ann[i]:.0f} %", va="center", fontsize=8, color="#555")
    ax.text(book[i] + 1, i, f"{book[i]:.0f} %", va="center", fontsize=8, color="#4a7bd0")
    ax.text(real[i] + 1, i - 0.27, f"{real[i]:.0f} %", va="center", fontsize=8, color="#e0563b", weight="bold")
ax.set_yticks(list(y)); ax.set_yticklabels(labels, fontsize=9); ax.invert_yaxis()
ax.set_xlim(0, 100); ax.set_xlabel("%")
ax.set_title("Paris retenus par la stratégie actuelle\n(proba ≥ 65 %, cote ≥ 1,35, value ≥ 1,05)", fontsize=10)
ax.legend(fontsize=7.5, loc="upper center", bbox_to_anchor=(0.45, -0.13), ncol=2, frameon=False)
for s in ("top", "right"): ax.spines[s].set_visible(False)
ax = axes[1]
roi = [r[1]["strategie_cloture"]["roi"] * 100 for r in rows]
roiw = [r[1]["strategie_winamax"]["roi"] * 100 for r in rows]
n = [r[1]["strategie_cloture"]["paris"] for r in rows]
ax.barh([i + 0.2 for i in y], roi, 0.38, color="#e0563b", alpha=0.55, label="Aux cotes de clôture")
ax.barh([i - 0.2 for i in y], roiw, 0.38, color="#e0563b", label="Aux cotes type Winamax (−3 %)")
for i in y:
    ax.text(min(roi[i], roiw[i]) - 0.4, i, f"{roiw[i]:+.1f} %\n{n[i]} paris", va="center", ha="right", fontsize=8)
ax.axvline(0, color="#333", lw=0.8)
ax.set_yticks(list(y)); ax.set_yticklabels(labels, fontsize=9); ax.invert_yaxis()
ax.set_xlim(-16, 3); ax.set_xlabel("Rentabilité (bénéfice ÷ mises)")
ax.set_title("Résultat sur 6 à 7 saisons passées", fontsize=10)
ax.legend(fontsize=7.5, loc="upper center", bbox_to_anchor=(0.45, -0.13), ncol=2, frameon=False)
for s in ("top", "right"): ax.spines[s].set_visible(False)
fig.tight_layout()
fig.savefig(Path(__file__).resolve().parent / "resultats" / "verdict.png")
