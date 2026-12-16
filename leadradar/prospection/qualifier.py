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

    system = (
        "Tu es un analyste commercial et rédacteur B2B exigeant qui travaille pour un développeur web senior indépendant.\n"
        "On te donne : un playbook (offre + critères), les constats techniques, les signaux métier détectés, et des extraits réels de 1 à 5 pages du site d'un prospect.\n\n"
        "RÈGLES STRICTES (ANTI-HALLUCINATION) :\n"
        "1. Analyse `summary_fr`, `reason` et `offer_angle` TOUJOURS en français.\n"
        "2. `fit` = 'yes' (vraie cible prioritaire avec un angle concret), 'maybe' (cible possible mais doute ou angle léger), 'no' (hors cible selon les critères d'exclusion ou aucun besoin réel).\n"
        "3. `score` entier de 0 à 10 cohérent avec `fit` ('no' <= 3, 'maybe' 4-6, 'yes' 7-10).\n"
        "4. `decision_maker` : prénom + nom (+ rôle) UNIQUEMENT s'il est explicitement écrit dans les extraits ; sinon chaîne vide ''.\n"
        "5. `needs` (0 à 3) : chaque besoin DOIT être prouvé par un fait réel (`evidence`) tiré des défauts, signaux ou extraits fournis. N'invente JAMAIS de chiffre, de trafic, de baisse de ventes, de client ni de défaut non fourni. Pour `url`, réutilise uniquement une URL exacte présente dans le dossier (ou '').\n"
        "6. Si `fit == 'no'`, retourne `sequence: []` (ne rédige aucun e-mail).\n"
        f"7. Si `fit` est 'yes' ou 'maybe', rédige une séquence de 3 e-mails (étapes 1/2/3 aux jours J+{days[0]}, J+{days[1]}, J+{days[2]}) dans la langue : {lang_desc}.\n"
        "   - Étape 1 (J0) : 70 à 130 mots. Salutation simple, 1 observation ultra-précise tirée du site/des besoins prouvés, proposition courte adaptée au playbook, 1 seule question simple pour finir.\n"
        "   - Étape 2 (relance) : 40 à 80 mots. Angle complémentaire ou deuxième observation concrète (pas de « je me permets de vous relancer »).\n"
        "   - Étape 3 (clôture) : 25 à 55 mots. Courte et élégante, laisse la porte ouverte sans pression.\n"
        "   - Sans émoji, sans liste à puces, sans titre, sans signature (ajoutée automatiquement ensuite), sans formule creuse ni urgence artificielle.\n"
        f"   - {price_rule}\n"
        f"   - Contexte fuseau horaire (à mentionner brièvement seulement si pertinent, ex. agences) : {_timezone_note(locale)}\n"
        "Retourne UNIQUEMENT un objet JSON valide conforme au schéma."
    )

    audit = prospect.get("audit") or {}
    defects = prospect.get("defects") or []
    signals = prospect.get("signals") or {}
    pages = signals.get("pages") or []
    sig_list = signals.get("signals") or []
    tech_list = signals.get("tech") or []
    agency = audit.get("agency") or {}

    defects_txt = "\n".join(
        f"- [gravité {d.get('severity')}] {d.get('label')}: {d.get('detail') or ''}" for d in defects[:8]
    ) or "Aucun défaut technique majeur relevé."
    sig_txt = "\n".join(
        f"- [{s.get('polarity')}] {s.get('label')}: {s.get('evidence')} ({s.get('url') or ''})" for s in sig_list[:15]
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
        agency_txt = (
            f"Données registre agence : SIREN {agency.get('siren') or '?'}, effectif {agency.get('effectif_label') or '?'}, "
            f"NAF {agency.get('naf_label') or '?'}, spécialités détectées {', '.join(agency.get('specialties') or []) or 'aucune'}, "
            f"CMS propre {agency.get('own_cms') or 'inconnu'}.\n"
        )

    user = (
        f"=== PLAYBOOK : {playbook.get('name')} ===\n"
        f"Secteur visé : {playbook.get('sector')}\n"
        f"Mon offre : {playbook.get('offer_pitch')}\n"
        f"Critères CIBLE : {playbook.get('target_criteria')}\n"
        f"Critères À EXCLURE : {playbook.get('exclude_criteria')}\n"
        f"Ton souhaité : {playbook.get('tone')}\n"
        f"Profil développeur (contexte, ne pas recopier) : {(profile or 'développeur web senior indépendant')[:350]}\n\n"
        f"=== PROSPECT ===\n"
        f"Nom : {prospect.get('name')}\n"
        f"Site : {audit.get('final_url') or prospect.get('website') or 'aucun'}\n"
        f"Métier / catégorie : {prospect.get('trade') or 'non précisé'}\n"
        f"Lieu : {prospect.get('place') or 'non précisé'} ({(prospect.get('country') or '').upper() or '?'})\n"
        f"Type de fiche : {prospect.get('kind')}\n"
        f"Technologies repérées : {', '.join(tech_list) or (audit.get('tech') or {}).get('cms') or 'inconnues'}\n"
        f"{agency_txt}"
        f"\nDéfauts techniques :\n{defects_txt}\n"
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
