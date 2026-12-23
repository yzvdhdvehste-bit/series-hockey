# Séries sport (hockey, football, NBA)

Rapport quotidien des séries ≥ 90 %, envoyé chaque jour vers 8 h (Paris) sur Telegram, pour tous les matchs de 8 h à 8 h le lendemain.
Le lancement vient d'une tâche planifiée du projet Claude « ps » ; la planification GitHub ne sert que de secours.
`series_joueurs.py` affiche en plus dans le journal les séries des joueurs NHL (point, passe, but).
Chaque série affiche sa taille d'échantillon et une « proba réaliste » ramenée vers la moyenne de saison et de ligue.

| Sport | Compétitions | Marchés | Source |
|---|---|---|---|
| Hockey | NHL (+ ligues ajoutées dans `series_hockey.py`) | vainqueur, buteur, passeur, point | API officielle NHL |
| Football | Premier League, Bundesliga, Ligue 1, Liga, Ligue des champions, Ligue Europa, Ligue Europa Conférence | vainqueur (90 min), vainqueur ou nul, les deux équipes marquent (oui/non), plus/moins de buts, buteur, joueur décisif, tirs et tirs cadrés de l'équipe (plus/moins) | API publique ESPN (non officielle) |
| Basket | NBA | vainqueur, vainqueur du 1er quart-temps, points de l'équipe et total du match (plus/moins) | API publique ESPN (non officielle) |

- Football : l'historique d'un club regroupe ses matchs dans les 7 compétitions suivies (championnat + coupe d'Europe).
- Plus/moins : pour chaque équipe on garde la ligne la plus exigeante qui tient encore la série ; les lignes que 80 % de la ligue passent sont ignorées.
- ESPN n'est pas une API officielle : elle peut changer ou couper sans prévenir. Une compétition en panne apparaît « erreur » dans la couverture, le reste du rapport part quand même.

- Secrets requis (Settings → Secrets and variables → Actions) : `TELEGRAM_TOKEN`, `TELEGRAM_CHAT_ID`
- Lancer à la main : onglet Actions → « Rapport series hockey » → Run workflow

## Suivi des gains et pertes (CRM)

- Chaque jour, les paris du rapport (proba réaliste ≥ 65 %) sont enregistrés dans `suivi/paris/`, avec la cote Winamax du moment.
- Le lendemain à midi, `suivi.py` les règle avec les vrais scores, met à jour `suivi/historique.json` et envoie sur Telegram le récap de la veille + le CRM (`suivi/paris_pour_le_goat.html`, rapport « Paris pour le goat » : fiche par match, Tout › Sport › Ligue, bénéfice en % de la mise).
- Cotes : `cotes_winamax.py` via OddsPapi (secret `ODDSPAPI_KEY`, formule gratuite, ~3 requêtes/jour). Sans cote Winamax disponible, cote estimée = 1 ÷ (proba × 1,07), marquée « estimée ».

## Modèle de proba (depuis décembre 2026)

Les séries ont été remplacées par un modèle (`modele.py`, `analyse_modele.py`), car le backtest (`backtest/`) a montré qu'elles perdaient de l'argent.

- Chaque équipe a une force d'attaque et de défense sur toute la saison, la forme récente pesant plus, corrigée par l'adversaire, le domicile (et l'avantage propre à l'équipe à domicile / à l'extérieur en foot et NBA) et la fatigue (2e match en 2 soirs).
- Joueurs : buts, passes, points par match (récents pondérés) × défense adverse. Blessures ESPN (NHL, NBA) : absent retiré, incertain signalé. Gardiens partants NHL : DailyFaceoff.
- Les probas sont calibrées sur les saisons passées (ramenées vers la fréquence de la ligue quand le modèle est trop sûr de lui).
- Chaque pari liste ses arguments pour (✅) et ce qui le contredit (⚠️) : forme, bilan domicile/extérieur, face-à-face, séries en cours, fatigue, absents, gardien.
- Sélection : cote Winamax entre 1,35 et 2,00, 3 à 5 paris par sport, un seul par match, 2 du même type au plus. La value (proba × cote) est affichée à titre indicatif, elle ne filtre pas.
- Mise : quart de Kelly en unités (1 u = 1 % de la bankroll), entre 0,5 et 2 u, moins 0,25 u par contre-indication. Le CRM calcule le bénéfice avec ces mises.
- CLV : `clv.py` (workflow « Cote de clôture », 20 h 15 Paris, 1 requête OddsPapi) relève la cote une seconde fois ; CLV positive = la cote a baissé après le pari.

## Alertes live (depuis le 9 décembre 2026)

`live.py` (workflow « Alertes live ») surveille **tous** les matchs en cours toutes les 30 s et envoie une alerte Telegram quand il voit une occasion. Aucun appel à une IA : c'est un script, donc zéro token.

- Sources live gratuites : foot ESPN, seulement les compétitions sérieuses proposées sur Winamax (`LIVE_FOOT` dans `live.py` : 1re et 2e divisions des grands pays, coupes d'Europe et nationales, MLS, Brésil, Argentine, Mexique, sélections ; jamais de jeunes ni d'amicaux ; tirs, tirs cadrés, possession, corners, cartons rouges), NHL (`api-web.nhle.com/v1/score/now` : score, tirs au but, buts), NBA ESPN (score par quart-temps), AHL (HockeyTech : score, horloge, tirs et buts des matchs en cours). KHL, DEL, Liiga : pas de stats live gratuites.
- Déclencheurs : une équipe domine (tirs, tirs cadrés, possession, pression des 15 dernières minutes) mais est menée d'un but ou à égalité → prochain but, les deux équipes marquent ou victoire ; profil de la saison (combien de fois l'équipe revient quand elle encaisse le 1er but) ; total de buts (plus de X buts si le match est très ouvert, moins de X si fermé) ; NBA : favori mené de 3 à 10 points.
- Anti-spam : la situation doit tenir 2 lectures de suite, 2 alertes au plus par match, 15 min de jeu entre deux alertes d'un même match, 40 par jour au plus. Tous les seuils sont dans `CFG` en haut de `live.py`.
- Cote : réponds à l'alerte sur Telegram avec la cote (« 2,10 ») ou « non » si tu ne joues pas. Sans réponse, l'alerte compte avec la cote minimale estimée.
- Suivi : `suivi/live/alertes.json`, réglé à la fin du match. Le rapport de midi a une rubrique « ⚡ Live » et les lives comptent dans le bilan global (1 unité par alerte).
- Hébergement : le dépôt est public, donc les minutes GitHub Actions sont gratuites et illimitées. La tâche planifiée relance la surveillance toutes les 20 min ; une exécution boucle tant qu'il y a des matchs (5 h 45 au plus) et s'arrête en moins d'une minute s'il n'y a rien.
- Test : onglet Actions → « Alertes live » → Run workflow → cocher « Envoyer seulement une alerte de test ».
