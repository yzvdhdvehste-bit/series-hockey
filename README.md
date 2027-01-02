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
- Cotes : `cotes_winamax.py` via OddsPapi (secret `ODDSPAPI_KEY`, formule gratuite, 250 requêtes/mois), cote Winamax (Betclic est refusé par la formule gratuite). Sans aucune cote, cote estimée = 1 ÷ (proba × 1,15), marquée « estimée ».

## Modèle de proba (depuis décembre 2026)

Les séries ont été remplacées par un modèle (`modele.py`, `analyse_modele.py`), car le backtest (`backtest/`) a montré qu'elles perdaient de l'argent.

- Chaque équipe a une force d'attaque et de défense sur toute la saison, la forme récente pesant plus, corrigée par l'adversaire, le domicile (et l'avantage propre à l'équipe à domicile / à l'extérieur en foot et NBA) et la fatigue (2e match en 2 soirs).
- Joueurs : buts, passes, points par match (récents pondérés) × défense adverse. Blessures ESPN (NHL, NBA) : absent retiré, incertain signalé. Gardiens partants NHL : DailyFaceoff.
- Les probas sont calibrées sur les saisons passées (ramenées vers la fréquence de la ligue quand le modèle est trop sûr de lui).
- Chaque pari liste ses arguments pour (✅) et ce qui le contredit (⚠️) : forme, bilan domicile/extérieur, face-à-face, séries en cours, fatigue, absents, gardien.
- Sélection (24/12/2026) : un pari n'est **conseillé** que si la vraie cote Winamax paie plus que les chances ne le justifient (chances ≥ 1 ÷ cote + 3 points, `avantage_min`). Cote de 1,30 à 2,00, 3 paris au plus par sport, un par match, plus 2 paris 🎲 fun (1,70 à 4,00). Rien ne passe : aucun pari ce jour-là.
  - Chances retenues : moitié modèle, moitié bookmaker (90 % bookmaker sur les marchés testés). Modèle plus de 15 points au-dessus du bookmaker : pari écarté, il lui manque sans doute une info.
  - **À vérifier** : pas de cote Winamax. Le rapport donne la cote à partir de laquelle jouer, avec un repère Unibet quand il existe.
  - **Pour info** : vainqueur NBA, gagnant ou nul et remboursé si nul ont perdu aux vraies cotes sur les saisons passées. Montrés, jamais conseillés, hors bilan, hors montante, plus d'alerte live.
- Mise : quart de Kelly en unités (1 u = 1 % de la bankroll, `BANKROLL` dans `suivi.py`), 1 u au plus tant que le marché n'a pas fait ses preuves, 3 u ensuite.

## Joueurs NHL et NBA (25/12/2026)

`joueurs_plus.py` calcule les chances des joueurs NHL et les points attendus des joueurs NBA avec des critères testés un par un par `backtest/joueurs_test.py` : 6 319 matchs de 2024-25 à 2026-27, réglage sur les saisons passées, contrôle sur 2026-27 (13 296 matchs de joueurs NHL, 2 428 NBA).

- NHL, gardés : saison passée, force de l'équipe, temps de jeu, tirs, avantage numérique. Écartés car sans effet mesurable une fois le reste connu : gardien adverse, coéquipiers absents, fatigue (ils restent affichés).
- NBA, gardés : tirs tentés, saison passée, coéquipiers absents, titulaire, adversaire et rythme, domicile et fatigue. Écartés : minutes récentes, cote du match.
- Erreur de prévision (log-loss) en contrôle : point 0,6113 → 0,5998 ; buteur 0,4128 → 0,4011 ; passeur 0,5391 → 0,5275 ; 2 points 0,2820 → 0,2714 ; points NBA 0,6109 → 0,5973. Les chances annoncées se réalisent tranche par tranche. Rentabilité inconnue : pas de cotes passées sur ces marchés.
- Vainqueur NBA : aucun critère ajouté ne fait mieux que la cote.
- KHL et AHL gardent l'ancien calcul (pas de temps de jeu ni de saison passée dans nos données).
- À refaire en début de saison : `feuilles NHL`, `feuilles NBA` (dans Actions), puis `regle`.

## Tirs cadrés par joueur NHL (1/1/2027)

- `joueurs_plus.NHL.tirs` : tirs attendus ce soir (tirs et temps de jeu du joueur, tirs laissés par l'adversaire, domicile, fatigue…), puis chances d'en faire 2, 3 ou 4 et plus (loi binomiale négative). Réglage et contrôle : `python backtest/tirs_test.py dossier`. Contrôle sur 2026-27 : chances justes à 1 ou 2 points près entre 60 et 85 %. Deux joueurs de deux matchs différents : le produit des chances est juste aussi.
- Cotes : bet365.fr (une requête par lecture). Le marché ouvre entre 7 h 45 et 10 h : le matin, les paris étudiés sont gardés dans `suivi/tirs.json` ; `live.py` lit les cotes à 10 h 40 (puis 12 h 30 et 15 h si elles manquent), choisit et envoie un message Telegram.
- Résumé à côté de chaque pari (`resume`) : 10 derniers matchs et moyenne, 5 derniers au même lieu, tirs concédés par l'adversaire, confrontations (`tirs_h2h.json` pour les saisons 2024-25 et 2025-26). Testés comme critères en plus : aucun gain utile (erreur 0,6134 → 0,6131), la moyenne du joueur, ses 10 derniers matchs et les tirs concédés sont déjà dans le calcul.
- Choix des paris : d'abord le nombre de critères de Hugo remplis (sur 5), puis la cote. Les chances affichées restent celles du calcul testé.
- Étiquettes (`tirs_joueurs.py`) : cible (cote bet365 de 1,17 à 1,45 : elle sert de repère, Hugo ne joue qu’à 1,30 ou plus sur son site), un peu moins safe (jusqu'à 1,70), value du jour (seulement si la cote dépasse la cote mini), petit combiné de deux matchs différents. Joueur absent : combiné annulé dans le suivi.
- Aucune cote passée sur ce marché : la rentabilité n'est pas connue, le carnet de cotes la dira.

## Carnet de cotes

`carnet.py` garde chaque matin toutes les vraies cotes lues (`suivi/cotes/<jour>.json`), les règle le lendemain et tient le rendement de chaque marché (`suivi/cotes/bilan.json`). Il faut au moins 100 paris réglés et un rendement positif pour dire qu'un marché rapporte.

Quota OddsPapi (250 requêtes par mois) : 2 requêtes Winamax et 1 repère Unibet le matin, 2 au plus pour le second contrôle. Le compte du mois est dans ces fichiers ; à partir de 210, seules les cotes Winamax du matin continuent.

## Second contrôle

`verif.py`, appelé par `live.py`, revoit chaque pari environ 55 min avant le match, et à 22 h 30 pour les matchs de la nuit : compositions officielles (foot), blessures ESPN (NBA, NHL), match reporté, cote relue une fois. Joueur absent ou remplaçant : pari retiré et message Telegram. Rien pour les absents en AHL et KHL (pas de source gratuite).

## Débrief et alertes sur mesure

- `debrief.py` : chaque matin, chaque pari de la veille reçoit un verdict (solide, de justesse, malchance, mauvaise analyse) d'après l'écart à la ligne et ce qui s'est passé dans le match. Fichier `suivi/debrief/<jour>.json`, résumé sur Telegram.
- `alertes_perso.py` : un message « Alertes : nom ; nom ; nom » envoyé au bot est épinglé et sert de liste. Le matin, une belle série (8 sur 10 récents, 60 % de chances au moins) déclenche un message. La liste n'est ni dans le dépôt, ni dans les journaux. Les jours sans match, le bot ne répond pas tout de suite : la liste est lue au plus tard avec le rapport de 8 h.

## Tennis

Test de `backtest/tennis_test.py` (24/12/2026, 48 852 matchs ATP et WTA de 2022 à 2026, ESPN) : modèle Elo général + surface, face-à-face, fatigue, absence. Sur 2026, les chances annoncées pour le vainqueur se réalisent (64,2 % annoncés, 64,5 % réels chez les hommes ; 64,8 % et 65,2 % chez les femmes). La forme sur 10 matchs n'apporte rien de plus. Les marchés en sets sont trop optimistes : 36 % des matchs vont au 3e set, le calcul en attendait 47 %. Pas de cotes passées dans ce test : aucun pari tennis conseillé tant que la rentabilité n'est pas connue.

`tennis.py` : depuis le 2 janvier 2027 (demande de Hugo), les matchs des 24 prochaines heures donnent des paris dans « tous les paris » : le joueur le plus probable à une cote Winamax de 1,30 à 2 (6 au plus), et en fun un outsider au-dessus de sa cote mini (2 au plus). Jamais dans le « safe » : rentabilité inconnue. Chaque pari a un résumé (niveau, 10 derniers matchs, surface, face-à-face, fatigue) et sa cote d'équilibre. Toutes les cotes vont aussi dans le carnet. 1 requête OddsPapi par jour. Résultats : tableaux ESPN, et bandeau des scores ESPN pour la United Cup. Niveaux recalculés à partir de `cache/tennis.json`.

## Petits marchés

- Marge des bookmakers français, relevée le 24/12/2026 sur 50 matchs environ : 12 à 18 % chez Winamax et Unibet (NBA 16 %, hockey 15 %, foot 13 %), contre 5 à 6 % dans les cotes du test sur les saisons passées. Le calcul enlève maintenant la marge lue sur chaque marché, 15 % quand elle est inconnue.
- `backtest/petits_marches.py` : 14 729 matchs de foot (2024-25 à décembre 2026), cotes Bet365. Le modèle n'ajoute rien à la cote, ni dans les 5 grands championnats, ni dans 17 petits. Marge de 5,6 % dans les grands et de 7,9 % dans les petits. Les paris que le modèle seul trouve bons perdent 11 % dans les deux cas. Entre 1,30 et 2,00, un pari au hasard perd 4 à 5 %, contre 7 à 9 % sur toutes les cotes.
- « Les deux équipes marquent au 1er tiers », contrôle sur les matchs joués : AHL 2025-26, 973 matchs, « non » annoncé 66,4 % et réel 66,7 % ; AHL 2026-27, 322 matchs, 69,3 % et 69,3 % ; KHL 2026-27, 286 matchs, 75,5 % et 73,8 %. En NHL, « oui » arrive 3 points de plus que prévu sur les deux saisons (1 479 matchs) : le calcul y est un peu prudent.
- AHL et KHL : pas de cotes passées gratuites, donc pas de test possible. Winamax propose l'AHL (résultat, périodes, les deux équipes marquent) et rien n'a été vu pour la KHL ; Unibet a les deux. `carnet.py` suit le rendement par championnat (`ligues` dans `suivi/cotes/bilan.json`).

## Remise à zéro du bilan

`BILAN_DEPUIS` dans `suivi.py` : seuls les paris datés de ce jour ou après comptent dans le bilan (Telegram, rapport, montante, appli). `historique.json` garde tout.

## Deux parties

- `safe` : 3 paris au plus, tous sports confondus, cote connue (Winamax, sinon repère Unibet) au-dessus de la cote mini. Souvent vide.
- `large` : la meilleure idée de chaque match (12 par compétition au plus), des paris fun (buteur, 2 points ou plus) et un marché perdant de chaque type pour information. Avantage non prouvé, pas un conseil. Comptés à 0,5 unité.
- Marchés mis en premier (25/12/2026) : points et buteurs en hockey, points d'un joueur en NBA, plus le vainqueur NBA de chaque match (dans `large` seulement : il a perdu 6,6 % sur les saisons passées). Cote de 1,40 au moins dans `large`. Les plus ou moins de points par quart-temps et mi-temps ne sont plus proposés ni joués en montante, seulement suivis dans le carnet.
- Bilan par partie ; « Tous les paris » comprend le safe. Les cotes estimées retirent 15 % de marge.

## Montante

Chaque jour, `suivi.py` choisit un palier parmi les paris du jour (cote 1,30 à 1,60, la plus forte proba, vraie cote Winamax en priorité). Départ 5 €, 5 paliers, la mise suivante = mise + gains ; palier perdu = retour au départ, palier retiré avant le match = même palier le lendemain. Réglages : `MONTANTE` dans `suivi.py`.

## Alertes live (depuis le 9 décembre 2026)

`live.py` (workflow « Alertes live ») surveille **tous** les matchs en cours toutes les 30 s et envoie une alerte Telegram quand il voit une occasion. Aucun appel à une IA : c'est un script, donc zéro token.

- Compétitions : les 5 grands championnats de foot, NHL, AHL et NBA. KHL : pas de stats live gratuites, donc pas d'alertes.
- Foot : une équipe domine mais est menée sans avoir marqué → les deux équipes marquent ; match très ouvert avec 1 but → plus de 1,5 but en 1re mi-temps.
- Hockey : une équipe domine aux tirs → elle marque encore. NBA : plus d'alerte depuis le 24/12/2026 (la seule portait sur le vainqueur, marché perdant).
- Anti-spam : la situation doit tenir 2 lectures de suite, 2 alertes au plus par match, 15 min de jeu entre deux alertes d'un même match, 40 par jour au plus. Tous les seuils sont dans `CFG` en haut de `live.py`.
- Cote : réponds à l'alerte sur Telegram avec la cote (« 2,10 ») ou « non » si tu ne joues pas. Sans réponse, l'alerte compte avec la cote minimale estimée.
- Suivi : `suivi/live/alertes.json`, réglé à la fin du match. Le rapport de midi a une rubrique « ⚡ Live » et les lives comptent dans le bilan global (1 unité par alerte).
- Hébergement : `rapport.yml` lance la surveillance chaque matin. Elle attend le premier match, se passe le relais toutes les 5 h 45 et s'arrête quand il n'y a plus de match d'ici le lendemain 8 h.
- Test : onglet Actions → « Alertes live » → Run workflow → cocher « Envoyer seulement une alerte de test ».
