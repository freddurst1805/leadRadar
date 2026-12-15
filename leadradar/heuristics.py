"""Scoring heuristique multilingue (FR/EN/ES/PT), détection de langue et modèles de réponses hors-ligne."""
from __future__ import annotations

import re
from typing import Any

# Détection de langue sur marqueurs grammaticaux & lexicaux discriminants (hors anglicismes tech)
LANG_PATTERNS = {
    "fr": re.compile(
        r"\b(bonjour|salut|merci|besoin|cherche|développeur|mission|équipe|problème|bloqué|sécurité|"
        r"entreprise|tjm|avec|pour|dans|nous|votre|être|j['’]ai|je|mon|mes|notre|cette|une|des|les|"
        r"mais|très|pas|plus|qui|que|sur|ça|peut|semaine|aujourd['’]hui|bonjour|salutations)\b",
        re.I,
    ),
    "pt": re.compile(
        r"\b(olá|ola|obrigado|preciso|desenvolvedor|projeto|sistema|ajuda|orçamento|orcamento|"
        r"freela|vaga|empresa|produção|producao|segurança|seguranca|estou|estamos|você|voce|para|com|"
        r"não|nao|são|sao|meu|minha|uma|mas|muito|mais|também|tambem|tenho|quero|aqui|esse|essa)\b",
        re.I,
    ),
    "es": re.compile(
        r"\b(hola|gracias|necesito|busco|desarrollador|proyecto|ayuda|presupuesto|empresa|"
        r"producción|produccion|seguridad|trabajo|remoto|estoy|estamos|usted|para|con|también|tambien|"
        r"qué|pero|muy|más|mas|tengo|quiero|una|los|las|del|este|esta|sobre|nosotros)\b",
        re.I,
    ),
    "en": re.compile(
        r"\b(looking for|need a|hiring|developer|engineer|seeking|willing to pay|help me|issue|"
        r"website|freelancer|contractor|with|from|this|that|would|should|could|have|been|their|"
        r"about|which|there|your|we['’]re|i['’]m|the|and|for)\b",
        re.I,
    ),
}

# --- Signaux forts d'intention d'achat / mission / blocage critique ---
STRONG_BUYER_PATTERNS: list[tuple[re.Pattern, int, str]] = [
    (re.compile(r"\[hiring\]|\bhiring\b|seeking (a )?(freelancer|developer|engineer|cto|contractor)|looking to hire", re.I), 4, "Recrutement / Hiring"),
    (re.compile(r"\b(looking for|need|seeking) (a )?(senior |full[- ]?stack |web |backend |frontend )?(dev|developer|engineer|freelancer|contractor|consultant|cto|tech lead)", re.I), 4, "Recherche dev/freelance"),
    (re.compile(r"\b(cherche|recherche|besoin d['’]un)\s+(dev|développeur|freelance|prestataire|cto|lead dev|expert)", re.I), 4, "Recherche dev (FR)"),
    (re.compile(r"\b(busco|necesito|requiero)\s+(un )?(dev|desarrollador|programador|freelance|experto|cto)", re.I), 4, "Recherche dev (ES)"),
    (re.compile(r"\b(procuro|preciso de|busco)\s+(um )?(dev|desenvolvedor|programador|freelancer|freela|cto)", re.I), 4, "Recherche dev (PT)"),
    (re.compile(r"\b(paid|budget|willing to pay|quote|rate|tjm|tarif|orçamento|orcamento|presupuesto|\$\d{3,}|\d{3,}\s?€|r\$\s?\d{3,})", re.I), 3, "Budget / Rémunéré"),
    (re.compile(r"\b(freelance|contractor|contract role|b2b|part[- ]time|fractional cto|mission freelance|pj|freela)\b", re.I), 2, "Contrat / Freelance"),
    (re.compile(r"\b(urgent|asap|deadline|production down|prod broken|en production|em produção|en producción|bloqué en prod)\b", re.I), 2, "Urgence / Prod"),
    (re.compile(r"\b(agency|agence|agência|agencia|white[- ]?label|subcontract|sous[- ]?traitan\w*|overflow)\b", re.I), 2, "Agence / Sous-traitance"),
]

