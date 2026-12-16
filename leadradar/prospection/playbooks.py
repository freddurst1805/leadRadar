"""Playbooks de prospection (secteur × offre × critères) et libellés des signaux métier.

Les 4 playbooks intégrés sont insérés en base au premier démarrage (`builtin = 1`),
modifiables depuis l'interface, et réinitialisables à tout moment.
"""
from __future__ import annotations

from typing import Any

DEFAULT_PLAYBOOKS: tuple[dict[str, Any], ...] = (
    {
        "id": "agences-web",
        "name": "Agences web & digitales",
        "sector": "Agences web, studios digitaux, ESN locales",
        "countries": ["fr", "ch", "be", "ca", "pt", "es"],
        "trade_ids": [],
        "offer_pitch": (
            "Développeur web senior full-stack indépendant (20 ans d'expérience, déjà habitué à collaborer avec "
            "des agences dont en Suisse). Disponible pour des interventions de toute envergure : prise en charge "
            "de projets complets de A à Z, missions longues ou à temps plein en prestataire (régie, forfait, "
            "marque blanche ou lead dev / Tech Lead), tout comme un renfort ponctuel sur un chantier complexe. "
            "Stack complète : WordPress / WooCommerce / WPML (thèmes & plugins sur mesure, refonte, performance, "
            "sécurité), PHP 8 (Laravel, Symfony, Filament), JavaScript/TypeScript (React, Next.js, Vue), "
            "Node.js, Python, APIs, applis métiers sur mesure, IA (LLM/RAG/agents) et SEO technique."
        ),
        "target_criteria": (
            "Vraie agence web / studio digital / agence e-commerce (idéalement 2 à 50 personnes) qui conçoit, "
            "maintient ou refond des sites clients (WordPress, WooCommerce, PrestaShop, Laravel, sur-mesure). "
            "Encore mieux si elle affiche des réalisations clients, du multilingue ou une page recrutement."
        ),
        "exclude_criteria": (
            "Éditeur de logiciel SaaS pur, hébergeur, créateur de sites en libre-service, cabinet comptable/conseil, "
            "agence de presse/imprimerie sans activité web, infogérance réseau pure, ou très grande ESN/groupe international."
        ),
        "signal_hints": ["wordpress", "woocommerce", "laravel", "prestashop", "shopify", "recruit_page", "case_studies", "multilingual"],
        "tone": (
            "Pair-à-pair entre professionnels du web : direct, concret, sans jargon commercial ni flatterie. "
            "Ne jamais critiquer ni proposer d'auditer ou refaire le propre site de l'agence : parler uniquement de renfort sur ses projets clients."
        ),
        "sequence_days": [0, 5, 12],
        "min_score": 0,
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "ecommerce-viticole",
        "name": "E-commerce PME & domaines viticoles",
        "sector": "Boutiques en ligne indépendantes, producteurs, domaines viticoles",
        "countries": ["fr", "be", "ch"],
        "trade_ids": ["winery", "shop"],
        "offer_pitch": (
            "Optimisation, sécurisation et évolution de boutiques WooCommerce / PrestaShop / WordPress : "
            "vitesse et expérience mobile, mises à jour et maintenance préventive, mise en place d'une version "
            "multilingue (FR/EN/ES/PT) pour l'export/tourisme, ou ajout d'une vraie vente en ligne sur un site vitrine."
        ),
        "target_criteria": (
            "PME e-commerce indépendante ou domaine viticole / producteur vendant ses produits avec son propre site. "
            "Particulièrement pertinent si le site tourne sous WooCommerce/WordPress/PrestaShop, manque de version "
            "multilingue (tourisme/export), présente un défaut technique (lenteur, mobile, CMS dépassé) ou n'a pas encore de boutique."
        ),
        "exclude_criteria": (
            "Grande chaîne, supermarché, marketplace (Amazon, Cdiscount), franchise nationale, distributeur massif "
            "ou blog/comparateur sans produits propres."
        ),
        "signal_hints": ["woocommerce", "prestashop", "shopify", "no_ecommerce", "no_multilingual", "no_schema"],
        "tone": "Orienté résultats concrets (ventes, confiance, visiteurs étrangers), simple et sans jargon technique.",
        "sequence_days": [0, 5, 12],
        "min_score": 0,
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "hotellerie-tourisme",
        "name": "Hôtellerie indépendante & tourisme",
        "sector": "Hôtels de charme, boutiques-hôtels, pousadas, gîtes, campings, agences d'excursions",
        "countries": ["fr", "ch", "pt", "es", "cl", "br"],
        "trade_ids": ["hotel", "camping", "travel", "dive"],
        "offer_pitch": (
            "Développement et refonte de sites pour établissements indépendants : intégration ou mise en valeur "
            "de la réservation directe (pour réduire les commissions des plateformes comme Booking), ajout d'une version "
            "multilingue soignée (FR/EN/ES/PT), correction de bugs/lenteur/mobile et forfait de maintenance."
        ),
        "target_criteria": (
            "Établissement touristique indépendant (hôtel, boutique-hôtel, chambre d'hôtes, pousada, camping, "
            "agence d'excursions) qui dépend fortement des OTA (Booking/Airbnb), n'a pas de moteur de réservation directe "
            "clair, manque de langues étrangères, ou a un site vieillissant / mal adapté au mobile."
        ),
        "exclude_criteria": (
            "Chaîne hôtelière (Accor, Ibis, Marriott, Hilton, etc.), portail comparateur, office de tourisme municipal, "
            "annuaire ou établissement fermé."
        ),
        "signal_hints": ["ota_dependency", "no_direct_booking", "direct_booking", "no_multilingual", "multilingual", "no_whatsapp", "pdf_menu"],
        "tone": "Chaleureux, pragmatique, centré sur les réservations directes et l'accueil des voyageurs étrangers.",
        "sequence_days": [0, 5, 12],
        "min_score": 0,
        "enabled": True,
        "builtin": True,
    },
    {
        "id": "general-pme",
        "name": "PME & pros (généraliste)",
        "sector": "Commerces, artisans, cabinets, restaurants, PME locales",
        "countries": ["fr", "ch", "be", "ca", "pt", "es", "cl", "br"],
        "trade_ids": [],
        "offer_pitch": (
            "Correction rapide de problèmes techniques visibles (sécurité HTTPS, mobile, lenteur, erreurs, "
            "mises à jour WordPress/PHP), refonte de site moderne, ou création d'un site simple avec forfait "
            "de maintenance mensuel (hébergement, sauvegardes, mises à jour, petites modifications)."
        ),
        "target_criteria": (
            "Entreprise ou professionnel indépendant ayant un besoin digital visible : défaut technique sérieux, "
            "site daté, absence de prise de rendez-vous en ligne, menu uniquement en PDF, ou simple page sociale."
        ),
        "exclude_criteria": (
            "Administration publique, grande chaîne nationale, association sans budget ou site parfaitement moderne "
            "et récent sans aucun levier d'amélioration concret."
        ),
        "signal_hints": ["pdf_menu", "no_form", "no_schema", "no_booking_rdv", "ota_dependency", "no_multilingual"],
        "tone": "Humain, court, honnête, mots de tous les jours (zéro jargon technique).",
        "sequence_days": [0, 5, 12],
        "min_score": 3,
        "enabled": True,
        "builtin": True,
    },
)

