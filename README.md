# LeadRadar

Radar personnel d'opportunités clients pour développeur web senior multilingue (**FR / EN / ES / PT**).  
Python 3 (bibliothèque standard + SQLite, zéro dépendance externe) + application web locale moderne (`http://127.0.0.1:8780`).

## Ce que fait LeadRadar

1. **Collecte automatique et conforme** sur les APIs officielles, forums Discourse (`.json`/`.rss`), Hacker News (Algolia), Reddit, TabNews (PT/BR) et flux RSS remote :
   - **IA, Vibe-Coding & No-Code :** Bubble Jobs, n8n Jobs & Questions, Make Hire a Pro, Cursor Forum, Replit Community, r/lovable, r/boltnew, r/replit, r/Bubble, r/n8n, r/Supabase.
   - **International (EN) :** Hacker News (*Freelancer / Seeking Freelancer*, *Who is Hiring*, *Ask HN*), r/forhire, r/SaaS, r/Entrepreneur, r/smallbusiness, Remotive, We Work Remotely.
   - **Francophone (FR) :** r/developpeurs, r/entrepreneurFR (+ alertes IMAP Malt / Free-Work / Comet / Collective / Crème de la Crème / FreelanceRepublik).
   - **Hispanophone (ES) :** r/programacion, r/devsarg (+ alertes IMAP Malt ES / Get on Brd / ForoBeta).
   - **Lusophone (PT/BR) :** TabNews API officielle, r/brdev, r/programadores.