# --- Signaux spécifiques de douleur technique (là où un senior excelle à l'ère IA) ---
PAIN_PATTERNS: list[tuple[re.Pattern, int, str, str]] = [
    (re.compile(r"\b(lovable|bolt\.new|boltnew|v0\.dev|replit|cursor|vibe[- ]?cod\w*|ai[- ]generated|code généré par ia)\b", re.I), 2, "ai_rescue", "App IA / Vibe-coding"),
    (re.compile(r"\b(supabase|rls|row[- ]level security|firebase rules|exposed api key|auth broken|oauth|jwt|csrf|xss|security audit|faille)\b", re.I), 2, "ai_rescue", "Sécurité / Auth / RLS"),
    (re.compile(r"\b(stripe|webhook|checkout|billing|subscription|payment failed|paiement|pagamento|mercadopago|pix)\b", re.I), 2, "automation_api", "Paiements / Stripe"),
    (re.compile(r"\b(n8n|make\.com|integromat|zapier|webhook|custom api|integration|automatisation|automação|automatización)\b", re.I), 2, "automation_api", "API / Automatisation"),
    (re.compile(r"\b(legacy|refactor\w*|technical debt|dette technique|migration|rewrite|slow query|performance|scalab\w*|architecture|audit)\b", re.I), 2, "audit_legacy", "Audit / Legacy / Perf"),
    # Cœur de métier : WordPress / WooCommerce (pondération la plus forte)
    (re.compile(r"\b(wordpress|woocommerce|wp[- ]admin|elementor|divi|gutenberg|advanced custom fields|wpml|yoast|wp ?engine|kinsta)\b", re.I), 3, "web_project", "WordPress / WooCommerce"),
    # Autres CMS & e-commerce
    (re.compile(r"\b(shopify|prestashop|magento|drupal|joomla|typo3|webflow|e-?commerce|boutique en ligne|tienda (?:en )?l[ií]nea|tienda online|loja virtual|online ?shop)\b", re.I), 2, "web_project", "CMS / E-commerce"),
    # Projet de site / application web (FR / EN / ES / PT)
    (re.compile(
        r"(\bsite (?:web|internet|vitrine|e-?commerce)\b|\brefonte\b|\bcréation (?:de|d['’]un) site\b|"
        r"\b(?:build|create|redesign|rebuild|develop|need|new)\s+(?:a\s+|our\s+|my\s+)?(?:new\s+)?website\b|"
        r"\bwebsite (?:redesign|development|build|rebuild|migration|maintenance)\b|\blanding page\b|"
        r"\bsitio web\b|\bp[aá]gina web\b|\bdesarrollo web\b|\bdise[nñ]o web\b|"
        r"\bdesenvolvimento (?:de )?(?:site|web)\b|\bcria[cç][aã]o de site\b|\bsite institucional\b|"
        r"\bapplication web\b|\bweb ?app\b|\bportail web\b|\bintranet\b|\bextranet\b)",
        re.I,
    ), 2, "web_project", "Projet web"),
    # Urgence / maintenance de site
    (re.compile(
        r"\b(site (?:en panne|down|lent)|piraté|hacké|hackeado|invadido|hacked|malware|white screen|"
        r"critical error|erreur critique|"
        r"maintenance (?:du site|wordpress|web)|tierce maintenance|site caído|sitio caído|site fora do ar|site invadido)\b",
        re.I,
    ), 2, "web_project", "Urgence / Maintenance site"),
    # SEO technique et performance web (tous CMS)
    (re.compile(
        r"(\bseo\b|référencement (?:naturel|technique)|\bcore web vitals\b|\bpage ?speed\b|\blighthouse\b|"
        r"search console|indexation|donn[ée]es structur[ée]es|schema(?:\.org| markup)|technical seo|"
        r"posicionamiento (?:web|seo)|otimiza[cç][aã]o (?:de )?(?:site|seo)|"
        r"site (?:trop )?lent|slow (?:website|site|page)|temps de chargement|load(?:ing)? time|"
        r"optimi[sz]ation des performances|web performance|site speed)",
        re.I,
    ), 2, "web_project", "SEO / Performance web"),
    # Sécurité de site web (audit, durcissement, nettoyage)
    (re.compile(
        r"(s[ée]curit[ée] (?:du|de|d['’]un) site|website security|web security|security hardening|durcissement|"
        r"\bpentest|test d['’]intrusion|vuln[ée]rabilit|wordfence|sucuri|\bwaf\b|certificat ssl|"
        r"seguran[cç]a (?:do|de) site|seguridad (?:web|del sitio))",
        re.I,
    ), 2, "web_project", "Sécurité site web"),
    # Stack web classique
    (re.compile(
        r"\b(php|laravel|filament|symfony|javascript|typescript|react|next\.?js|vue\.?js|nuxt|node\.?js|python|"
        r"tailwind|prisma|vite|capacitor|full[- ]?stack|front[- ]?end|back[- ]?end)\b",
        re.I,
    ), 1, "web_project", "Stack web"),
    # Poste ou mission front-end / full-stack sur la stack JS (aussi dans le métier, même long ou à plein temps)
    (re.compile(
        r"\b(front[- ]?end|full[- ]?stack)\b.{0,40}\b(react|next\.?js|typescript|vue(?:\.?js)?)\b|"
        r"\b(react|next\.?js|typescript|vue\.?js)\b.{0,25}\b(developer|engineer|d[ée]veloppeu\w*|desarrollador\w*|"
        r"desenvolvedor\w*|programador\w*)",
        re.I,
    ), 1, "freelance", "Front-end React / TS"),
    (re.compile(r"\b(bubble\.io|bubble app|saas mvp|mvp to prod)\b", re.I), 1, "freelance", "Produit / MVP"),
    (re.compile(r"\b(stuck|can't figure out|help me fix|broken|error 500|cors error|deploy failed|bloqué|travado|atascado)\b", re.I), 1, "ai_rescue", "Blocage technique"),
]