DEFAULT_PLAYBOOK_BY_ID: dict[str, dict[str, Any]] = {p["id"]: p for p in DEFAULT_PLAYBOOKS}

# Polarité d'affichage des signaux métier : opportunity (ambre), positive (émeraude), info (neutre).
SIGNAL_META: dict[str, dict[str, str]] = {
    "direct_booking": {"label": "Réservation directe", "polarity": "positive"},
    "no_direct_booking": {"label": "Pas de moteur de résa détecté", "polarity": "opportunity"},
    "ota_dependency": {"label": "Liens plateformes / OTA", "polarity": "opportunity"},
    "multilingual": {"label": "Site multilingue", "polarity": "positive"},
    "no_multilingual": {"label": "Une seule langue", "polarity": "opportunity"},
    "ecommerce": {"label": "E-commerce actif", "polarity": "positive"},
    "no_ecommerce": {"label": "Pas de boutique détectée", "polarity": "info"},
    "pdf_menu": {"label": "Carte / tarifs en PDF", "polarity": "opportunity"},
    "online_booking_rdv": {"label": "Prise de RDV en ligne", "polarity": "positive"},
    "recruit_page": {"label": "Page recrutement", "polarity": "opportunity"},
    "case_studies": {"label": "Portfolio / réalisations", "polarity": "info"},
    "has_schema": {"label": "Données structurées SEO", "polarity": "positive"},
    "no_schema": {"label": "Pas de Schema.org", "polarity": "info"},
    "has_form": {"label": "Formulaire de contact", "polarity": "info"},
    "no_form": {"label": "Pas de formulaire détecté", "polarity": "opportunity"},
    "has_whatsapp": {"label": "WhatsApp visible", "polarity": "positive"},
    "no_whatsapp": {"label": "Pas de WhatsApp détecté", "polarity": "info"},
}