2. **Ingestion d'alertes e-mail (IMAP SSL/TLS)** : branche tes alertes Malt, Free-Work, Comet, Arc.dev, Lemon.io, Toptal, Get on Brd ou ForoBeta directement dans le même fil, sans jamais scraper de page protégée.
3. **Capture rapide Discord & Slack (100 % conforme aux CGU)** : pas de self-bot risquant de bannir ton compte Discord. Utilise le bouton **+ Capturer Discord / Slack** (raccourci `N`) pour coller un message repéré sur Discord (Supabase, Lovable, Bolt…), Slack (No-Code France) ou LinkedIn → qualification instantanée + brouillon de réponse + ajout au CRM.
4. **Double scoring intelligent** :
   - **Heuristique multilingue instantané** (détection FR/EN/ES/PT, signaux d'achat/budget/urgence, pénalité automatique sur les auto-promos `[FOR HIRE]`).
   - **Qualification IA locale (Ajean / `llama-server`) ou API compatible OpenAI** : réutilise automatiquement Ajean (`http://127.0.0.1:8081/v1`) s'il tourne, ou démarre son propre `llama-server` léger sur un port dédié (`8083`) si VRAM et RAM sont disponibles, puis l'arrête en fin d'analyse.
5. **Générateur de réponses humaines sur mesure** (3 tons : *Aide gratuite d'abord*, *Audit forfait fixe*, *Approche directe senior* — dans la langue du client : FR, EN, ES ou PT).
6. **Mini-CRM intégré (Vue Kanban)** : suivi par statut (`À répondre`, `Répondu`, `En discussion`, `Proposition`, `Gagné`), notes privées, date de relance, valeur estimée et statistiques de performance par source.
7. **Export Briefing du jour** : génération Markdown & JSON (`exports/briefing-du-jour.md`).

## Outil Prospection (diagnostic de sites)

Deuxième outil hébergé dans la même fenêtre (menu **Prospection → Diagnostic de sites**), indépendant du radar d'annonces : sa propre base (`data/prospection.db`), ses propres routes (`/api/prospection/...`), sa propre page (`web/prospection.js`, `web/prospection.css`). Code dans `leadradar/prospection/`.

1. **Trouver** : par métier et ville (fiches OpenStreetMap, via Nominatim + Overpass ; pour les hébergements au Brésil, le registre officiel Cadastur en plus, voir `cadastur.py`) ou en collant une liste d'adresses de sites.
2. **Diagnostiquer** : une visite de la page d'accueil par site (`audit.py`) : certificat expiré ou invalide, absence de HTTPS, site non adapté aux téléphones, erreurs visibles, WordPress / Joomla / Drupal / PHP dépassés, lenteur, site injoignable, commerce qui n'a qu'une page Facebook ou Booking. Note d'opportunité de 0 à 10.
3. **Contacter** : e-mail, téléphone, WhatsApp et pages contact relevés sur le site ; message et objet d'e-mail prêts en FR / PT / ES / EN, écrits à partir d'un modèle ou par l'agent local (Ajean) s'il tourne. Rien n'est envoyé automatiquement. Offre aux commerces sans site : site simple à petit prix, puis mensualité légère avec engagement d'un an, gros travaux chiffrés à part (prix facultatifs dans les réglages de la page).
4. **Suivre** : statuts (À trier, À contacter, Contacté, A répondu, Client, Écarté), notes et date de relance. Les prospects ne sont jamais purgés.
5. **Retrouver** : chaque recherche est enregistrée (panneau « Recherches enregistrées ») et peut être affichée seule, relancée ou supprimée.

### Agences web (France)

Troisième mode de recherche (**Agences web (France)**), pour proposer un renfort en marque blanche aux agences (`leadradar/prospection/agencies.py`) :

1. **Registre officiel** (API publique « Recherche d'entreprises », sans clé) : entreprises actives d'un ou plusieurs départements dans les codes d'activité des agences web (62.01Z, 62.02A, 63.12Z, 73.11Z, 74.10Z), de 1 à 49 salariés (option : sans salarié). Les entreprises qui ont refusé la prospection commerciale au registre, celles en diffusion partielle et les entreprises individuelles sont toujours écartées.
2. **Site de l'agence** : le registre ne donne pas les sites. Les noms de domaine tirés du nom de l'entreprise sont essayés, et un site n'est retenu que si son numéro SIREN y figure (accueil ou mentions légales) ou, à défaut, si le nom est dans le titre, que le site est en français et qu'il n'affiche pas le SIREN d'une autre entreprise.
3. **Qualification** : la page d'accueil dit si c'est bien une agence web (création de sites, e-commerce, référencement, CMS…), ce qu'elle fait (WordPress, PrestaShop, SEO…), son e-mail (contact@ du domaine de préférence) et sa page recrutement ou freelances. Note de 0 à 10 : agence confirmée, WordPress, e-commerce, 3 à 49 salariés, page recrutement ; moins s'il n'y a pas d'e-mail. Hébergeurs et créateurs de sites en libre-service sont écartés.
4. **Message** : proposition de renfort, en FR / PT / ES / EN, avec une accroche tirée de ce que le site montre (« réalise des sites WordPress », « boutiques en ligne »…).

Chaque passage examine 250 entreprises par département ; les entreprises déjà en base ou déjà cherchées sans site trouvé (table `seen_refs`) sont sautées, donc « Relancer » va plus loin dans le registre. La signature peut être différente pour chaque langue de message (réglages de la page).

Couverture OpenStreetMap : inégale. Beaucoup de fiches n'ont pas de site renseigné (25 sur 133 hébergements à Búzios), et les artisans sont presque absents. Le registre Cadastur (classeur trimestriel, téléchargé dans `data/cadastur/` et rafraîchi après 60 jours) en donne 336 pour la même ville. Pour le reste, passer par « Coller des adresses ».

## Annuaire & Canaux (modifiable)

La liste des communautés, annuaires et canaux se modifie depuis la page : ajout d'un lien, modification, suppression, ordre des liens et des groupes, renommage d'un groupe, filtre par langue et recherche. La liste d'origine reste dans `COMMUNITY_DIRECTORY` (`leadradar/config.py`) ; les changements sont enregistrés à part dans `data/directory.json` (`leadradar/directory.py`, page `web/directory.js`). Un lien d'origine jamais retouché suit donc les mises à jour du code, et « Revenir à l'annuaire d'origine » efface tous les changements.

## Discord / Slack et Accès rapides (modifiables)

Les mots-clés Slack, les recherches Discord, les cinq listes de liens d'« Accès rapides » et les modèles de messages d'approche se modifient depuis leurs pages : bouton « Modifier » sur chaque liste (ajout, modification, suppression, ordre), enregistrement direct pour les mots-clés et les modèles. Les valeurs d'origine restent dans `leadradar/config.py` ; les changements sont enregistrés à part dans `data/channels.json` (`leadradar/channels.py`, page `web/channels.js`), et chaque liste peut revenir à son état d'origine.

## Sources lues dans une page publique

Certaines sources n'ont ni flux ni API : le radar lit alors leur page d'annonces comme un visiteur, avec son identité déclarée, et en extrait les annonces (404Works, Les Pépites Tech, FreelanceRepublik, Collective.work). Pour les trois dernières, la page est gardée en mémoire 20 heures (`http_get_page` dans `leadradar/collectors.py`), donc lue une fois par jour même si la collecte tourne toutes les deux heures. Si une page change de structure, la source passe en erreur dans « Sources & IMAP » au lieu de ne plus rien remonter sans rien dire. Un site qui refuse les robots n'est pas lu.

## Démarrage rapide

```powershell
cd C:\wamp64\www\leadRadar
python leadradar.py
```

Ou double-clique sur `start.bat`. L'interface s'ouvre sur `http://127.0.0.1:8780`.

### Commandes CLI utiles

```powershell
pythonw leadradar.py             # Lance le service et ouvre la fenêtre dédiée (mono-instance)
python leadradar.py --install    # Crée le raccourci Bureau, Menu Démarrer et la tâche nocturne Windows
python leadradar.py --uninstall  # Retire les raccourcis et la tâche planifiée Windows
python leadradar.py --nightly    # Lance la routine complète (collecte + IA + brouillons Top 10 + briefing)
python leadradar.py --fetch      # Collecte immédiate avec résumé par source
python leadradar.py --analyze    # Qualification IA des leads en attente
python leadradar.py --export     # Export du briefing dans exports/briefing-du-jour.md
python leadradar.py --rescore    # Recalcule le score heuristique de tous les leads (après un changement de règles)
python leadradar.py --no-open    # Serveur en fond sans ouvrir la fenêtre
```

### Raccourcis clavier dans l'interface

- `R` : Actualiser toutes les sources
- `A` : Lancer l'analyse IA
- `N` : Ouvrir la Capture rapide Discord / Slack / LinkedIn
- `/` : Rechercher dans les leads
- `Échap` : Fermer le panneau de détail / modal
