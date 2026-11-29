# Bot Discord – alertes de ventes WikiMasters

Le bot récupère les **ventes du marketplace** de wiki-masters.com et prévient
dans un salon Discord quand une **carte que tu as choisie** apparaît en vente.

## Important (règles du site)
Les règles de WikiMasters (section 3) interdisent les bots, scripts et
l'interception du trafic. La source `site` se connecte donc **avec ton compte**
et peut entraîner un bannissement. Le plus sûr est de demander une API ou une
autorisation à support@wiki-masters.com, puis de brancher cette API dans
`sources.py`. Tant que tu n'as pas d'accord, reste en `SOURCE=mock`.

## Installation
1. Crée le bot sur https://discord.com/developers/applications (onglet Bot,
   copie le token) puis invite-le avec les scopes `bot` et `applications.commands`.
2. Dans le dossier :
   ```
   pip install -r requirements.txt
   copy .env.example .env    # puis remplis le token et tes identifiants WikiMasters
   python bot.py
   ```
3. Dans Discord, utilise `/canal #salon` pour choisir où arrivent les alertes.
4. Ajoute des cartes avec `/suivre carte:Chat`.

## Commandes
- `/canal #salon` : salon des notifications (admin)
- `/notifications mode:MP` : choisir entre ping `@` dans le salon et message privé
- `/suivre carte:Chat pourcentage:20` : suivre les ventes d'une carte
  (autocomplétion sur les vrais noms de cartes ; tape quelques lettres puis
  choisis dans la liste). `pourcentage` est le **seuil propre à cette carte** :
  - `0` (ou rien) = notifier seulement au **prix de référence ou en dessous** ;
  - `20` = notifier seulement si la vente est **au moins 20 % sous** le prix de
    référence.
  Relance `/suivre` sur la même carte avec un autre pourcentage pour l'ajuster.
- `/oublier carte:Chat` : ne plus suivre une carte
- `/liste` : voir tes cartes suivies et leur seuil

## Fonctionnement
- Toutes les `POLL_SECONDS` secondes, le bot fait une **recherche ciblée**
  (`/api/marketplace?q=...`) pour chaque carte suivie, au lieu de parcourir
  les milliers d'annonces du site.
- **Prix de référence** : moyenne de la dernière semaine de ventes de la carte
  et de la même rareté, d'après l'historique officiel du site
  (`/api/marketplace/cards/{id}/price-history`). Sans historique, le bot prend
  la **médiane des autres annonces actives** de la même carte et rareté.
- Une annonce **au-dessus du prix de référence** n'est jamais notifiée, et
  chaque membre peut exiger un pourcentage de réduction différent par carte.
- Si aucun prix de référence n'existe (carte très rare, aucune vente passée),
  l'alerte est envoyée avec la mention « référence inconnue ».
- Le prix de référence est mis en cache `REF_CACHE_HEURES` heures.
- Une vente n'est annoncée qu'une seule fois (table `vente_vue`). Tant que son
  prix est trop haut, elle n'est pas marquée vue : si le prix baisse, elle
  pourra être notifiée plus tard.
- Au premier démarrage, les ventes déjà en ligne sont mémorisées sans être
  annoncées. Mets `NOTIFIER_EXISTANTES=1` pour les annoncer aussi.
- Quand tu ajoutes une carte, ses ventes déjà en ligne peuvent être annoncées
  une fois (comportement utile pour vérifier que tout marche).

## Session WikiMasters (obligatoire)

Le site protège sa connexion email/mot de passe par un **captcha** : le bot ne
peut donc pas se connecter seul. Il réutilise la session de ton navigateur.

1. Connecte-toi normalement sur https://wiki-masters.com (dans Chrome, Edge,
   Firefox…).
2. Ouvre la console du navigateur : `F12` → onglet **Console**.
3. Colle cette ligne et appuie sur Entrée (elle copie le cookie de session) :
   ```js
   copy(document.cookie.split('; ').filter(c => c.startsWith('sb-')).map(c => c.split('=').slice(1).join('=')).join(''))
   ```
4. Dans `.env`, colle la valeur après `WIKIMASTERS_COOKIE=` (une seule ligne,
   sans guillemets), puis enregistre.
5. Vérifie avec `tester-connexion.bat`, puis lance `launch.bat`.

Le bot renouvelle ensuite la session tout seul et la garde dans
`.wm_session.json`. Si le site te déconnecte (ou si tu changes de mot de passe),
recommence l'étape 3 pour copier un cookie neuf. Ce fichier contient un accès à
ton compte : ne le partage pas.

## Vérifier la connexion WikiMasters
```
python sources.py
```
Affiche le nombre de ventes récupérées. En cas d'échec, mets `SOURCE_DEBUG=1`
dans `.env` : la réponse brute du site sera affichée. Le format du marketplace
peut changer ; l'extraction dans `sources.py` est volontairement tolérante.

## Sur un serveur Ubuntu / Debian

1. Copie le dossier du bot sur le serveur, puis :
   ```bash
   sudo apt update && sudo apt install -y python3 python3-venv python3-pip
   cd wikimasters-bot
   chmod +x launch.sh
   ./launch.sh
   ```
   Le premier lancement crée l'environnement `.venv` et un fichier `.env`.
   Édite `.env` (`nano .env`) pour mettre le token Discord et le cookie
   WikiMasters, puis relance `./launch.sh`.

2. `launch.sh` installe les dépendances dans `.venv` et démarre `bot.py`.
   Si les commandes slash n'apparaissent pas tout de suite, attends une
   minute ou redémarre Discord.

3. Pour que le bot tourne **en permanence** (même après déconnexion SSH),
   utilise le service fourni `wikimasters-bot.service` :
   ```bash
   # adapte User= et les chemins si besoin
   nano wikimasters-bot.service
   sudo cp wikimasters-bot.service /etc/systemd/system/
   sudo systemctl daemon-reload
   sudo systemctl enable --now wikimasters-bot
   journalctl -u wikimasters-bot -f    # suivre les logs
   ```
   Commandes utiles : `sudo systemctl restart wikimasters-bot`,
   `sudo systemctl stop wikimasters-bot`.

4. Vérifier la connexion WikiMasters sur le serveur :
   ```bash
   source .venv/bin/activate
   python sources.py
   ```

Note : le cookie de session et `.wm_session.json` sont liés à ton compte.
Si tu copies le dossier depuis Windows, tu peux garder `.env` et
`.wm_session.json`, mais ne les mets jamais dans un dépôt public.

## Fichiers
- `bot.py` : commandes Discord et boucle de surveillance
- `sources.py` : connexion WikiMasters + récupération des ventes
- `matching.py` : normalisation des noms de cartes
- `launch.sh` : lancement sur Ubuntu (venv + dépendances + bot)
- `wikimasters-bot.service` : service systemd pour un serveur
