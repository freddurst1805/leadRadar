"""Configuration par défaut, catalogue des sources et annuaire des communautés (FR/EN/ES/PT)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = APP_DIR / "data"
WEB_DIR = APP_DIR / "web"
EXPORTS_DIR = APP_DIR / "exports"
CONFIG_PATH = APP_DIR / "config.json"
DB_PATH = DATA_DIR / "leadradar.db"
LOG_PATH = DATA_DIR / "leadradar.log"
ENGINE_PID_PATH = DATA_DIR / "engine.pid"

DEFAULT_PROFILE = (
    "Développeur web senior full-stack indépendant. "
    "Spécialité n°1 : WordPress / WooCommerce (création, refonte, migration, thèmes et plugins sur mesure, "
    "multilingue WPML, performance, sécurité, maintenance). "
    "Stack : front-end JavaScript/TypeScript, React (Next.js, Vite, React Query, Zustand), Vue, Tailwind ; "
    "back-end PHP 8 (Laravel, Filament, Symfony), Node.js (Express, WebSocket/Socket.io, Prisma), Python ; "
    "bases MySQL, PostgreSQL, SQLite ; WordPress/WooCommerce/WPML, Shopify, Joomla (reprise, migration) ; "
    "applis mobiles et de bureau (Capacitor, Electron) ; APIs REST, webhooks, Stripe, n8n/Make ; "
    "IA (LLM, RAG, agents, modèles locaux) ; tests et mise en production (Playwright, Vitest/Jest, CI/CD, Cloudflare). "
    "Le front-end React/TypeScript (interfaces, tableaux de bord, back-offices) et le back-end Node/Python font "
    "partie du métier au même titre que WordPress. "
    "Je parle couramment 4 langues : français (FR), anglais (EN), espagnol (ES) et portugais (PT). "
    "En télétravail, environ 20 h par semaine en général ; les missions longues de prestataire (freelance, "
    "contractor, régie ou forfait), même à temps plein, conviennent aussi. Seul le CDI salarié est exclu.\n"
    "Marchés prioritaires (meilleure rémunération) : France (outre-mer compris), Suisse, Chili, Belgique, Québec, Monaco, Luxembourg. Aussi : reste de "
    "l'Europe et de l'Amérique du Nord, LATAM et Brésil.\n"
    "Clients cibles : PME/TPE, e-commerçants, professions libérales, agences web (marque blanche), "
    "startups et fondateurs SaaS, acheteurs publics.\n"
    "WordPress est ma spécialité, pas ma limite : je couvre tout le web, quel que soit le CMS ou la stack "
    "(SEO technique, sécurité, performance, hébergement, maintenance, audits).\n"
    "Mes offres phares :\n"
    "1. Sites et boutiques WordPress / WooCommerce : création, refonte, migration, maintenance, "
    "sauvetage de sites piratés ou en panne.\n"
    "1 bis. SEO technique, performance et sécurité de tout site web : audit, Core Web Vitals / PageSpeed, "
    "indexation, données structurées, migrations sans perte de référencement, durcissement, nettoyage de "
    "malware, hébergement et maintenance.\n"
    "2. Applications web sur mesure (back-offices, ERP, APIs) et intégrations (paiements, CRM, comptabilité, "
    "n8n/Make, IA).\n"
    "3. Sauvetage & mise en production d'apps générées par IA / No-Code (Lovable, Cursor, Bolt, Replit, Bubble) : "
    "sécurité, authentification, paiements Stripe, performance.\n"
    "4. Audit technique, reprise de code legacy, refactoring, migrations et scalabilité.\n"
    "5. Renfort senior en marque blanche pour agences web / Tech Lead à temps partiel.\n"
    "6. Missions longues de développeur front-end React/TypeScript ou full-stack en prestataire, "
    "pour une entreprise ou via une plateforme (Arc, Timofi…)."
)

DEFAULT_OFFERS = [
    {
        "id": "web_wordpress",
        "name": "Sites & boutiques WordPress / WooCommerce, applications web sur mesure",
        "category": "web_project",
        "pitch": (
            "Création, refonte ou reprise de sites et boutiques WordPress/WooCommerce (thèmes et plugins sur mesure, "
            "multilingue, performance, sécurité), maintenance et sauvetage de sites piratés, "
            "et applications web sur mesure (Laravel, React, APIs)."
        ),
    },
    {
        "id": "seo_perf_security",
        "name": "SEO technique, performance & sécurité de sites web (tous CMS)",
        "category": "audit_legacy",
        "pitch": (
            "Audit et correction SEO technique (indexation, Core Web Vitals, données structurées, migrations sans "
            "perte de positions), optimisation des performances, durcissement sécurité, nettoyage de sites piratés, "
            "hébergement et maintenance, sur WordPress comme sur tout autre CMS ou application web."
        ),
    },
    {
        "id": "ai_rescue_audit",
        "name": "Audit & Sauvetage App IA / No-Code (Forfait 2-3 jours)",
        "category": "ai_rescue",
        "pitch": (
            "Audit complet sécurité/architecture (clés API, droits d'accès, auth, Stripe, perf) "
            "avec plan d'action priorisé et correction des blocages critiques sans tout réécrire."
        ),
    },
    {
        "id": "prod_hardening",
        "name": "Mise en production & Reprise Legacy",
        "category": "audit_legacy",
        "pitch": (
            "Stabilisation d'une codebase existante, refactoring ciblé, mise en place CI/CD, "
            "tests critiques et optimisation base de données."
        ),
    },
    {
        "id": "api_automation",
        "name": "Intégrations API, Webhooks & IA sur mesure",
        "category": "automation_api",
        "pitch": (
            "Développement des briques techniques que le no-code ne gère pas proprement : "
            "webhooks Stripe, connecteurs n8n/Make custom, agents IA et APIs robustes."
        ),
    },
    {
        "id": "fractional_lead",
        "name": "Renfort Senior / Tech Lead / Sous-traitance Agence",
        "category": "agency_partner",
        "pitch": (
            "Intervention rapide en renfort senior (FR/EN/ES/PT) pour débloquer un projet client, "
            "encadrer une équipe ou fiabiliser un livrable complexe."
        ),
    },
    {
        "id": "frontend_fullstack",
        "name": "Développeur front-end React/TypeScript ou full-stack en mission longue",
        "category": "freelance",
        "pitch": (
            "Mission de prestataire, même longue ou à temps plein : interfaces et tableaux de bord en React, "
            "Next.js et TypeScript, back-ends Node, PHP ou Python, applis mobiles Capacitor, au sein de l'équipe du client."
        ),
    },
]

# Titres à écarter sur les places de marché généralistes (Freelancer…) : pas du développement web
FREELANCE_MARKET_EXCLUDE = (
    r"(sales (call|rep|agent|executive|manager|closer)|representative|virtual assistant|data entry|appointment setter|telemarket|cold call|"
    r"lead generation|client acquisition|referral|\btest(ing|er)?\b|translat|voice ?over|video|logo|"
    r"ad campaign|\bads\b|social media|copywrit|presentation|site plan|recruit)"
)
# Missions Free-Work sur des technologies hors développement web
FREEWORK_EXCLUDE = (
    r"(\bcobol\b|mainframe|as/?400|guidewire|salesforce|servicenow|\bsap\b|\babap\b|dynamics 365|"
    r"peoplesoft|siebel|\bpega\b|mulesoft|tibco|informatica|\bqlik|power ?bi|tableau|"
    r"data (engineer|scientist|analyst)|embedded|embarqu|firmware|devops|\bsre\b|r[ée]seau|network|windev|delphi)"
)

# Sources automatiquement collectables (APIs officielles, Discourse JSON/RSS, TabNews, Get on Brd, RSS)
DEFAULT_SOURCES = [
    # --- Discourse : Forums IA, Vibe-Coding, E-commerce & No-Code (catégories exactes vérifiées) ---
    {
        "id": "discourse-bubble-jobs",
        "type": "discourse",
        "name": "Bubble · Jobs / Freelance",
        "base_url": "https://forum.bubble.io",
        "path": "/c/jobs-freelance/13.json",
        "fallback_paths": ["/latest.json"],
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "freelance",
        "limit": 30,
        "enabled": True,
    },
    {
        "id": "discourse-bubble-help",
        "type": "discourse",
        "name": "Bubble · Need Help (Blocages)",
        "base_url": "https://forum.bubble.io",
        "path": "/c/help/5.json",
        "fallback_paths": ["/latest.json"],
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "ai_rescue",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "discourse-bubble-plugins",
        "type": "discourse",
        "name": "Bubble · Plugin Builders (JS/API)",
        "base_url": "https://forum.bubble.io",
        "path": "/c/plugin-builders/26.json",
        "fallback_paths": ["/latest.json"],
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "automation_api",
        "limit": 20,
        "enabled": True,
    },
    {
        "id": "discourse-n8n-workflow",
        "type": "discourse",
        "name": "n8n · Help me Build my Workflow",
        "base_url": "https://community.n8n.io",
        "path": "/c/help-me-build-my-workflow/36.json",
        "fallback_paths": ["/latest.json"],
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "automation_api",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "discourse-n8n-jobs",
        "type": "discourse",
        "name": "n8n · Jobs",
        "base_url": "https://community.n8n.io",
        "path": "/c/jobs/13.json",
        "fallback_paths": ["/latest.json"],
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "freelance",
        "limit": 20,
        "enabled": True,
    },
    {
        "id": "discourse-n8n-questions",
        "type": "discourse",
        "name": "n8n · Questions Techniques",
        "base_url": "https://community.n8n.io",
        "path": "/c/questions/12.json",
        "fallback_paths": ["/latest.json"],
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "automation_api",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "discourse-make-questions",
        "type": "discourse",
        "name": "Make · Questions & Intégrations",
        "base_url": "https://community.make.com",
        "path": "/c/questions/66.json",
        "fallback_paths": ["/latest.json"],
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "automation_api",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "discourse-cursor",
        "type": "discourse",
        "name": "Cursor · Forum Communauté",
        "base_url": "https://forum.cursor.com",
        "path": "/latest.json",
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "ai_rescue",
        "limit": 25,
        # Désactivée (rev 1) : surtout du support et des demandes de fonctionnalités, très peu de clients
        "enabled": False,
        "rev": 1,
    },
    {
        "id": "discourse-shopify-dev",
        "type": "discourse",
        "name": "Shopify · Developer Community",
        "base_url": "https://community.shopify.dev",
        "path": "/latest.json",
        "lang": "en",
        "group": "international",
        "default_category": "automation_api",
        "limit": 25,
        "enabled": True,
    },
    # --- Hacker News (API Algolia officielle) ---
    {
        "id": "hn-freelancer",
        "type": "hn_whoishiring",
        "name": "Hacker News · Seeking Freelancer",
        "mode": "freelancer",
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 45,
        "enabled": True,
    },
    {
        "id": "hn-hiring",
        "type": "hn_whoishiring",
        "name": "Hacker News · Who is Hiring (Remote/Contract)",
        "mode": "hiring",
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 35,
        "enabled": True,
    },
    {
        "id": "hn-ask",
        "type": "hn_search",
        "name": "Hacker News · Ask HN (Prod / SaaS / Audit)",
        "tags": "ask_hn",
        "lang": "en",
        "group": "international",
        "default_category": "audit_legacy",
        "limit": 25,
        "enabled": True,
    },
    # --- International Remote (APIs publiques officielles & RSS) ---
    {
        "id": "api-remotive",
        "type": "remotive",
        "name": "Remotive · Software Dev Remote",
        "category": "software-dev",
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "api-jobicy",
        "type": "jobicy",
        "name": "Jobicy · Remote Web Developers",
        "tag": "developer",
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "api-himalayas",
        "type": "himalayas",
        "name": "Himalayas · Remote Tech & Full-Stack",
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "api-arbeitnow",
        "type": "arbeitnow",
        "name": "Arbeitnow · Remote Tech Europe",
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "rss-weworkremotely-prog",
        "type": "rss",
        "name": "We Work Remotely · Programming, Full-Stack, Front & Back-End",
        "rev": 1,
        "urls": [
            "https://weworkremotely.com/categories/remote-programming-jobs.rss",
            "https://weworkremotely.com/categories/remote-full-stack-programming-jobs.rss",
            "https://weworkremotely.com/categories/remote-front-end-programming-jobs.rss",
            "https://weworkremotely.com/categories/remote-back-end-programming-jobs.rss",
        ],
        "keyword_filter": "dev_title",
        "max_age_days": 30,
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "rss-chiletrabajos-informatica",
        "type": "rss",
        "name": "Chiletrabajos · Informática (remoto, por proyecto, part time)",
        "url": "https://www.chiletrabajos.cl/rss/informatica",
        # Flux d'environ 1 000 annonces sans ordre de date : on lit tout et on ne garde que les postes
        # de développeur en remote, à temps partiel ou par projet (les postes hybrides ou sur place sont exclus)
        "scan_all": True,
        "keyword_filter": "dev_flexible",
        "max_age_days": 30,
        "lang": "es",
        "group": "hispanophone",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
        "rev": 1,
    },
    # --- Francophone (FR) ---
    {
        "id": "rss-developpez-annonces",
        "type": "rss",
        "name": "Developpez.net · Annonces Emplois & Missions (FR)",
        "url": "https://www.developpez.net/forums/external.php?type=RSS2&forumids=47",
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 25,
        # Désactivée (rev 1) : le forum f47 est une catégorie parente sans messages, et ses sous-forums
        # d'annonces n'ont plus d'activité depuis plusieurs mois
        "enabled": False,
        "rev": 1,
    },
    {
        "id": "rss-developpez-projets",
        "type": "rss",
        "name": "Developpez.net · Projets & Équipes (FR)",
        "url": "https://www.developpez.net/forums/external.php?type=RSS2&forumids=12",
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    # --- Hispanophone (ES / LATAM — API officielle Get on Brd) ---
    {
        "id": "getonbrd-programming",
        "type": "getonbrd",
        "name": "Get on Brd · Programming Remote (ES/LATAM)",
        "category": "programming",
        "remote_only": True,
        "lang": "es",
        "group": "hispanophone",
        "default_category": "freelance",
        "limit": 30,
        "enabled": True,
    },
    {
        "id": "getonbrd-ai",
        "type": "getonbrd",
        "name": "Get on Brd · Machine Learning & AI (ES/LATAM)",
        "category": "machine-learning-ai",
        "remote_only": True,
        "lang": "es",
        "group": "hispanophone",
        "default_category": "ai_rescue",
        "limit": 20,
        "enabled": True,
    },
    # --- Lusophone (PT / BR — API officielle TabNews) ---
    {
        "id": "tabnews-recentes",
        "type": "tabnews",
        "name": "TabNews · Récents (PT/BR)",
        "strategy": "new",
        "lang": "pt",
        "group": "lusophone",
        "default_category": "freelance",
        "limit": 35,
        "enabled": True,
    },
    {
        "id": "tabnews-relevantes",
        "type": "tabnews",
        "name": "TabNews · Pertinents (PT/BR)",
        "strategy": "relevant",
        "lang": "pt",
        "group": "lusophone",
        "default_category": "audit_legacy",
        "limit": 25,
        "enabled": True,
    },
    # --- WordPress / WooCommerce (cœur de métier) ---
    {
        "id": "wpjobs-all",
        "type": "rss",
        "name": "WordPress Jobs · jobs.wordpress.net (EN)",
        "url": "https://jobs.wordpress.net/feed/",
        "max_score": 8,
        "lang": "en",
        "group": "web_wordpress",
        "default_category": "web_project",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "himalayas-wordpress",
        "type": "himalayas",
        "name": "Himalayas · Web, WordPress & React en télétravail (ouverts CL/BR/FR/CH)",
        "rev": 2,
        "queries": [
            "wordpress", "woocommerce", "shopify", "php", "laravel", "drupal",
            "web developer", "frontend developer", "full stack developer",
            "react", "typescript", "next.js", "node.js",
        ],
        "eligible_countries": ["Chile", "Brazil", "France", "Switzerland"],
        "lang": "en",
        "group": "web_wordpress",
        "default_category": "web_project",
        "limit": 40,
        "enabled": True,
    },
    {
        "id": "wporg-support-rescue",
        "type": "rss",
        "name": "WordPress.org · Forums d'aide, WooCommerce & Elementor (urgences & demandes payées)",
        "rev": 1,
        "urls": [
            "https://wordpress.org/support/forum/how-to-and-troubleshooting/feed/",
            "https://wordpress.org/support/forum/installation/feed/",
            "https://wordpress.org/support/forum/wp-advanced/feed/",
            "https://wordpress.org/support/forum/miscellaneous/feed/",
            "https://wordpress.org/support/plugin/woocommerce/feed/",
            "https://wordpress.org/support/plugin/elementor/feed/",
        ],
        "keyword_filter": "wp_rescue",
        "lang": "en",
        "group": "web_wordpress",
        "default_category": "web_project",
        "limit": 10,
        "enabled": True,
    },
    {
        "id": "wporg-support-es",
        "type": "rss",
        "rev": 1,
        "name": "WordPress.org · Foros de soporte en español (urgencias y pedidos de ayuda)",
        "urls": [
            "https://es.wordpress.org/support/forum/instalacion/feed/",
            "https://es.wordpress.org/support/forum/manuales-y-resolucion-de-problemas/feed/",
            "https://es.wordpress.org/support/forum/plugins-y-hacks/feed/",
            "https://es.wordpress.org/support/forum/seguridad/feed/",
            "https://es.wordpress.org/support/forum/wp-avanzado/feed/",
        ],
        "keyword_filter": "wp_rescue",
        "max_score": 7,
        # ces forums sont lents : on écarte les vieux sujets restés en tête du flux
        "max_age_days": 21,
        "lang": "es",
        "group": "web_wordpress",
        "default_category": "web_project",
        "limit": 5,
        "enabled": True,
    },
    {
        "id": "wporg-support-br",
        "type": "rss",
        "rev": 1,
        "name": "WordPress.org · Fóruns de suporte em português (urgências e pedidos de ajuda)",
        "urls": [
            "https://br.wordpress.org/support/forum/resolucao-de-problemas/feed/",
            "https://br.wordpress.org/support/forum/instalacao-e-migracao/feed/",
            "https://br.wordpress.org/support/forum/plugins-e-codigos/feed/",
            "https://br.wordpress.org/support/forum/questoes-avancadas/feed/",
        ],
        "keyword_filter": "wp_rescue",
        "max_score": 7,
        # ces forums sont lents : on écarte les vieux sujets restés en tête du flux
        "max_age_days": 21,
        "lang": "pt",
        "group": "web_wordpress",
        "default_category": "web_project",
        "limit": 5,
        "enabled": True,
    },
    # --- France ---
    {
        "id": "freework-remote-fr",
        "type": "freework",
        "name": "Free-Work · Missions freelance web en télétravail total (FR)",
        "rev": 1,
        "exclude_regex": FREEWORK_EXCLUDE,
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 40,
        "enabled": True,
    },
    {
        "id": "adzuna-fr-ch",
        "type": "adzuna",
        "name": "Adzuna · Offres web France & Suisse (clé gratuite requise)",
        # Clés gratuites sur https://developer.adzuna.com, à saisir avec le bouton « Clé » de la source
        "key_fields": ["app_id", "app_key"],
        "app_id": "",
        "app_key": "",
        "countries": ["fr", "ch"],
        "queries": ["wordpress", "woocommerce", "développeur web freelance", "développeur php", "drupal"],
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 40,
        "enabled": False,
    },
    # --- Suisse ---
    {
        "id": "jobsch-web",
        "type": "jobsch",
        "name": "jobs.ch & jobup.ch · Postes développement web (CH)",
        "rev": 1,
        "hosts": ["www.jobs.ch", "www.jobup.ch"],
        "queries": [
            "développeur web", "webentwickler", "wordpress", "drupal", "typo3", "php", "frontend", "full stack",
            "react", "typescript",
        ],
        "max_age_days": 45,
        "lang": "fr",
        "group": "suisse",
        "default_category": "freelance",
        "limit": 40,
        "enabled": True,
    },
    {
        "id": "simap-web-ch",
        "type": "simap",
        "name": "simap.ch · Appels d'offres web (CH)",
        "lang": "fr",
        "group": "suisse",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    # --- Luxembourg (et Belgique via TED) ---
    {
        "id": "pmp-lu-web",
        "type": "atexo",
        "name": "Portail des marchés publics · Appels d'offres web (LU)",
        "base_url": "https://pmp.b2g.etat.lu",
        "label": "pmp.lu",
        "country_label": "Luxembourg",
        "country_code": "LU",
        "min_interval_hours": 6,
        # Des « pools » restent ouverts des années (ex. publié en 2023, clos en 2028) : on ne garde que le récent
        "max_age_days": 90,
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # L'identifiant garde « be » pour ne pas créer une seconde source : la Belgique est passée à
        # publicprocurement.be (bosa-web-be), qui publie aussi les avis belges envoyés à TED.
        "id": "ted-eu-web-lu-be",
        "type": "ted",
        "rev": 1,
        "name": "TED · Appels d'offres européens web au Luxembourg (avis en FR/EN)",
        "countries": ["LUX"],
        "languages": ["FRA", "ENG"],
        "max_age_days": 45,
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # Avis français publiés au JOUE et sur le profil d'acheteur sans passer par le BOAMP (SAE POPB, Opéra de Paris,
        # CNRS, hôpitaux…) : une dizaine d'appels web par an en plus du BOAMP. Gros montants : plutôt avec l'agence.
        # Les avis aussi présents au BOAMP sont écartés par le dédoublonnage (même titre, même date limite).
        "id": "ted-eu-web-fr",
        "type": "ted",
        "rev": 1,
        "name": "TED · Appels d'offres européens web en France (avis absents du BOAMP compris)",
        "countries": ["FRA"],
        "languages": ["FRA", "ENG"],
        "max_age_days": 45,
        "silent_after_days": 45,
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # Nouvelle-Calédonie : droit calédonien, avis absents du BOAMP ; même logiciel Atexo que pmp.lu
        "id": "marchespublics-nc-web",
        "type": "atexo",
        "rev": 1,
        "name": "marchespublics.nc · Appels d'offres web de Nouvelle-Calédonie (NC)",
        "base_url": "https://portail.marchespublics.nc",
        "label": "marchespublics.nc",
        "country_label": "Nouvelle-Calédonie",
        "country_code": "NC",
        "min_interval_hours": 6,
        "max_age_days": 90,
        "silent_after_days": 180,
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # Petits marchés belges compris (sous les seuils européens, absents de TED). API non documentée du site
        # public : le collecteur prend le jeton anonyme que le site donne à chaque visiteur.
        "id": "bosa-web-be",
        "type": "bosa",
        "name": "publicprocurement.be · Appels d'offres web belges (avis en FR/EN)",
        "languages": ["FR", "EN"],
        "max_age_days": 60,
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    # --- Québec ---
    {
        # Données ouvertes du SEAO : un fichier par semaine, publié le lundi (pas de flux quotidien)
        "id": "seao-web-qc",
        "type": "seao",
        "rev": 1,
        "name": "SEAO · Appels d'offres web du Québec (QC)",
        "weeks": 5,
        "min_interval_hours": 12,
        # Environ un avis web par semaine, publié avec une semaine de retard
        "silent_after_days": 30,
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    # --- Monaco ---
    {
        # Journal officiel : une dizaine d'appels d'offres par an, surtout des travaux ; on lit chaque avis récent
        "id": "journal-monaco-web",
        "type": "journal_monaco",
        "rev": 1,
        "name": "Journal de Monaco · Appels d'offres web (MC)",
        "max_age_days": 60,
        "min_interval_hours": 12,
        # Pas d'avis web depuis 2019 : une source vide est normale (une page changée lève une erreur)
        "silent_after_days": 365,
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    # --- Organisations internationales (dépôt par e-mail, sans signature électronique qualifiée) ---
    {
        # Union postale universelle (Berne) : une vingtaine d'appels par an, rarement du web
        "id": "upu-procurement-web",
        "type": "upu",
        "rev": 1,
        "name": "UPU · Appels d'offres web de l'Union postale universelle (Berne)",
        "min_interval_hours": 12,
        "silent_after_days": 365,
        "lang": "en",
        "group": "suisse",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # EIT Food (UE) : quelques appels d'offres par an, dont parfois la maintenance de ses sites
        "id": "eitfood-procurement-web",
        "type": "eitfood",
        "rev": 1,
        "name": "EIT Food · Appels d'offres web (UE)",
        "min_interval_hours": 12,
        "silent_after_days": 365,
        "lang": "en",
        "group": "international",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # ONU et organisations partenaires (UNGM) : une cinquantaine d'appels web par an, dont une trentaine des sièges
        # (Genève, Vienne, La Haye, Bonn, Montréal…). Pays bénéficiaires gardés : voir UNGM_COUNTRIES, ou ["*"].
        "id": "ungm-web-intl",
        "type": "ungm",
        "rev": 1,
        "name": "UNGM · Appels d'offres web de l'ONU et des organisations internationales",
        "min_interval_hours": 12,
        "silent_after_days": 60,
        "lang": "en",
        "group": "international",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # EIT RawMaterials (Berlin) : ~35 appels par an, dont six à huit dans le numérique (plateformes, LMS, logiciel)
        "id": "eitrawmaterials-procurement-web",
        "type": "eitrawmaterials",
        "rev": 1,
        "name": "EIT RawMaterials · Appels d'offres web & logiciel (UE)",
        "min_interval_hours": 12,
        "silent_after_days": 180,
        "lang": "en",
        "group": "international",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # EIT Urban Mobility (Barcelone) : ~90 appels par an, une dizaine dans le numérique (WordPress, site, plateformes)
        "id": "eiturbanmobility-procurement-web",
        "type": "eiturbanmobility",
        "rev": 1,
        "name": "EIT Urban Mobility · Appels d'offres web & plateformes (UE)",
        "min_interval_hours": 12,
        "silent_after_days": 120,
        "lang": "en",
        "group": "international",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # Mercator Ocean International (Toulouse, Copernicus Marine) : ~45 appels par an, une douzaine web (SEO, sites,
        # outils web, applications). Dépôt sur achatpublic.com ; absent du BOAMP.
        "id": "mercatorocean-procurement-web",
        "type": "mercatorocean",
        "rev": 1,
        "name": "Mercator Ocean · Appels d'offres web, SEO & applications (Toulouse)",
        "min_interval_hours": 12,
        "max_age_days": 60,
        "silent_after_days": 120,
        "lang": "en",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        # UICN (Gland) : portail achats ouvert en 05/2026, ~370 consultations en sept mois, quelques sites web par an
        "id": "iucn-procurement-web",
        "type": "iucn",
        "rev": 1,
        "name": "UICN · Appels d'offres web de l'Union internationale pour la conservation de la nature (Gland)",
        "min_interval_hours": 12,
        "silent_after_days": 180,
        "lang": "en",
        "group": "suisse",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "swissdevjobs-remote",
        "type": "swissdevjobs",
        "name": "SwissDevJobs · Postes tech en télétravail (CH)",
        "lang": "en",
        "group": "suisse",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    # --- Chili & Amérique latine ---
    {
        "id": "getonbrd-web-cl",
        "type": "getonbrd",
        "name": "Get on Brd · WordPress, PHP, React & web (Chili + télétravail)",
        "rev": 1,
        "queries": [
            "wordpress", "php", "laravel", "drupal", "desarrollador web", "frontend", "full stack", "javascript",
            "react", "typescript", "node", "python",
        ],
        "countries": ["Chile"],
        "max_age_days": 60,
        "lang": "es",
        "group": "hispanophone",
        "default_category": "freelance",
        "limit": 40,
        "enabled": True,
    },
    {
        "id": "workana-web-es",
        "type": "workana",
        # Chaque projet affiche un budget : plafond pour laisser l'IA trier
        "max_score": 7,
        "name": "Workana · Projets WordPress, web, SEO & apps mobiles (ES, Amérique latine)",
        "rev": 2,
        "searches": [
            {"language": "es", "skills": "wordpress"},
            {"language": "es", "skills": "woocommerce"},
            {"language": "es", "skills": "seo"},
            {"language": "es", "category": "it-programming", "subcategory": "web-development"},
            {"language": "es", "category": "it-programming", "subcategory": "mobile-development"},
        ],
        "pages": 2,
        "lang": "es",
        "group": "hispanophone",
        "default_category": "web_project",
        "limit": 30,
        "enabled": True,
    },
    {
        "id": "workana-web-pt",
        "type": "workana",
        "max_score": 7,
        "name": "Workana · Projetos WordPress, web, SEO & apps mobiles (PT, Brésil)",
        "rev": 2,
        "searches": [
            {"language": "pt", "skills": "wordpress"},
            {"language": "pt", "skills": "seo"},
            {"language": "pt", "category": "it-programming", "subcategory": "web-development"},
            {"language": "pt", "category": "it-programming", "subcategory": "mobile-development"},
        ],
        "pages": 2,
        "lang": "pt",
        "group": "lusophone",
        "default_category": "web_project",
        "limit": 30,
        "enabled": True,
    },
    {
        "id": "github-vagas-br",
        "type": "github_issues",
        "name": "GitHub · Vagas dev Brasil (frontendbr, backend-br, phpdevbr) — remoto / PJ",
        "repos": ["frontendbr/vagas", "backend-br/vagas", "phpdevbr/vagas"],
        "max_age_days": 45,
        "include_regex": r"(remot|home office|\bPJ\b|freela|latam|anywhere)",
        "lang": "pt",
        "group": "lusophone",
        "default_category": "freelance",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "mercadopublico-web-cl",
        "type": "mercadopublico",
        "name": "Mercado Público · Licitations web & logiciel (CL)",
        # Ticket gratuit à demander sur https://api.mercadopublico.cl, à saisir avec le bouton « Clé » de la source
        "key_fields": ["ticket"],
        "rev": 1,
        "ticket": "",
        "lang": "es",
        "group": "hispanophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": False,
    },
    # --- Appels d'offres publics & Bounties Open-Source payés ---
    {
        "id": "boamp-web-fr",
        "type": "boamp",
        "name": "BOAMP · Appels d'offres Web & Apps (FR)",
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 25,
        "enabled": True,
    },
    {
        "id": "approch-web-fr",
        "type": "approch",
        "rev": 1,
        "name": "APProch · Achats publics web & apps à venir, moins de 100 k€ (FR)",
        # accès à un service en ligne existant, abonnements et licences : pas des projets à réaliser
        "exclude_regex": "acc[eè]s (?:au|à un) site|abonnement|licences?",
        "lang": "fr",
        "group": "francophone",
        "default_category": "bounty_tender",
        "limit": 20,
        "enabled": True,
    },
    {
        "id": "404works-dev-fr",
        "type": "404works",
        "rev": 1,
        "name": "404Works · Missions web & apps (FR, 0 % de commission freelance)",
        "category": "development",
        "pages": 2,
        "max_age_days": 30,
        # les missions « en régie » sont des postes d'ingénieur sur site, pas des projets web
        "exclude_regex": "en r[ée]gie",
        "base_score": 5,
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 20,
        "enabled": True,
    },
    {
        "id": "bounty-algora-gh",
        "type": "github_bounties",
        "name": "GitHub · Bounties Algora (USD)",
        "query": 'is:open is:issue label:"💎 Bounty" -"wildcard" -repo:limitlessprojects/Go-Hybrid',
        "lang": "en",
        "group": "international",
        "default_category": "bounty_tender",
        "limit": 20,
        "enabled": True,
    },
    {
        "id": "bounty-opire-gh",
        "type": "github_bounties",
        "name": "GitHub · Bounties Opire (USD)",
        "query": 'is:open is:issue "opire.dev" in:body',
        "lang": "en",
        "group": "international",
        "default_category": "bounty_tender",
        "limit": 20,
        "enabled": True,
    },
    # --- Levées de fonds Startups (FR / EU / LATAM / BR — cash frais à contacter sous 48h) ---
    {
        "id": "funding-maddyness-fr",
        "type": "rss",
        "name": "Maddyness · Levées de fonds (FR)",
        "url": "https://www.maddyness.com/feed/",
        "keyword_filter": "funding",
        "lang": "fr",
        "group": "francophone",
        "default_category": "funding",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "funding-frenchweb-fr",
        "type": "rss",
        "name": "FrenchWeb · Levées de fonds (FR)",
        "url": "https://www.frenchweb.fr/feed/",
        "keyword_filter": "funding",
        "lang": "fr",
        "group": "francophone",
        "default_category": "funding",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "funding-eustartups-en",
        "type": "rss",
        "name": "EU-Startups · Funding Rounds (EU)",
        "url": "https://www.eu-startups.com/feed/",
        "keyword_filter": "funding",
        "lang": "en",
        "group": "international",
        "default_category": "funding",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "funding-latamlist-es",
        "type": "rss",
        "name": "LatamList · Funding LATAM (ES/EN)",
        "url": "https://latamlist.com/feed/",
        "keyword_filter": "funding",
        "lang": "es",
        "group": "hispanophone",
        "default_category": "funding",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "funding-startupsbr-pt",
        "type": "rss",
        "name": "Startups.com.br · Rodadas (PT/BR)",
        "url": "https://startups.com.br/feed/",
        "keyword_filter": "funding",
        "lang": "pt",
        "group": "lusophone",
        "default_category": "funding",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "funding-startupticker-ch",
        "type": "rss",
        "rev": 1,
        "name": "Startupticker · Levées de fonds des startups suisses (CH)",
        "url": "https://www.startupticker.ch/en/rss/news",
        # le flux mêle anglais, allemand et français : on se fie à la rubrique « Investment » du site
        "tag_filter": "investment",
        "max_age_days": 21,
        "lang": "en",
        "group": "international",
        "default_category": "funding",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "funding-ecosistemastartup-cl",
        "type": "rss",
        "rev": 1,
        "name": "Ecosistema Startup · Levées de fonds des startups chiliennes (CL)",
        "url": "https://ecosistemastartup.com/category/startups-por-pais/startup-chile/feed/",
        "keyword_filter": "funding",
        # appels à candidatures et fonds publics : de l'argent offert aux startups, pas une levée
        "exclude_regex": "postulaci|convocatoria|abre fondos|concurso",
        "max_age_days": 30,
        "lang": "es",
        "group": "hispanophone",
        "default_category": "funding",
        "limit": 10,
        "enabled": True,
    },
    # --- Pages publiques lues une fois par jour (pas de flux ni d'API pour ces annonces) ---
    {
        "id": "pepites-annonces-fr",
        "type": "pepites_annonces",
        "rev": 2,
        "name": "Les Pépites Tech · Startups qui cherchent un partenaire technique (FR)",
        "max_age_days": 60,
        "base_score": 5,
        # Beaucoup de recherches d'associé non rémunéré : l'IA locale décide si l'annonce mérite plus
        "max_score": 8,
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 12,
        "enabled": True,
    },
    {
        # Startups tout juste référencées : aucune demande exprimée, ce sont des cibles à démarcher.
        # La note est plafonnée pour qu'elles ne passent pas devant les vraies annonces.
        "id": "startups-pepites-fr",
        "type": "rss",
        "rev": 2,
        "name": "Les Pépites Tech · Nouvelles startups françaises (cibles à démarcher)",
        "url": "https://lespepitestech.com/feed",
        "max_age_days": 14,
        "max_score": 5,
        "lang": "fr",
        "group": "francophone",
        "default_category": "discussion",
        "force_category": "discussion",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "freelancerepublik-remote-fr",
        "type": "freelancerepublik",
        "rev": 1,
        "name": "FreelanceRepublik · Missions web en télétravail (FR)",
        "remote_only": True,
        "max_age_days": 30,
        "exclude_regex": r"(\bsap\b|\babap\b|salesforce|dynamics|servicenow|devops|\bsre\b|\bdba\b|data (engineer|scientist|analyst)|product (owner|manager)|chef de projet|testeur|\.net\b)",
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 15,
        "enabled": True,
    },
    {
        "id": "99freelas-web-br",
        "type": "99freelas",
        "rev": 1,
        "name": "99Freelas · Projetos web, mobile & software (PT, Brésil)",
        "category": "web-mobile-e-software",
        "pages": 3,
        "min_interval_hours": 3,
        "lang": "pt",
        "group": "lusophone",
        "default_category": "freelance",
        "limit": 30,
        "enabled": True,
    },
    # Pages de recherche d'offres d'emploi : "searches" = la partie après « ? » de l'URL de recherche du site.
    {
        "id": "francetravail-web-fr",
        "type": "francetravail",
        "rev": 2,
        "name": "France Travail · WordPress, SEO technique et missions freelance web (+ offres Indeed, Hellowork…)",
        "searches": [
            "motsCles=wordpress&tri=1",
            "motsCles=d%C3%A9veloppeur+web&typeContrat=LIB&tri=1",
            "motsCles=seo+technique&tri=1",
            "motsCles=react&typeContrat=LIB&tri=1",
        ],
        "exclude_regex": r"(alternan|apprenti|\bstage|stagiaire|formateur|formatrice|enseignant)",
        "max_age_days": 30,
        "min_interval_hours": 6,
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 50,
        "enabled": True,
    },
    {
        "id": "hellowork-web-fr",
        "type": "hellowork",
        "rev": 2,
        "name": "Hellowork · WordPress, SEO technique et freelance web (FR)",
        "searches": [
            "k=wordpress&d=w",
            "k=d%C3%A9veloppeur+web&c=Freelance&c=Independant&d=m",
            "k=seo+technique&d=w",
            "k=react&c=Freelance&c=Independant&d=m",
        ],
        "exclude_contracts": ["Alternance", "Stage"],
        "exclude_regex": r"(alternan|apprenti|\bstage|stagiaire|formateur|formatrice|^formation\b)",
        "min_interval_hours": 6,
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 50,
        "enabled": True,
    },
    {
        "id": "computrabajo-web-cl",
        "type": "computrabajo",
        "rev": 2,
        "name": "Computrabajo Chile · Desarrollo web, WordPress y SEO (7 últimos días)",
        "searches": [
            "trabajo-de-desarrollador-web?pubdate=7",
            "trabajo-de-wordpress?pubdate=7",
            "trabajo-de-programador-web?pubdate=7",
            "trabajo-de-seo?pubdate=7",
            "trabajo-de-react?pubdate=7",
            "trabajo-de-desarrollador-frontend?pubdate=7",
        ],
        "max_age_days": 14,
        "min_interval_hours": 6,
        "lang": "es",
        "group": "hispanophone",
        "default_category": "freelance",
        "limit": 40,
        "enabled": True,
    },
    {
        "id": "programathor-web-br",
        "type": "programathor",
        "rev": 2,
        "name": "ProgramaThor · Vagas WordPress, PHP, front-end e SEO (PT, Brésil)",
        "pages": 3,
        "match_regex": (
            r"(wordpress|woocommerce|\bphp\b|laravel|shopify|\bseo\b|front[ -]?end|back[ -]?end|full[ -]?stack|"
            r"\breact\b|next\.?js|vue|typescript|javascript|node|python|\bweb\b|freela)"
        ),
        "min_interval_hours": 6,
        "lang": "pt",
        "group": "lusophone",
        "default_category": "freelance",
        "limit": 30,
        "enabled": True,
    },
    {
        "id": "arc-freelance-en",
        "type": "arc",
        "rev": 1,
        "name": "Arc.dev · Missions freelance « Arc Exclusive » ouvertes au Chili ou au Brésil (EN)",
        "countries": ["CL", "BR"],
        "roles": ["engineering", "marketing"],
        # Métiers que le profil ne couvre pas : finance quantitative, natif Apple, jeux, ColdFusion, data science
        "exclude_regex": r"(\bquant\b|\bios\b|swift|coldfusion|unity|c\+\+|data (scientist|analyst)|analytics|audio ml|\bgis\b)",
        "max_age_days": 60,
        "min_interval_hours": 6,
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 40,
        "enabled": True,
    },
    {
        "id": "collective-remote-fr",
        "type": "collective",
        "rev": 1,
        "name": "Collective.work · Missions freelance web en télétravail (FR)",
        "pages": 2,
        "remote_only": True,
        "freelance_only": True,
        "max_age_days": 30,
        "exclude_regex": r"(\bsap\b|\babap\b|salesforce|dynamics|servicenow|devops|\bsre\b|\bdba\b|data (engineer|scientist|analyst)|product (owner|manager)|chef de projet|testeur|\.net\b)",
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 15,
        "enabled": True,
    },
    {
        # Peu de sujets (un ou deux par mois) et beaucoup de prestataires qui se proposent : on les écarte.
        "id": "discourse-shopify-jobs",
        "type": "discourse",
        "rev": 1,
        "name": "Shopify Community · Job Listings (offres de mission)",
        "base_url": "https://community.shopify.com",
        "path": "/c/job-listings/334.json",
        "exclude_regex": r"(\bavailable\b|free (seo |cro )?audit|side hustle|guidelines|partner:|à la recherche d'une collaboration)",
        "max_age_days": 45,
        "lang": "en",
        "group": "international",
        "default_category": "web_project",
        "limit": 15,
        "enabled": True,
    },
    # --- Reddit (activés automatiquement dès que Reddit OAuth est configuré dans Sources & IMAP) ---
    {
        "id": "reddit-forhire",
        "type": "reddit",
        "name": "Reddit · r/forhire (Hiring)",
        "subreddit": "forhire",
        "sort": "new",
        "only_hiring": True,
        "lang": "en",
        "group": "international",
        "default_category": "freelance",
        "limit": 30,
        "enabled": False,
    },
    {
        "id": "reddit-saas",
        "type": "reddit",
        "name": "Reddit · r/SaaS",
        "subreddit": "SaaS",
        "sort": "new",
        "lang": "en",
        "group": "international",
        "default_category": "ai_rescue",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-lovable",
        "type": "reddit",
        "name": "Reddit · r/lovable (Sauvetage IA)",
        "subreddit": "lovable",
        "sort": "new",
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "ai_rescue",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-boltnew",
        "type": "reddit",
        "name": "Reddit · r/boltnew (Sauvetage IA)",
        "subreddit": "boltnew",
        "sort": "new",
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "ai_rescue",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-supabase",
        "type": "reddit",
        "name": "Reddit · r/Supabase (RLS / Auth)",
        "subreddit": "Supabase",
        "sort": "new",
        "lang": "en",
        "group": "ai_nocode",
        "default_category": "ai_rescue",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-wordpress",
        "type": "reddit",
        "name": "Reddit · r/Wordpress (EN)",
        "subreddit": "Wordpress",
        "sort": "new",
        "lang": "en",
        "group": "web_wordpress",
        "default_category": "web_project",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-woocommerce",
        "type": "reddit",
        "name": "Reddit · r/woocommerce (EN)",
        "subreddit": "woocommerce",
        "sort": "new",
        "lang": "en",
        "group": "web_wordpress",
        "default_category": "web_project",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-developpeurs",
        "type": "reddit",
        "name": "Reddit · r/developpeurs (FR)",
        "subreddit": "developpeurs",
        "sort": "new",
        "lang": "fr",
        "group": "francophone",
        "default_category": "freelance",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-programacion",
        "type": "reddit",
        "name": "Reddit · r/programacion (ES)",
        "subreddit": "programacion",
        "sort": "new",
        "lang": "es",
        "group": "hispanophone",
        "default_category": "freelance",
        "limit": 25,
        "enabled": False,
    },
    {
        "id": "reddit-brdev",
        "type": "reddit",
        "name": "Reddit · r/brdev (PT/BR)",
        "subreddit": "brdev",
        "sort": "new",
        "lang": "pt",
        "group": "lusophone",
        "default_category": "freelance",
        "limit": 25,
        "enabled": False,
    },
]

# Annuaire complet de toutes les communautés, plateformes et canaux Discord/Slack (avec mode d'intégration)
COMMUNITY_DIRECTORY = [
    # IA & No-Code
    {"name": "Lovable Community Hub", "url": "https://community.lovable.app/", "lang": "EN", "group": "IA & No-Code",
     "mode": "Manuel / Capture", "tip": "Salons Help & Showcase : repère les fondateurs bloqués sur Supabase/Stripe."},
    {"name": "Cursor Community Forum", "url": "https://forum.cursor.com/", "lang": "EN", "group": "IA & No-Code",
     "mode": "Collecte auto", "tip": "Flux Discourse collecté automatiquement dans LeadRadar."},
    {"name": "Bolt.new / StackBlitz Discord", "url": "https://discord.com/invite/stackblitz", "lang": "EN", "group": "IA & No-Code",
     "mode": "Discord (Capture)", "tip": "Cherche `in:help deploy` ou `in:help supabase` puis colle ici pour analyser."},
    {"name": "Supabase Discord", "url": "https://discord.com/invite/supabase", "lang": "EN", "group": "IA & No-Code",
     "mode": "Discord (Capture)", "tip": "Mine d'or pour sauvetages RLS, Auth et Edge Functions générées par IA."},
    {"name": "Replit Community", "url": "https://community.replit.com/", "lang": "EN", "group": "IA & No-Code",
     "mode": "Collecte auto", "tip": "Flux Discourse collecté automatiquement."},
    {"name": "Bubble Forum", "url": "https://forum.bubble.io/", "lang": "EN", "group": "IA & No-Code",
     "mode": "Collecte auto", "tip": "Catégorie Jobs / Freelance surveillée automatiquement."},
    {"name": "n8n Community Forum", "url": "https://community.n8n.io/", "lang": "EN", "group": "IA & No-Code",
     "mode": "Collecte auto", "tip": "Catégories Help me Build my Workflow, Jobs & Questions surveillées automatiquement."},
    {"name": "Make Community", "url": "https://community.make.com/", "lang": "EN", "group": "IA & No-Code",
     "mode": "Collecte auto", "tip": "Catégorie Questions surveillée automatiquement."},
    {"name": "Reddit · r/lovable & r/boltnew & r/Supabase", "url": "https://www.reddit.com/r/lovable/", "lang": "EN", "group": "IA & No-Code",
     "mode": "Veille rapide / Capture", "tip": "Ouvre 5 min/jour et colle les meilleurs blocages dans Capture rapide."},
    {"name": "No-Code France (Slack)", "url": "https://www.nocode-france.fr/", "lang": "FR", "group": "IA & No-Code",
     "mode": "Slack (Mots-clés)", "tip": "Active les mots-clés d'alerte Slack + Capture rapide dans LeadRadar."},
    {"name": "NoCodeHackers", "url": "https://nocodehackers.es/", "lang": "ES", "group": "IA & No-Code",
     "mode": "Manuel / E-mail", "tip": "Communauté ES/LATAM très active autour IA + produit."},
    # International / EN
    {"name": "Hacker News · Who is Hiring / Freelancer", "url": "https://news.ycombinator.com/submitted?id=whoishiring", "lang": "EN", "group": "International (EN)",
     "mode": "Collecte auto", "tip": "Threads mensuels collectés via l'API Algolia HN."},
    {"name": "Shopify Developer Community", "url": "https://community.shopify.dev/", "lang": "EN", "group": "International (EN)",
     "mode": "Collecte auto", "tip": "Forum technique Shopify collecté automatiquement (apps custom, API, checkout)."},
    {"name": "Reddit · r/SaaS & r/forhire", "url": "https://www.reddit.com/r/SaaS/", "lang": "EN", "group": "International (EN)",
     "mode": "Veille rapide / Capture", "tip": "Cherche les posts de fondateurs qui cherchent un senior ou un sauvetage IA."},
    {"name": "Indie Hackers", "url": "https://www.indiehackers.com/", "lang": "EN", "group": "International (EN)",
     "mode": "Alertes e-mail", "tip": "Active les digests e-mail ou colle un post intéressant via Capture rapide."},
    {"name": "Shopify Community", "url": "https://community.shopify.com/", "lang": "EN", "group": "International (EN)",
     "mode": "Manuel / Capture", "tip": "Marchands e-commerce avec budget direct (apps custom, perfs, API)."},
    {"name": "Toptal", "url": "https://www.toptal.com/", "lang": "EN", "group": "International (EN)",
     "mode": "Alertes e-mail", "tip": "Réseau sélectif senior (USD). Connecte les alertes via IMAP."},
    {"name": "Arc.dev", "url": "https://arc.dev/", "lang": "EN", "group": "International (EN)",
     "mode": "Alertes e-mail", "tip": "Missions remote seniors US/EU. Connecte les alertes via IMAP."},
    {"name": "Lemon.io", "url": "https://lemon.io/", "lang": "EN", "group": "International (EN)",
     "mode": "Alertes e-mail", "tip": "Startups financées cherchant des seniors fiables. Alertes via IMAP."},
    {"name": "Gun.io", "url": "https://gun.io/", "lang": "EN", "group": "International (EN)",
     "mode": "Alertes e-mail", "tip": "Missions seniors directes. Alertes via IMAP."},
    # Francophone
    {"name": "Free-Work", "url": "https://www.free-work.com/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Alertes e-mail", "tip": "Active l'alerte missions e-mail → ingestion automatique via IMAP."},
    {"name": "Indie Makers FR", "url": "https://indiemakers.fr/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Manuel / Capture", "tip": "Fondateurs SaaS FR : idéal pour audits, CTO fractionné et sauvetages."},
    {"name": "Developpez.net Forums", "url": "https://www.developpez.net/forums/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Manuel / RSS", "tip": "Sections Freelance & Projets : réseau établi et sous-traitance."},
    {"name": "Collective.work", "url": "https://www.collective.work/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Alertes e-mail", "tip": "Collectifs de freelances seniors pour projets complets."},
    {"name": "Crème de la Crème", "url": "https://www.cremedelacreme.io/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Alertes e-mail", "tip": "Missions grands comptes/ETI filtrées → alertes IMAP."},
    {"name": "Comet", "url": "https://www.comet.co/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Alertes e-mail", "tip": "Missions tech seniors FR/EU → alertes IMAP."},
    {"name": "FreelanceRepublik", "url": "https://www.freelancerepublik.com/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Alertes e-mail", "tip": "Missions tech filtrées → alertes IMAP."},
    {"name": "Malt France", "url": "https://www.malt.fr/", "lang": "FR", "group": "Francophone (FR)",
     "mode": "Alertes e-mail", "tip": "Positionnement pointu (Audit IA/Prod, Architecture, Reprise Legacy)."},
    # Hispanophone
    {"name": "ForoBeta", "url": "https://forobeta.com/", "lang": "ES", "group": "Hispanophone (ES)",
     "mode": "Alertes e-mail", "tip": "Vise les sections business/agences et projets complexes (pas les petits prix)."},
    {"name": "Malt España", "url": "https://www.malt.es/", "lang": "ES", "group": "Hispanophone (ES)",
     "mode": "Alertes e-mail", "tip": "PME et scale-ups en Espagne → alertes IMAP."},
    {"name": "Get on Brd", "url": "https://www.getonbrd.com/", "lang": "ES", "group": "Hispanophone (ES)",
     "mode": "Alertes e-mail", "tip": "Offres tech LATAM/Espagne dont contrats freelance → alertes IMAP."},
    # Lusophone
    {"name": "TabNews", "url": "https://www.tabnews.com.br/", "lang": "PT", "group": "Lusophone (PT/BR)",
     "mode": "Collecte auto", "tip": "API officielle collectée automatiquement dans LeadRadar."},
    {"name": "Comunidade Micro-SaaS", "url": "https://microsaas.com.br/", "lang": "PT", "group": "Lusophone (PT/BR)",
     "mode": "Manuel / Capture", "tip": "Fondateurs SaaS brésiliens : audits, paiements, scalabilité et IA."},
    {"name": "GeekHunter", "url": "https://www.geekhunter.com.br/", "lang": "PT", "group": "Lusophone (PT/BR)",
     "mode": "Alertes e-mail", "tip": "Plateforme tech BR orientée profils confirmés/seniors."},
    # Agences web & Marque blanche (B2B récurrent)
    {"name": "Sortlist", "url": "https://www.sortlist.fr/", "lang": "FR", "group": "Agences & Marque Blanche",
     "mode": "Prospection B2B", "tip": "Filtre les agences Design/SEO/Marketing FR/EU qui manquent d'un dev senior de secours."},
    {"name": "Clutch", "url": "https://clutch.co/", "lang": "EN", "group": "Agences & Marque Blanche",
     "mode": "Prospection B2B", "tip": "Annuaire mondial d'agences (FR, ES, PT, BR, US, CA) — vise les structures de 2 à 50 personnes."},
    {"name": "Webflow Certified Partners", "url": "https://webflow.com/certified-partners", "lang": "EN", "group": "Agences & Marque Blanche",
     "mode": "Prospection B2B", "tip": "Studios no-code ayant besoin d'un senior en marque blanche pour APIs, auth et backend."},
    {"name": "Framer Experts", "url": "https://framer.com/experts", "lang": "EN", "group": "Agences & Marque Blanche",
     "mode": "Prospection B2B", "tip": "Studios design Framer cherchant un partenaire full-stack fiable."},
    {"name": "Awwwards Agencies", "url": "https://www.awwwards.com/agencies", "lang": "EN", "group": "Agences & Marque Blanche",
     "mode": "Prospection B2B", "tip": "Studios créatifs haut de gamme cherchant régulièrement du renfort front/full-stack senior."},
    # Monaco : le Fonds Bleu de l'État finance jusqu'à 70 % des projets numériques des entreprises monégasques, mais
    # seulement via un prestataire inscrit au registre du commerce de Monaco. Un freelance à distance y accède donc en
    # sous-traitance d'une entreprise locale.
    {"name": "Chambre Monégasque du Numérique · Adhérents", "url": "https://www.chambre-numerique.mc/les-adherents/", "lang": "FR",
     "group": "Agences & Marque Blanche", "mode": "Prospection B2B",
     "tip": "Une cinquantaine d'entreprises du numérique de Monaco, dont 18 en « Développement et maintenance de sites Internet ». "
            "Les aides publiques (Fonds Bleu) passent par elles : propose-leur de la sous-traitance en marque blanche."},
    {"name": "Monaco Economic Board · Annuaire des membres", "url": "https://www.mcc.mc/fr/annuaire", "lang": "FR",
     "group": "Agences & Marque Blanche", "mode": "Prospection B2B",
     "tip": "649 entreprises monégasques classées par secteur, dont 58 dans l'informatique et 47 en communication. "
            "Seuls le nom et le secteur sont publics : cherche le site et le contact de chaque entreprise."},
    # Niches sélectives & Partenaires officiels
    {"name": "Codeable", "url": "https://www.codeable.io/", "lang": "EN", "group": "Niches Sélectives & Partenaires",
     "mode": "Plateforme sélective", "tip": "WordPress / WooCommerce haut de gamme uniquement — tarifs seniors protégés."},
    {"name": "Storetasker", "url": "https://www.storetasker.com/", "lang": "EN", "group": "Niches Sélectives & Partenaires",
     "mode": "Plateforme sélective", "tip": "Réseau sélectif 100 % Shopify — marchands e-commerce avec budget direct."},
    {"name": "Contra", "url": "https://contra.com/", "lang": "EN", "group": "Niches Sélectives & Partenaires",
     "mode": "Alertes e-mail", "tip": "Réseau freelance moderne à 0 % de commission, prisé des startups et studios US/EU."},
    {"name": "Supabase Partners", "url": "https://supabase.com/partners", "lang": "EN", "group": "Niches Sélectives & Partenaires",
     "mode": "Partenaire officiel", "tip": "Se référencer comme expert Supabase pour capter du flux entrant sur les apps IA/SaaS."},
    # Nearshore US / LATAM (USD — fuseau UTC-3)
    {"name": "Braintrust", "url": "https://www.usebraintrust.com/", "lang": "EN", "group": "Nearshore US / LATAM (USD)",
     "mode": "Alertes e-mail", "tip": "Réseau tech senior 0 % commission côté talent (startups et grands comptes US)."},
    {"name": "CloudDevs", "url": "https://clouddevs.com/", "lang": "EN", "group": "Nearshore US / LATAM (USD)",
     "mode": "Alertes e-mail", "tip": "Spécialisé seniors basés en Amérique latine pour clients US/EU (USD)."},
    {"name": "Revelo", "url": "https://www.revelo.com/", "lang": "EN", "group": "Nearshore US / LATAM (USD)",
     "mode": "Alertes e-mail", "tip": "Missions long terme payées en USD pour développeurs seniors en LATAM/Brésil."},
    # Bounties, Appels d'offres & Reprises SaaS
    {"name": "Algora Bounties", "url": "https://algora.io/", "lang": "EN", "group": "Bounties, Appels d'offres & Reprises",
     "mode": "Collecte auto", "tip": "Issues GitHub payées en USD collectées automatiquement — souvent un tremplin vers un contrat."},
    {"name": "Opire", "url": "https://opire.dev/", "lang": "EN", "group": "Bounties, Appels d'offres & Reprises",
     "mode": "Collecte auto", "tip": "Primes open-source sur issues GitHub collectées automatiquement."},
    {"name": "BOAMP (Appels d'offres FR)", "url": "https://www.boamp.fr/", "lang": "FR", "group": "Bounties, Appels d'offres & Reprises",
     "mode": "Collecte auto", "tip": "API OpenData officielle collectée automatiquement (lots web, refonte, accessibilité, maintenance)."},
    {"name": "Acquire.com", "url": "https://acquire.com/", "lang": "EN", "group": "Bounties, Appels d'offres & Reprises",
     "mode": "Prospection B2B", "tip": "Acheteurs non-tech de micro-SaaS cherchant due diligence technique et maintenance."},
    {"name": "LeHibou", "url": "https://www.lehibou.com/", "lang": "FR", "group": "Bounties, Appels d'offres & Reprises",
     "mode": "Alertes e-mail", "tip": "Missions freelances IT PME/ETI/grands comptes FR."},
    {"name": "Cherry Pick", "url": "https://www.cherry-pick.io/", "lang": "FR", "group": "Bounties, Appels d'offres & Reprises",
     "mode": "Alertes e-mail", "tip": "Réseau sélectif de freelances tech seniors FR."},
    {"name": "Freelance.com", "url": "https://www.freelance.com/", "lang": "FR", "group": "Bounties, Appels d'offres & Reprises",
     "mode": "Alertes e-mail", "tip": "Gros volume de missions IT B2B & grands comptes FR."},
    # Startups & Levées de fonds
    {"name": "Wellfound (ex-AngelList)", "url": "https://wellfound.com/", "lang": "EN", "group": "Startups & Levées de fonds",
     "mode": "Alertes e-mail", "tip": "Filtre Contract + Remote pour viser les startups en croissance."},
    {"name": "YC · Work at a Startup", "url": "https://www.workatastartup.com/", "lang": "EN", "group": "Startups & Levées de fonds",
     "mode": "Manuel / E-mail", "tip": "Startups Y Combinator très réceptives aux seniors autonomes en fuseau US/LATAM."},
    {"name": "Maddyness (Levées FR)", "url": "https://www.maddyness.com/", "lang": "FR", "group": "Startups & Levées de fonds",
     "mode": "Collecte auto", "tip": "Flux levées de fonds FR filtré automatiquement — contacte le CTO sous 48h."},
    {"name": "FrenchWeb (Levées FR)", "url": "https://www.frenchweb.fr/", "lang": "FR", "group": "Startups & Levées de fonds",
     "mode": "Collecte auto", "tip": "Flux levées de fonds FR filtré automatiquement."},
    {"name": "EU-Startups (Funding EU)", "url": "https://www.eu-startups.com/", "lang": "EN", "group": "Startups & Levées de fonds",
     "mode": "Collecte auto", "tip": "Flux levées de fonds européennes filtré automatiquement."},
    {"name": "LatamList (Funding LATAM)", "url": "https://latamlist.com/", "lang": "ES", "group": "Startups & Levées de fonds",
     "mode": "Collecte auto", "tip": "Flux levées de fonds LATAM filtré automatiquement."},
    {"name": "Startups.com.br (Rodadas BR)", "url": "https://startups.com.br/", "lang": "PT", "group": "Startups & Levées de fonds",
     "mode": "Collecte auto", "tip": "Flux levées de fonds Brésil filtré automatiquement."},
    # Startups par pays visé : France, Suisse, Chili, Monaco
    {"name": "Les Pépites Tech · Annuaire des startups de France", "url": "https://lespepitestech.com/", "lang": "FR", "group": "Startups & Levées de fonds",
     "mode": "Prospection B2B", "tip": "Annuaire par ville French Tech (plus de 4 000 fiches pour le Grand Paris) : repère les startups récentes d'un secteur que tu connais."},
    {"name": "Welcome to the Jungle · Entreprises qui recrutent (FR)", "url": "https://www.welcometothejungle.com/fr/companies", "lang": "FR", "group": "Startups & Levées de fonds",
     "mode": "Manuel / E-mail", "tip": "Startups et scale-ups en recrutement : une offre de développeur ouverte depuis longtemps est une porte d'entrée pour proposer une mission."},
    {"name": "Startupticker (Levées CH)", "url": "https://www.startupticker.ch/en/news", "lang": "EN", "group": "Startups & Levées de fonds",
     "mode": "Collecte auto", "tip": "Tours de table des startups suisses collectés automatiquement (rubrique Investment)."},
    {"name": "startup.ch · Annuaire des startups suisses", "url": "https://www.startup.ch/", "lang": "EN", "group": "Startups & Levées de fonds",
     "mode": "Prospection B2B", "tip": "Annuaire tenu par Venturelab : fiches de startups et d'investisseurs, classées par secteur."},
    {"name": "Top 100 Swiss Startups", "url": "https://www.top100startups.swiss/", "lang": "EN", "group": "Startups & Levées de fonds",
     "mode": "Prospection B2B", "tip": "Classement annuel des 100 startups suisses de moins de cinq ans choisies par un jury d'investisseurs : des équipes en pleine croissance."},
    {"name": "French Tech Switzerland · Annuaire", "url": "https://lespepitestech.com/french-tech-hub/french-tech-switzerland", "lang": "FR", "group": "Startups & Levées de fonds",
     "mode": "Prospection B2B", "tip": "Startups francophones installées en Suisse (une cinquantaine de fiches) : prise de contact en français."},
    {"name": "Ecosistema Startup (Rondas CL)", "url": "https://ecosistemastartup.com/category/startups-por-pais/startup-chile/", "lang": "ES", "group": "Startups & Levées de fonds",
     "mode": "Collecte auto", "tip": "Levées de fonds des startups chiliennes collectées automatiquement."},
    {"name": "Start-Up Chile · Portfolio", "url": "https://startupchile.org/en/portfolio/", "lang": "ES", "group": "Startups & Levées de fonds",
     "mode": "Prospection B2B", "tip": "Startups passées par l'accélérateur public chilien (Corfo) : petites équipes déjà financées."},
    {"name": "Monaco Boost · Entrepreneurs", "url": "https://monacoboost.mc/nos-entrepreneurs/", "lang": "FR", "group": "Startups & Levées de fonds",
     "mode": "Prospection B2B", "tip": "Une soixantaine de jeunes entreprises de Monaco hébergées par la pépinière de l'État, chacune avec sa fiche : de bonnes cibles pour un site vitrine ou une boutique en ligne."},
]

SLACK_KEYWORDS = (
    "freelance, mission, développeur, dev senior, audit, bloqué, production, sécurité, "
    "RLS, Supabase, Stripe, webhook, API, budget, urgent, CTO, lead dev, refactoring, legacy, "
    "hiring, contractor, necesito desarrollador, desenvolvedor, freela"
)

DISCORD_SEARCH_TEMPLATES = [
    {"label": "Sauvetage Supabase / RLS", "query": "in:help rls OR policy OR auth OR production"},
    {"label": "Paiement Stripe / Webhook bloqué", "query": "in:help stripe OR webhook OR checkout OR billing"},
    {"label": "Déploiement / Erreur prod", "query": "in:help deploy OR production OR crash OR urgent"},
    {"label": "Recherche dev / freelance", "query": "in:jobs OR in:hiring OR in:freelance senior OR remote OR contract"},
    {"label": "Besoin d'aide payante / budget", "query": "\"willing to pay\" OR \"looking to hire\" OR \"budget\" OR \"freelancer\""},
]

# Accès rapides organisés par routine pour toutes les sources non automatisables
MANUAL_SOURCES_HUB = {
    "daily_chat": [
        {"id": "chat-supabase", "name": "Supabase Discord", "url": "https://discord.com/invite/supabase", "lang": "EN", "note": "#help / RLS / Auth / Edge Functions"},
        {"id": "chat-lovable", "name": "Lovable Community Hub", "url": "https://community.lovable.app/", "lang": "EN", "note": "Apps IA bloquées en prod"},
        {"id": "chat-bolt", "name": "Bolt / StackBlitz Discord", "url": "https://discord.com/invite/stackblitz", "lang": "EN", "note": "#help déploiement / Stripe / API"},
        {"id": "chat-nocodefr", "name": "No-Code France (Slack)", "url": "https://www.nocode-france.fr/", "lang": "FR", "note": "Alertes par mots-clés Slack"},
    ],
    "daily_reddit": [
        {"id": "red-all-8", "name": "★ Les 8 subreddits réunis · New", "url": "https://www.reddit.com/r/forhire+SaaS+lovable+boltnew+supabase+developpeurs+programacion+brdev/new/", "lang": "ALL", "note": "Un seul fil chronologique combiné (1 clic !)"},
        {"id": "red-en-pack", "name": "Pack EN · Hiring + SaaS + Sauvetage IA", "url": "https://www.reddit.com/r/forhire+SaaS+lovable+boltnew+supabase/new/", "lang": "EN", "note": "forhire + SaaS + lovable + boltnew + supabase"},
        {"id": "red-lat-pack", "name": "Pack FR / ES / PT · Devs", "url": "https://www.reddit.com/r/developpeurs+programacion+brdev/new/", "lang": "FR", "note": "developpeurs + programacion + brdev"},
        {"id": "red-forhire", "name": "r/forhire · New", "url": "https://www.reddit.com/r/forhire/new/", "lang": "EN", "note": "Chercher [Hiring]"},
        {"id": "red-saas", "name": "r/SaaS · New", "url": "https://www.reddit.com/r/SaaS/new/", "lang": "EN", "note": "Fondateurs & sauvetages IA"},
        {"id": "red-lovable", "name": "r/lovable · New", "url": "https://www.reddit.com/r/lovable/new/", "lang": "EN", "note": "Sauvetage Vibe-coding"},
        {"id": "red-boltnew", "name": "r/boltnew · New", "url": "https://www.reddit.com/r/boltnew/new/", "lang": "EN", "note": "Sauvetage Vibe-coding"},
        {"id": "red-supabase", "name": "r/supabase · New", "url": "https://www.reddit.com/r/supabase/new/", "lang": "EN", "note": "RLS, Auth & DB bloquées"},
        {"id": "red-devfr", "name": "r/developpeurs · New", "url": "https://www.reddit.com/r/developpeurs/new/", "lang": "FR", "note": "Réseau & missions FR"},
        {"id": "red-proges", "name": "r/programacion · New", "url": "https://www.reddit.com/r/programacion/new/", "lang": "ES", "note": "Réseau & missions ES/LATAM"},
        {"id": "red-brdev", "name": "r/brdev · New", "url": "https://www.reddit.com/r/brdev/new/", "lang": "PT", "note": "Réseau & freelas PT/BR"},
    ],
    "daily_communities": [
        {"id": "com-ih", "name": "Indie Hackers", "url": "https://www.indiehackers.com/", "lang": "EN", "note": "Fondateurs bootstrapped"},
        {"id": "com-imfr", "name": "Indie Makers FR", "url": "https://indiemakers.fr/", "lang": "FR", "note": "Créateurs SaaS FR"},
        {"id": "com-nch", "name": "NoCodeHackers", "url": "https://nocodehackers.es/", "lang": "ES", "note": "Communauté IA + produit ES/LATAM"},
        {"id": "com-msbr", "name": "Comunidade Micro-SaaS", "url": "https://microsaas.com.br/", "lang": "PT", "note": "Fondateurs Micro-SaaS BR"},
        {"id": "com-shop", "name": "Shopify Community", "url": "https://community.shopify.com/", "lang": "EN", "note": "Marchands e-commerce avec budget"},
    ],
    "weekly_agencies": [
        {"id": "ag-sortlist", "name": "Sortlist (Agences FR/EU)", "url": "https://www.sortlist.fr/", "lang": "FR", "note": "Cibler agences Design/SEO/Marketing"},
        {"id": "ag-clutch", "name": "Clutch (Agences Monde)", "url": "https://clutch.co/", "lang": "EN", "note": "Agences 2–50 pers. FR/ES/PT/BR/US"},
        {"id": "ag-webflow", "name": "Webflow Certified Partners", "url": "https://webflow.com/certified-partners", "lang": "EN", "note": "Studios no-code → besoin backend/API"},
        {"id": "ag-framer", "name": "Framer Experts", "url": "https://framer.com/experts", "lang": "EN", "note": "Studios design → marque blanche dev"},
        {"id": "ag-awwwards", "name": "Awwwards Agencies", "url": "https://www.awwwards.com/agencies", "lang": "EN", "note": "Studios créatifs haut de gamme"},
        {"id": "ag-acquire", "name": "Acquire.com (Reprises SaaS)", "url": "https://acquire.com/", "lang": "EN", "note": "Due diligence & reprise technique"},
        {"id": "ag-wellfound", "name": "Wellfound (Startups)", "url": "https://wellfound.com/", "lang": "EN", "note": "Filtre Contract + Remote"},
        {"id": "ag-yc", "name": "YC · Work at a Startup", "url": "https://www.workatastartup.com/", "lang": "EN", "note": "Startups Y Combinator (fuseau US/LATAM)"},
    ],
    "setup_imap": [
        {"id": "im-freework", "name": "Free-Work", "url": "https://www.free-work.com/", "lang": "FR", "note": "Missions IT PME/ETI/Grands comptes"},
        {"id": "im-maltfr", "name": "Malt France", "url": "https://www.malt.fr/", "lang": "FR", "note": "Profil pointu Audit IA / Legacy"},
        {"id": "im-comet", "name": "Comet", "url": "https://www.comet.co/", "lang": "FR", "note": "Missions tech seniors FR/EU"},
        {"id": "im-collective", "name": "Collective.work", "url": "https://www.collective.work/", "lang": "FR", "note": "Collectifs seniors"},
        {"id": "im-creme", "name": "Crème de la Crème", "url": "https://www.cremedelacreme.io/", "lang": "FR", "note": "ETI & Grands comptes"},
        {"id": "im-frrep", "name": "FreelanceRepublik", "url": "https://www.freelancerepublik.com/", "lang": "FR", "note": "Missions tech filtrées"},
        {"id": "im-lehibou", "name": "LeHibou", "url": "https://www.lehibou.com/", "lang": "FR", "note": "Missions B2B / ESN / Grands comptes"},
        {"id": "im-cherry", "name": "Cherry Pick", "url": "https://www.cherry-pick.io/", "lang": "FR", "note": "Réseau sélectif tech seniors"},
        {"id": "im-freelancecom", "name": "Freelance.com", "url": "https://www.freelance.com/", "lang": "FR", "note": "Gros volume B2B FR"},
        {"id": "im-toptal", "name": "Toptal", "url": "https://www.toptal.com/", "lang": "EN", "note": "Réseau sélectif senior (USD)"},
        {"id": "im-arc", "name": "Arc.dev", "url": "https://arc.dev/", "lang": "EN", "note": "Missions remote seniors US/EU"},
        {"id": "im-lemon", "name": "Lemon.io", "url": "https://lemon.io/", "lang": "EN", "note": "Startups financées (USD)"},
        {"id": "im-gun", "name": "Gun.io", "url": "https://gun.io/", "lang": "EN", "note": "Missions directes seniors"},
        {"id": "im-braintrust", "name": "Braintrust", "url": "https://www.usebraintrust.com/", "lang": "EN", "note": "0 % commission talent (USD)"},
        {"id": "im-clouddevs", "name": "CloudDevs", "url": "https://clouddevs.com/", "lang": "EN", "note": "Nearshore LATAM → US (USD)"},
        {"id": "im-revelo", "name": "Revelo", "url": "https://www.revelo.com/", "lang": "EN", "note": "Seniors LATAM/BR → US (USD)"},
        {"id": "im-contra", "name": "Contra", "url": "https://contra.com/", "lang": "EN", "note": "0 % commission · Studios & SaaS"},
        {"id": "im-codeable", "name": "Codeable", "url": "https://www.codeable.io/", "lang": "EN", "note": "WordPress/WooCommerce haut de gamme"},
        {"id": "im-storetasker", "name": "Storetasker", "url": "https://www.storetasker.com/", "lang": "EN", "note": "Shopify haut de gamme"},
        {"id": "im-supabase", "name": "Supabase Partners", "url": "https://supabase.com/partners", "lang": "EN", "note": "Référencement expert officiel"},
        {"id": "im-maltes", "name": "Malt España", "url": "https://www.malt.es/", "lang": "ES", "note": "PME & scale-ups Espagne"},
        {"id": "im-forobeta", "name": "ForoBeta", "url": "https://forobeta.com/", "lang": "ES", "note": "Sections business & projets avancés"},
        {"id": "im-geekhunter", "name": "GeekHunter", "url": "https://www.geekhunter.com.br/", "lang": "PT", "note": "Tech seniors Brésil"},
    ],
}

OUTREACH_TEMPLATES = {
    "fr": {
        "agency_title": "Approche Agence Web / Studio (Marque blanche)",
        "agency_body": (
            "Bonjour [Prénom],\n\n"
            "J'ai vu le travail de [Nom de l'agence] sur [projet/spécialité]. "
            "Je suis développeur web senior full-stack (JS/TS, Node, PHP, Python, APIs, Stripe/Supabase, intégrations IA) "
            "et j'interviens en marque blanche auprès d'agences quand un projet client demande du sur-mesure, "
            "un déblocage prod ou un renfort ponctuel.\n\n"
            "Si ça vous est utile d'avoir un senior fiable sous le coude pour vos prochains pics de charge ou chiffrages techniques, "
            "ravi d'en parler 10 min cette semaine."
        ),
        "funding_title": "Approche CTO / Fondateur (Suite à levée de fonds)",
        "funding_body": (
            "Bonjour [Prénom],\n\n"
            "Bravo pour la levée de [Nom de la startup] ! Sur cette phase, la roadmap accélère souvent plus vite que le recrutement CDI.\n\n"
            "Je suis développeur web senior full-stack (architecture, APIs, sécurité, intégration IA, reprise de dette) "
            "et j'interviens en renfort immédiat pour livrer vite et solidifier la prod le temps de structurer l'équipe.\n\n"
            "Si un sujet technique coince ou attend des bras seniors ce trimestre, dispo pour un échange court de 10 min."
        ),
    },
    "en": {
        "agency_title": "Web Agency / Studio Outreach (White-Label Backup)",
        "agency_body": (
            "Hi [First Name],\n\n"
            "I liked [Agency Name]'s recent work on [project/specialty]. "
            "I'm a senior full-stack web engineer (JS/TS, Node, PHP, Python, APIs, Stripe/Supabase, AI integrations; fluent EN/FR/ES/PT, UTC-3) "
            "and I partner white-label with studios when a client project needs custom backend work, tricky integrations, or a fast production rescue.\n\n"
            "If having a reliable senior dev on call for overflow or technical scoping sounds useful, happy to do a quick 10-min intro."
        ),
        "funding_title": "CTO / Founder Outreach (Post-Funding Round)",
        "funding_body": (
            "Hi [First Name],\n\n"
            "Congrats on [Startup Name]'s funding round! Post-raise roadmaps usually move much faster than full-time hiring.\n\n"
            "I'm a senior full-stack web engineer (production hardening, APIs, security, legacy cleanup, AI features; UTC-3 overlapping US & EU) "
            "available for immediate contract bandwidth so your team can ship without waiting months to hire.\n\n"
            "Open to a brief 10-min chat if any engineering bottleneck is slowing you down this quarter?"
        ),
    },
    "es": {
        "agency_title": "Contacto Agencia Web / Estudio (Marca blanca)",
        "agency_body": (
            "Hola [Nombre],\n\n"
            "Vi el trabajo de [Nombre de la agencia] en [proyecto/especialidad]. "
            "Soy desarrollador web senior full-stack (JS/TS, Node, PHP, Python, APIs, Stripe/Supabase e integraciones IA; ES/EN/FR/PT) "
            "y colaboro en marca blanca con agencias cuando un proyecto requiere backend a medida, integraciones complejas o destrabar producción.\n\n"
            "Si les sirve tener un senior de confianza de respaldo para picos de trabajo o estimaciones técnicas, encantado de conversar 10 min."
        ),
        "funding_title": "Contacto CTO / Fundador (Tras ronda de inversión)",
        "funding_body": (
            "Hola [Nombre],\n\n"
            "¡Felicidades por la ronda de [Nombre de la startup]! En esta etapa el producto suele avanzar más rápido que la contratación interna.\n\n"
            "Soy desarrollador web senior full-stack (arquitectura, APIs, seguridad, refactorización e IA) con disponibilidad inmediata "
            "para acelerar entregas críticas y blindar producción mientras arman el equipo.\n\n"
            "¿Te parece si hablamos 10 min esta semana por si tienen algún cuello de botella técnico?"
        ),
    },
    "pt": {
        "agency_title": "Abordagem Agência Web / Estúdio (White-label)",
        "agency_body": (
            "Olá [Nome],\n\n"
            "Curti bastante o trabalho da [Nome da agência] em [projeto/especialidade]. "
            "Sou desenvolvedor web sênior full-stack (JS/TS, Node, PHP, Python, APIs, pagamentos/Supabase e integrações de IA; PT/EN/ES/FR) "
            "e atuo em parceria white-label com agências quando um projeto precisa de backend sob medida, integrações complexas ou resgate em produção.\n\n"
            "Se fizer sentido ter um sênior confiável de apoio para picos de demanda ou orçamentos técnicos, topo um papo rápido de 10 min."
        ),
        "funding_title": "Abordagem CTO / Founder (Pós-rodada de investimento)",
        "funding_body": (
            "Olá [Nome],\n\n"
            "Parabéns pela rodada da [Nome da startup]! Nessa fase, o roadmap costuma acelerar muito antes das contratações CLT fecharem.\n\n"
            "Sou desenvolvedor web sênior full-stack (arquitetura, APIs, segurança, performance e IA) com disponibilidade imediata "
            "para destravar entregas críticas e fortalecer a produção enquanto o time cresce.\n\n"
            "Faz sentido trocarmos uma ideia de 10 min caso exista algum gargalo técnico prioritário agora?"
        ),
    },
}

DEFAULT_CONFIG = {
    "port": 8780,
    "open_mode": "app",
    "browser": "chrome",
    "quit_when_closed": True,
    "auto_refresh_minutes": 120,
    "max_age_days": 21,
    "min_heuristic_for_llm": 3,
    "automation": {
        "auto_collect_enabled": True,
        "auto_analyze_after_collect": True,
        "night_mode_enabled": True,
        "night_time": "03:30",
        "night_max_analyze": 200,
        "night_pregenerate_drafts": 10,
        "night_draft_tone": "value_first",
    },
    "profile": DEFAULT_PROFILE,
    "offers": DEFAULT_OFFERS,
    "ai": {
        "enabled": True,
        "url": "http://127.0.0.1:8081/v1",
        "api_key": "",
        "model": "local",
        "ajean_url": "http://127.0.0.1:8090",
        "auto_start_engine": True,
        "engine_preset": r"C:\AI\Ajean\data\presets\Quotidien.env",
        "engine_port": 8083,
        "engine_ctx": 8192,
        "engine_extra_args": ["--spec-type", "draft-mtp", "--cache-ram", "0"],
        "temperature": 0.1,
        "min_free_vram_mb": 20500,
        "min_free_ram_mb": 6000,
        "batch_size": 6,
        "threshold": 7,
        "days": 14,
        "max_per_run": 120,
    },
    "reddit": {
        "enabled": False,
        "client_id": "",
        "client_secret": "",
        "username": "",
    },
    "imap": {
        "enabled": False,
        "host": "imap.gmail.com",
        "port": 993,
        "username": "",
        "password": "",
        "folder": "INBOX",
        "max_emails": 40,
        "days_back": 14,
        "allowed_senders": [
            "malt.fr",
            "malt.es",
            "malt.com",
            "free-work.com",
            "comet.co",
            "collective.work",
            "cremedelacreme.io",
            "freelancerepublik.com",
            "getonbrd.com",
            "toptal.com",
            "arc.dev",
            "lemon.io",
            "gun.io",
            "indiehackers.com",
            "forobeta.com",
            "nocodehackers.es",
            "nocode-france.fr",
            "shopify.com",
            "bubble.io",
            "n8n.io",
            "make.com",
            "lehibou.com",
            "cherry-pick.io",
            "freelance.com",
            "codeable.io",
            "storetasker.com",
            "contra.com",
            "usebraintrust.com",
            "clouddevs.com",
            "revelo.com",
            "wellfound.com",
            "algora.io",
            "opire.dev",
            "geekhunter.com.br",
            "99freelas.com.br",
            "codeur.com",
            "linkedin.com",
            "jobup.ch",
            "jobs.ch",
            "welcometothejungle.com",
            "indeed.com",
            "freelancer.com",
            "himalayas.app",
            "wordpress.net",
            "laborum.cl",
            "chiletrabajos.cl",
            "workana.com",
        ],
    },
    "sources": DEFAULT_SOURCES,
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)


def _deep_merge(defaults: dict, current: dict) -> dict:
    merged = copy.deepcopy(defaults)
    for k, v in (current or {}).items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config() -> dict:
    ensure_dirs()
    if not CONFIG_PATH.exists():
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        save_config(cfg)
        return cfg
    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = {}
    merged = _deep_merge(DEFAULT_CONFIG, raw)
    # Fusionne automatiquement les nouvelles sources par défaut (par id) sans écraser les réglages existants.
    # Une source par défaut dont la révision ("rev") a augmenté remplace la copie locale (correctif voulu),
    # en conservant les secrets saisis par l'utilisateur (ex. ticket d'API).
    existing_sources = list(merged.get("sources") or [])
    known_ids = {s.get("id") for s in existing_sources}
    added = False
    defaults_by_id = {s["id"]: s for s in DEFAULT_SOURCES}
    for idx, cur in enumerate(existing_sources):
        default_src = defaults_by_id.get(cur.get("id"))
        if default_src and int(default_src.get("rev", 0)) > int(cur.get("rev", 0)):
            upgraded = copy.deepcopy(default_src)
            for keep in set(default_src.get("key_fields") or []) | {"ticket"}:
                if cur.get(keep):
                    upgraded[keep] = cur[keep]
            existing_sources[idx] = upgraded
            added = True
    for default_src in DEFAULT_SOURCES:
        if default_src["id"] not in known_ids:
            existing_sources.append(copy.deepcopy(default_src))
            known_ids.add(default_src["id"])
            added = True
    if added:
        merged["sources"] = existing_sources
        save_config(merged)
    return merged


def save_config(cfg: dict) -> None:
    ensure_dirs()
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(CONFIG_PATH)
