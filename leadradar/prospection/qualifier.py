"""Qualification et rédaction personnalisée par l'agent local (JSON strict avec preuves).

Réutilise le client OpenAI-compatible et la gestion auto-start/stop de `llama-server`
de `leadradar.ai_engine` (via `LeadAnalyzer` partagé pour éviter toute double charge GPU).
"""
from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from ..ai_engine import LLMUnavailable, OpenAICompatClient, parse_json_loose
from . import messages

log = logging.getLogger("leadradar.prospection.qualifier")

QUALIFY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "fit": {"type": "string", "enum": ["yes", "maybe", "no"]},
        "score": {"type": "integer", "minimum": 0, "maximum": 10},
        "reason": {"type": "string"},
        "decision_maker": {"type": "string"},
        "summary_fr": {"type": "string"},
        "offer_angle": {"type": "string"},
        "needs": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "evidence": {"type": "string"},
                    "url": {"type": "string"},
                },
                "required": ["title", "detail", "evidence"],
            },
        },
        "sequence": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "step": {"type": "integer", "minimum": 1, "maximum": 3},
                    "day": {"type": "integer", "minimum": 0, "maximum": 60},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["step", "day", "subject", "body"],
            },
        },
    },
    "required": ["fit", "score", "reason", "decision_maker", "summary_fr", "offer_angle", "needs", "sequence"],
}


@contextmanager
def engine_session(
    analyzer: Any | None,
    get_cfg: Callable[[], dict[str, Any]],
    *,
    allow_autostart: bool = True,
) -> Iterator[tuple[OpenAICompatClient, str]]:
    """Acquiert le serveur IA local (Ajean 8081 ou llama-server temporaire 8083) et le libère proprement."""
    cfg = get_cfg() or {}
    ai = cfg.get("ai") or {}
    if not ai.get("enabled", True):
        raise LLMUnavailable("Le moteur IA est désactivé dans les réglages.")

    if analyzer is not None:
        if not analyzer._run_lock.acquire(blocking=False):
            raise LLMUnavailable("Une analyse IA du radar est déjà en cours : réessaie quand elle est terminée.")
        started_tmp = False
        try:
            analyzer.cancel_requested = False
            client, started_tmp = analyzer._acquire_client(allow_autostart=allow_autostart)
            # Copie légère avec température 0.3 pour des messages naturels tout en restant ancrés.
            session_client = OpenAICompatClient(client.url, client.api_key, client.model, temperature=0.3)
            label = analyzer.engine_label or client.url
            yield session_client, label
        finally:
            if started_tmp:
                analyzer._stop_own_engine()
            analyzer._run_lock.release()
        return

    # Mode autonome (sans LeadAnalyzer partagé, ex. tests ou script isolé).
    primary = OpenAICompatClient(
        str(ai.get("url") or ""),
        str(ai.get("api_key") or ""),
        str(ai.get("model") or "local"),
        temperature=0.3,
    )
    if primary.available():
        yield primary, f"Serveur actif ({primary.url})"
        return
    raise LLMUnavailable("Serveur IA local injoignable (démarre Ajean ou active le démarrage automatique).")


_SEO_SEG_WORDS = (
    "creation de site", "création de site", "agence web", "agence digitale", "agence de communication",
    "agence communication", "site internet", "sites internet", "marketing digital", "strategies en communication",
    "stratégies en communication", "referencement", "référencement", "seo", "webdesign", "web design",
    "developpement web", "développement web", "atelier de communication", "digital marketing",
    "digital growth", "e-commerce", "ecommerce", "geneve", "genève", "lausanne", "suisse", "paris", "lyon",
)


def _short_brand_name(name: str) -> str:
    """Nettoie un titre Google Places SEO à rallonge (« ABiL MEDiAS - Agence web - ... » -> « ABiL MEDiAS »)."""
    raw = re.sub(r"\s+", " ", (name or "").strip())
    if not raw or len(raw) <= 28 and not any(sep in raw for sep in (" | ", " - ", " – ", " — ")):
        return raw
    parts = [p.strip(" ,;:-–—|·") for p in re.split(r"\s+(?:\||-|–|—|·)\s+", raw) if p.strip(" ,;:-–—|·")]
    if len(parts) <= 1:
        return raw[:60]

    def _seo_score(seg: str) -> tuple[int, int]:
        low = seg.lower()
        hits = sum(1 for w in _SEO_SEG_WORDS if w in low)
        return (hits, len(seg))

    non_seo = [p for p in parts if _seo_score(p)[0] == 0]
    if non_seo:
        return min(non_seo, key=len)[:60]
    return min(parts, key=_seo_score)[:60]


