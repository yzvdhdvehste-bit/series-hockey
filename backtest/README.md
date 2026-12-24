# Backtest de la stratégie des séries

`python backtest/backtest.py` rejoue le moteur du rapport (`scan_series` de `series_hockey.py`, mêmes réglages `CFG`)
jour par jour sur des saisons passées, contre de vraies cotes de clôture, sans jamais utiliser un match futur.
Les données (gratuites) sont téléchargées une fois dans `backtest/data/` (ignoré par git).

Résultats : `resultats/resume.json`, `resultats/paris.csv` (chaque pari simulé), `resultats/verdict.png`.

## Verdict (décembre 2026)

| Marché | Saisons | Paris retenus | Proba annoncée | Gagnés | Proba bookmaker | Rentabilité (clôture) | Type Winamax |
|---|---|---|---|---|---|---|---|
| NHL vainqueur | 2016-17 → 2021-22 | 482 | 70 % | 52 % | 56 % | −7,8 % ± 4,1 | −10,0 % |
| NBA vainqueur | 2016-17 → 2021-22 | 491 | 73 % | 53 % | 54 % | −2,8 % ± 4,7 | −5,7 % |
| Premier League vainqueur | 2019-20 → 2025-26 | 34 | 74 % | 53 % | 55 % | −6,9 % ± 16 | −3,8 % |
| Premier League vainqueur ou nul | 2019-20 → 2025-26 | 299 | 76 % | 52 % | 55 % | −5,6 % ± 5,6 | −8,5 % |

- La stratégie perd de l'argent sur tous les marchés testés, et pas mieux qu'en pariant au hasard (marge du bookmaker ≈ −4 à −5 %).
- La « proba réaliste » surestime fortement : 70 % annoncés pour 52 % gagnés en NHL.
- Le filtre value (proba × cote ≥ 1,05) aggrave le problème : il garde justement les paris où le modèle
  contredit le plus le bookmaker, et c'est le bookmaker qui a raison.
- Marchés joueurs NHL (2024-25, 2025-26, sans cotes historiques gratuites) : « point » annoncé à 65-70 % → 64 % réel,
  70-80 % → 67 % réel ; « passeur » annoncé 60-70 % → 50 % réel. Surestimation de 3 à 15 points.
- « Type Winamax » = cote de clôture − 3 % (marge Winamax plus forte que les livres US).

Sources : panneau « The Closing Line » (github.com/ethanbell528-cmd/fda-project-1) : NHL Stats API, cotes
SportsbookReviewsOnline (archive), football-data.co.uk.

## Marchés du rapport (24 décembre 2026)

`backtest/marches_test.py` (workflow « Test des marchés sur les matchs passés ») rejoue le vrai code du rapport sur 2025-26
(réglage) et 2026-27 (contrôle) : 483 531 paris simulés, foot, NHL, AHL, KHL (saison en cours seulement) et NBA.
Synthèse : `resultats/marches.json`, détail : `resultats/marches_detail.json`.

- Les probas annoncées se réalisent à quelques points près. Exceptions corrigées par `calibration.json` : buteurs, passeurs, points (hockey), buteurs et tirs (foot).
- Là où de vraies cotes existent, on perd : gagnant ou nul −4,7 %, remboursé si nul −5,8 %, vainqueur NBA −6,6 % ; les paris « value » perdent encore plus.
- La cote seule prévoit mieux que le modèle : quand elle est connue, elle pèse 90 % dans la proba affichée.
- Les séries aident un peu pour les joueurs et les périodes NBA ; pour les marchés d'équipe au foot, au 1er tiers et pour le vainqueur NBA, elles n'aident pas et ne changent plus la proba.
- Palier de la montante : 821 paliers simulés, 70 % réussis (sans vraies cotes).