# --- Signaux négatifs : auto-promo d'autres devs ou bruit pur ---
NEGATIVE_PATTERNS: list[tuple[re.Pattern, int, str]] = [
    (re.compile(r"\[for hire\]|\bfor hire\b|\bavailable for (hire|work|paid projects?|freelance|contract|new clients?)\b|\bi am a (senior |full[- ]?stack )?developer looking for", re.I), -7, "Auto-promo [FOR HIRE]"),
    (re.compile(r"\b(hire me|offering my services|i offer freelance|i specialize in building|accepting new clients?|open to work|open for freelance|seeking work|looking for freelance work|looking for (new )?projects?)\b", re.I), -6, "Auto-promo prestataire"),
    (re.compile(r"\b(je suis disponible|je propose mes services|disponible pour vos missions|procuro vaga|estou disponível para freela|ofrezco mis servicios|busco trabajo como|disponible para proyectos)\b", re.I), -7, "Auto-promo freelance"),
    (re.compile(r"\b(show hn:|check out my|i built a|just launched my|roast my|feedback on my landing|promote your|monthly promo)\b", re.I), -3, "Auto-promo produit"),
    (re.compile(r"\b(netlinking|link ?building|backlinks? outreach|guest posts?|community manager|"
                r"r[ée]dacteur web|copywriter|content writer|google ads|paid ads|growth marketing|\bsem\b|"
                r"tr[áa]fego pago|social media manager)\b", re.I), -3, "Marketing pur"),
    (re.compile(r"\b(homework|bootcamp|first job|junior resume|cv review|leet ?code|interview prep|unpaid|equity only|rev[- ]?share only)\b", re.I), -4, "Non-payé / Étudiant / CV"),
    # Présence sur site exigée : le développeur vit en Amérique du Sud et ne travaille qu'à distance
    (re.compile(r"(t[ée]l[ée]travail partiel|travail hybride|\bhybrid (?:work|role|position|schedule)|\(hybrid\)|"
                r"\bpresencial\b|\bpr[ée]sentiel\b|\bon[- ]site (?:\d|days?|role|position|presence))", re.I),
     -3, "Présence sur site"),
]