def _timezone_note(locale: str) -> str:
    if locale == "fr-CA":
        return "Développeur francophone basé en Amérique du Sud (UTC-3, à 1 ou 2 heures d'écart avec le Québec)."
    if locale in ("pt-BR", "es-LATAM"):
        return "Développeur français basé en Amérique du Sud (UTC-3)."
    return "Développeur français basé en Amérique du Sud, qui travaille aux heures de bureau européennes."


def build_prompts(
    prospect: dict[str, Any],
    playbook: dict[str, Any],
    *,
    locale: str,
    profile: str = "",
    prices: dict[str, str] | None = None,
) -> tuple[str, str]:
    lang, locale = messages.resolve_locale(prospect.get("lang") or "", locale)
    lang_desc = messages.LOCALE_PROMPT_NAMES.get(locale, messages.LANG_NAMES[lang])
    days = list(playbook.get("sequence_days") or [0, 5, 12])[:3]
    while len(days) < 3:
        days.append(days[-1] + 5 if days else 0)

    site_price = ((prices or {}).get("site") or "").strip()
    monthly_price = ((prices or {}).get("monthly") or "").strip()
    price_rule = (
        f"Prix autorisés UNIQUEMENT si pertinents (sinon ne cite aucun prix) : création {site_price or 'non précisé'}, maintenance {monthly_price or 'non précisé'}/mois."
        if (site_price or monthly_price)
        else "N'invente et ne cite AUCUN prix."
    )

    is_agency_mode = playbook.get("id") == "agences-web" or prospect.get("kind") == "agency"
    short_name = _short_brand_name(str(prospect.get("name") or ""))
    agency_rule = (
        "8. MODE AGENCE (PAIR-À-PAIR, OPTION B — STYLE SOBRE ET NON INVASIF) :\n"
        "   - Ce prospect est une agence web/digitale, PAS un client final. Ne critique JAMAIS son propre site "
        "(lenteur, version WordPress/CMS, responsive, SEO, formulaire, pied de page, Schema.org, mono-langue) "
        "et ne lui propose JAMAIS d'auditer, corriger, optimiser ou refaire son propre site.\n"
        "   - INTRO ULTRA-SOBRE (OBLIGATOIRE) : 1 seule phrase courte (12 à 20 mots) et neutre qui indique "
        "uniquement le point commun de métier ou de stack qui motive le contact (ex. « Je vous contacte car j'ai vu "
        "que [Marque] travaille sur des projets [WordPress et e-commerce] qui recoupent bien mon profil. »).\n"
        "   - INTERDICTIONS STRICTES DANS L'INTRO ET LE CORPS :\n"
        "     * Ne JAMAIS compter leurs projets, employés, clients ou bureaux (ex. interdit : « 8 sur 11 », « 5 personnes », « 4 bureaux », « 200+ clients »).\n"
        "     * Ne JAMAIS citer les noms de leurs clients, marques ou réalisations du portfolio.\n"
        "     * Ne JAMAIS commenter ni expliquer leur métier (interdit : « ce qui demande une capacité au-delà du CMS », « un périmètre technique large », « exigeant côté développement »).\n"
        "     * Ne JAMAIS supposer ni juger leur charge ou organisation interne (interdit : « j'imagine que… », « je suppose que… », « la capacité peut fluctuer », « équilibre fragile », « structure réduite »).\n"
        "     * Ne JAMAIS réexpliquer la marque blanche (interdit : « sans que vos clients sachent… », « en sous-traitance discrète »).\n"
        "     * Évite les tics IA (« En parcourant…, j'ai remarqué », « Concrètement : », « pourrait avoir du sens »).\n"
        "   - SPECTRE COMPLET : indique toujours clairement qu'il peut prendre en charge des projets de TOUTE envergure "
        "(complets de A à Z, complexes ou gros volumes), des missions longues ou à temps plein en prestataire "
        "(régie, forfait, marque blanche ou lead dev / Tech Lead), tout comme un appui ponctuel. Ne réduis pas "
        "le message à un « petit renfort ».\n"
        "   - RÉFÉRENCES : tu peux mentionner l'expérience avec des agences (dont en Suisse) car c'est dans le profil, "
        "mais NE CITE PAS nommément ses agences clientes à un concurrent (dis simplement « des agences suisses »).\n"
        "   - OBJETS ET NOMS : utilise uniquement le nom court de la marque (jamais un titre SEO avec « - » ou « | »). "
        "Évite de commencer systématiquement l'objet par « Renfort » ; privilégie des objets sobres et variés "
        "(ex. « Collaboration dev full-stack », « Dev senior WordPress / PHP », « Développeur full-stack — [Marque] », « Collaboration dev web — [Marque] »).\n"
        "   - GÉOGRAPHIE : inutile de mentionner l'Amérique du Sud ou la localisation en J0 (tu peux préciser « aux heures européennes » uniquement si utile).\n"
        "   - Exemple de ton cible (à adapter librement, ne pas recopier mot pour mot) :\n"
        "     « Bonjour [Prénom],\\n\\n"
        "Je vous contacte car j'ai vu que [Marque] travaille sur des projets WordPress et e-commerce qui recoupent bien mon profil.\\n\\n"
        "Je suis développeur web senior full-stack indépendant (20 ans d'expérience) et je collabore déjà avec des agences suisses. "
        "J'interviens sur des projets de toute envergure — de A à Z, en mission longue ou à temps plein en prestataire, "
        "ou en appui ponctuel en marque blanche (WordPress/WooCommerce, PHP, React/Node, APIs).\\n\\n"
        "Est-ce qu'il vous arrive de collaborer avec un dev externe sur vos projets ? »\n"
        "   - Dans `needs`, liste sobrement les axes de collaboration potentiels sur ses projets clients "
        "(stack technique, e-commerce, applis métiers, multilingue, recrutement).\n"
        if is_agency_mode
        else ""
    )

    system = (
        "Tu es un analyste commercial et rédacteur B2B exigeant qui travaille pour un développeur web senior indépendant.\n"
        + (
            "On te donne : un playbook agence (collaboration / prestataire / marque blanche), les spécialités et signaux métier détectés, et des extraits réels de 1 à 5 pages du site de l'agence.\n\n"
            if is_agency_mode
            else "On te donne : un playbook (offre + critères), les constats techniques, les signaux métier détectés, et des extraits réels de 1 à 5 pages du site d'un prospect.\n\n"
        )
        + "RÈGLES STRICTES (ANTI-HALLUCINATION) :\n"
        "1. Analyse `summary_fr`, `reason` et `offer_angle` TOUJOURS en français.\n"
        "2. `fit` = 'yes' (vraie cible prioritaire avec un angle concret), 'maybe' (cible possible mais doute ou angle léger), 'no' (hors cible selon les critères d'exclusion ou aucun besoin réel).\n"
        "3. `score` entier de 0 à 10 cohérent avec `fit` ('no' <= 3, 'maybe' 4-6, 'yes' 7-10).\n"
        "4. `decision_maker` : prénom + nom (+ rôle) UNIQUEMENT s'il est explicitement écrit dans les extraits ; sinon chaîne vide ''.\n"
        + (
            "5. `needs` (0 à 3) : chaque besoin DOIT être prouvé par un fait réel (`evidence`) tiré des spécialités, signaux ou extraits fournis. N'invente JAMAIS de chiffre, d'effectif, de client ni de besoin non fourni. Pour `url`, réutilise uniquement une URL exacte présente dans le dossier (ou '').\n"
            if is_agency_mode
            else "5. `needs` (0 à 3) : chaque besoin DOIT être prouvé par un fait réel (`evidence`) tiré des défauts, signaux ou extraits fournis. N'invente JAMAIS de chiffre, de trafic, de baisse de ventes, de client ni de défaut non fourni. Pour `url`, réutilise uniquement une URL exacte présente dans le dossier (ou '').\n"
        )
        + "6. Si `fit == 'no'`, retourne `sequence: []` (ne rédige aucun e-mail).\n"
        f"7. Si `fit` est 'yes' ou 'maybe', rédige une séquence de 3 e-mails (étapes 1/2/3 aux jours J+{days[0]}, J+{days[1]}, J+{days[2]}) dans la langue : {lang_desc}.\n"
        + (
            "   - Étape 1 (J0) : 60 à 95 mots. Salutation simple, 1 seule phrase d'intro courte et neutre sur le point commun de stack/métier (SANS chiffre, SANS nom de client, SANS commentaire sur leur boîte), présentation concise (20 ans, agences suisses, toute envergure / temps plein / ponctuel, 3–4 technos clés), puis 1 seule question simple.\n"
            "   - Étape 2 (relance) : 35 à 65 mots. Courte et courtoise, sans commentaire sur leur boîte ni « je me permets de vous relancer ».\n"
            "   - Étape 3 (clôture) : 20 à 45 mots. Directe et élégante, laisse la porte ouverte sans pression.\n"
            if is_agency_mode
            else "   - Étape 1 (J0) : 70 à 130 mots. Salutation simple, 1 observation ultra-précise tirée du site/des besoins prouvés, proposition courte adaptée au playbook, 1 seule question simple pour finir.\n"
            "   - Étape 2 (relance) : 40 à 80 mots. Angle complémentaire ou deuxième observation concrète (pas de « je me permets de vous relancer »).\n"
            "   - Étape 3 (clôture) : 25 à 55 mots. Courte et élégante, laisse la porte ouverte sans pression.\n"
        )
        + "   - Sans émoji, sans liste à puces, sans titre, sans signature (ajoutée automatiquement ensuite), sans formule creuse ni urgence artificielle.\n"
        f"   - {price_rule}\n"
        + ("" if is_agency_mode else f"   - Contexte fuseau horaire (à mentionner brièvement seulement si pertinent) : {_timezone_note(locale)}\n")
        + f"{agency_rule}"
        "Retourne UNIQUEMENT un objet JSON valide conforme au schéma."
    )

    audit = prospect.get("audit") or {}
    defects = prospect.get("defects") or []
    signals = prospect.get("signals") or {}
    pages = signals.get("pages") or []
    sig_list = signals.get("signals") or []
    tech_list = signals.get("tech") or []
    agency = audit.get("agency") or {}

    _agency_skip_signals = {"no_schema", "no_form", "no_multilingual", "pdf_menu", "no_direct_booking", "no_booking_rdv", "no_whatsapp", "no_ecommerce"}
    visible_signals = [s for s in sig_list if not (is_agency_mode and s.get("code") in _agency_skip_signals)]
    defects_txt = "\n".join(
        f"- [gravité {d.get('severity')}] {d.get('label')}: {d.get('detail') or ''}" for d in defects[:8]
    ) or "Aucun défaut technique majeur relevé."
    sig_txt = "\n".join(
        f"- [{s.get('polarity')}] {s.get('label')}: {s.get('evidence')} ({s.get('url') or ''})" for s in visible_signals[:15]
    ) or "Aucun signal métier extrait."
    pages_txt = ""
    for pg in pages[:5]:
        heads = " | ".join((pg.get("headings") or [])[:6])
        pages_txt += (
            f"\n--- PAGE [{pg.get('role')}] {pg.get('url')} ---\n"
            f"Titre: {pg.get('title') or ''}\n"
            + (f"Titres H1-H3: {heads}\n" if heads else "")
            + f"{pg.get('excerpt') or ''}\n"
        )
    if not pages_txt.strip():
        pages_txt = (
            f"Aucune page crawlée en profondeur. "
            f"Titre accueil: {audit.get('title') or 'inconnu'}. "
            f"Description: {audit.get('description') or 'inconnue'}. "
            f"Type: {prospect.get('kind') or 'site'}."
        )

    agency_txt = ""
    if agency:
        parts = []
        if agency.get("siren"):
            parts.append(f"SIREN {agency['siren']}")
        if agency.get("effectif_label"):
            parts.append(f"effectif {agency['effectif_label']}")
        if agency.get("naf_label"):
            parts.append(f"NAF {agency['naf_label']}")
        parts.append(f"spécialités détectées {', '.join(agency.get('specialties') or []) or 'aucune'}")
        if agency.get("own_cms"):
            parts.append(f"CMS propre {agency['own_cms']}")
        agency_txt = f"Données agence : {', '.join(parts)}.\n"

    defects_block = "" if is_agency_mode else f"\nDéfauts techniques :\n{defects_txt}\n"
    user = (
        f"=== PLAYBOOK : {playbook.get('name')} ===\n"
        f"Secteur visé : {playbook.get('sector')}\n"
        f"Mon offre : {playbook.get('offer_pitch')}\n"
        f"Critères CIBLE : {playbook.get('target_criteria')}\n"
        f"Critères À EXCLURE : {playbook.get('exclude_criteria')}\n"
        f"Ton souhaité : {playbook.get('tone')}\n"
        f"Profil développeur (contexte factuel autorisé, ne pas recopier) : {(profile or 'développeur web senior indépendant')[:3000]}\n\n"
        f"=== PROSPECT ===\n"
        f"Nom court (à utiliser dans l'objet et le message) : {short_name}\n"
        f"Nom complet : {prospect.get('name')}\n"
        f"Site : {audit.get('final_url') or prospect.get('website') or 'aucun'}\n"
        f"Métier / catégorie : {prospect.get('trade') or 'non précisé'}\n"
        f"Lieu : {prospect.get('place') or 'non précisé'} ({(prospect.get('country') or '').upper() or '?'})\n"
        f"Type de fiche : {prospect.get('kind')}\n"
        f"Technologies repérées : {', '.join(tech_list) or (audit.get('tech') or {}).get('cms') or 'inconnues'}\n"
        f"{agency_txt}"
        f"{defects_block}"
        f"\nSignaux métier :\n{sig_txt}\n"
        f"\nExtraits réels du site :{pages_txt}"
    )
    return system, user


