# Séries sport (hockey, football, NBA)

Rapport quotidien des séries ≥ 90 %, envoyé chaque jour vers 12 h (Paris) sur Telegram.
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
- Le lendemain à midi, `suivi.py` les règle avec les vrais scores, met à jour `suivi/historique.json` et envoie sur Telegram le récap de la veille + le CRM (`suivi/tableau_de_bord.html` : Tout › Sport › Ligue, bénéfice en % de la mise).
- Cotes : `cotes_winamax.py` via OddsPapi (secret `ODDSPAPI_KEY`, formule gratuite, ~3 requêtes/jour). Sans cote Winamax disponible, cote estimée = 1 ÷ (proba × 1,07), marquée « estimée ».