# --- Marchés prioritaires (meilleure rémunération) : France (outre-mer et Genevois compris), Suisse, Chili,
# Belgique, Québec, Monaco, Luxembourg ---
# « Monaco Editor » (l'éditeur de code de VS Code) et la police Monaco ne désignent pas la principauté.
# Monte-Carlo est écarté : c'est aussi une méthode de calcul courante, et les entreprises qui y sont
# installées écrivent presque toujours « Monaco » dans leur adresse.
# Outre-mer : les annonces du BOAMP de ces territoires n'écrivent presque jamais « France ». Mots écartés car
# ambigus : « DOM » seul (Document Object Model), « Cayenne » (la Porsche), « Saint-Martin » et « Saint-Pierre »
# seuls (communes de métropole, mais aussi villes anglophones), « Paita » (ville du Pérou), « Caledonia » (Écosse),
# « Strassen » (« rues » en allemand). La Réunion est repérée à part, en respectant la casse (voir plus bas).
TARGET_MARKET_RE = re.compile(
    r"\b(france|français|française|french|paris|lyon|marseille|toulouse|bordeaux|nantes|lille|rennes|strasbourg|"
    r"montpellier|suisse|switzerland|swiss|schweiz|romandie|genève|geneve|geneva|lausanne|zurich|zürich|bern|berne|"
    r"neuchâtel|neuchatel|fribourg|valais|vaud|chile|chili|chilean[oa]?|santiago|valparaíso|valparaiso|"
    r"viña del mar|concepción|"
    r"belgique|belgium|belges?|belgian|belgië|belgien|bruxelles|brussels|brussel|wallonie|wallonia|liège|liege|"
    r"namur|charleroi|mons|louvain-la-neuve|wavre|tournai|nivelles|"
    r"québec|quebec|québécois(es?)?|quebecois|montréal|montreal|laval|gatineau|longueuil|sherbrooke|"
    r"trois-rivières|lévis|"
    r"monaco(?![\s-]*(editor|font))|monégasques?|monegasques?|fontvieille|la condamine|"
    # Luxembourg
    r"luxembourg|luxembourgeois(es?)?|luxemburg|lëtzebuerg|grand-duché|esch-sur-alzette|differdange|dudelange|"
    r"hesperange|belval|"
    # Genevois français : clientèle au pouvoir d'achat suisse
    r"genevois|annemasse|pays de gex|ferney-voltaire|saint-genis-pouilly|thonon|évian|evian|chablais|annecy|"
    r"haute-savoie|"
    # Outre-mer : Antilles, Guyane, Saint-Martin, Saint-Barthélemy
    r"outre-mer|ultramarin(e?s)?|dom-tom|antilles|antillais(es?)?|guadeloupe|guadeloupéen(ne)?s?|"
    r"pointe-à-pitre|pointe-a-pitre|baie-mahault|les abymes|le gosier|martinique|martiniquais(es?)?|"
    r"fort-de-france|schoelcher|schœlcher|le lamentin|guyane|guyanais(es?)?|kourou|saint-laurent-du-maroni|"
    r"matoury|sint[ -]maarten|st[ .-]{0,2}maarten|marigot|grand-case|saint-barthélemy|saint-barthelemy|"
    r"saint[ -]barths?|st[ .-]{0,2}barth?s?|gustavia|"
    # Outre-mer : océan Indien, Pacifique, Saint-Pierre-et-Miquelon
    r"mayotte|mahorais(es?)?|mamoudzou|dzaoudzi|polynésie|polynesie|polynesia|polynésien(ne)?s?|"
    r"tahiti(en(ne)?s?)?|papeete|punaauia|moorea|bora[ -]?bora|raiatea|îles marquises|iles marquises|xpf|"
    r"francs? cfp|nouvelle[- ]calédonie|nouvelle[- ]caledonie|new caledonia|calédonien(ne)?s?|caledonien(ne)?s?|"
    r"nouméa|noumea|dumbéa|dumbea|païta|lifou|saint-pierre-et-miquelon|miquelon)\b|\bCHF\b",
    re.I,
)
# « réunion » veut aussi dire « meeting » : l'île n'est reconnue qu'avec sa majuscule (« La Réunion », « à la Réunion »)
TARGET_MARKET_CASED_RE = re.compile(r"\b([Ll]a R[ée]union|Reunion Island|[Rr]éunionnais(es?)?)\b")
# Sources dont toutes les annonces viennent d'un marché prioritaire
# (les appels d'offres publics ont déjà un score de base élevé : pas de bonus en plus)
TARGET_MARKET_SOURCES = ("codeur", "swissdevjobs")
# Sources d'appels d'offres publics (score de base élevé, catégorie bounty_tender)
TENDER_SOURCES = (
    "boamp", "simap", "mercadopublico", "approch", "pmp-lu", "ted-eu", "bosa", "seao", "monaco", "upu", "eitfood",
    "ungm", "eitrawmaterials", "eiturbanmobility", "mercatorocean", "iucn", "marchespublics-nc",
)