def normalize_result(
    raw: Any,
    *,
    allowed_urls: set[str],
    sequence_days: list[int],
) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Réponse JSON IA invalide (objet attendu).")
    fit = str(raw.get("fit") or "no").strip().lower()
    if fit not in ("yes", "maybe", "no"):
        fit = "maybe"
    try:
        score = int(round(float(raw.get("score") if raw.get("score") is not None else 0)))
    except (TypeError, ValueError):
        score = 0
    score = max(0, min(10, score))

    needs: list[dict[str, str]] = []
    for item in (raw.get("needs") or [])[:3]:
        if not isinstance(item, dict):
            continue
        title = str(item.get("title") or "").strip()[:140]
        detail = str(item.get("detail") or "").strip()[:360]
        evidence = str(item.get("evidence") or "").strip()[:360]
        url = str(item.get("url") or "").strip()
        if url and url not in allowed_urls:
            url = ""
        if title and evidence:
            needs.append({"title": title, "detail": detail, "evidence": evidence, "url": url})

    days = list(sequence_days or [0, 5, 12])[:3]
    while len(days) < 3:
        days.append(days[-1] + 5 if days else 0)

    sequence: list[dict[str, Any]] = []
    if fit != "no":
        for idx, item in enumerate((raw.get("sequence") or [])[:3]):
            if not isinstance(item, dict):
                continue
            subject = str(item.get("subject") or "").strip().strip('"')[:180]
            body = str(item.get("body") or "").strip()
            if len(body) < 20:
                continue
            day = days[idx] if idx < len(days) else int(item.get("day") or 0)
            sequence.append({"step": idx + 1, "day": day, "subject": subject, "body": body})

    return {
        "fit": fit,
        "score": score,
        "reason": str(raw.get("reason") or "").strip()[:400],
        "decision_maker": str(raw.get("decision_maker") or "").strip()[:120],
        "summary_fr": str(raw.get("summary_fr") or "").strip()[:500],
        "offer_angle": str(raw.get("offer_angle") or "").strip()[:300],
        "needs": needs,
        "sequence": sequence,
    }