_HOTEL_WORDS = ("hôtel", "hotel", "pousada", "chambre", "gîte", "gite", "camping", "auberge", "hostel", "resort", "voyage", "travel", "plongée", "surf", "excursion", "touris")
_ECOM_WORDS = ("vin", "viticole", "vignoble", "cave", "winery", "boutique", "e-commerce", "ecommerce", "shop", "commerce", "magasin", "store", "loja", "tienda", "vente")
_AGENCY_WORDS = ("agence web", "agence digitale", "studio digital", "web agency", "agência web", "agencia web", "création de site")


def pick_playbook(prospect: dict[str, Any], playbooks: list[dict[str, Any]]) -> dict[str, Any]:
    """Choisit le meilleur playbook pour un prospect (override explicite > métier/origine > signaux > généraliste)."""
    by_id = {p["id"]: p for p in playbooks}
    explicit = (prospect.get("playbook_id") or "").strip()
    if explicit and explicit in by_id:
        return by_id[explicit]

    enabled = [p for p in playbooks if p.get("enabled", True)] or list(DEFAULT_PLAYBOOKS)
    en_by_id = {p["id"]: p for p in enabled}

    origin = (prospect.get("origin") or "").lower()
    kind = (prospect.get("kind") or "").lower()
    trade = (prospect.get("trade") or "").lower()
    campaign = (prospect.get("campaign") or "").lower()
    probe = f"{trade} {campaign}"

    if origin == "registre-agences" or kind in ("agency", "not_agency") or any(w in probe for w in _AGENCY_WORDS):
        if "agences-web" in en_by_id:
            return en_by_id["agences-web"]

    if origin in ("cadastur", "atout-france") or any(w in probe for w in _HOTEL_WORDS):
        if "hotellerie-tourisme" in en_by_id:
            return en_by_id["hotellerie-tourisme"]

    if any(w in probe for w in _ECOM_WORDS):
        if "ecommerce-viticole" in en_by_id:
            return en_by_id["ecommerce-viticole"]

    # Signaux extraits du crawl (si déjà disponibles)
    signals = prospect.get("signals") or {}
    codes = {s.get("code") for s in (signals.get("signals") or []) if isinstance(s, dict)}
    if codes & {"direct_booking", "no_direct_booking", "ota_dependency"} and "hotellerie-tourisme" in en_by_id:
        return en_by_id["hotellerie-tourisme"]
    if "ecommerce" in codes and "ecommerce-viticole" in en_by_id:
        return en_by_id["ecommerce-viticole"]

    return en_by_id.get("general-pme") or enabled[0]