def detect_language(text: str, fallback: str = "en") -> str:
    sample = (text or "")[:1500]
    if not sample.strip():
        return fallback
    counts = {lang: len(pat.findall(sample)) for lang, pat in LANG_PATTERNS.items()}
    # Bonus léger sur la langue attendue de la source en cas d'égalité
    if fallback in counts:
        counts[fallback] += 1
    best_lang, best_cnt = max(counts.items(), key=lambda kv: kv[1])
    if best_cnt <= 1:
        return fallback
    # Distinguer PT vs ES sur caractères typiques
    if best_lang in ("pt", "es"):
        pt_chars = len(re.findall(r"[ãõçêô]|ção|ções|\bnão\b|\bvocê\b", sample, re.I))
        es_chars = len(re.findall(r"[ñ¿¡]|\btambién\b|\bnecesito\b|\bestoy\b", sample, re.I))
        if pt_chars > es_chars + 1:
            return "pt"
        if es_chars > pt_chars + 1:
            return "es"
    return best_lang


def score_lead_heuristic(
    title: str,
    body: str,
    *,
    source_id: str = "",
    source_type: str = "",
    source_lang: str = "en",
    default_category: str = "discussion",
    is_manual: bool = False,
    base_score: int | None = None,
    max_score: int | None = None,
) -> dict[str, Any]:
    """Calcule un score d'intention d'achat (0-10), la catégorie, la langue et les signaux détectés."""
    text = f"{title}\n{body}".strip()
    lang = detect_language(text, fallback=source_lang or "en")

    # Base selon la nature de la source (un board Jobs, BOAMP, Bounty ou Levée part plus haut qu'un forum général)
    score = 2
    if any(k in source_id for k in TENDER_SOURCES + ("bounty",)):
        score = 7
    elif "funding" in source_id:
        score = 6
    elif any(k in source_id for k in ("jobs", "hire", "forhire", "freelancer", "hiring", "imap", "remotive", "weworkremotely", "getonbrd", "jobicy", "himalayas", "arbeitnow", "codeur")):
        score = 5
    elif is_manual:
        score = 6
    # Une source peut imposer son score de base (ex. places de marché où chaque annonce affiche un budget)
    if base_score is not None:
        score = int(base_score)

    signals: list[str] = []
    cat_votes: dict[str, int] = {}

    for pat, pts, label in STRONG_BUYER_PATTERNS:
        if pat.search(text):
            score += pts
            signals.append(label)
            if "Agence" in label:
                cat_votes["agency_partner"] = cat_votes.get("agency_partner", 0) + 3
            else:
                cat_votes["freelance"] = cat_votes.get("freelance", 0) + 2

    for pat, pts, cat, label in PAIN_PATTERNS:
        if pat.search(text):
            score += pts
            signals.append(label)
            cat_votes[cat] = cat_votes.get(cat, 0) + pts + 1

    # Bonus combinaison forte : outil IA/no-code + blocage ou sécurité/paiement
    has_ai_tool = "App IA / Vibe-coding" in signals
    has_pain = any(s in signals for s in ("Sécurité / Auth / RLS", "Paiements / Stripe", "Blocage technique", "Urgence / Prod"))
    if has_ai_tool and has_pain:
        score += 2
        signals.append("Combo Sauvetage IA")
        cat_votes["ai_rescue"] = cat_votes.get("ai_rescue", 0) + 4

    # Bonus combinaison : WordPress + urgence / sécurité / blocage
    has_wp = "WordPress / WooCommerce" in signals
    has_site_pain = any(
        s in signals for s in ("Urgence / Maintenance site", "Urgence / Prod", "Sécurité / Auth / RLS", "Blocage technique")
    )
    if has_wp and has_site_pain:
        score += 1
        signals.append("Combo Sauvetage WordPress")
        cat_votes["web_project"] = cat_votes.get("web_project", 0) + 3

    # Bonus marché prioritaire (France et outre-mer, Suisse, Chili, Belgique, Québec, Monaco, Luxembourg)
    if (
        TARGET_MARKET_RE.search(text)
        or TARGET_MARKET_CASED_RE.search(text)
        or any(k in source_id for k in TARGET_MARKET_SOURCES)
    ):
        score += 2
        signals.append("Marché prioritaire FR/CH/CL/BE/QC/MC/LU")

    for pat, penalty, label in NEGATIVE_PATTERNS:
        if pat.search(text):
            score += penalty
            signals.append(f"⚠ {label}")

    # Bonus pour les descriptions riches (un vrai prospect décrit son besoin)
    if len(body or "") >= 220 and score >= 4:
        score += 1

    # Plafond par source : l'IA locale décide ensuite si l'annonce mérite plus
    score = max(0, min(10, score, int(max_score) if max_score is not None else 10))

    if "funding" in source_id:
        category = "funding"
        signals.insert(0, "Levée de fonds récente")
    elif any(k in source_id for k in TENDER_SOURCES + ("bounty",)):
        category = "bounty_tender"
        signals.insert(0, "Appel d'offres public" if any(k in source_id for k in TENDER_SOURCES) else "Bounty payé")
    elif cat_votes:
        category = max(cat_votes.items(), key=lambda kv: kv[1])[0]
    elif score >= 4:
        category = default_category or "freelance"
    else:
        category = "discussion"

    # Dédupliquer les signaux en gardant l'ordre
    unique_signals = list(dict.fromkeys(signals))[:6]

    return {
        "lang": lang,
        "heuristic_score": score,
        "heuristic_category": category,
        "heuristic_signals": unique_signals,
    }