def qualify_prospect(
    client: OpenAICompatClient,
    prospect: dict[str, Any],
    playbook: dict[str, Any],
    *,
    locale: str = "",
    profile: str = "",
    prices: dict[str, str] | None = None,
    timeout: int = 180,
) -> dict[str, Any]:
    """Appelle le LLM local sur un prospect et retourne le résultat validé."""
    _, resolved_locale = messages.resolve_locale(prospect.get("lang") or "", locale or prospect.get("locale") or "")
    system, user = build_prompts(prospect, playbook, locale=resolved_locale, profile=profile, prices=prices)
    text = client.chat(system, user, max_tokens=1800, json_schema=QUALIFY_SCHEMA, timeout=timeout) or ""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    if not text:
        raise ValueError("Réponse vide du serveur IA.")
    parsed = parse_json_loose(text)

    allowed_urls: set[str] = set()
    audit = prospect.get("audit") or {}
    if audit.get("final_url"):
        allowed_urls.add(str(audit["final_url"]))
    if prospect.get("website"):
        allowed_urls.add(str(prospect["website"]))
    for pg in (prospect.get("signals") or {}).get("pages") or []:
        if pg.get("url"):
            allowed_urls.add(str(pg["url"]))
    for sg in (prospect.get("signals") or {}).get("signals") or []:
        if sg.get("url"):
            allowed_urls.add(str(sg["url"]))

    return normalize_result(parsed, allowed_urls=allowed_urls, sequence_days=list(playbook.get("sequence_days") or [0, 5, 12]))
