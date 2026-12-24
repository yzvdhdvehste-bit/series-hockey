# Séries sport (hockey, football, NBA)

Rapport quotidien des paris du jour (séries + probabilités), envoyé chaque jour vers 8 h (Paris) sur Telegram, pour tous les matchs de 8 h à 8 h le lendemain.
Le lancement vient d'une tâche planifiée du projet Claude « ps » ; la planification GitHub ne sert que de secours.
`series_joueurs.py` affiche en plus dans le journal les séries des joueurs NHL (point, passe, but).
Chaque série affiche sa taille d'échantillon et une « proba réaliste » ramenée vers la moyenne de saison et de ligue.

| Sport | Compétitions | Marchés | Source |
|---|---|---|---|
| Football | Ligue 1, Liga, Bundesliga, Serie A, Premier League | les deux équipes marquent, gagnant ou nul, remboursé si nul, plus de 1,5 but en 1re mi-temps, tirs et tirs cadrés de l'équipe (plus de X), buteur (fun) | API publique ESPN (non officielle) |
| Hockey | NHL, AHL, KHL | point, passe, but d'un joueur ; équipe qui marque au 1er tiers. Jamais le nombre de buts | API NHL, HockeyTech, PDF khl.ru |
| Basket | NBA | points par quart-temps et par mi-temps, points d'un joueur, gagnant | API publique ESPN (non officielle) |

- Les marchés sont calculés dans `marches.py` : modèle de proba corrigé par la série réelle des 20 derniers matchs.
- Les coupes d'Europe ne servent que d'historique aux clubs.
- ESPN n'est pas une API officielle : elle peut changer ou couper sans prévenir. Une compétition en panne apparaît « erreur » dans la couverture, le reste du rapport part quand même.

- Secrets requis (Settings → Secrets and variables → Actions) : `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`
- Lancer à la main : onglet Actions → « Rapport series hockey » → Run workflow

## Suivi des gains et pertes (CRM)

- Chaque jour, les paris du rapport sont enregistrés dans `suivi/paris/`, avec la cote Winamax du moment.
- Le lendemain à midi, `suivi.py` les règle avec les vrais scores, met à jour `suivi/historique.json` et envoie sur Telegram le récap de la veille + le CRM (`suivi/paris_pour_le_goat.html`, rapport « Paris pour le goat » : fiche par match, Tout › Sport › Ligue, bénéfice en % de la mise).
- Cotes : `cotes_winamax.py` via OddsPapi (secret `ODDSPAPI_KEY`, formule gratuite, 250 requêtes/mois), cote Winamax (Betclic est refusé par la formule gratuite). Sans cote disponible, cote estimée = 1 ÷ (proba × 1,07), marquée « estimée ».

## Modèle de proba (depuis décembre 2026)

Les séries ont été remplacées par un modèle (`modele.py`, `analyse_modele.py`), car le backtest (`backtest/`) a montré qu'elles perdaient de l'argent.

- Chaque équipe a une force d'attaque et de défense sur toute la saison, la forme récente pesant plus, corrigée par l'adversaire, le domicile (et l'avantage propre à l'équipe à domicile / à l'extérieur en foot et NBA) et la fatigue (2e match en 2 soirs).
- Joueurs : buts, passes, points par match (récents pondérés) × défense adverse. Blessures ESPN (NHL, NBA) : absent retiré, incertain signalé. Gardiens partants NHL : DailyFaceoff.
- Les probas sont calibrées sur les saisons passées (ramenées vers la fréquence de la ligue quand le modèle est trop sûr de lui).
- Chaque pari liste ses arguments pour (✅) et ce qui le contredit (⚠️) : forme, bilan domicile/extérieur, face-à-face, séries en cours, fatigue, absents, gardien.
- Sélection : cote entre 1,30 et 2,00, 5 paris au plus par sport, un seul par match, 2 du même type au plus ; puis 3 paris 🎲 fun au plus par sport, cote 1,70 à 4,00 (buteurs au foot, joueurs au hockey). La value (proba × cote) est affichée à titre indicatif, elle ne filtre pas.
- Mise : quart de Kelly en unités (1 u = 1 % de la bankroll), entre 0,5 et 2 u, moins 0,25 u par contre-indication. Le CRM calcule le bénéfice avec ces mises.
- CLV : `clv.py` (workflow « Cote de clôture », 20 h 15 Paris, 1 requête OddsPapi) relève la cote une seconde fois ; CLV positive = la cote a baissé après le pari.

## Montante

Chaque jour, `suivi.py` choisit un palier parmi les paris du jour (cote 1,30 à 1,60, la plus forte proba, vraie cote Winamax en priorité). Départ 10 €, 5 paliers, la mise suivante = mise + gains ; palier perdu = retour à 10 €. Réglages : `MONTANTE` dans `suivi.py`.

## Alertes live (depuis le 9 décembre 2026)

`live.py` (workflow « Alertes live ») surveille **tous** les matchs en cours toutes les 30 s et envoie une alerte Telegram quand il voit une occasion. Aucun appel à une IA : c'est un script, donc zéro token.

- Compétitions : les 5 grands championnats de foot, NHL, AHL et NBA. KHL : pas de stats live gratuites, donc pas d'alertes.
- Foot : une équipe domine mais est menée ou à égalité → les deux équipes marquent, gagnant ou nul, ou remboursé si nul ; match très ouvert avec 1 but → plus de 1,5 but en 1re mi-temps.
- Hockey : une équipe domine aux tirs → elle marque encore. NBA : favori mené de 3 à 10 points → gagnant.
- Anti-spam : la situation doit tenir 2 lectures de suite, 2 alertes au plus par match, 15 min de jeu entre deux alertes d'un même match, 40 par jour au plus. Tous les seuils sont dans `CFG` en haut de `live.py`.
- Cote : réponds à l'alerte sur Telegram avec la cote (« 2,10 ») ou « non » si tu ne joues pas. Sans réponse, l'alerte compte avec la cote minimale estimée.
- Suivi : `suivi/live/alertes.json`, réglé à la fin du match. Le rapport de midi a une rubrique « ⚡ Live » et les lives comptent dans le bilan global (1 unité par alerte).
- Hébergement : `rapport.yml` lance la surveillance chaque matin. Elle attend le premier match, se passe le relais toutes les 5 h 45 et s'arrête quand il n'y a plus de match d'ici le lendemain 8 h.
- Test : onglet Actions → « Alertes live » → Run workflow → cocher « Envoyer seulement une alerte de test ».