def generate_template_reply(lead: dict[str, Any], tone: str = "value_first", target_lang: str = "auto") -> str:
    """Générateur de brouillon intelligent hors-ligne (utilisé si l'IA locale n'est pas disponible)."""
    lang = (lead.get("lang") or "en") if target_lang == "auto" else target_lang
    cat = lead.get("effective_category") or "freelance"
    title = (lead.get("title") or "").strip()[:90]
    angle = (lead.get("ai_reply_angle") or "").strip()

    if lang == "fr":
        if tone == "audit":
            return (
                f"Bonjour,\n\n"
                f"J'ai lu ton message sur « {title} ». C'est un cas que je croise régulièrement en accompagnant "
                f"des projets web / IA vers la production.\n\n"
                f"{('Point clé à vérifier en priorité : ' + angle + chr(10) + chr(10)) if angle else ''}"
                f"Je suis développeur web senior (10+ ans, full-stack, sécurité, API, Stripe/Supabase). "
                f"Si tu veux sécuriser et débloquer ça proprement sans tout réécrire, je propose un audit & plan d'action "
                f"en forfait fixe (2–3 jours) avec correction directe des points bloquants.\n\n"
                f"Dispo pour un court échange de 15 min si ça t'aide !"
            )
        if tone == "direct":
            return (
                f"Bonjour,\n\n"
                f"Développeur web senior full-stack (FR/EN/ES/PT, JS/TS, Node, PHP, Python, SQL/Supabase, intégrations API & IA), "
                f"ton besoin autour de « {title} » correspond exactement à ce sur quoi j'interviens.\n\n"
                f"{(angle + chr(10) + chr(10)) if angle else ''}"
                f"Je peux démarrer rapidement (renfort ponctuel, forfait ou accompagnement continu). "
                f"Est-ce qu'on peut faire un point rapide cette semaine sur le contexte technique et tes priorités ?"
            )
        return (
            f"Bonjour,\n\n"
            f"Concernant ton souci sur « {title} » : avant de tout reconstruire, je te conseille de vérifier en priorité "
            f"{angle or 'la séparation client/serveur, les règles de sécurité (RLS/auth) et les logs côté webhook/API'}.\n\n"
            f"Si tu veux partager l'erreur exacte ou la stack utilisée ici, je peux t'aiguiller volontiers. "
            f"Et si tu as besoin d'un senior pour reprendre/sécuriser la mise en prod rapidement, n'hésite pas à m'écrire en privé."
        )

    if lang == "es":
        if tone == "audit":
            return (
                f"Hola,\n\n"
                f"Vi tu publicación sobre « {title} ». Es un problema muy común al llevar proyectos web o generados con IA a producción.\n\n"
                f"{('Punto clave a revisar primero: ' + angle + chr(10) + chr(10)) if angle else ''}"
                f"Soy desarrollador web senior full-stack (seguridad, APIs, Stripe/Supabase, arquitectura). "
                f"Ofrezco una auditoría técnica a precio fijo (2–3 días) para destrabar y blindar tu app sin tener que reescribirla desde cero.\n\n"
                f"Si te sirve, podemos tener una llamada rápida de 15 minutos para revisarlo."
            )
        if tone == "direct":
            return (
                f"Hola,\n\n"
                f"Soy desarrollador web senior full-stack (ES/EN/FR/PT, JS/TS, Node, PHP, Python, SQL, integraciones API e IA) "
                f"y tu necesidad sobre « {title} » encaja directamente con mi experiencia.\n\n"
                f"{(angle + chr(10) + chr(10)) if angle else ''}"
                f"Tengo disponibilidad inmediata para apoyarte. ¿Te parece si conversamos 15 min sobre el alcance y los tiempos?"
            )
        return (
            f"Hola,\n\n"
            f"Sobre tu problema con « {title} »: antes de rehacer todo, te sugiero revisar "
            f"{angle or 'las políticas de seguridad/autenticación, los logs del backend y el manejo de webhooks/APIs'}.\n\n"
            f"Si quieres compartir el error exacto por aquí te ayudo con gusto. Y si necesitas un senior para llevarlo a producción de forma segura, escríbeme por DM."
        )

    if lang == "pt":
        if tone == "audit":
            return (
                f"Olá!\n\n"
                f"Vi seu post sobre « {title} ». É um cenário muito comum ao colocar apps web ou gerados com IA em produção.\n\n"
                f"{('Ponto crítico para checar primeiro: ' + angle + chr(10) + chr(10)) if angle else ''}"
                f"Sou desenvolvedor web sênior full-stack (segurança, APIs, Supabase/RLS, pagamentos, performance). "
                f"Faço auditoria técnica e correção de bloqueios em escopo fechado (2–3 dias) sem precisar reescrever tudo do zero.\n\n"
                f"Se fizer sentido, podemos bater um papo rápido de 15 min para olhar o cenário."
            )
        if tone == "direct":
            return (
                f"Olá!\n\n"
                f"Sou desenvolvedor web sênior full-stack (PT/EN/ES/FR — JS/TS, Node, PHP, Python, SQL, integrações API e IA) "
                f"e a demanda em « {title} » bate exatamente com o tipo de projeto que entrego.\n\n"
                f"{(angle + chr(10) + chr(10)) if angle else ''}"
                f"Tenho disponibilidade imediata. Podemos conversar 15 minutos esta semana para alinhar escopo e prioridades?"
            )
        return (
            f"Olá!\n\n"
            f"Sobre o problema em « {title} »: antes de refazer tudo, vale validar "
            f"{angle or 'as regras de segurança/RLS, logs do backend e o fluxo de autenticação/webhooks'}.\n\n"
            f"Se quiser mandar o erro exato aqui, te ajudo a destravar. E se precisar de um sênior para blindar e colocar em produção rápido, pode me chamar no privado."
        )

    # Default: English
    if tone == "audit":
        return (
            f"Hi,\n\n"
            f"I read your post about \"{title}\" — this is a very common bottleneck when taking a fast prototype or AI-assisted app to production.\n\n"
            f"{('First thing I would inspect: ' + angle + chr(10) + chr(10)) if angle else ''}"
            f"I'm a senior full-stack web engineer specializing in production hardening (security/RLS, Stripe webhooks, auth, DB performance, legacy refactoring) "
            f"without forcing a full rewrite. I offer a fixed-fee 2–3 day Audit & Rescue sprint to unblock and secure the codebase.\n\n"
            f"Happy to jump on a quick 15-min call if helpful!"
        )
    if tone == "direct":
        return (
            f"Hi,\n\n"
            f"I'm a senior full-stack web developer (JS/TS, Node, React/Next, PHP, Python, SQL/Supabase, APIs & AI integrations; fluent in EN/FR/ES/PT) "
            f"and your post on \"{title}\" is right in my wheelhouse.\n\n"
            f"{(angle + chr(10) + chr(10)) if angle else ''}"
            f"I have immediate bandwidth for a focused rescue sprint, contract, or ongoing technical lead support. "
            f"Would you be open to a quick chat about the stack and priorities?"
        )
    extra = (
        angle
        or (
            "your Row-Level Security / auth rules, server-side env boundaries, and webhook retry/idempotency handling"
            if cat in ("ai_rescue", "automation_api")
            else "the exact bottleneck in your backend logs and database queries before rewriting anything"
        )
    )
    return (
        f"Hi,\n\n"
        f"Regarding \"{title}\" — before rebuilding from scratch, I'd first double-check {extra}.\n\n"
        f"Feel free to share the exact error trace or stack setup here and I'll gladly point you in the right direction. "
        f"If you ever want a senior engineer to jump in and get it production-ready fast, feel free to DM me."
    )
