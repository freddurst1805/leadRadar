"""Collecteurs propres et officiels : Discourse, HN Algolia, Get on Brd, TabNews, Remotive, Jobicy, Himalayas, Arbeitnow, BOAMP, simap.ch, SwissDevJobs, Mercado Público, Reddit, RSS."""
from __future__ import annotations

import base64
import concurrent.futures as cf
import email.utils
import gzip
import html
import http.cookiejar
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import LeadDB, make_lead_id, utcnow_iso
from .heuristics import score_lead_heuristic

log = logging.getLogger("leadradar.collectors")

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) LeadRadar/1.0 (+personal-lead-monitor)"
TAG_RE = re.compile(r"<[^>]+>")
WS_RE = re.compile(r"\s+")
TECH_ROLE_RE = re.compile(
    r"\b(web|full[- ]?stack|front[- ]?end|back[- ]?end|software|developer|engineer|javascript|typescript|"
    r"react|next\.?js|vue|node\.?js|php|symfony|laravel|python|django|fastapi|ruby|rails|golang|rust|"
    r"devops|api|saas|shopify|wordpress|supabase|ai engineer|llm|cto|tech lead|architect)\b",
    re.I,
)
ASK_HN_RE = re.compile(
    r"\b(freelanc\w*|contract\w*|client|agency|audit|legacy|refactor|supabase|stripe|auth|security|"
    r"vibe[- ]?cod\w*|cursor|lovable|bolt|replit|saas|mvp|production|deploy|scale|hiring|consult\w*|"
    r"web ?app|website|shopify|n8n|automat\w*|webhook|api)\b",
    re.I,
)
FUNDING_RE = re.compile(
    r"\b(lève|levée de fonds|millions? d['’]euros?|m€|\$\d+\s?[mk]|raises?|raised|funding|series [a-c]|"
    r"pre-?seed|seed round|secures? \$|secures? €|rodada|capta|levantou|levanta|aporte|milhões|millones|"
    r"inversión|recauda|recaudó|ronda de)\b",
    re.I,
)
BOUNTY_AMOUNT_RE = re.compile(r"(\$\s?\d[\d,\.]*\s?[kK]?|\d[\d,\.]*\s?(?:USD|EUR|€))")
# Filtre « web » pour les places de marché généralistes (Codeur.com…) : on écarte marketing, rédaction, télévente…
WEB_JOB_RE = re.compile(
    r"\b(site|sites|web|wordpress|woocommerce|prestashop|shopify|drupal|joomla|magento|elementor|cms|"
    r"e-?commerce|boutique en ligne|application|applications|appli|logiciel|développement|développeur|"
    r"d[ée]veloppeur|programmation|php|laravel|symfony|javascript|typescript|react|vue|node|python|"
    r"api|base de donn[ée]es|mysql|intégration|int[ée]grateur|bug|maintenance|refonte|hébergement|"
    r"serveur|plugin|extension|module|landing page|saas|mobile|android|ios)\b",
    re.I,
)
# Filtre « sauvetage WordPress » pour les forums de support wordpress.org (on ne garde que les urgences / demandes payées)
WP_RESCUE_RE = re.compile(
    r"\b(hacked|hack|malware|virus|infected|spam injection|redirect(?:s|ing)? to|white screen|critical error|"
    r"fatal error|site (?:is )?down|can't access|cannot access|locked out|lost access|database error|"
    r"error establishing|hire|hiring|paid|pay someone|developer needed|need a developer|urgent|asap|"
    r"migration|migrate|slow|performance|"
    # forums wordpress.org en espagnol, portugais et français
    r"hackead[oa]|infectad[oa]|invadid[oa]|pirat[ée]e?|piratage|pantalla (?:en )?blanca|tela branca|[ée]cran blanc|"
    r"error cr[ií]tico|erro cr[ií]tico|erreur critique|error fatal|erro fatal|erreur fatale|error 500|erro 500|"
    r"no puedo (?:acceder|entrar)|n[ãa]o consigo (?:acessar|entrar)|impossible d'acc[ée]der|sitio ca[ií]do|fora do ar|"
    r"urgente|migraci[óo]n|migra[çc][ãa]o|migrar|migrer|lent[oa]|lentid[ãa]o|"
    r"busco (?:un |a )?(?:programador|desarrollador|freelance|experto)|procuro (?:um )?(?:programador|desenvolvedor|freelancer?)|"
    r"contratar|cherche (?:un )?(?:d[ée]veloppeur|freelance|prestataire))\b",
    re.I,
)
# Réponses dans les flux bbPress de wordpress.org (anglais, espagnol, portugais, français) : on ne garde que les sujets
WP_REPLY_TITLE_RE = re.compile(r"^(?:Reply To|Respuesta a|Responder a|R[ée]ponse [àa]|R[ée]pondre [àa])\s*:", re.I)
# Catégories Codeur.com liées au développement (ligne « Catégories : … » de chaque projet)
CODEUR_DEV_CATS_RE = re.compile(
    r"(développement|création de site|site e-commerce|site clé en main|gestion site web|migration ou refonte|"
    r"wordpress|prestashop|shopify|cms|base de données|mysql|php|javascript|html|css|\bapi\b|full-stack|"
    r"modules et composants|système de paiement|maintenance|logiciel|saas|marketplace|application mobile|"
    r"sécurité|crm|no code)",
    re.I,
)
CODEUR_CATS_LINE_RE = re.compile(r"Cat[ée]gories\s*:\s*([^<\n]+)", re.I)
# Objet d'un marché public réellement lié au web / numérique (filtre après la recherche plein texte du BOAMP)
TENDER_WEB_RE = re.compile(
    r"(sites? (?:web|internet|vitrine|e-?commerce)|\bweb\b|internet|wordpress|woocommerce|drupal|joomla|"
    r"prestashop|e-?commerce|boutique en ligne|intranet|extranet|portail|applicati|logiciel|num[ée]rique|"
    r"digital|accessibilit[ée]|cms\b|r[ée]f[ée]rencement naturel|\bseo\b)",
    re.I,
)
# Missions Free-Work / offres suisses : on ne garde que les métiers du développement web
WEB_DEV_ROLE_RE = re.compile(
    r"(d[ée]velopp|developer|entwickler|webmaster|int[ée]grateur|wordpress|woocommerce|drupal|typo3|joomla|"
    r"prestashop|magento|shopify|php|symfony|laravel|javascript|typescript|react|vue|angular|node|"
    r"full[ -]?stack|front[ -]?end|back[ -]?end|\bweb\b|web-?applikation|tech lead|lead dev|"
    r"\bseo\b|r[ée]f[ée]renceu|r[ée]f[ée]rencement (?:naturel|web|seo)|suchmaschinen|performance web|web performance|"
    r"s[ée]curit[ée] (?:web|des sites|applicative)|web security|application security)",
    re.I,
)
# Compétences Free-Work qui signalent une mission de développement web
WEB_STACK_SKILL_RE = re.compile(
    r"^(php|wordpress|woocommerce|drupal|joomla|typo3|prestashop|magento|shopify|symfony|laravel|javascript|"
    r"typescript|react(\.?js)?|vue(\.?js)?|nuxt(\.?js)?|next(\.?js)?|angular|node(\.?js)?|html5?|css3?|sass)$",
    re.I,
)
# Titre d'offre réellement orienté développement (pour les gros tableaux d'offres génériques)
DEV_TITLE_RE = re.compile(
    r"(developer|d[ée]veloppeu|entwickler|desarrollador|desenvolvedor|programmer|webmaster|"
    # « programador » seul attrape aussi les métiers de la mine et de l'industrie (« operador programador »)
    r"programador(?:a|/a|\(a\))?\s+(?:web|full|front|back|php|javascript|react|node|python|wordpress|de software|"
    r"de sistemas|junior|j[úu]nior|senior|s[êe]nior|semi|pleno)|"
    r"ingeniero de software|engenheir[oa]\(?a?\)? de software|ing[ée]nieur (?:logiciel|d[ée]veloppement|"
    r"full[ -]?stack|front[ -]?end|back[ -]?end)|"
    r"(software|front[ -]?end|back[ -]?end|full[ -]?stack|web|wordpress|php|javascript|typescript|react|"
    r"react native|next\.?js|vue(?:\.?js)?|node(?:\.?js)?|python|mobile|ai|llm|platform|seo|"
    r"(?:web|application) security|performance) engineer|technical seo|seo (?:technique|consultant|specialist|expert)|"
    r"\breact\b|next\.?js|vue\.?js|typescript|node\.?js|"
    r"consultant seo|expert seo|sp[ée]cialiste seo|r[ée]f[ée]renceu|performance web|web performance|"
    r"s[ée]curit[ée] web|web security|"
    r"wordpress|woocommerce|shopify|drupal|php|laravel|symfony|full[ -]?stack|front[ -]?end|back[ -]?end)",
    re.I,
)
# Projets de places de marché : il faut un vrai sujet web (site, boutique, CMS, PHP…)
# (« site », « store » ou « shop » seuls attrapaient des plans de chantier et des offres de vente)
WEB_STRICT_RE = re.compile(
    r"(website|web ?site|site web|site internet|sitio web|web ?app|wordpress|woocommerce|elementor|divi|shopify|"
    r"wix|webflow|\bcms\b|\bphp\b|laravel|symfony|landing ?page|e-?commerce|online (store|shop)|web ?shop|"
    r"tienda (online|en l[ií]nea|virtual)|loja virtual|boutique en ligne|"
    r"plugin|\btheme\b|front-?end|html|css|seo)",
    re.I,
)
# Offres brésiliennes sur GitHub : seulement le télétravail ou le freelance (PJ)
REMOTE_OR_FREELANCE_RE = re.compile(r"(remot|home office|\bPJ\b|freela|latam|anywhere)", re.I)
# Pays depuis lesquels le développeur peut prendre un poste à distance (Himalayas…)
DEFAULT_ELIGIBLE_COUNTRIES = ("Chile", "Brazil", "France", "Switzerland")


def clean_html(raw: str, limit: int = 2400) -> str:
    if not raw:
        return ""
    text = html.unescape(str(raw))
    text = re.sub(r"<(br|p|div|li|tr)[^>]*>", "\n", text, flags=re.I)
    text = TAG_RE.sub(" ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + "…"
    return text


def parse_dt_iso(val: Any) -> str:
    if not val:
        return utcnow_iso()
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val, tz=timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
    s = str(val).strip()
    if s.isdigit() and len(s) >= 9:
        try:
            return datetime.fromtimestamp(int(s), tz=timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OSError):
            pass
    for parser in (
        lambda x: email.utils.parsedate_to_datetime(x),
        lambda x: datetime.fromisoformat(x.replace("Z", "+00:00")),
    ):
        try:
            d = parser(s)
            if d is not None:
                if d.tzinfo is None:
                    d = d.replace(tzinfo=timezone.utc)
                return d.astimezone(timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (TypeError, ValueError, IndexError):
            continue
    return _fr_absolute_date(s) or utcnow_iso()


def http_get(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> bytes:
    hdrs = {
        "User-Agent": UA,
        "Accept": "application/json, application/rss+xml, application/xml, text/xml;q=0.9, */*;q=0.5",
        "Accept-Encoding": "gzip",
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        if resp.headers.get("Content-Encoding", "").lower() == "gzip" or data[:2] == b"\x1f\x8b":
            try:
                data = gzip.decompress(data)
            except OSError:
                pass
        return data


def http_get_json(url: str, headers: dict[str, str] | None = None, timeout: int = 20) -> Any:
    return json.loads(http_get(url, headers=headers, timeout=timeout).decode("utf-8", errors="replace"))


def short_error(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code} ({e.reason})"
    return f"{type(e).__name__}: {str(e)[:140]}"


def build_lead(
    src: dict[str, Any],
    *,
    external_key: str,
    url: str,
    title: str,
    body: str = "",
    author: str = "",
    published_at: str = "",
    tags: list[str] | None = None,
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    title_clean = WS_RE.sub(" ", html.unescape(title or "")).strip()[:280]
    body_clean = clean_html(body, limit=2500)
    scored = score_lead_heuristic(
        title_clean,
        body_clean,
        source_id=src["id"],
        source_type=src["type"],
        source_lang=src.get("lang", "en"),
        default_category=src.get("default_category", "discussion"),
        base_score=src.get("base_score"),
        max_score=src.get("max_score"),
    )
    # Une source peut imposer sa catégorie quand le texte trompe les mots-clés (« Site web : … » d'un annuaire)
    if src.get("force_category"):
        scored["heuristic_category"] = src["force_category"]
    return {
        "id": make_lead_id(src["id"], external_key or url),
        "source_id": src["id"],
        "source_name": src["name"],
        "source_type": src["type"],
        "source_group": src.get("group", "international"),
        "external_url": url,
        "title": title_clean or "(Sans titre)",
        "body": body_clean,
        "author": (author or "")[:100],
        "lang": scored["lang"],
        "published_at": published_at or utcnow_iso(),
        "tags": list(dict.fromkeys([t for t in (tags or []) if t]))[:8],
        "meta": meta or {},
        "heuristic_score": scored["heuristic_score"],
        "heuristic_category": scored["heuristic_category"],
        "heuristic_signals": scored["heuristic_signals"],
    }


# --------------------------------------------------------------------------- Discourse (.json / .rss)

def fetch_discourse(src: dict[str, Any]) -> list[dict[str, Any]]:
    base = src["base_url"].rstrip("/")
    paths = [src.get("path", "/latest.json")] + list(src.get("fallback_paths") or [])
    limit = int(src.get("limit", 25))
    data = None
    last_err = None

    for p in paths:
        url = base + p if p.startswith("/") else p
        try:
            data = http_get_json(url, timeout=20)
            if isinstance(data, dict) and data.get("topic_list"):
                break
        except Exception as e:
            last_err = e

    if not data or not data.get("topic_list"):
        rss_path = paths[0].replace(".json", ".rss")
        try:
            return fetch_rss({**src, "url": base + rss_path})
        except Exception as e:
            raise last_err or e

    users = {u["id"]: u.get("username", "") for u in data.get("users", []) if isinstance(u, dict) and "id" in u}
    topics = (data.get("topic_list") or {}).get("topics") or []
    items: list[dict[str, Any]] = []

    for t in topics:
        if t.get("pinned_globally") or t.get("pinned") or t.get("closed"):
            continue
        tid = t.get("id")
        slug = t.get("slug") or "topic"
        url = f"{base}/t/{slug}/{tid}"
        author = ""
        posters = t.get("posters") or []
        if posters and isinstance(posters[0], dict):
            author = users.get(posters[0].get("user_id"), "")
        excerpt = t.get("excerpt") or ""
        tags = [str(x) for x in (t.get("tags") or [])]
        items.append(
            build_lead(
                src,
                external_key=str(tid),
                url=url,
                title=t.get("title") or t.get("fancy_title") or "",
                body=excerpt,
                author=author,
                published_at=parse_dt_iso(t.get("created_at") or t.get("bumped_at")),
                tags=tags,
                meta={
                    "replies": max(0, int(t.get("posts_count", 1)) - 1),
                    "views": int(t.get("views", 0)),
                    "likes": int(t.get("like_count", 0)),
                },
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- Hacker News (Algolia API)

def fetch_hn_whoishiring(src: dict[str, Any]) -> list[dict[str, Any]]:
    mode = src.get("mode", "freelancer")
    limit = int(src.get("limit", 40))
    needle = "Freelancer? Seeking freelancer?" if mode == "freelancer" else "Who is hiring?"
    q = urllib.parse.quote(needle)
    # Le fil « Who is hiring? » est publié par le compte whoishiring. Le fil « Freelancer? Seeking
    # freelancer? » ne l'est plus depuis fin 2025 (d'autres comptes le postent) : on le cherche sans
    # filtre d'auteur. Dans les deux cas, la recherche Algolia est floue et mélange les deux fils :
    # on ne garde que les titres « Ask HN: <needle> », puis le plus récent (le plus commenté si un
    # même mois a des doublons).
    tags = "story,author_whoishiring" if mode == "hiring" else "story"
    stories_url = f"https://hn.algolia.com/api/v1/search_by_date?tags={tags}&query={q}&hitsPerPage=20"
    stories = http_get_json(stories_url, timeout=20).get("hits") or []
    prefix = f"ask hn: {needle.lower()}"
    stories = [s for s in stories if (s.get("title") or "").lower().startswith(prefix)]
    if not stories:
        return []

    month = lambda s: (s.get("title") or "").rsplit("(", 1)[-1]  # « December 2026) »
    newest = max(stories, key=lambda s: int(s.get("created_at_i") or 0))
    story = max((s for s in stories if month(s) == month(newest)), key=lambda s: int(s.get("num_comments") or 0))
    story_id = story.get("objectID")
    story_title = story.get("title") or needle

    comments_url = (
        f"https://hn.algolia.com/api/v1/search_by_date?"
        f"tags=comment,story_{story_id}&hitsPerPage={min(100, limit * 2)}"
    )
    hits = http_get_json(comments_url, timeout=20).get("hits") or []
    items: list[dict[str, Any]] = []

    for h in hits:
        if str(h.get("parent_id")) != str(story_id):
            continue
        body = clean_html(h.get("comment_text") or "", limit=2500)
        if len(body) < 40:
            continue
        first_line = body.splitlines()[0][:180]
        if mode == "freelancer":
            upper_head = body[:180].upper()
            # Dans ce fil, chaque message commence par SEEKING WORK (un freelance se présente)
            # ou SEEKING FREELANCER (un client cherche) : seuls les seconds sont des missions.
            if "SEEKING FREELANCER" not in upper_head:
                continue
        if mode == "hiring":
            head_low = first_line.lower()
            low = body.lower()
            # Exclure les offres strictement onsite/hybrid sans mention remote sur l'en-tête
            if any(k in head_low for k in ("onsite", "on-site", "hybrid")) and "remote" not in head_low:
                continue
            if not any(k in low for k in ("remote", "contract", "freelance", "worldwide", "latam", "anywhere")):
                continue

        cid = h.get("objectID")
        items.append(
            build_lead(
                src,
                external_key=str(cid),
                url=f"https://news.ycombinator.com/item?id={cid}",
                title=f"[HN] {first_line}",
                body=body,
                author=h.get("author") or "",
                published_at=parse_dt_iso(h.get("created_at")),
                tags=["Hacker News", mode],
                meta={"thread": story_title},
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_hn_search(src: dict[str, Any]) -> list[dict[str, Any]]:
    tags = urllib.parse.quote(src.get("tags") or "ask_hn")
    limit = int(src.get("limit", 25))
    url = f"https://hn.algolia.com/api/v1/search_by_date?tags={tags}&hitsPerPage=80"
    hits = http_get_json(url, timeout=20).get("hits") or []
    items: list[dict[str, Any]] = []
    for h in hits:
        title = h.get("title") or ""
        body = clean_html(h.get("story_text") or "", limit=2000)
        if not ASK_HN_RE.search(f"{title}\n{body}"):
            continue
        oid = h.get("objectID")
        items.append(
            build_lead(
                src,
                external_key=str(oid),
                url=f"https://news.ycombinator.com/item?id={oid}",
                title=title,
                body=body,
                author=h.get("author") or "",
                published_at=parse_dt_iso(h.get("created_at")),
                tags=["Ask HN"],
                meta={"points": h.get("points") or 0, "comments": h.get("num_comments") or 0},
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- APIs Remote & LATAM/ES officielles

def fetch_getonbrd(src: dict[str, Any]) -> list[dict[str, Any]]:
    cat = src.get("category", "programming")
    limit = int(src.get("limit", 30))
    queries = [q for q in (src.get("queries") or []) if q]
    if queries:
        # Recherche par mots-clés (WordPress, PHP…) : télétravail ou pays ciblés (ex. Chili, y compris hybride)
        rows, seen = [], set()
        for q in queries:
            url = f"https://www.getonbrd.com/api/v0/search/jobs?query={urllib.parse.quote(q)}&per_page=50"
            for r in (http_get_json(url, timeout=20) or {}).get("data") or []:
                if r.get("id") not in seen:
                    seen.add(r.get("id"))
                    rows.append(r)
    else:
        url = f"https://www.getonbrd.com/api/v0/categories/{cat}/jobs?per_page={min(50, limit)}&page=1"
        rows = (http_get_json(url, timeout=20) or {}).get("data") or []
    countries = {c.lower() for c in (src.get("countries") or [])}
    items: list[dict[str, Any]] = []
    for r in rows:
        attr = r.get("attributes") or {}
        in_country = bool(countries) and bool(countries.intersection(str(c).lower() for c in (attr.get("countries") or [])))
        if src.get("remote_only", True) and not attr.get("remote") and not in_country:
            continue
        title = attr.get("title") or ""
        sal = ""
        if attr.get("min_salary") or attr.get("max_salary"):
            sal = f"Salaire : ${attr.get('min_salary') or '?'} - ${attr.get('max_salary') or '?'} USD/mois\n"
        body = sal + clean_html(
            "\n".join(filter(None, [attr.get("projects"), attr.get("description"), attr.get("functions")])),
            limit=2400,
        )
        pub_url = (r.get("links") or {}).get("public_url") or f"https://www.getonbrd.com/jobs/{r.get('id')}"
        items.append(
            build_lead(
                src,
                external_key=str(r.get("id")),
                url=pub_url,
                title=title,
                body=body,
                author=(attr.get("remote_zone") or "LATAM / Remote"),
                published_at=parse_dt_iso(attr.get("published_at")),
                tags=["Get on Brd", "Remote" if attr.get("remote") else ", ".join(attr.get("countries") or []), attr.get("category_name") or cat],
                meta={"min_salary": attr.get("min_salary"), "max_salary": attr.get("max_salary")},
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_remotive(src: dict[str, Any]) -> list[dict[str, Any]]:
    cat = src.get("category", "software-dev")
    limit = int(src.get("limit", 30))
    url = f"https://remotive.com/api/remote-jobs?category={urllib.parse.quote(cat)}&limit={limit}"
    jobs = (http_get_json(url, timeout=20) or {}).get("jobs") or []
    items: list[dict[str, Any]] = []
    for j in jobs[:limit]:
        company = j.get("company_name") or ""
        loc = j.get("candidate_required_location") or "Remote"
        sal = f"Salary: {j['salary']}\n" if j.get("salary") else ""
        head = f"{company} · {loc} · {j.get('job_type', '')}\n{sal}"
        items.append(
            build_lead(
                src,
                external_key=str(j.get("id") or j.get("url")),
                url=j.get("url") or "https://remotive.com",
                title=f"{j.get('title', '')} — {company}" if company else (j.get("title") or ""),
                body=head + clean_html(j.get("description") or "", limit=2200),
                author=company,
                published_at=parse_dt_iso(j.get("publication_date")),
                tags=["Remotive", loc] + list(j.get("tags") or [])[:4],
            )
        )
    return items


def fetch_jobicy(src: dict[str, Any]) -> list[dict[str, Any]]:
    tag = src.get("tag", "developer")
    limit = int(src.get("limit", 30))
    url = f"https://jobicy.com/api/v2/remote-jobs?count={min(50, limit)}&tag={urllib.parse.quote(tag)}"
    jobs = (http_get_json(url, timeout=20) or {}).get("jobs") or []
    items: list[dict[str, Any]] = []
    for j in jobs[:limit]:
        company = j.get("companyName") or ""
        geo = j.get("jobGeo") or "Worldwide"
        jtype = ", ".join(j.get("jobType") or []) if isinstance(j.get("jobType"), list) else str(j.get("jobType") or "")
        body = f"{company} · {geo} · {jtype}\n" + clean_html(j.get("jobExcerpt") or j.get("jobDescription") or "", limit=2200)
        items.append(
            build_lead(
                src,
                external_key=str(j.get("id") or j.get("url")),
                url=j.get("url") or "https://jobicy.com",
                title=f"{j.get('jobTitle', '')} — {company}" if company else (j.get("jobTitle") or ""),
                body=body,
                author=company,
                published_at=parse_dt_iso(j.get("pubDate")),
                tags=["Jobicy", geo, jtype],
            )
        )
    return items


def fetch_himalayas(src: dict[str, Any]) -> list[dict[str, Any]]:
    limit = int(src.get("limit", 30))
    queries = [q.strip() for q in (src.get("queries") or [src.get("query") or ""]) if q and q.strip()]
    query = queries[0] if queries else ""
    eligible = {c.lower() for c in (src.get("eligible_countries") or DEFAULT_ELIGIBLE_COUNTRIES)}
    if queries:
        # Recherche par mots-clés (ex. WordPress), en ne gardant que les postes ouverts depuis nos pays
        jobs, seen = [], set()
        for q in queries:
            url = f"https://himalayas.app/jobs/api/search?q={urllib.parse.quote(q)}&limit=50"
            for j in (http_get_json(url, timeout=20) or {}).get("jobs") or []:
                key = j.get("guid") or j.get("applicationLink") or j.get("title")
                if key not in seen:
                    seen.add(key)
                    jobs.append(j)
    else:
        url = f"https://himalayas.app/jobs/api?limit={min(50, limit * 2)}"
        jobs = (http_get_json(url, timeout=20) or {}).get("jobs") or []
    items: list[dict[str, Any]] = []
    for j in jobs:
        title = j.get("title") or ""
        cats = " ".join(j.get("categories") or [])
        if not TECH_ROLE_RE.search(f"{title} {cats}"):
            continue
        if query:
            restrictions = [str(x).lower() for x in (j.get("locationRestrictions") or [])]
            if restrictions and not eligible.intersection(restrictions):
                continue
        company = j.get("companyName") or ""
        sal = ""
        if j.get("minSalary") or j.get("maxSalary"):
            sal = f"Budget/Salaire : {j.get('minSalary') or '?'} - {j.get('maxSalary') or '?'} {j.get('currency') or 'USD'}\n"
        body = sal + f"{company} · {j.get('employmentType') or ''}\n" + clean_html(j.get("excerpt") or j.get("description") or "", limit=2200)
        items.append(
            build_lead(
                src,
                external_key=str(j.get("guid") or j.get("applicationLink") or title),
                url=j.get("applicationLink") or j.get("guid") or "https://himalayas.app",
                title=f"{title} — {company}" if company else title,
                body=body,
                author=company,
                published_at=parse_dt_iso(j.get("pubDate")),
                tags=["Himalayas", j.get("employmentType") or "Remote"] + list(j.get("categories") or [])[:3],
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_arbeitnow(src: dict[str, Any]) -> list[dict[str, Any]]:
    limit = int(src.get("limit", 25))
    rows = (http_get_json("https://www.arbeitnow.com/api/job-board-api", timeout=20) or {}).get("data") or []
    items: list[dict[str, Any]] = []
    for j in rows:
        if not j.get("remote"):
            continue
        title = j.get("title") or ""
        tags = j.get("tags") or []
        if not TECH_ROLE_RE.search(f"{title} {' '.join(tags)}"):
            continue
        company = j.get("company_name") or ""
        items.append(
            build_lead(
                src,
                external_key=str(j.get("slug") or j.get("url")),
                url=j.get("url") or "https://www.arbeitnow.com",
                title=f"{title} — {company}" if company else title,
                body=f"{company} · {j.get('location') or 'Remote EU'}\n" + clean_html(j.get("description") or "", limit=2200),
                author=company,
                published_at=parse_dt_iso(j.get("created_at")),
                tags=["Arbeitnow", "Remote EU"] + list(tags)[:4],
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- TabNews (PT/BR API officielle)

def fetch_tabnews(src: dict[str, Any]) -> list[dict[str, Any]]:
    strategy = src.get("strategy", "new")
    limit = int(src.get("limit", 30))
    url = f"https://www.tabnews.com.br/api/v1/contents?page=1&per_page={min(50, limit)}&strategy={strategy}"
    rows = http_get_json(url, timeout=20)
    if not isinstance(rows, list):
        return []
    items: list[dict[str, Any]] = []
    for r in rows:
        if r.get("parent_id"):
            continue
        owner = r.get("owner_username") or ""
        slug = r.get("slug") or ""
        post_url = f"https://www.tabnews.com.br/{owner}/{slug}"
        items.append(
            build_lead(
                src,
                external_key=str(r.get("id") or slug),
                url=post_url,
                title=r.get("title") or "",
                body=r.get("body") or "",
                author=owner,
                published_at=parse_dt_iso(r.get("published_at") or r.get("created_at")),
                tags=["TabNews", "PT/BR"],
                meta={"tabcoins": r.get("tabcoins", 0), "comments": r.get("children_deep_count", 0)},
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- BOAMP (API OpenData France) & GitHub Bounties

def fetch_boamp(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres publics web/applicatifs ouverts en France via l'API OpenData officielle du BOAMP."""
    limit = int(src.get("limit", 25))
    terms = (
        "site internet", "site web", "sites internet", "application web", "plateforme web", "refonte du site",
        "refonte de site", "développement web", "accessibilité numérique", "portail web", "wordpress", "woocommerce",
        "référencement naturel", "hébergement de site", "maintenance de site", "maintenance du site",
        "drupal", "joomla", "prestashop", "site vitrine", "boutique en ligne", "e-commerce", "intranet", "extranet",
        "tierce maintenance applicative",
    )
    where = "(" + " OR ".join(f'search(objet,"{t}")' for t in terms) + ') AND nature="APPEL_OFFRE"'
    url = (
        "https://boamp-datadila.opendatasoft.com/api/explore/v2.1/catalog/datasets/boamp/records?"
        f"limit={min(50, limit)}&order_by=dateparution%20DESC&where={urllib.parse.quote(where)}"
    )
    rows = (http_get_json(url, timeout=20) or {}).get("results") or []
    now_iso = utcnow_iso()
    items: list[dict[str, Any]] = []
    for r in rows:
        deadline = r.get("datelimitereponse") or ""
        if deadline and parse_dt_iso(deadline) < now_iso:
            continue
        idweb = str(r.get("idweb") or "")
        buyer = r.get("nomacheteur") or "Acheteur public"
        objet = r.get("objet") or ""
        # La recherche plein texte du BOAMP est large (« multi sites », « maintenance des bâtiments »…)
        if not TENDER_WEB_RE.search(objet):
            continue
        avis_url = r.get("url_avis") or f"https://www.boamp.fr/pages/avis/?q=idweb:{idweb}"
        dl_txt = deadline[:10] if deadline else "Non précisée"
        body = (
            f"Acheteur public : {buyer}\n"
            f"Date limite de réponse : {dl_txt}\n"
            f"Référence BOAMP : {idweb}\n\n"
            f"Objet du marché : {objet}"
        )
        items.append(
            build_lead(
                src,
                external_key=idweb or avis_url,
                url=avis_url,
                title=f"[BOAMP] {objet[:240]}",
                body=body,
                author=buyer,
                published_at=parse_dt_iso(r.get("dateparution")),
                tags=["BOAMP", "Appel d'offres", "FR"],
                meta={"deadline": dl_txt, "idweb": idweb},
            )
        )
        if len(items) >= limit:
            break
    return items



# --------------------------------------------------------------------------- APProch (achats publics à venir, FR)
APPROCH_URL = "https://data.economie.gouv.fr/api/explore/v2.1/catalog/datasets/projets-dachats-publics/records"
APPROCH_TERMS = (
    "site internet", "site web", "sites internet", "portail", "wordpress", "drupal", "application mobile",
    "application web", "plateforme web", "refonte", "intranet", "extranet", "e-commerce", "boutique en ligne",
    "accessibilité numérique", "référencement naturel", "hébergement de site", "maintenance de site",
)


def fetch_approch(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Projets d'achats publics annoncés à l'avance sur APProch (open data de l'État), limités au web et aux
    applications de petit montant : on les voit plusieurs semaines avant l'appel d'offres."""
    limit = int(src.get("limit", 20))
    amounts = src.get("amounts") or ["0 - 40k€", "40k - 100k€"]
    since = (datetime.now(timezone.utc) - timedelta(days=int(src.get("past_days", 15)))).strftime("%Y-%m-%d")
    where = (
        "(" + " OR ".join(f'search(libelle,"{t}") OR search(description,"{t}")' for t in APPROCH_TERMS) + ")"
        + " AND (" + " OR ".join(f'montant_estime_du_marche="{a}"' for a in amounts) + ")"
        + f" AND date_previsionnelle_de_publication >= date'{since}'"
    )
    url = APPROCH_URL + "?" + urllib.parse.urlencode(
        {"where": where, "limit": min(100, limit * 3), "order_by": "date_previsionnelle_de_publication ASC"}
    )
    rows = (http_get_json(url, timeout=25) or {}).get("results") or []
    items: list[dict[str, Any]] = []
    for r in rows:
        libelle = (r.get("libelle") or "").strip()
        desc = (r.get("description") or "").strip()
        # « site » seul attrape des chantiers (« site de relogement ») : il faut un vrai sujet web ou numérique
        if not TENDER_WEB_RE.search(f"{libelle}\n{desc[:400]}"):
            continue
        code = str(r.get("code") or libelle)
        planned = (r.get("date_previsionnelle_de_publication") or "")[:10]
        amount = r.get("montant_estime_du_marche") or "Non précisé"
        depts = (r.get("departement_s_d_execution_du_marche") or "").replace("|", ", ")
        link = r.get("lien_vers_la_consultation") or "https://projets-achats.marches-publics.gouv.fr/"
        body = (
            f"Projet d'achat public annoncé (pas encore d'appel d'offres)\n"
            f"Publication prévue : {planned or 'Non précisée'}\n"
            f"Remise des offres visée : {(r.get('date_cible_de_remise_des_offres') or '')[:10] or 'Non précisée'}\n"
            f"Montant estimé : {amount}\n"
            f"Procédure : {r.get('type_de_procedure') or 'Non précisée'}\n"
            f"Départements : {depts[:120] or 'Non précisés'}\n"
            f"Catégorie : {r.get('categorie_d_achat') or ''} · CPV {r.get('code_s_cpv') or ''}\n\n"
            f"{desc}"
        )
        items.append(
            build_lead(
                src,
                external_key=code,
                url=link,
                title=f"[APProch · {planned[:7] or 'à venir'}] {libelle[:230]}",
                body=body,
                author=f"SIREN {r.get('siren_de_l_entite_acheteuse') or '?'}",
                # pas de date de mise en ligne dans les données : la base prend la date de découverte
                published_at="",
                tags=["APProch", "Achat public à venir", amount, "FR"],
                meta={"planned": planned, "amount": amount},
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- 404Works (missions FR, 0 % côté freelance)
FOURWORKS_BASE = "https://www.404works.com"
# Le site répond 500 si on lui demande du JSON (en-tête Accept par défaut de http_get)
FOURWORKS_HEADERS = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", "Accept-Language": "fr-FR,fr;q=0.9"}
# Annonces commerciales rangées par erreur dans la catégorie Développement (« Business Developer », SDR…)
FOURWORKS_SALES_RE = re.compile(r"business ?developer|commercial|\bsdr\b|apporteur|prospection|t[ée]l[ée]vente|vendeu", re.I)
_FR_REL_RE = re.compile(r"il y a\s+(\d+|une?|quelques)\s+(minute|heure|jour|semaine|mois|an)", re.I)
_FR_REL_SECONDS = {"minute": 60, "heure": 3600, "jour": 86400, "semaine": 7 * 86400, "mois": 30 * 86400, "an": 365 * 86400}


def _fr_relative_date(txt: str) -> str:
    """« Il y a 3 jours » → date ISO approximative (UTC) ; vide si le texte n'est pas reconnu."""
    m = _FR_REL_RE.search(txt or "")
    if not m:
        return ""
    n = m.group(1).lower()
    qty = 1 if n in ("un", "une") else 2 if n == "quelques" else int(n)
    when = datetime.now(timezone.utc) - timedelta(seconds=qty * _FR_REL_SECONDS[m.group(2).lower()])
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_404works(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Missions de la catégorie Développement de 404Works : liste publique, puis la page de chaque mission
    récente pour le titre complet et la description."""
    limit = int(src.get("limit", 20))
    pages = int(src.get("pages", 1))
    max_age = int(src.get("max_age_days", 30))
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(1, pages + 1):
        url = f"{FOURWORKS_BASE}/fr/projects/category:{src.get('category', 'development')}" + (f"/page:{page}" if page > 1 else "")
        raw = http_get(url, headers=FOURWORKS_HEADERS, timeout=25).decode("utf-8", "replace")
        chunks = raw.split('class="row bloc')[1:]
        if not chunks:
            break
        for ch in chunks:
            m = re.search(r'href="/fr/project/([^"]+)"[^>]*>([^<]+)</a>', ch)
            if not m or m.group(1) in seen:
                continue
            seen.add(m.group(1))

            def li(cls: str, ch: str = ch) -> str:
                mm = re.search(rf'<li class="{cls}">(.*?)</li>', ch, re.S)
                return clean_html(mm.group(1), limit=80) if mm else ""

            status = re.search(r'<span class="labelled[^"]*">([^<]+)</span>', ch)
            if status and status.group(1).strip().lower() != "ouverte":
                continue
            roles = re.search(r'<p class="grey[^"]*"[^>]*>(.*?)</p>', ch, re.S)
            props = re.search(r"(\d+)\s+propositions?", ch)
            cards.append({
                "slug": m.group(1),
                "title": html.unescape(m.group(2)).strip(),
                "where": li("pin"),
                "when": _fr_relative_date(li("time")),
                "budget": li("cash"),
                "roles": clean_html(roles.group(1), limit=200) if roles else "",
                "tags": [clean_html(t, limit=40) for t in re.findall(r'<span class="tag">(.*?)</span>', ch, re.S)][:6],
                "proposals": int(props.group(1)) if props else 0,
            })
    items: list[dict[str, Any]] = []
    for c in cards:
        if c["when"] and c["when"] < cutoff:
            continue
        if FOURWORKS_SALES_RE.search(f"{c['title']}\n{c['roles']}"):
            continue
        title, desc = c["title"], ""
        try:
            page_html = http_get(f"{FOURWORKS_BASE}/fr/project/{c['slug']}", headers=FOURWORKS_HEADERS, timeout=20).decode("utf-8", "replace")
            og = re.search(r'<meta property="og:title" content="(?:Mission )?(.+?) \| 404Works"', page_html)
            if og:
                title = html.unescape(og.group(1)).strip()
            d = re.search(r"<!-- Texte de description -->(.*?)(?:<h4|<!-- /|</div>)", page_html, re.S)
            if d:
                desc = d.group(1)
        except Exception as e:  # la liste suffit si une page de mission ne répond pas
            log.debug("404Works %s : %s", c["slug"], e)
        # La catégorie Développement mélange web, logiciel embarqué et DevOps en régie : on garde le web et les apps
        probe = f"{title}\n{c['roles']}\n{' '.join(c['tags'])}\n{clean_html(desc, limit=500)}"
        if not (WEB_DEV_ROLE_RE.search(probe) or WEB_STRICT_RE.search(probe)):
            continue
        body = (
            f"Lieu : {c['where'] or 'Non précisé'}\n"
            f"Budget : {c['budget'] or 'Non précisé'}\n"
            f"Profils recherchés : {c['roles'] or 'Non précisés'}\n"
            + (f"Compétences : {', '.join(c['tags'])}\n" if c["tags"] else "")
            + f"Propositions déjà reçues : {c['proposals']}\n\n{desc}"
        )
        items.append(
            build_lead(
                src,
                external_key=c["slug"],
                url=f"{FOURWORKS_BASE}/fr/project/{c['slug']}",
                title=title,
                body=body,
                published_at=c["when"],
                tags=["404Works", c["budget"], c["where"]] + c["tags"][:3],
                meta={"budget": c["budget"], "proposals": c["proposals"]},
            )
        )
        if len(items) >= limit:
            break
    return items

SIMAP_WEB_TITLE_RE = re.compile(
    r"(web|site internet|internet|wordpress|drupal|typo3|joomla|\bcms\b|portail|portal|"
    r"plateforme (?:web|numérique|digitale|en ligne)|online|e-?shop|onlineshop|e-?commerce|application|"
    r"applikation|applicazione|logiciel|software|digital|numérique|intranet|extranet|\bseo\b|suchmaschinen|"
    r"référencement naturel)",
    re.I,
)


def fetch_simap(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres publics suisses (simap.ch, API publique officielle) liés au web."""
    limit = int(src.get("limit", 25))
    max_age = int(src.get("max_age_days", 45))
    # L'API ne gère bien que des mots-clés simples : une requête par mot-clé, puis filtre sur le titre
    keywords = src.get("keywords") or [
        "wordpress", "website", "webseite", "internetauftritt", "webapplikation", "drupal", "typo3",
        "joomla", "onlineshop", "portail", "webportal", "seo", "suchmaschinenoptimierung",
    ]
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age)).strftime("%Y-%m-%d")
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    last_err: Exception | None = None
    for kw in keywords:
        url = "https://www.simap.ch/api/publications/v2/project/project-search?" + urllib.parse.urlencode(
            {"search": kw, "lang": "fr"}
        )
        try:
            projects = (http_get_json(url, timeout=20) or {}).get("projects") or []
        except Exception as e:  # une requête en échec ne doit pas bloquer les autres mots-clés
            last_err = e
            continue
        for p in projects:
            pid = str(p.get("id") or "")
            if not pid or pid in seen:
                continue
            seen.add(pid)
            if (p.get("publicationDate") or "") < cutoff:
                continue
            if p.get("projectSubType") not in (None, "", "service"):
                continue
            titles = p.get("title") or {}
            title = titles.get("fr") or titles.get("en") or titles.get("de") or titles.get("it") or ""
            all_titles = " ".join(str(v) for v in titles.values() if v)
            if not SIMAP_WEB_TITLE_RE.search(all_titles):
                continue
            offices = p.get("procOfficeName") or {}
            buyer = offices.get("fr") or offices.get("de") or offices.get("en") or offices.get("it") or "Acheteur public"
            body = (
                f"Acheteur public : {buyer}\n"
                f"Type : {p.get('projectType') or ''} / {p.get('projectSubType') or ''} ({p.get('processType') or ''})\n"
                f"Publication : {p.get('publicationDate') or ''} · N° {p.get('projectNumber') or ''}\n\n"
                f"Objet du marché : {all_titles}"
            )
            items.append(
                build_lead(
                    src,
                    external_key=pid,
                    url=f"https://www.simap.ch/fr/project-detail/{pid}",
                    title=f"[simap.ch] {title[:240]}",
                    body=body,
                    author=buyer,
                    published_at=parse_dt_iso(p.get("publicationDate")),
                    tags=["simap.ch", "Appel d'offres", "CH"],
                    meta={"project_number": p.get("projectNumber") or ""},
                )
            )
            if len(items) >= limit:
                return items
    if not items and not seen and last_err is not None:
        raise last_err
    return items


ATEXO_DATE_RE = re.compile(
    r'class="day[^"]*">\s*<span>(\d{1,2})</span>.*?class="month">\s*<span>([^<]+)</span>.*?'
    r'class="year">\s*<span>(20\d{2})</span>',
    re.S,
)


def _atexo_field(pattern: str, chunk: str) -> str:
    m = re.search(pattern, chunk, re.S)
    return WS_RE.sub(" ", html.unescape(m.group(1))).strip() if m else ""


def fetch_atexo(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres web d'un portail Atexo MPE (marchés publics du Luxembourg ; même logiciel en Nouvelle-Calédonie).

    La recherche publique se fait en GET et renvoie du HTML rendu côté serveur, 10 consultations par page,
    les plus récentes d'abord : une requête par mot-clé suffit à voir les nouveautés."""
    base = (src.get("base_url") or "https://pmp.b2g.etat.lu").rstrip("/")
    site = urllib.parse.urlparse(base).netloc
    label = src.get("label") or site
    country = src.get("country_label") or ""
    limit = int(src.get("limit", 25))
    keywords = src.get("keywords") or [
        "web", "website", "site internet", "wordpress", "drupal", "webseite", "portail", "application web",
    ]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    last_err: Exception | None = None
    for kw in keywords:
        url = f"{base}/?page=Entreprise.EntrepriseAdvancedSearch&AllCons&" + urllib.parse.urlencode({"keyWord": kw})
        try:
            raw = http_get_page(url, max_age_hours=float(src.get("min_interval_hours", 6)))
        except Exception as e:  # une requête en échec ne doit pas bloquer les autres mots-clés
            last_err = e
            continue
        if "nombreElement" not in raw:
            if "Aucun résultat trouvé" in raw:  # mot-clé sans aucune consultation
                continue
            raise _page_changed(site)
        for chunk in raw.split('<div id="row-consultation-')[1:]:
            ref = _atexo_field(r'refCons" value="(\d+)"', chunk)
            if not ref or ref in seen:
                continue
            seen.add(ref)
            # Consultation close (lien vers les « clotures ») ou marché de travaux et de fournitures
            if "clotures" in chunk:
                continue
            category = _atexo_field(r'class="cons_categorie">\s*<span>([^<]*)', chunk)
            if re.match(r"(travaux|fournitures|works|supplies)", category, re.I):
                continue
            head, _, tail = chunk.partition("cons_dateEnd")
            published = [_fr_absolute_date(" ".join(d)) for d in ATEXO_DATE_RE.findall(head)]
            deadlines = [_fr_absolute_date(" ".join(d)) for d in ATEXO_DATE_RE.findall(tail)]
            deadline = deadlines[0][:10] if deadlines and deadlines[0] else ""
            if deadline and deadline < today:
                continue
            title = _atexo_field(r'truncate">\s*<span data-toggle="tooltip"\s*title="([^"]*)"', chunk)
            objet = _atexo_field(r'panelBlocObjet".*?title="([^"]*)"', chunk)
            if not SIMAP_WEB_TITLE_RE.search(f"{title} {objet}"):
                continue
            buyer = _atexo_field(r'panelBlocDenomination".*?title="([^"]*)"', chunk)
            # Sur pmp.lu, la liste affiche le portail lui-même (« Portail des marchés publics ( - ) ») et non
            # l'acheteur, qui n'apparaît que sur la fiche de la consultation.
            if not buyer or buyer.startswith("Portail des marchés publics"):
                buyer = "Acheteur public (nom sur la fiche)"
            reference = _atexo_field(r'<div class="small pull-left">\s*([^<]+?)\s*</div>', chunk)
            org = _atexo_field(r'orgCons" value="([^"]*)"', chunk)
            pub = published[0] if published and published[0] else ""
            body = (
                f"Acheteur public : {buyer}\n"
                + (f"Pays : {country}\n" if country else "")
                + f"Référence : {reference or ref} · Catégorie : {category or 'non précisée'}\n"
                f"Publication : {pub[:10] or 'non précisée'} · Date limite : {deadline or 'non précisée'}\n\n"
                f"Objet du marché : {title}\n{objet}"
            )
            items.append(
                build_lead(
                    src,
                    external_key=ref,
                    url=f"{base}/entreprise/consultation/{ref}?" + urllib.parse.urlencode({"orgAcronyme": org}),
                    title=f"[{label}] {title[:240]}",
                    body=body,
                    author=buyer,
                    published_at=pub,
                    tags=[label, "Appel d'offres", src.get("country_code") or ""],
                    meta={"reference": reference, "deadline": deadline},
                )
            )
            if len(items) >= limit:
                return items
    if not items and not seen and last_err is not None:
        raise last_err
    return items


TED_SEARCH_URL = "https://api.ted.europa.eu/v3/notices/search"
# Codes CPV du web : conception de sites (72413000), hébergement de sites (72415000), fournisseurs d'applications
# en ligne (72416000), développement internet (72420000), applications web client et serveur (72421000, 72422000),
# logiciels d'édition de pages web (72212224). 72400000 (« services internet ») est écarté : il couvre surtout la
# connectivité (fibre, Wi-Fi, transit IP).
TED_WEB_CPV = ("72413000", "72415000", "72416000", "72420000", "72421000", "72422000", "72212224")
TED_COUNTRY_LABELS = {"LUX": "Luxembourg", "BEL": "Belgique", "FRA": "France", "CHE": "Suisse"}
TED_PROCEDURE_LABELS = {
    "open": "ouverte",
    "restricted": "restreinte (candidature d'abord, offre sur invitation)",
    "neg-w-call": "négociée avec mise en concurrence (candidature d'abord, offre sur invitation)",
    "comp-dial": "dialogue compétitif (candidature d'abord)",
    "innovation": "partenariat d'innovation (candidature d'abord)",
}
# Plus strict que SIMAP_WEB_TITLE_RE : le code 72416000 (applications en ligne) fait remonter de gros marchés
# informatiques où seul le mot « application » évoque le logiciel (ex. AI Gigafactories)
TED_WEB_RE = re.compile(
    r"(\bweb|sites? internet|internet|wordpress|drupal|typo3|joomla|liferay|\bcms\b|portail|portal|e-?shop|"
    r"e-?commerce|boutique en ligne|intranet|extranet|\bseo\b|r[ée]f[ée]rencement|en ligne|online)",
    re.I,
)


def _ted_text(val: Any, prefer: tuple[str, ...] = ("fra", "eng")) -> str:
    """Champ multilingue de TED ({"fra": "…", "eng": ["…"]}) → texte, en français ou en anglais de préférence."""
    if isinstance(val, dict):
        val = next((val[k] for k in prefer if val.get(k)), next(iter(val.values()), ""))
    if isinstance(val, list):
        val = " / ".join(dict.fromkeys(str(v) for v in val if v))
    return WS_RE.sub(" ", str(val or "")).strip()


def fetch_ted(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres européens liés au web (TED, API officielle sans clé), filtrés par pays acheteur et par langue."""
    limit = int(src.get("limit", 25))
    max_age = int(src.get("max_age_days", 45))
    countries = [c.upper() for c in src.get("countries") or ["LUX", "BEL"]]
    # Langue officielle de l'avis : on y répond dans cette langue (un avis flamand en néerlandais est hors de portée)
    languages = {lang.upper() for lang in src.get("languages") or ["FRA", "ENG"]}
    cpv = src.get("cpv") or TED_WEB_CPV
    since = (datetime.now(timezone.utc) - timedelta(days=max_age)).strftime("%Y%m%d")
    payload = {
        "query": (
            f"buyer-country IN ({' '.join(countries)}) AND classification-cpv IN ({' '.join(cpv)}) "
            "AND notice-type IN (cn-standard cn-social pin-cfc-standard pin-cfc-social) "
            f"AND publication-date>={since} SORT BY publication-date DESC"
        ),
        "fields": [
            "publication-number", "title-proc", "description-proc", "buyer-name", "buyer-city", "buyer-country",
            "publication-date", "deadline-receipt-tender-date-lot", "deadline-receipt-request", "procedure-type",
            "official-language", "notice-type",
        ],
        "page": 1,
        "limit": 100,
        "paginationMode": "PAGE_NUMBER",
    }
    req = urllib.request.Request(
        TED_SEARCH_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        notices = json.loads(resp.read().decode("utf-8", errors="replace")).get("notices") or []
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    items: list[dict[str, Any]] = []
    for n in notices:
        number = str(n.get("publication-number") or "")
        if not number:
            continue
        official = {str(lang).upper() for lang in n.get("official-language") or []}
        if official and not official & languages:
            continue
        # Procédure restreinte ou négociée : l'avis ne donne que la date des candidatures, l'offre vient ensuite sur
        # invitation. Cette date passée, l'appel est fermé aux nouveaux venus.
        requests = sorted(str(d)[:10] for d in n.get("deadline-receipt-request") or [] if d)
        tenders = sorted(str(d)[:10] for d in n.get("deadline-receipt-tender-date-lot") or [] if d)
        deadline = requests[-1] if requests else (tenders[-1] if tenders else "")
        if deadline and deadline < today:
            continue
        procedure = TED_PROCEDURE_LABELS.get(str(n.get("procedure-type") or ""), "")
        title = _ted_text(n.get("title-proc"))
        description = _ted_text(n.get("description-proc"))
        if not TED_WEB_RE.search(f"{title} {description}"):
            continue
        buyer = _ted_text(n.get("buyer-name")).split(" / ")[0] or "Acheteur public"
        city = _ted_text(n.get("buyer-city"), prefer=("mul", "fra", "eng"))
        country = " / ".join(
            dict.fromkeys(TED_COUNTRY_LABELS.get(str(c), str(c)) for c in n.get("buyer-country") or [])
        )
        published = str(n.get("publication-date") or "")[:10]
        kind = "Pré-information valant appel à concurrence" if "pin" in str(n.get("notice-type")) else "Avis de marché"
        body = (
            f"Acheteur public : {buyer}" + (f" ({city})" if city else "") + "\n"
            f"Pays : {country}\n"
            f"{kind} · TED n° {number} · Langue : {', '.join(sorted(official)) or 'non précisée'}\n"
            + (f"Procédure : {procedure}\n" if procedure else "")
            + f"Publication : {published or 'non précisée'} · "
            + (f"Date limite des candidatures : {deadline}" if requests else f"Date limite : {deadline or 'non précisée'}")
            + "\n\n"
            f"Objet du marché : {title}\n{description}"
        )
        items.append(
            build_lead(
                src,
                external_key=number,
                url=f"https://ted.europa.eu/fr/notice/-/detail/{number}",
                title=f"[TED · {country}] {title[:220]}",
                body=body,
                author=buyer,
                published_at=f"{published}T00:00:00Z" if published else "",
                tags=["TED", "Appel d'offres", *(str(c)[:2] for c in n.get("buyer-country") or [])],
                meta={"deadline": deadline, "languages": sorted(official)},
            )
        )
        if len(items) >= limit:
            break
    return items


BOSA_BASE = "https://www.publicprocurement.be"
BOSA_NUTS_REGIONS = {"BE1": "Bruxelles-Capitale", "BE2": "Flandre", "BE3": "Wallonie"}
# Les descriptions belges répètent « soumission en ligne », « via le portail » : un objet web se lit dans le titre,
# ou bien le marché est classé en services informatiques (CPV 72…) et son texte parle de web.
BOSA_WEB_TITLE_RE = re.compile(
    r"(sites? (?:internet|web)|\bwebsites?\b|\bweb\b|wordpress|drupal|joomla|typo3|\bcms\b|portail (?:web|internet)|"
    r"applications? web|e-?commerce|boutique en ligne|intranet|extranet|\bseo\b|r[ée]f[ée]rencement naturel)",
    re.I,
)
_BOSA_TOKEN: dict[str, Any] = {"value": "", "expires": 0.0}
_BOSA_TOKEN_LOCK = threading.Lock()


def _bosa_token() -> str:
    """Jeton anonyme du portail public belge, obtenu comme le fait le navigateur de chaque visiteur.

    Le site public lit dans sa propre configuration (env.config.js) les identifiants de son client OAuth, puis
    demande un jeton « client_credentials ». On fait de même à chaque expiration : ces identifiants ne sont
    jamais écrits dans le dépôt, et s'ils changent côté site, le prochain appel les relit."""
    with _BOSA_TOKEN_LOCK:
        if _BOSA_TOKEN["value"] and time.time() < _BOSA_TOKEN["expires"] - 60:
            return _BOSA_TOKEN["value"]
        env = http_get(f"{BOSA_BASE}/env.config.js", headers=PAGE_HEADERS, timeout=20).decode("utf-8", "replace")
        cfg = dict(re.findall(r"(VITE_AUTH_[A-Z]+):\s*'([^']*)'", env))
        if not all(cfg.get(k) for k in ("VITE_AUTH_URL", "VITE_AUTH_REALM", "VITE_AUTH_CLIENTID", "VITE_AUTH_CLIENTSECRET")):
            raise RuntimeError("publicprocurement.be : configuration d'accès introuvable, le site a sans doute changé")
        token_url = f"{cfg['VITE_AUTH_URL'].rstrip('/')}/realms/{cfg['VITE_AUTH_REALM']}/protocol/openid-connect/token"
        form = urllib.parse.urlencode({
            "grant_type": "client_credentials",
            "scope": "openid",
            "client_id": cfg["VITE_AUTH_CLIENTID"],
            "client_secret": cfg["VITE_AUTH_CLIENTSECRET"],
        }).encode("utf-8")
        req = urllib.request.Request(
            token_url, data=form, headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"}
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            tok = json.loads(resp.read().decode("utf-8", "replace"))
        if not tok.get("access_token"):
            raise RuntimeError("publicprocurement.be : jeton d'accès anonyme refusé")
        _BOSA_TOKEN.update(value=tok["access_token"], expires=time.time() + float(tok.get("expires_in") or 300))
        return _BOSA_TOKEN["value"]


def _bosa_text(items: Any, prefer: tuple[str, ...] = ("FR", "EN")) -> str:
    """Liste multilingue du portail ([{"language": "FR", "text": "…"}]) → texte en français ou en anglais de préférence."""
    by_lang = {str(i.get("language") or "").upper(): str(i.get("text") or "") for i in items or [] if isinstance(i, dict)}
    text = next((by_lang[k] for k in prefer if by_lang.get(k)), next(iter(by_lang.values()), ""))
    return WS_RE.sub(" ", text).strip()


def fetch_bosa(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres belges liés au web (publicprocurement.be, Bulletin des Adjudications), petits marchés compris.

    Recherche plein texte du portail, limitée aux avis dont la date limite n'est pas passée, puis filtres : avis
    publié en français ou en anglais, marché de services, objet web (même filtre que TED)."""
    limit = int(src.get("limit", 25))
    languages = {lang.upper() for lang in src.get("languages") or ["FR", "EN"]}
    terms = src.get("terms") or [
        "site internet", "site web", "website", "wordpress", "drupal", "application web", "portail web", "e-commerce",
    ]
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    token = _bosa_token()
    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    last_err: Exception | None = None
    answered = 0
    for term in terms:
        body = {"terms": term, "withActiveSubmissionDeadline": True, "page": 1, "pageSize": int(src.get("page_size", 50))}
        req = urllib.request.Request(
            f"{BOSA_BASE}/api/sea/search/publications",
            data=json.dumps(body).encode("utf-8"),
            headers={
                "User-Agent": UA,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Accept-Language": "fr",
                "BelGov-Trace-Id": str(uuid.uuid4()),
                "Authorization": f"Bearer {token}",
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except Exception as e:  # une recherche en échec ne doit pas bloquer les autres mots-clés
            last_err = e
            continue
        if "publications" not in data and "totalCount" not in data:
            raise _page_changed("publicprocurement.be")
        answered += 1
        for p in data.get("publications") or []:
            wid = str(p.get("publicationWorkspaceId") or "")
            key = str(p.get("procedureId") or wid)
            if not wid or key in seen:
                continue
            seen.add(key)
            published_in = {str(lang).upper() for lang in p.get("publicationLanguages") or []}
            if published_in and not published_in & languages:
                continue
            if p.get("natures") and "SERVICES" not in p["natures"]:
                continue
            deadline = str(p.get("vaultSubmissionDeadline") or "")[:10]
            if deadline and deadline < today:
                continue
            dossier = p.get("dossier") or {}
            title = _bosa_text(dossier.get("titles"))
            description = _bosa_text(dossier.get("descriptions"))
            cpv_codes = [str(c.get("code") or "") for c in [p.get("cpvMainCode") or {}, *(p.get("cpvAdditionalCodes") or [])]]
            # 72400000 et 7241xxxx : accès internet, fournisseur d'accès, messagerie (abonnements, pas du développement)
            it_services = any(
                code.startswith("72") and code[:8] not in ("72400000", "72410000", "72411000", "72412000")
                for code in cpv_codes
            )
            if not (BOSA_WEB_TITLE_RE.search(title) or (it_services and TED_WEB_RE.search(f"{title} {description}"))):
                continue
            buyer = _bosa_text((p.get("organisation") or {}).get("organisationNames")) or "Acheteur public"
            regions = sorted({BOSA_NUTS_REGIONS.get(str(n)[:3], "") for n in p.get("nutsCodes") or []} - {""})
            cpv = p.get("cpvMainCode") or {}
            reference = ", ".join(p.get("publicationReferenceNumbersBDA") or []) or str(dossier.get("referenceNumber") or "")
            published = str(p.get("publicationDate") or "")[:10]
            text = (
                f"Acheteur public : {buyer}\n"
                f"Pays : Belgique" + (f" ({', '.join(regions)})" if regions else "") + "\n"
                f"Référence : {reference or 'non précisée'} · Langue de l'avis : {', '.join(sorted(published_in)) or 'non précisée'}\n"
                f"Publication : {published or 'non précisée'} · Date limite : {deadline or 'non précisée'}\n"
                + (f"Code CPV : {cpv.get('code')} — {_bosa_text(cpv.get('descriptions'))}\n" if cpv.get("code") else "")
                + f"\nObjet du marché : {title}\n{description if description != title else ''}"
            )
            items.append(
                build_lead(
                    src,
                    external_key=key,
                    url=f"{BOSA_BASE}/publication-workspaces/{wid}/general",
                    title=f"[publicprocurement.be] {title[:230]}",
                    body=text,
                    author=buyer,
                    published_at=f"{published}T00:00:00Z" if published else "",
                    tags=["publicprocurement.be", "Appel d'offres", "BE", *regions],
                    meta={"deadline": deadline, "reference": reference, "languages": sorted(published_in)},
                )
            )
            if len(items) >= limit:
                return items
    if not answered and last_err is not None:
        raise last_err
    return items


# --------------------------------------------------------------------------- SEAO (Québec)
SEAO_PACKAGE_URL = (
    "https://www.donneesquebec.ca/recherche/api/3/action/package_show?id=systeme-electronique-dappel-doffres-seao"
)
# Comme TED_WEB_RE, sans « cms » (au Québec, souvent une clinique médicale spécialisée)
SEAO_WEB_RE = re.compile(
    r"(\bweb|sites? (?:internet|web)|internet|wordpress|drupal|typo3|joomla|liferay|portail|portal|e-?commerce|"
    r"boutique en ligne|transactionnel en ligne|intranet|extranet|\bseo\b|r[ée]f[ée]rencement|en ligne|"
    r"\.(?:ca|com|org|quebec)\b)",
    re.I,
)
# Connectivité et diffusion vidéo : « internet » ou « web » sans site à faire
SEAO_EXCLUDE_RE = re.compile(r"(acc[eè]s (?:[àa] )?internet|internet (?:haute vitesse|secondaire)|webdiffusion|fibre)", re.I)
# Fichiers hebdomadaires déjà lus : un fichier publié ne change plus. url → (avis web, mises à jour par ocid)
_SEAO_FILE_CACHE: dict[str, tuple[list[dict[str, Any]], dict[str, tuple[str, str, str]]]] = {}


def _seao_read_week(url: str) -> tuple[list[dict[str, Any]], dict[str, tuple[str, str, str]]]:
    """Un fichier hebdo OCDS (~20 Mo) → avis de services web publiés cette semaine, et pour chaque appel d'offres
    touché (avis, addenda, annulation) sa dernière date limite et son statut."""
    if url in _SEAO_FILE_CACHE:
        return _SEAO_FILE_CACHE[url]
    data = json.loads(http_get(url, headers=PAGE_HEADERS, timeout=120))
    notices: list[dict[str, Any]] = []
    updates: dict[str, tuple[str, str, str]] = {}
    for rel in data.get("releases") or []:
        tags = rel.get("tag") or []
        tender = rel.get("tender") or {}
        ocid = str(rel.get("ocid") or "")
        if not ocid or not any(t.startswith("tender") for t in tags):
            continue
        raw_end = (tender.get("tenderPeriod") or {}).get("endDate")
        end = parse_dt_iso(raw_end) if raw_end else ""
        status = "cancelled" if "tenderCancellation" in tags else str(tender.get("status") or "")
        date = str(rel.get("date") or "")
        if ocid not in updates or date >= updates[ocid][0]:
            updates[ocid] = (date, end, status)
        if "tender" not in tags or tender.get("mainProcurementCategory") != "services":
            continue
        items = tender.get("items") or []
        classes = [i.get("classification") or {} for i in items]
        text = " ".join([str(tender.get("title") or ""), str(tender.get("description") or "")]
                        + [str(c.get("description") or "") for c in classes])
        if not SEAO_WEB_RE.search(text) or SEAO_EXCLUDE_RE.search(text):
            continue
        if any(str(c.get("id") or "").startswith("83") for c in classes):  # télécoms et services publics
            continue
        buyer = rel.get("buyer") or tender.get("procuringEntity") or {}
        party = next((p for p in rel.get("parties") or [] if "buyer" in (p.get("roles") or [])), {})
        docs = [d.get("url") for d in tender.get("documents") or [] if d.get("url")]
        notices.append({
            "ocid": ocid,
            "number": str(tender.get("id") or ""),
            "title": str(tender.get("title") or ""),
            "description": str(tender.get("description") or ""),
            "buyer": str(buyer.get("name") or "Acheteur public"),
            "city": str((party.get("address") or {}).get("locality") or ""),
            "municipal": str((party.get("details") or {}).get("municipal") or "") == "1",
            "published": parse_dt_iso(rel.get("date")),
            "deadline": end,
            "method": str(tender.get("procurementMethodDetails") or ""),
            "unspsc": [f"{c.get('id')} {c.get('description') or ''}".strip() for c in classes if c.get("id")],
            "url": docs[0] if docs else "https://seao.gouv.qc.ca/",
        })
    if len(_SEAO_FILE_CACHE) > 12:
        _SEAO_FILE_CACHE.clear()
    _SEAO_FILE_CACHE[url] = (notices, updates)
    return notices, updates


def fetch_seao(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres web du Québec (SEAO), via les données ouvertes de Données Québec.

    Le SEAO publie chaque lundi un fichier OCDS de la semaine écoulée (pas de flux quotidien) : on lit les
    `weeks` dernières semaines et on garde les avis de services web dont la date limite n'est pas passée,
    en tenant compte des reports et des annulations publiés ensuite."""
    limit = int(src.get("limit", 25))
    weeks = int(src.get("weeks", 5))
    package = json.loads(http_get_page(SEAO_PACKAGE_URL, max_age_hours=float(src.get("min_interval_hours", 12))))
    resources = (package.get("result") or {}).get("resources") or []
    weekly = sorted(
        (r for r in resources if str(r.get("name") or "").startswith("hebdo_") and r.get("url")),
        key=lambda r: str(r.get("name")),
        reverse=True,
    )[:weeks]
    if not weekly:
        raise _page_changed("donneesquebec.ca (SEAO)")
    notices: dict[str, dict[str, Any]] = {}
    latest: dict[str, tuple[str, str, str]] = {}
    last_err: Exception | None = None
    read = 0
    for res in weekly:
        try:
            week_notices, updates = _seao_read_week(str(res["url"]))
        except Exception as e:  # une semaine illisible ne doit pas bloquer les autres
            last_err = e
            continue
        read += 1
        for n in week_notices:
            notices.setdefault(n["ocid"], n)
        for ocid, upd in updates.items():
            if ocid not in latest or upd[0] >= latest[ocid][0]:
                latest[ocid] = upd
    if not read and last_err is not None:
        raise last_err
    now_iso = utcnow_iso()
    items: list[dict[str, Any]] = []
    for n in sorted(notices.values(), key=lambda n: n["published"], reverse=True):
        _, deadline, status = latest.get(n["ocid"], ("", n["deadline"], "active"))
        if status in ("cancelled", "unsuccessful", "complete") or not deadline or deadline < now_iso:
            continue
        body = (
            f"Acheteur public : {n['buyer']}" + (f" ({n['city']})" if n["city"] else "") + "\n"
            f"Pays : Canada (Québec){' · organisme municipal' if n['municipal'] else ''}\n"
            f"Numéro : {n['number']} · {n['method'] or 'Avis d’appel d’offres'}\n"
            f"Publication : {n['published'][:10]} · Date limite : {deadline[:10]}\n"
            + (f"Catégorie UNSPSC : {', '.join(n['unspsc'])}\n" if n["unspsc"] else "")
            + f"\nObjet du marché : {n['title']}"
            + (f"\n{n['description']}" if n["description"] else "")
        )
        items.append(
            build_lead(
                src,
                external_key=n["ocid"],
                url=n["url"],
                title=f"[SEAO] {n['title'][:240]}",
                body=body,
                author=n["buyer"],
                published_at=n["published"],
                tags=["SEAO", "Appel d'offres", "QC"],
                meta={"deadline": deadline[:10], "number": n["number"], "ocid": n["ocid"]},
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- Journal de Monaco (appels d'offres)
JDM_BASE = "https://journaldemonaco.gouv.mc"
JDM_SEARCH_URL = (
    JDM_BASE + "/fr/content/search?SearchText=&filter%5B%5D=attr_theme_s%3A%22Appel+d%27offres%22"
    "&filter%5B%5D=attr_category_s%3A%22Avis+et+Communiqu%C3%A9s%22&sort=published_desc&page_limit=30"
)
JDM_ITEM_RE = re.compile(
    r'<a href="(/fr/Journaux/[^"]+)" class="result-item"\s*>.*?<span>du ([^<]+)</span>.*?'
    r'result-item__subtitle">(.*?)</div>',
    re.S,
)
# Pas de « numérique » ni d'« internet » seuls : ils reviennent dans les marchés de matériel et de connectivité
JDM_WEB_RE = re.compile(
    r"(\bweb|sites? (?:internet|web)|wordpress|drupal|joomla|typo3|portail|e-?commerce|boutique en ligne|intranet|"
    r"extranet|\bseo\b|r[ée]f[ée]rencement|applications? (?:web|mobiles?)|plateforme (?:web|num[ée]rique|en ligne)|"
    r"d[ée]marches? en ligne|t[ée]l[ée]services?)",
    re.I,
)
JDM_DEADLINE_RE = re.compile(
    r"(?:date limite|remise des (?:offres|plis|candidatures)|r[ée]ception des (?:offres|plis|candidatures)|avant le)"
    r"[^.;]{0,80}?\b(\d{1,2})(?:er)?\s+(janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|septembre|octobre|"
    r"novembre|d[ée]cembre)(?:\s+(20\d{2}))?",
    re.I,
)


def _jdm_deadline(text: str, published: str) -> str:
    """Dernière date citée près de « date limite », « remise des offres », « avant le »… ; l'année manque parfois
    (« avant le 28 septembre ») : celle de la publication, ou la suivante si la date tombe avant."""
    pub_year = int(published[:4]) if published[:4].isdigit() else datetime.now(timezone.utc).year
    found = []
    for day, month, year in JDM_DEADLINE_RE.findall(text):
        iso = _fr_absolute_date(f"{day} {month} {year or pub_year}")
        if iso and not year and iso[:10] < published[:10]:
            iso = _fr_absolute_date(f"{day} {month} {pub_year + 1}")
        if iso:
            found.append(iso[:10])
    return max(found) if found else ""


def fetch_journal_monaco(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres de Monaco (État, Mairie, CHPG…), publiés au Journal de Monaco, le journal officiel.

    La recherche du site, filtrée sur le thème « Appel d'offres », liste les avis les plus récents d'abord, avec des
    titres génériques (« Marché public de Services ») : on lit chaque avis récent pour juger son objet et trouver
    sa date limite. Monaco publie peu (une dizaine d'avis par an, surtout des travaux)."""
    limit = int(src.get("limit", 25))
    max_age = int(src.get("max_age_days", 60))
    raw = http_get_page(JDM_SEARCH_URL, max_age_hours=float(src.get("min_interval_hours", 12)))
    if "search-results__content" not in raw:
        raise _page_changed("journaldemonaco.gouv.mc")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age)).strftime("%Y-%m-%d")
    items: list[dict[str, Any]] = []
    for path, date_txt, subtitle in JDM_ITEM_RE.findall(raw):
        published = _fr_absolute_date(date_txt)
        if not published or published[:10] < cutoff:
            continue
        if re.search(r"\b(erratum|rectificati|annulation|infructueu|attribution)", path, re.I):
            continue
        url = JDM_BASE + path
        try:
            page = http_get_page(url, max_age_hours=24 * 7)  # un avis publié ne change plus
        except Exception:  # un avis illisible ne doit pas bloquer les autres
            continue
        title = _atexo_field(r"<h1[^>]*>(.*?)</h1>", page) or html.unescape(subtitle).strip()
        start = page.find("</h1>")
        end = page.find("nav-toolbar--article", start)
        text = clean_html(page[start:end if end > 0 else None], 20000)
        text = text[text.find("Section I"):] if "Section I" in text else text
        m = re.search(r"Section II\b.*?(?=Section III\b|$)", text, re.S)
        objet = m.group(0) if m else text[:1500]
        if not JDM_WEB_RE.search(f"{title} {objet}"):
            continue
        deadline = _jdm_deadline(text, published)
        if deadline and deadline < today:
            continue
        intitule = re.search(r"Intitul[ée]\s*:\s*(.+?)\s*(?:II\.1\.2|$)", objet, re.S)
        name = WS_RE.sub(" ", intitule.group(1)).strip(" .") if intitule else title
        buyer = re.search(r"Personne responsable du March[ée]\s*:\s*([^\n]+)", text)
        author = WS_RE.sub(" ", buyer.group(1)).strip(" .") if buyer else "Principauté de Monaco"
        body = (
            f"Acheteur public : {author}\n"
            "Pays : Monaco\n"
            f"Publication : {published[:10]} (Journal de Monaco) · Date limite : {deadline or 'voir l’avis'}\n\n"
            f"Objet du marché : {name}\n\n{objet[:1800]}"
        )
        items.append(
            build_lead(
                src,
                external_key=path,
                url=url,
                title=f"[Journal de Monaco] {name[:230]}",
                body=body,
                author=author,
                published_at=published,
                tags=["Journal de Monaco", "Appel d'offres", "MC"],
                meta={"deadline": deadline},
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- Organisations internationales
# Organisations internationales et communautés EIT qui publient leurs appels sur leur propre site ou sur UNGM. On y
# répond le plus souvent par e-mail, sans signature électronique qualifiée (eIDAS), ce qui ouvre ces marchés à une
# agence suisse comme à un freelance.
INTL_WEB_RE = re.compile(
    r"(\bweb|wordpress|drupal|typo3|craft ?cms|\bcms\b|content management|portal|e-?commerce|online platform|"
    r"digital platform|intranet|extranet|\bseo\b|search engine|digital support|site internet)",
    re.I,
)
_EN_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_EN_DATE_RE = re.compile(
    r"\b(?:(\d{1,2})\s+([A-Za-z]{3,9})\.?,?\s+(20\d{2})|([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(20\d{2}))\b"
)


def _en_date(txt: str) -> str:
    """« 2 February 2027 » ou « December 30, 2026 » → AAAA-MM-JJ (première date reconnue) ; vide sinon."""
    for m in _EN_DATE_RE.finditer(txt or ""):
        day, name, year = (m.group(1), m.group(2), m.group(3)) if m.group(1) else (m.group(5), m.group(4), m.group(6))
        month = next((i + 1 for i, prefix in enumerate(_EN_MONTHS) if name.lower().startswith(prefix)), 0)
        try:
            return datetime(int(year), month, int(day)).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return ""


UPU_BASE = "https://www.upu.int"
UPU_PROCUREMENT_URL = UPU_BASE + "/en/Universal-Postal-Union/Procurement"
UPU_CARD_RE = re.compile(
    r'<h4 class="card-title">\s*<a href="(/en/Universal-Postal-Union/Procurement/[^"]+)"[^>]*>([^<]+)</a>\s*</h4>'
    r'\s*<p class="card-text">(.*?)</p>',
    re.S,
)


def fetch_upu(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres de l'Union postale universelle (Berne) : une vingtaine par an, rarement du web.

    Les marchés de plus de 50 000 CHF doivent aussi paraître sur simap.ch, mais la refonte du site upu.int
    (RFP-2026-023) n'y figurait pas en décembre 2026 : d'où cette source."""
    limit = int(src.get("limit", 25))
    raw = http_get_page(UPU_PROCUREMENT_URL, max_age_hours=float(src.get("min_interval_hours", 12)))
    cards = UPU_CARD_RE.findall(raw)
    if not cards:
        if "Current calls for tenders" in raw:  # aucun appel en cours : normal
            return []
        raise _page_changed("upu.int")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    items: list[dict[str, Any]] = []
    for path, ref, card in cards:
        text = clean_html(card, 1500)
        subject, _, rest = text.partition("The deadline")
        # « DACAB - Design, build… » : le sigle du service acheteur précède l'objet
        subject = re.sub(r"^[A-Z]{2,8}\s*[-–]\s*", "", WS_RE.sub(" ", subject).strip())
        if not INTL_WEB_RE.search(subject):
            continue
        deadline = _en_date(rest)
        if deadline and deadline < today:
            continue
        url = UPU_BASE + path
        summary = ""
        try:
            page = http_get_page(url, max_age_hours=24 * 7)
            m = re.search(r'id="subject".*?<div class="fr-view">(.*?)</div>', page, re.S)
            summary = clean_html(m.group(1), 1800) if m else ""
        except Exception:  # sans le résumé, l'objet suffit
            pass
        ref = WS_RE.sub(" ", html.unescape(ref)).strip()
        body = (
            "Acheteur : Union postale universelle (UPU), Berne\n"
            "Pays : Suisse (organisation internationale)\n"
            f"Appel d'offres {ref} · Date limite : {deadline or 'voir la page'}\n"
            "Dossier et modalités de dépôt sur la page de l'appel\n\n"
            f"Objet du marché : {subject}\n\n{summary}"
        )
        items.append(
            build_lead(
                src,
                external_key=path,
                url=url,
                title=f"[UPU · {ref}] {subject[:220]}",
                body=body,
                author="Union postale universelle (UPU)",
                tags=["UPU", "Appel d'offres", "CH", "Organisation internationale"],
                meta={"deadline": deadline, "reference": ref},
            )
        )
        if len(items) >= limit:
            break
    return items


EITFOOD_PROCUREMENT_URL = "https://www.eitfood.eu/open-procurements-overview"


def fetch_eitfood(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres (« Procurement ») d'EIT Food, communauté de l'Institut européen d'innovation et de
    technologie : quelques-uns par an, dont parfois du web (site sous Craft CMS, WordPress apprécié)."""
    limit = int(src.get("limit", 25))
    raw = http_get_page(EITFOOD_PROCUREMENT_URL, max_age_hours=float(src.get("min_interval_hours", 12)))
    chunks = raw.split('<h3 class="mb-1">')[1:]
    if not chunks:
        raise _page_changed("eitfood.eu")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    items: list[dict[str, Any]] = []
    for chunk in chunks:
        m = re.search(r'href="(https://www\.eitfood\.eu/open-calls/[^"#?]+)"[^>]*>\s*(.*?)\s*</a>', chunk, re.S)
        if not m:
            continue
        url, title = m.group(1), clean_html(m.group(2), 300)
        if re.search(r">\s*Closed\s*<", chunk):
            continue
        dl = re.search(r"Deadline:\s*([^<]+)", chunk)
        deadline = _en_date(dl.group(1)) if dl else ""
        if deadline and deadline < today:
            continue
        desc = re.search(r'class="mb-4 redactor[^"]*">(.*?)</div>', chunk, re.S)
        desc_txt = clean_html(desc.group(1), 600) if desc else ""
        if not INTL_WEB_RE.search(f"{title} {desc_txt}"):
            continue
        detail = ""
        try:
            page = http_get_page(url, max_age_hours=24 * 7)
            start = page.find("<h1")
            end = page.find("Apply now", start)
            detail = clean_html(page[start:end if end > 0 else start + 20000], 1800) if start >= 0 else ""
        except Exception:  # sans le détail, le résumé de la carte suffit
            pass
        body = (
            "Acheteur : EIT Food (Institut européen d'innovation et de technologie)\n"
            "Pays : Union européenne\n"
            f"Appel d'offres · Date limite : {deadline or 'voir la page'}\n"
            "Dossier et modalités de dépôt sur la page de l'appel\n\n"
            f"Objet du marché : {title}\n{desc_txt}\n\n{detail}"
        )
        items.append(
            build_lead(
                src,
                external_key=url,
                url=url,
                title=f"[EIT Food] {title[:230]}",
                body=body,
                author="EIT Food",
                tags=["EIT Food", "Appel d'offres", "UE", "Organisation internationale"],
                meta={"deadline": deadline},
            )
        )
        if len(items) >= limit:
            break
    return items


UNGM_BASE = "https://www.ungm.org"
# Mots cherchés dans le titre des avis (UNGM ignore un filtre de moins de 5 lettres)
UNGM_TERMS = (
    "website", "web portal", "web application", "web-based", "web platform", "Drupal", "WordPress",
    "content management", "intranet", "digital platform", "online platform", "e-commerce", "site web", "site internet",
)
# Pays bénéficiaires où un prestataire étranger a sa chance : sièges des organisations (Genève, Vienne, La Haye,
# Bonn, Copenhague, Rome, Montréal, New York…), « Multiple destinations » (appels des sièges) et marchés cibles.
# Les bureaux de pays (PNUD Maldives, OIT Laos…) cherchent surtout des entreprises ou des consultants locaux.
UNGM_COUNTRIES = (
    "Multiple destinations", "Switzerland", "France", "Belgium", "Luxembourg", "Monaco", "Canada", "Chile",
    "Austria", "Germany", "Netherlands", "Denmark", "Italy", "Spain", "Portugal", "Hungary", "United States of America",
    "French Guiana", "Guadeloupe", "Martinique", "Reunion", "Mayotte", "New Caledonia", "French Polynesia",
    "Saint Pierre and Miquelon",
)
# « Submitted via the e-procurement portal », « digital platform workers » : pas des marchés web
UNGM_NOT_WEB_RE = re.compile(r"(procurement|tender|supplier|submission|bidding) portal|platform (work|econom)", re.I)
UNGM_ROW_RE = re.compile(r'<div role="row"[^>]*\bdata-noticeid="(\d+)"')


def _ungm_date(txt: str) -> str:
    """« 02-Feb-2027 18:00 (GMT 1.00) » → 2027-02-02 ; vide si la date n'est pas reconnue."""
    m = re.search(r"\b(\d{1,2})-([A-Za-z]{3})-(20\d{2})\b", txt or "")
    if not m:
        return ""
    month = next((i + 1 for i, prefix in enumerate(_EN_MONTHS) if m.group(2).lower() == prefix), 0)
    try:
        return datetime(int(m.group(3)), month, int(m.group(1))).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def _ungm_open(opener: urllib.request.OpenerDirector, url: str, data: bytes | None = None,
               headers: dict[str, str] | None = None) -> str:
    hdrs = {"User-Agent": UA, "Accept-Encoding": "gzip", "Accept-Language": "en;q=0.9"}
    hdrs.update(headers or {})
    with opener.open(urllib.request.Request(url, data=data, headers=hdrs), timeout=40) as resp:
        raw = resp.read()
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8", "replace")


def _ungm_search_pages(terms: tuple[str, ...] | list[str], max_age_hours: float) -> dict[str, str]:
    """Résultats de la recherche publique d'UNGM (avis ouverts), un mot à la fois, gardés `max_age_hours`.

    La page publique donne à chaque visiteur un jeton anti-falsification et un cookie ; la recherche s'appelle
    ensuite comme le fait le navigateur. UNGM limite le débit (HTTP 429) : une pause sépare les requêtes, et un
    refus arrête la série sans perdre les résultats déjà lus."""
    now = time.time()
    pages: dict[str, str] = {}
    missing: list[str] = []
    with _PAGE_CACHE_LOCK:
        for term in terms:
            hit = _PAGE_CACHE.get(f"ungm-search:{term}")
            if hit and now - hit[0] < max_age_hours * 3600:
                pages[term] = hit[1]
            else:
                missing.append(term)
    if not missing:
        return pages
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    page = _ungm_open(opener, UNGM_BASE + "/Public/Notice")
    m = re.search(r'name="__RequestVerificationToken" type="hidden" value="([^"]+)"', page)
    if not m:
        raise _page_changed("ungm.org")
    headers = {"Content-Type": "application/json", "RequestVerificationToken": m.group(1),
               "X-Requested-With": "XMLHttpRequest"}
    for n, term in enumerate(missing):
        options = {
            "PageIndex": 0, "PageSize": 15, "Title": term, "Description": "", "Reference": "", "PublishedFrom": "",
            "PublishedTo": "", "DeadlineFrom": "", "DeadlineTo": "", "Countries": [], "Agencies": [], "UNSPSCs": [],
            "NoticeTypes": [], "SortField": "DatePublished", "SortAscending": False, "isPicker": False,
            "IsSustainable": False, "IsActive": True, "NoticeDisplayType": None,
            "NoticeSearchTotalLabelId": "noticeSearchTotal", "TypeOfCompetitions": [],
        }
        result = ""
        try:
            for page_index in range(3):  # 15 avis par page ; au-delà, le mot est trop vague
                time.sleep(0.0 if n == 0 and page_index == 0 else 1.5)
                options["PageIndex"] = page_index
                chunk = _ungm_open(opener, UNGM_BASE + "/Public/Notice/Search", json.dumps(options).encode(), headers)
                result += chunk
                if len(UNGM_ROW_RE.findall(chunk)) < 15:
                    break
        except (urllib.error.URLError, TimeoutError) as e:
            # 429, ou connexion coupée quand le site freine les visites répétées : on garde ce qui est déjà lu
            if isinstance(e, urllib.error.HTTPError) and e.code != 429:
                raise
            log.info("UNGM : recherche interrompue après %d mots (%s)", n, short_error(e))
            break
        pages[term] = result
        with _PAGE_CACHE_LOCK:
            _PAGE_CACHE[f"ungm-search:{term}"] = (now, result)
    if not pages:
        raise RuntimeError("ungm.org : le site limite les visites répétées, nouvel essai à la prochaine collecte")
    return pages


def fetch_ungm(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Avis ouverts du United Nations Global Marketplace (ungm.org) qui concernent le web.

    Une cinquantaine d'appels web par an sur l'ensemble de l'ONU, dont une trentaine des sièges (OMS, OIT, OIM,
    OMM, UIT, OMPI, OMC, UNOPS, HCR à Genève ; Conseil de l'Europe, OSCE, OIAC, OACI…). On garde les pays où un
    prestataire étranger peut répondre (`countries`, ou ["*"] pour tous). Le dossier se lit sans compte ; l'offre
    part le plus souvent par e-mail, parfois par la plateforme de l'agence (inscription UNGM « Basic » gratuite)."""
    limit = int(src.get("limit", 25))
    countries = src.get("countries") or UNGM_COUNTRIES
    all_countries = "*" in countries
    wanted = {c.lower() for c in countries}
    pages = _ungm_search_pages(src.get("terms") or UNGM_TERMS, float(src.get("min_interval_hours", 12)))
    # Une recherche sans résultat renvoie quand même le script de la liste ; sans lui ni avis, le site a changé
    if not any(UNGM_ROW_RE.search(p) or "lblNoticeSearchTotalSelector" in p for p in pages.values()):
        raise _page_changed("ungm.org")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    def field(pattern: str, chunk: str) -> str:
        m = re.search(pattern, chunk, re.S)
        return WS_RE.sub(" ", html.unescape(TAG_RE.sub(" ", m.group(1)))).strip() if m else ""

    seen: set[str] = set()
    items: list[dict[str, Any]] = []
    for result in pages.values():
        starts = list(UNGM_ROW_RE.finditer(result))
        for i, row_m in enumerate(starts):
            nid = row_m.group(1)
            if nid in seen:
                continue
            seen.add(nid)
            row = result[row_m.end(): starts[i + 1].start() if i + 1 < len(starts) else len(result)]
            title = field(r'ungm-title--small">(.*?)</span>', row)
            country = field(r'data-description="Reference">.*?</div>\s*<div role="cell" class="tableCell">\s*<span>(.*?)</span>', row)
            if not title:
                raise _page_changed("ungm.org")
            if not INTL_WEB_RE.search(title) or UNGM_NOT_WEB_RE.search(title):
                continue
            if not all_countries and country.lower() not in wanted:
                continue
            deadline_txt = field(r'data-description="Deadline">\s*<span>(.*?)</span>', row)
            deadline = _ungm_date(deadline_txt)
            if deadline and deadline < today:
                continue
            published = _ungm_date(field(r'data-description="Deadline">.*?</div>\s*<div role="cell" class="tableCell">\s*<span>(.*?)</span>', row))
            agency = field(r'resultAgency">\s*<span>(.*?)</span>', row) or "ONU"
            notice_type = field(r"<label for='[^']*'>(.*?)</label>", row)
            ref = field(r'data-description="Reference">\s*<span>(.*?)</span>', row)
            url = f"{UNGM_BASE}/Public/Notice/{nid}"
            summary, registration = "", ""
            try:
                page = http_get_page(url, max_age_hours=24 * 7)
                d = re.search(r'<div class="title">Description</div>(.*?)(?:<div class="accessibilityTabs"|$)', page, re.S)
                summary = clean_html(d.group(1), 1800) if d else ""
                registration = field(r'Registration level:</span>\s*<span class="value">(.*?)</span>', page)
            except Exception:  # sans le résumé, le titre suffit
                pass
            body = (
                f"Acheteur : {agency} (système des Nations unies et organisations partenaires, via UNGM)\n"
                f"Pays bénéficiaire : {country or 'non précisé'}\n"
                f"{notice_type or 'Avis'} {ref} · Date limite : {deadline_txt or 'voir la page'}\n"
                f"Dossier sur la page de l'avis (onglet Documents) ; dépôt selon le dossier, souvent par e-mail"
                f"{f' ; inscription gratuite à UNGM demandée (niveau {registration})' if registration else ''}\n\n"
                f"Objet du marché : {title}\n\n{summary}"
            )
            items.append(
                build_lead(
                    src,
                    external_key=nid,
                    url=url,
                    title=f"[UNGM · {agency}] {title[:220]}",
                    body=body,
                    author=agency,
                    published_at=f"{published}T00:00:00Z" if published else "",
                    tags=["UNGM", agency, "Appel d'offres", "Organisation internationale", country],
                    meta={"deadline": deadline, "reference": ref, "country": country, "notice_type": notice_type},
                )
            )
            if len(items) >= limit:
                return items
    return items


EITRM_BASE = "https://eitrawmaterials.eu"
EITRM_PROCUREMENT_URL = EITRM_BASE + "/about-us/procurement"
# Les communautés EIT et Mercator Ocean achètent surtout des événements, du conseil et de la formation ; on garde le
# numérique (sites, plateformes, applications, LMS, logiciel, marketing digital), plus large que INTL_WEB_RE
INTL_IT_RE = re.compile(
    r"(\bweb|website|wordpress|\bwp\b|drupal|\bcms\b|portal|software|platform|learning management|\blms\b|"
    r"\bapp\b|application development|digital marketing|\bseo\b|search engine|front-?end|it[- ]services|intranet|"
    r"e-?commerce|hris)",
    re.I,
)
_NUM_DATE_RE = re.compile(r"\b(\d{1,2})\.(\d{1,2})\.(20\d{2})\b|\b(20\d{2})-(\d{2})-(\d{2})\b")


def _any_date(txt: str) -> str:
    """Première date du texte, en anglais (« 9 November 2026 ») ou en chiffres (« 24.08.2026 », « 2026-08-24 »)."""
    found: list[tuple[int, str]] = []
    m = _NUM_DATE_RE.search(txt or "")
    if m:
        y, mo, d = (m.group(3), m.group(2), m.group(1)) if m.group(1) else (m.group(4), m.group(5), m.group(6))
        try:
            found.append((m.start(), datetime(int(y), int(mo), int(d)).strftime("%Y-%m-%d")))
        except ValueError:
            pass
    m = _EN_DATE_RE.search(txt or "")
    if m:
        en = _en_date(txt[m.start():])
        if en:
            found.append((m.start(), en))
    return min(found)[1] if found else ""


def _submission_deadline(text: str) -> str:
    """Date limite de dépôt des offres dans le texte d'un appel (et non celle des questions)."""
    for m in re.finditer(r"([^|.:]{0,90}deadline[^|:]{0,90}):?\s*\|?\s*([^|]{0,80})", text, re.I):
        label = m.group(1).lower()
        if re.search(r"question|clarification|request", label):
            continue
        date = _any_date(m.group(2)) or _any_date(label)
        if date:
            return date
    return ""


def fetch_eitrawmaterials(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres d'EIT RawMaterials (Berlin), communauté de l'Institut européen d'innovation et de technologie.

    Trois appels par mois environ, dont six à huit par an dans le numérique (plateformes, LMS, maintenance logicielle,
    marketing digital). Les petits marchés se déposent par e-mail ; les plus gros passent par le portail allemand
    DTVP (inscription gratuite). La page ne montre que les dix derniers appels."""
    limit = int(src.get("limit", 25))
    raw = http_get_page(EITRM_PROCUREMENT_URL, max_age_hours=float(src.get("min_interval_hours", 12)))
    cards = re.findall(
        r'<a class="card__link" href="(/[^"]+)">\s*<span>(.*?)</span>.*?<time datetime="([^"]+)"', raw, re.S
    )
    if not cards:
        raise _page_changed("eitrawmaterials.eu")
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    max_age = float(src.get("max_age_days", 90))
    items: list[dict[str, Any]] = []
    for path, title_raw, published in cards:
        title = WS_RE.sub(" ", html.unescape(TAG_RE.sub(" ", title_raw))).strip()
        if re.search(r"\bclosed\b|\bawarded\b|cancel", title, re.I) or not INTL_IT_RE.search(title):
            continue
        pub_iso = parse_dt_iso(published)
        url = EITRM_BASE + path
        try:
            page = http_get_page(url, max_age_hours=24 * 3)
        except Exception as e:  # sans la fiche, impossible de connaître la date limite : on réessaiera
            log.info("EIT RawMaterials : fiche %s illisible (%s)", path, short_error(e))
            continue
        m = re.search(r'<div class="detail__content">(.*?)(?:<div class="detail__related"|</article>)', page, re.S)
        content = m.group(1) if m else page
        text = re.sub(r"\s*\n\s*", "\n", clean_html(content, 12000))
        plain = WS_RE.sub(" ", html.unescape(TAG_RE.sub(" | ", content)))
        deadline = _submission_deadline(plain)
        if deadline and deadline < today:
            continue
        if not deadline and (now - datetime.fromisoformat(pub_iso.replace("Z", "+00:00"))).days > max_age:
            continue
        if re.search(r"dtvp", plain, re.I):
            how = "Dépôt sur le portail allemand DTVP (inscription gratuite)"
        elif re.search(r"[\w.+-]+@eitrawmaterials\.eu", plain):
            how = "Dépôt par e-mail : " + re.search(r"[\w.+-]+@eitrawmaterials\.eu", plain).group(0)
        else:
            how = "Modalités de dépôt sur la page de l'appel"
        body = (
            "Acheteur : EIT RawMaterials (Institut européen d'innovation et de technologie), Berlin\n"
            "Pays : Union européenne\n"
            f"Appel d'offres · Date limite : {deadline or 'voir la page'}\n"
            f"{how}\n\n"
            f"Objet du marché : {title}\n\n{text[:1800]}"
        )
        items.append(
            build_lead(
                src,
                external_key=path,
                url=url,
                title=f"[EIT RawMaterials] {title[:225]}",
                body=body,
                author="EIT RawMaterials",
                published_at=pub_iso,
                tags=["EIT RawMaterials", "Appel d'offres", "UE", "Organisation internationale"],
                meta={"deadline": deadline},
            )
        )
        if len(items) >= limit:
            break
    return items


EITUM_API_URL = (
    "https://www.eiturbanmobility.eu/wp-json/wp/v2/request-for-proposal"
    "?per_page=100&status-request=832&_fields=id,date,link,title,content"  # 832 = « Open request »
)


def fetch_eiturbanmobility(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres (« Requests for proposals ») d'EIT Urban Mobility (Barcelone), communauté de l'EIT.

    Près de 90 appels par an, dont une dizaine dans le numérique : maintenance de sa plateforme WordPress de
    cours en ligne, stratégie de site web, plateformes communautaires, applications (budgets de 30 à 40 k€ par an).
    L'offre part par e-mail (PDF signé, scanné), sans signature qualifiée. Liste lue par l'API WordPress publique
    du site, limitée aux appels ouverts."""
    limit = int(src.get("limit", 25))
    raw = http_get_page(EITUM_API_URL, max_age_hours=float(src.get("min_interval_hours", 12)))
    try:
        posts = json.loads(raw)
    except ValueError:
        raise RuntimeError("eiturbanmobility.eu : réponse illisible (page d'erreur ou protection anti-robot ?)")
    if not isinstance(posts, list):
        raise _page_changed("eiturbanmobility.eu")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    items: list[dict[str, Any]] = []
    for post in posts:
        title = WS_RE.sub(" ", html.unescape(TAG_RE.sub(" ", (post.get("title") or {}).get("rendered") or ""))).strip()
        url = post.get("link") or ""
        if not title or not url or not INTL_IT_RE.search(title):
            continue
        content = (post.get("content") or {}).get("rendered") or ""
        plain = WS_RE.sub(" ", html.unescape(TAG_RE.sub(" | ", content)))
        m = re.search(r"Deadline[^:|]{0,60}:\s*(?:\|\s*)*(\d{1,2}\s+[A-Za-z]{3,9}\s+20\d{2})", plain, re.I)
        deadline = _en_date(m.group(1)) if m else _submission_deadline(plain)
        if deadline and deadline < today:
            continue
        mail = re.search(r"[\w.+-]+@eiturbanmobility\.eu", plain)
        how = (
            f"Dépôt par e-mail ({mail.group(0) if mail else 'adresse dans le dossier'}) : formulaire de soumission et "
            "déclaration signés, scannés en PDF"
        )
        # Certains appels excluent les personnes physiques : il faut alors répondre avec une société (l'agence)
        if re.search(r"natural persons?\W+(?:\w+\W+){0,4}(?:not|cannot|excluded|ineligible)|"
                     r"(?:not open|not eligible)\W+(?:\w+\W+){0,3}(?:individuals|natural persons|freelancers)", plain, re.I):
            how += "\nPersonnes physiques exclues : répondre avec une société"
        text = re.sub(r"\s*\n\s*", "\n", clean_html(content, 1800))
        body = (
            "Acheteur : EIT Urban Mobility (Institut européen d'innovation et de technologie), Barcelone\n"
            "Pays : Union européenne\n"
            f"Appel d'offres · Date limite : {deadline or 'voir la page'}\n"
            f"{how}\n\n"
            f"Objet du marché : {title}\n\n{text}"
        )
        published = str(post.get("date") or "")
        items.append(
            build_lead(
                src,
                external_key=str(post.get("id") or url),
                url=url,
                title=f"[EIT Urban Mobility] {title[:220]}",
                body=body,
                author="EIT Urban Mobility",
                published_at=parse_dt_iso(published) if published else "",
                tags=["EIT Urban Mobility", "Appel d'offres", "UE", "Organisation internationale"],
                meta={"deadline": deadline},
            )
        )
        if len(items) >= limit:
            break
    return items


MERCATOR_BASE = "https://www.mercator-ocean.eu"
# 2426 = « Open » ; l'état reste « Open » quelques jours après la clôture : la date limite se lit sur la fiche
MERCATOR_API_URL = MERCATOR_BASE + "/wp-json/wp/v2/tender?per_page=100&tenders-state=2426&_fields=id,date,link,title"


def fetch_mercatorocean(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Appels d'offres de Mercator Ocean International (Toulouse), opérateur du service marin Copernicus.

    Environ 45 appels par an, dont une douzaine web : SEO et gestion de ses sites, outils web front-end, applications
    web et mobiles, plateformes (montants de 50 à 210 k€). Avis en anglais, droit français des marchés publics, dépôt
    sur sa plateforme achatpublic.com (inscription gratuite, en français). Absent du BOAMP, parfois sur TED."""
    limit = int(src.get("limit", 25))
    raw = http_get_page(MERCATOR_API_URL, max_age_hours=float(src.get("min_interval_hours", 12)))
    try:
        posts = json.loads(raw)
    except ValueError:
        raise RuntimeError("mercator-ocean.eu : réponse illisible (page d'erreur ou protection anti-robot ?)")
    if not isinstance(posts, list):
        raise _page_changed("mercator-ocean.eu")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    items: list[dict[str, Any]] = []
    for post in posts:
        title = WS_RE.sub(" ", html.unescape(TAG_RE.sub(" ", (post.get("title") or {}).get("rendered") or ""))).strip()
        url = post.get("link") or ""
        if not title or not url or not (INTL_IT_RE.search(title) or INTL_WEB_RE.search(title)):
            continue
        try:
            page = http_get_page(url, max_age_hours=24)
        except Exception as e:  # sans la fiche, pas de date limite : on réessaiera à la prochaine collecte
            log.info("Mercator Ocean : fiche %s illisible (%s)", url, short_error(e))
            continue
        plain = WS_RE.sub(" ", html.unescape(TAG_RE.sub(" | ", re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", page, flags=re.S))))

        def field(label: str) -> str:
            m = re.search(rf"{label}\s*(?:\|\s*)+([^|]+?)\s*\|", plain)
            return m.group(1).strip() if m else ""

        deadline = _en_date(field("Closing date"))
        if deadline and deadline < today:
            continue
        published = str(post.get("date") or "")
        # Fiche sans date de clôture : on ne garde l'appel « Open » que s'il est récent
        if not deadline and published[:10] < (datetime.now(timezone.utc) - timedelta(days=float(src.get("max_age_days", 60)))).strftime("%Y-%m-%d"):
            continue
        ref, amount, duration = field("Reference"), field("Maximum amount"), field("Estimated duration")
        duration = f"{duration} mois" if duration.isdigit() else ("" if duration.lower() in ("months", "not set") else duration)
        apply = re.search(r'href="(https://[^"]*achatpublic\.com[^"]*)"', page)
        anchor = max(plain.find("Closing date"), plain.find("Maximum amount"), plain.find("Reference"))
        start = plain.find(title[:50], anchor) if anchor >= 0 else -1
        summary = plain[start + len(title): start + len(title) + 1500] if start >= 0 else ""
        summary = re.split(r"Click here to apply|To see the description", summary)[0].strip(" |").replace(" | ", "\n")
        body = (
            "Acheteur : Mercator Ocean International (Toulouse), service marin Copernicus\n"
            "Pays : France (organisation intergouvernementale)\n"
            f"Appel d'offres {ref} · Date limite : {deadline or 'voir la page'}"
            + (f" · Montant maximum : {amount} €" if amount and amount.lower() != "not set" else "")
            + (f" · Durée : {duration}" if duration else "")
            + "\n"
            "Dépôt sur la plateforme achatpublic.com de Mercator Ocean (inscription gratuite, interface en français)"
            + (f" : {html.unescape(apply.group(1))}" if apply else "") + "\n\n"
            f"Objet du marché : {title}\n\n{summary}"
        )
        items.append(
            build_lead(
                src,
                external_key=str(post.get("id") or url),
                url=url,
                title=f"[Mercator Ocean] {title[:225]}",
                body=body,
                author="Mercator Ocean International",
                published_at=parse_dt_iso(published) if published else "",
                tags=["Mercator Ocean", "Copernicus", "Appel d'offres", "FR", "Organisation internationale"],
                meta={"deadline": deadline, "reference": ref, "amount": amount},
            )
        )
        if len(items) >= limit:
            break
    return items


IUCN_PROCUREMENT_BASE = "https://procurement.iucn.org"
# « format=json » : sans lui, l'API (Django REST Framework) répond en HTML à un en-tête Accept de page web
IUCN_LIST_URL = IUCN_PROCUREMENT_BASE + "/api/procurement/public-list/?format=json"


def fetch_iucn(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Consultations de l'UICN (Union internationale pour la conservation de la nature, Gland) sur son portail achats.

    Le portail, ouvert en mai 2026, publie toutes ses procédures ouvertes (~370 en sept mois, siège et bureaux
    régionaux), dont quelques sites web par an, souvent sous 25 000 CHF. La liste se lit sans compte (JSON public) ;
    répondre demande une inscription gratuite au portail. L'ancienne page iucn.org est derrière un défi anti-robot."""
    limit = int(src.get("limit", 25))
    raw = http_get_page(IUCN_LIST_URL, max_age_hours=float(src.get("min_interval_hours", 12)))
    try:
        rows = json.loads(raw)
    except ValueError:
        raise RuntimeError("procurement.iucn.org : réponse illisible (page d'erreur ou protection anti-robot ?)")
    if not isinstance(rows, list) or (rows and not isinstance(rows[0], dict)):
        raise _page_changed("procurement.iucn.org")
    now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    items: list[dict[str, Any]] = []
    for r in rows:
        title = WS_RE.sub(" ", str(r.get("short_title") or r.get("name") or "")).strip()
        if not title or not INTL_WEB_RE.search(title):
            continue
        # Ouvertes : en attente des offres, ou préqualification en cours (sa date limite vient alors d'abord)
        stage = str(r.get("stage") or "")
        if stage not in ("awaiting_proposals", "pre_qualification_started"):
            continue
        deadline_iso = str(r.get("tech_financial_response_deadline") or r.get("pre_qualification_response_deadline") or "")
        if stage == "pre_qualification_started" and r.get("pre_qualification_response_deadline"):
            deadline_iso = str(r["pre_qualification_response_deadline"])
        if not deadline_iso or deadline_iso < now_iso:
            continue
        deadline = deadline_iso[:10]
        value = str(r.get("total_value_of_procurement") or "")
        country = str(r.get("country_of_performance") or "")
        office = str(r.get("nav_company") or "UICN")
        ref = str(r.get("unique_reference") or r.get("name") or "")
        body = (
            f"Acheteur : UICN ({office})\n"
            f"Pays d'exécution : {country or 'non précisé'} · Langue du dossier : {r.get('language_of_documents') or 'non précisée'}\n"
            f"Appel d'offres {ref} · Date limite : {deadline}"
            + (f" · Questions jusqu'au {str(r['question_deadline'])[:10]}" if r.get("question_deadline") else "")
            + "\n"
            f"Montant : {value or 'non précisé'} · Durée prévue : {r.get('expected_contract_duration') or 'non précisée'}"
            f" · Type : {r.get('type') or 'non précisé'}\n"
            "Dossier et dépôt sur le portail achats de l'UICN (inscription gratuite)\n\n"
            f"Objet du marché : {title}"
        )
        items.append(
            build_lead(
                src,
                external_key=str(r.get("id") or ref),
                url=f"{IUCN_PROCUREMENT_BASE}/procurement/bidder/detail?id={r.get('id')}",
                title=f"[UICN] {title[:240]}",
                body=body,
                author=f"UICN · {office}",
                published_at=parse_dt_iso(r.get("date_modified")) if r.get("date_modified") else "",
                tags=["UICN", "Appel d'offres", "Organisation internationale", country],
                meta={"deadline": deadline, "reference": ref, "value": value, "country": country},
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_swissdevjobs(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Offres tech en Suisse (swissdevjobs.ch, flux public) : uniquement les postes en télétravail."""
    limit = int(src.get("limit", 25))
    rows = http_get_json("https://swissdevjobs.ch/api/jobsLight", timeout=25) or []
    items: list[dict[str, Any]] = []
    for j in rows if isinstance(rows, list) else []:
        if str(j.get("workplace") or "").lower() != "remote":
            continue
        title = j.get("name") or ""
        company = j.get("company") or ""
        techs = j.get("technologies") or []
        sal = ""
        if j.get("annualSalaryFrom") or j.get("annualSalaryTo"):
            sal = f"Salaire annuel : {j.get('annualSalaryFrom') or '?'} - {j.get('annualSalaryTo') or '?'} CHF\n"
        body = (
            sal
            + f"{company} · {j.get('actualCity') or j.get('cityCategory') or 'Suisse'} · {j.get('jobType') or ''} · "
            f"{j.get('expLevel') or ''} · langue : {j.get('language') or '?'}\n"
            f"Technologies : {', '.join(str(t) for t in techs)}"
        )
        slug = j.get("jobUrl") or j.get("_id") or title
        items.append(
            build_lead(
                src,
                external_key=str(j.get("_id") or slug),
                url=f"https://swissdevjobs.ch/jobs/{slug}",
                title=f"{title} — {company}" if company else title,
                body=body,
                author=company,
                published_at=parse_dt_iso(j.get("activeFrom")),
                tags=["SwissDevJobs", "CH", "Remote"] + [str(t) for t in techs[:3]],
            )
        )
        if len(items) >= limit:
            break
    return items


MERCADOPUBLICO_WEB_RE = re.compile(
    r"(sitio web|sitios web|p[aá]gina web|portal web|portal|plataforma web|plataforma digital|desarrollo web|"
    r"desarrollo de software|aplicaci[oó]n web|wordpress|tienda online|e-?commerce|intranet|software)",
    re.I,
)


def fetch_mercadopublico(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Licitations publiques chiliennes (API Mercado Público / ChileCompra). Nécessite un ticket gratuit."""
    ticket = (src.get("ticket") or "").strip()
    if not ticket:
        raise RuntimeError("Ticket API Mercado Público manquant : demande-le sur api.mercadopublico.cl puis ajoute-le à la source.")
    limit = int(src.get("limit", 25))
    url = "https://api.mercadopublico.cl/servicios/v1/publico/licitaciones.json?" + urllib.parse.urlencode(
        {"estado": "activas", "ticket": ticket}
    )
    data = http_get_json(url, timeout=30) or {}
    rows = data.get("Listado") or []
    items: list[dict[str, Any]] = []
    for r in rows:
        name = r.get("Nombre") or ""
        if not MERCADOPUBLICO_WEB_RE.search(name):
            continue
        code = str(r.get("CodigoExterno") or "")
        deadline = r.get("FechaCierre") or ""
        items.append(
            build_lead(
                src,
                external_key=code or name,
                url=f"https://www.mercadopublico.cl/Procurement/Modules/RFB/DetailsAcquisition.aspx?idlicitacion={code}",
                title=f"[Mercado Público] {name[:240]}",
                body=f"Licitación {code}\nFecha de cierre : {deadline or 'No indicada'}\n\nObjeto : {name}",
                author="ChileCompra",
                published_at=utcnow_iso(),
                tags=["Mercado Público", "Licitación", "CL"],
                meta={"deadline": deadline, "code": code},
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_github_bounties(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Issues GitHub ouvertes avec prime financière (Algora / Opire) via l'API GitHub officielle."""
    q = src.get("query") or 'is:open is:issue label:"💎 Bounty" -"wildcard" -repo:limitlessprojects/Go-Hybrid'
    limit = int(src.get("limit", 25))
    url = (
        "https://api.github.com/search/issues?"
        f"q={urllib.parse.quote(q)}&sort=updated&order=desc&per_page={min(40, limit)}"
    )
    data = http_get_json(url, headers={"Accept": "application/vnd.github+json"}, timeout=20)
    rows = data.get("items") or []
    items: list[dict[str, Any]] = []
    for it in rows[:limit]:
        title = it.get("title") or ""
        body_raw = it.get("body") or ""
        repo = "/".join((it.get("repository_url") or "").split("/")[-2:])
        amt_m = BOUNTY_AMOUNT_RE.search(f"{title} {body_raw[:500]}")
        amt = amt_m.group(1) if amt_m else ""
        prefix = f"[{amt} · {repo}] " if amt else (f"[{repo}] " if repo else "")
        labels = [l.get("name", "") for l in (it.get("labels") or []) if isinstance(l, dict)]
        items.append(
            build_lead(
                src,
                external_key=str(it.get("id") or it.get("html_url")),
                url=it.get("html_url") or "https://github.com",
                title=f"{prefix}{title}",
                body=f"Dépôt GitHub : {repo}\n" + clean_html(body_raw, limit=2200),
                author=(it.get("user") or {}).get("login") or repo,
                published_at=parse_dt_iso(it.get("updated_at") or it.get("created_at")),
                tags=["GitHub Bounty", amt] + labels[:4],
                meta={"repo": repo, "comments": it.get("comments", 0)},
            )
        )
    return items


def fetch_freework(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Missions freelance Free-Work (France) en télétravail total, limitées aux métiers du développement web."""
    limit = int(src.get("limit", 40))
    remote = src.get("remote_mode", "full")
    items: list[dict[str, Any]] = []
    for page in range(1, int(src.get("pages", 2)) + 1):
        url = (
            "https://www.free-work.com/api/job_postings?"
            f"contracts=contractor&remoteMode={urllib.parse.quote(remote)}&itemsPerPage=50&page={page}"
        )
        data = http_get_json(url, headers={"Accept": "application/ld+json"}, timeout=25) or {}
        rows = data.get("hydra:member") or []
        for m in rows:
            if "contractor" not in (m.get("contracts") or []):
                continue
            title = m.get("title") or ""
            skills = [s.get("name") for s in (m.get("skills") or []) if isinstance(s, dict) and s.get("name")]
            job = m.get("job") or {}
            if not (DEV_TITLE_RE.search(title) or any(WEB_STACK_SKILL_RE.match(sk.strip()) for sk in skills)):
                continue
            company = (m.get("company") or {}).get("name") or ""
            loc = m.get("location") or {}
            where = ", ".join(x for x in (loc.get("locality"), loc.get("adminLevel1"), loc.get("country")) if x)
            duration = f"{m.get('durationValue')} {m.get('durationPeriod')}" if m.get("durationValue") else ""
            head = " · ".join(
                x for x in (
                    company,
                    where,
                    "Télétravail total" if m.get("remoteMode") == "full" else f"Télétravail : {m.get('remoteMode')}",
                    f"TJM {m['dailySalary']}" if m.get("dailySalary") else "",
                    f"Durée {duration}" if duration else "",
                ) if x
            )
            body = head + "\n" + (f"Compétences : {', '.join(skills[:12])}\n" if skills else "") + clean_html(
                "\n".join(filter(None, [m.get("description"), m.get("candidateProfile")])), limit=2200
            )
            job_slug = job.get("slug") or job.get("nameForUserSlug") or "developpeur"
            items.append(
                build_lead(
                    src,
                    external_key=str(m.get("id") or m.get("slug")),
                    url=f"https://www.free-work.com/fr/tech-it/job-mission/{job_slug}/{m.get('slug')}",
                    title=title,
                    body=body,
                    author=company,
                    published_at=parse_dt_iso(m.get("publishedAt") or m.get("createdAt")),
                    tags=["Free-Work", "Freelance", "Remote" if m.get("remoteMode") == "full" else "", m.get("dailySalary") or ""] + skills[:3],
                    meta={"daily_rate": m.get("dailySalary"), "remote_mode": m.get("remoteMode")},
                )
            )
        if len(rows) < 50 or len(items) >= limit:
            break
    return items[:limit]


_WORKANA_AGO_RE = re.compile(r"(\d+)\s*(minuto|minute|hora|hour|d[ií]a|day|semana|week|mes|m[eê]s|month)", re.I)


def _workana_published(label: str) -> str:
    m = _WORKANA_AGO_RE.search(label or "")
    if not m:
        return utcnow_iso()
    n, unit = int(m.group(1)), m.group(2).lower()
    if unit.startswith(("minut",)):
        delta = timedelta(minutes=n)
    elif unit.startswith(("hora", "hour")):
        delta = timedelta(hours=n)
    elif unit.startswith(("semana", "week")):
        delta = timedelta(weeks=n)
    elif unit.startswith(("mes", "mês", "month")):
        delta = timedelta(days=30 * n)
    else:
        delta = timedelta(days=n)
    return (datetime.now(timezone.utc) - delta).strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_workana(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Projets freelance Workana (Amérique latine), via le JSON public de la page de recherche."""
    limit = int(src.get("limit", 40))
    pages = int(src.get("pages", 2))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for search in src.get("searches") or [{"language": "es", "category": "it-programming"}]:
        for page in range(1, pages + 1):
            url = "https://www.workana.com/jobs?" + urllib.parse.urlencode({**search, "page": page})
            data = http_get_json(url, headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}, timeout=25)
            rows = ((data or {}).get("results") or {}).get("results") or []
            for r in rows:
                slug = r.get("slug") or ""
                if not slug or slug in seen:
                    continue
                seen.add(slug)
                raw_title = r.get("title") or ""
                t_m = re.search(r'title="([^"]+)"', raw_title)
                title = html.unescape(t_m.group(1)) if t_m else clean_html(raw_title, limit=200)
                skills = [s.get("anchorText") for s in (r.get("skills") or []) if isinstance(s, dict) and s.get("anchorText")]
                budget = clean_html(str(r.get("budget") or ""), limit=80)
                head = " · ".join(x for x in (f"Budget {budget}" if budget else "", "Paiement vérifié" if r.get("hasVerifiedPaymentMethod") else "") if x)
                body = (head + "\n" if head else "") + (f"Compétences : {', '.join(skills[:10])}\n" if skills else "") + clean_html(r.get("description") or "", limit=2200)
                items.append(
                    build_lead(
                        src,
                        external_key=slug,
                        url=f"https://www.workana.com/job/{slug}",
                        title=title,
                        body=body,
                        author=r.get("authorName") or "",
                        published_at=_workana_published(str(r.get("postedDate") or "")),
                        tags=["Workana", budget] + skills[:4],
                        meta={"budget": budget},
                    )
                )
            if len(rows) < 5:
                break
    return items[: limit * 3]


SWISS_WEB_ROLE_RE = re.compile(
    r"(web-?entwickl|webentwickl|web developer|développeur|developpeur|d[ée]veloppeu|entwickler|developer|"
    r"full[ -]?stack|front[ -]?end|back[ -]?end|php|wordpress|drupal|typo3|webmaster|web-?applikation|"
    r"software engineer|int[ée]grateur web|\bweb\b)",
    re.I,
)


def fetch_jobsch(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Offres suisses jobs.ch / jobup.ch (recherche publique), limitées aux métiers du développement web."""
    limit = int(src.get("limit", 40))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    last_err: Exception | None = None
    for host in src.get("hosts") or ["www.jobs.ch", "www.jobup.ch"]:
        for q in src.get("queries") or ["développeur web"]:
            url = f"https://{host}/api/v1/public/search?query={urllib.parse.quote(q)}&rows=20"
            try:
                docs = (http_get_json(url, timeout=20) or {}).get("documents") or []
            except Exception as e:  # le site coupe parfois les requêtes rapprochées : on passe à la suivante
                last_err = e
                time.sleep(2)
                continue
            time.sleep(0.6)
            for d in docs:
                jid = str(d.get("job_id") or "")
                title = d.get("title") or ""
                if not jid or jid in seen or not SWISS_WEB_ROLE_RE.search(title):
                    continue
                seen.add(jid)
                links = d.get("_links") or {}
                link = (links.get("detail_fr") or links.get("detail_de") or links.get("detail_en") or {}).get("href") or f"https://{host}"
                grades = d.get("employment_grades") or []
                rate = f"{min(grades)}-{max(grades)} %" if len(grades) > 1 else (f"{grades[0]} %" if grades else "")
                head = " · ".join(x for x in (d.get("company_name") or "", d.get("place") or "", f"Taux d'occupation {rate}" if rate else "") if x)
                items.append(
                    build_lead(
                        src,
                        external_key=jid,
                        url=link,
                        title=title,
                        body=head + "\n" + clean_html(d.get("preview") or "", limit=1500),
                        author=d.get("company_name") or "",
                        published_at=parse_dt_iso(d.get("publication_date")),
                        tags=[host.replace("www.", ""), "Suisse", d.get("place") or "", rate],
                    )
                )
    if not items and last_err is not None:
        raise last_err
    return items[:limit]


def fetch_github_issues(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Issues GitHub servant de tableau d'offres (ex. dépôts « vagas » brésiliens), filtrées par regex."""
    limit = int(src.get("limit", 30))
    # API « issues » de chaque dépôt (la recherche GitHub sans compte est trop vite limitée)
    rows: list[dict[str, Any]] = []
    for repo_name in src.get("repos") or ["frontendbr/vagas"]:
        url = f"https://api.github.com/repos/{repo_name}/issues?state=open&sort=created&direction=desc&per_page=30"
        for it in http_get_json(url, headers={"Accept": "application/vnd.github+json"}, timeout=20) or []:
            if isinstance(it, dict) and not it.get("pull_request"):
                rows.append(it)
    rows.sort(key=lambda it: it.get("created_at") or "", reverse=True)
    include = re.compile(src["include_regex"], re.I) if src.get("include_regex") else None
    items: list[dict[str, Any]] = []
    for it in rows:
        title = it.get("title") or ""
        labels = [l.get("name", "") for l in (it.get("labels") or []) if isinstance(l, dict)]
        if include and not include.search(f"{title} {' '.join(labels)}"):
            continue
        repo = "/".join((it.get("repository_url") or "").split("/")[-2:])
        items.append(
            build_lead(
                src,
                external_key=str(it.get("id") or it.get("html_url")),
                url=it.get("html_url") or "https://github.com",
                title=title,
                body=(f"Labels : {', '.join(labels)}\n" if labels else "") + clean_html(it.get("body") or "", limit=2200),
                author=(it.get("user") or {}).get("login") or repo,
                published_at=parse_dt_iso(it.get("created_at")),
                tags=[repo] + labels[:5],
            )
        )
        if len(items) >= limit:
            break
    return items


def fetch_adzuna(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Agrégateur Adzuna (France, Suisse, Brésil…) : clés gratuites sur developer.adzuna.com."""
    app_id = (src.get("app_id") or "").strip()
    app_key = (src.get("app_key") or "").strip()
    if not app_id or not app_key:
        raise RuntimeError("Clés Adzuna manquantes : crée-les gratuitement sur developer.adzuna.com puis renseigne-les (bouton Clé)")
    limit = int(src.get("limit", 40))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for country in src.get("countries") or ["fr"]:
        for q in src.get("queries") or ["wordpress"]:
            params = {
                "app_id": app_id,
                "app_key": app_key,
                "what": q,
                "results_per_page": 30,
                "max_days_old": int(src.get("max_age_days", 14)),
                "sort_by": "date",
                "content-type": "application/json",
            }
            params.update(src.get("extra_params") or {})
            url = f"https://api.adzuna.com/v1/api/jobs/{country}/search/1?" + urllib.parse.urlencode(params)
            for j in (http_get_json(url, timeout=25) or {}).get("results") or []:
                jid = str(j.get("id") or j.get("redirect_url") or "")
                title = clean_html(j.get("title") or "", limit=200)
                if not jid or jid in seen or not WEB_DEV_ROLE_RE.search(title):
                    continue
                seen.add(jid)
                company = (j.get("company") or {}).get("display_name") or ""
                where = (j.get("location") or {}).get("display_name") or country.upper()
                sal = ""
                if j.get("salary_min") or j.get("salary_max"):
                    sal = f"Salaire {j.get('salary_min') or '?'} - {j.get('salary_max') or '?'}"
                head = " · ".join(x for x in (company, where, j.get("contract_type") or "", j.get("contract_time") or "", sal) if x)
                items.append(
                    build_lead(
                        src,
                        external_key=jid,
                        url=j.get("redirect_url") or "https://www.adzuna.com",
                        title=title,
                        body=head + "\n" + clean_html(j.get("description") or "", limit=2000),
                        author=company,
                        published_at=parse_dt_iso(j.get("created")),
                        tags=["Adzuna", country.upper(), j.get("contract_type") or "", j.get("contract_time") or ""],
                    )
                )
    return items[:limit]


# --------------------------------------------------------------------------- RSS / Atom & Reddit

def _parse_atom_rss_entries(raw: bytes) -> list[dict[str, Any]]:
    # Gestion propre des encodages RSS (UTF-8 ou ISO-8859-1 comme Developpez.net)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        text = raw.decode("latin-1", errors="replace")
        text = re.sub(r'encoding=["\'][^"\']+["\']', 'encoding="utf-8"', text, count=1)
        root = ET.fromstring(text.encode("utf-8"))

    entries: list[dict[str, Any]] = []
    ns_atom = "{http://www.w3.org/2005/Atom}"

    if root.tag == f"{ns_atom}feed" or root.tag.endswith("}feed"):
        for e in root.findall(f"{ns_atom}entry"):
            title = (e.findtext(f"{ns_atom}title") or "").strip()
            link = ""
            for lk in e.findall(f"{ns_atom}link"):
                href = lk.attrib.get("href", "")
                if href and (lk.attrib.get("rel", "alternate") == "alternate" or not link):
                    link = href
            eid = (e.findtext(f"{ns_atom}id") or link).strip()
            body = e.findtext(f"{ns_atom}content") or e.findtext(f"{ns_atom}summary") or ""
            author = ""
            au = e.find(f"{ns_atom}author")
            if au is not None:
                author = (au.findtext(f"{ns_atom}name") or "").strip()
            dt = e.findtext(f"{ns_atom}published") or e.findtext(f"{ns_atom}updated") or ""
            # startupticker.ch écrit « 2026-12-14CET11:18:00+01:00 » : le fuseau à la place du « T »
            dt = re.sub(r"^(\d{4}-\d{2}-\d{2})[A-Z]{2,5}(?=\d{2}:)", r"\1T", dt.strip())
            cats = [c.attrib.get("term", "") for c in e.findall(f"{ns_atom}category") if c.attrib.get("term")]
            # Certains flux rangent leurs rubriques dans un élément <tags> maison (« Investment », « Award »…)
            cats += [t.strip() for t in re.split(r"[,;|]", e.findtext(f"{ns_atom}tags") or "") if t.strip()]
            entries.append({"id": eid, "title": title, "url": link, "body": body, "author": author, "date": dt, "tags": cats})
        return entries

    channel = root.find("channel")
    nodes = channel.findall("item") if channel is not None else root.findall(".//item")
    for it in nodes:
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        guid = (it.findtext("guid") or link).strip()
        body = (
            it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
            or it.findtext("description")
            or ""
        )
        author = (
            it.findtext("{http://purl.org/dc/elements/1.1/}creator")
            or it.findtext("author")
            or ""
        ).strip()
        dt = it.findtext("pubDate") or it.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
        cats = [(c.text or "").strip() for c in it.findall("category") if (c.text or "").strip()]
        entries.append({"id": guid, "title": title, "url": link, "body": body, "author": author, "date": dt, "tags": cats})
    return entries


# Offre d'emploi compatible avec un freelance à l'étranger : titre de développeur, et travail à
# distance ou à temps partiel / par projet. Les postes hybrides ou sur place sont écartés.
FLEX_REMOTE_RE = re.compile(r"remot|teletrabajo|home ?office|a distancia|desde casa", re.I)
FLEX_ONSITE_RE = re.compile(r"h[ií]brid|presencial", re.I)
FLEX_PARTTIME_RE = re.compile(
    r"part[ -]?time|medio tiempo|media jornada|jornada parcial|freelance|por proyecto|honorarios", re.I
)


def _is_flexible_dev_job(title: str, body: str) -> bool:
    if not DEV_TITLE_RE.search(title):
        return False
    text = f"{title}\n{body}"
    if FLEX_ONSITE_RE.search(text):
        return False
    return bool(FLEX_REMOTE_RE.search(text) or FLEX_PARTTIME_RE.search(text))


def fetch_rss(src: dict[str, Any]) -> list[dict[str, Any]]:
    urls = [u for u in (src.get("urls") or [src.get("url")]) if u]
    url = urls[0]
    limit = int(src.get("limit", 25))
    kw_filter = src.get("keyword_filter")
    # Rubrique exigée (ex. « investment ») : plus fiable qu'un mot-clé quand le flux mêle plusieurs langues
    tag_rx = re.compile(src["tag_filter"], re.I) if src.get("tag_filter") else None
    # Plusieurs flux possibles (ex. compétences Freelancer) : la limite s'applique à chaque flux
    entries, seen, last_err = [], set(), None
    for u in urls:
        try:
            feed_entries = _parse_atom_rss_entries(http_get(u, timeout=20))
        except Exception as e:  # un flux en panne ne bloque pas les autres
            last_err = e
            continue
        # « scan_all » : flux non trié par date et très long (ex. Chiletrabajos, ~1 000 annonces) :
        # on lit tout, puis on garde les plus récentes après filtrage.
        for e in feed_entries if src.get("scan_all") else feed_entries[: limit * 2]:
            key = e.get("id") or e.get("url")
            if key not in seen:
                seen.add(key)
                entries.append(e)
    if not entries and last_err is not None:
        raise last_err
    limit = limit * len(urls)
    if src.get("scan_all"):
        entries.sort(key=lambda e: parse_dt_iso(e.get("date")) or "", reverse=True)
    items: list[dict[str, Any]] = []
    for e in entries:
        title = e.get("title") or ""
        body = e.get("body") or ""
        if tag_rx and not any(tag_rx.search(t) for t in (e.get("tags") or [])):
            continue
        if kw_filter == "funding" and not FUNDING_RE.search(f"{title}\n{clean_html(body, limit=600)}"):
            continue
        if kw_filter == "web" and not WEB_JOB_RE.search(f"{title}\n{clean_html(body, limit=600)}"):
            continue
        if kw_filter == "wp_rescue" and (
            WP_REPLY_TITLE_RE.match(title) or not WP_RESCUE_RE.search(f"{title}\n{clean_html(body, limit=800)}")
        ):
            continue
        if kw_filter == "dev_title" and not DEV_TITLE_RE.search(title):
            continue
        if kw_filter == "dev_flexible" and not _is_flexible_dev_job(title, clean_html(body, limit=1500)):
            continue
        if kw_filter == "web_strict" and not WEB_STRICT_RE.search(f"{title}\n{clean_html(body, limit=300)}"):
            continue
        if kw_filter == "codeur_dev":
            cats_line = CODEUR_CATS_LINE_RE.search(html.unescape(body))
            probe = cats_line.group(1) if cats_line else title
            if not (CODEUR_DEV_CATS_RE.search(probe) if cats_line else WEB_JOB_RE.search(probe)):
                continue
        items.append(
            build_lead(
                src,
                external_key=str(e.get("id") or e.get("url")),
                url=e.get("url") or url,
                title=title,
                body=body,
                author=e.get("author") or "",
                published_at=parse_dt_iso(e.get("date")),
                tags=list(e.get("tags") or []),
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- Reddit OAuth2 officiel (oauth.reddit.com)

_REDDIT_TOKEN_LOCK = threading.Lock()
_REDDIT_TOKEN_CACHE: dict[str, Any] = {"key": "", "token": "", "expires_at": 0.0}


def _reddit_user_agent(reddit_cfg: dict[str, Any]) -> str:
    user = (reddit_cfg.get("username") or "").strip().lstrip("u/").lstrip("/u/") or "leadradar"
    return f"windows:leadradar.personal:v1.0 (by /u/{user})"


def get_reddit_oauth_token(reddit_cfg: dict[str, Any], force_refresh: bool = False) -> str:
    """Obtient un jeton Bearer officiel Reddit (grant_type=client_credentials) et le met en cache."""
    cid = (reddit_cfg.get("client_id") or "").strip()
    secret = (reddit_cfg.get("client_secret") or "").strip()
    if not cid or not secret:
        raise RuntimeError("Configure Reddit OAuth (client_id et client_secret) dans Sources & IMAP.")

    cache_key = f"{cid}:{secret}"
    now = time.time()
    with _REDDIT_TOKEN_LOCK:
        if (
            not force_refresh
            and _REDDIT_TOKEN_CACHE["key"] == cache_key
            and _REDDIT_TOKEN_CACHE["token"]
            and now < _REDDIT_TOKEN_CACHE["expires_at"]
        ):
            return _REDDIT_TOKEN_CACHE["token"]

        basic = base64.b64encode(f"{cid}:{secret}".encode("utf-8")).decode("ascii")
        body = urllib.parse.urlencode({"grant_type": "client_credentials"}).encode("utf-8")
        req = urllib.request.Request(
            "https://www.reddit.com/api/v1/access_token",
            data=body,
            method="POST",
            headers={
                "Authorization": f"Basic {basic}",
                "User-Agent": _reddit_user_agent(reddit_cfg),
                "Content-Type": "application/x-www-form-urlencoded",
            },
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        token = payload.get("access_token") or ""
        if not token:
            raise RuntimeError(f"Réponse OAuth Reddit invalide : {payload.get('error') or 'pas de token'}")
        ttl = max(60, int(payload.get("expires_in", 3600)) - 60)
        _REDDIT_TOKEN_CACHE.update({"key": cache_key, "token": token, "expires_at": now + ttl})
        return token


def test_reddit_oauth(reddit_cfg: dict[str, Any]) -> dict[str, Any]:
    """Teste les identifiants OAuth2 Reddit et vérifie la lecture d'un subreddit via oauth.reddit.com."""
    try:
        token = get_reddit_oauth_token(reddit_cfg, force_refresh=True)
        url = "https://oauth.reddit.com/r/SaaS/new.json?limit=2&raw_json=1"
        data = http_get_json(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "User-Agent": _reddit_user_agent(reddit_cfg),
            },
            timeout=15,
        )
        cnt = len(((data or {}).get("data") or {}).get("children") or [])
        return {"ok": True, "message": f"Connexion Reddit OAuth2 réussie ({cnt} posts lus sur r/SaaS via oauth.reddit.com)."}
    except Exception as e:
        return {"ok": False, "error": short_error(e)}


def fetch_reddit(src: dict[str, Any], cfg: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    sub = src["subreddit"].lstrip("r/").strip()
    sort = src.get("sort", "new")
    limit = int(src.get("limit", 25))
    only_hiring = bool(src.get("only_hiring", False))
    reddit_cfg = (cfg or {}).get("reddit") or {}

    entries: list[dict[str, Any]] = []
    if (reddit_cfg.get("client_id") or "").strip() and (reddit_cfg.get("client_secret") or "").strip():
        token = get_reddit_oauth_token(reddit_cfg)
        url = f"https://oauth.reddit.com/r/{sub}/{sort}.json?limit={min(50, limit)}&raw_json=1"
        headers = {
            "Authorization": f"Bearer {token}",
            "User-Agent": _reddit_user_agent(reddit_cfg),
        }
        try:
            data = http_get_json(url, headers=headers, timeout=20)
        except urllib.error.HTTPError as e:
            if e.code == 401:
                token = get_reddit_oauth_token(reddit_cfg, force_refresh=True)
                headers["Authorization"] = f"Bearer {token}"
                data = http_get_json(url, headers=headers, timeout=20)
            else:
                raise
        for child in ((data or {}).get("data") or {}).get("children") or []:
            d = child.get("data") or {}
            if d.get("stickied"):
                continue
            entries.append(
                {
                    "id": d.get("id") or d.get("permalink"),
                    "title": d.get("title") or "",
                    "url": "https://www.reddit.com" + (d.get("permalink") or ""),
                    "body": d.get("selftext") or "",
                    "author": d.get("author") or "",
                    "date": d.get("created_utc"),
                    "tags": [x for x in (d.get("link_flair_text"), f"r/{sub}") if x],
                }
            )
    else:
        raise RuntimeError("Configure Reddit OAuth (client_id / client_secret) dans Sources & IMAP")

    items: list[dict[str, Any]] = []
    for e in entries:
        title = e.get("title") or ""
        if only_hiring:
            low = title.lower()
            if "[for hire]" in low or ("for hire" in low and "hiring" not in low):
                continue
        body = re.sub(r"submitted by\s+/u/\S+\s*\[link\]\s*\[comments\]", "", e.get("body") or "", flags=re.I)
        items.append(
            build_lead(
                src,
                external_key=str(e.get("id") or e.get("url")),
                url=e.get("url") or f"https://www.reddit.com/r/{sub}/",
                title=title,
                body=body,
                author=(e.get("author") or "").replace("/u/", ""),
                published_at=parse_dt_iso(e.get("date")),
                tags=[f"r/{sub}"] + list(e.get("tags") or []),
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- Orchestrateur

# --------------------------------------------------------------------------- Lecture légère de pages publiques
# Sources sans flux ni API : on lit leur page d'annonces comme un visiteur, avec l'identité déclarée du radar.
# La collecte tourne toutes les deux heures, mais une page d'annonces ne mérite pas plus d'une lecture par jour :
# la page est gardée en mémoire entre deux collectes.
PAGE_HEADERS = {"Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5", "Accept-Language": "fr-FR,fr;q=0.9"}
_PAGE_CACHE: dict[str, tuple[float, str]] = {}
_PAGE_CACHE_LOCK = threading.Lock()


def http_get_page(url: str, max_age_hours: float = 20, timeout: int = 25) -> str:
    """Page en texte, relue sur le site seulement si la copie en mémoire a plus de `max_age_hours`."""
    now = time.time()
    with _PAGE_CACHE_LOCK:
        hit = _PAGE_CACHE.get(url)
        if hit and now - hit[0] < max_age_hours * 3600:
            return hit[1]
    text = http_get(url, headers=PAGE_HEADERS, timeout=timeout).decode("utf-8", "replace")
    with _PAGE_CACHE_LOCK:
        if len(_PAGE_CACHE) > 400:
            _PAGE_CACHE.clear()
        _PAGE_CACHE[url] = (now, text)
    return text


_FR_MONTHS = (
    ("janv", 1), ("jan", 1), ("févr", 2), ("fév", 2), ("fev", 2), ("mars", 3), ("mar", 3), ("avr", 4), ("mai", 5),
    ("juin", 6), ("juil", 7), ("août", 8), ("aou", 8), ("sept", 9), ("sep", 9), ("oct", 10), ("nov", 11),
    ("déc", 12), ("dec", 12),
)
_FR_DATE_RE = re.compile(r"\b(\d{1,2})(?:er)?\s+([a-zéûô]{3,9})\.?\s+(20\d{2})\b", re.I)


def _fr_absolute_date(txt: str) -> str:
    """« 11 décembre 2026 » ou « 14 déc 2026 - 4:00am » → date ISO (UTC) ; vide si le texte n'est pas reconnu."""
    m = _FR_DATE_RE.search(txt or "")
    if not m:
        return ""
    name = m.group(2).lower()
    month = next((n for prefix, n in _FR_MONTHS if name.startswith(prefix)), 0)
    try:
        return datetime(int(m.group(3)), month, int(m.group(1)), tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return ""


def _page_changed(site: str) -> RuntimeError:
    """Erreur visible dans « Sources & IMAP » : mieux qu'une source qui ne remonte plus rien sans rien dire."""
    return RuntimeError(f"{site} : aucune annonce trouvée dans la page, sa structure a sans doute changé")


PEPITES_BASE = "https://lespepitestech.com"
# Annonces où une startup cherche quelqu'un pour construire son produit (et non un local, un repreneur ou des abonnés)
PEPITES_NEED_RE = re.compile(
    r"(partenaire technique|associ[ée]e? (technique|cto)|\bcto\b|d[ée]veloppeu(r|se)|prestataire (technique|web|informatique)|agence web|"
    r"(d[ée]velopp|cr[ée]|construi|refon|r[ée]alis)\w*\s+(une?|notre|son|sa|mon|ma|le|la|l')\s*"
    r"(application|appli\b|app\b|site|plateforme|mvp|logiciel|saas|outil)|"
    r"(aide|partenaire) pour (le )?d[ée]veloppement)",
    re.I,
)
# Rubriques sans besoin de développement : vente d'entreprise, bureaux, tours de table
PEPITES_SKIP_CATEGORY_RE = re.compile(r"cession|locaux|lev[ée]e", re.I)


def fetch_pepites_annonces(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Petites annonces des startups françaises (Les Pépites Tech) : celles qui cherchent un partenaire technique.
    La liste est lue une fois par jour ; la page d'une annonce retenue (date, texte complet) une seule fois."""
    limit = int(src.get("limit", 12))
    raw = http_get_page(f"{PEPITES_BASE}/annonces", max_age_hours=float(src.get("min_interval_hours", 20)))
    chunks = raw.split('<a class="an-card"')[1:]
    if not chunks:
        raise _page_changed("Les Pépites Tech")
    need = re.compile(src["include_regex"], re.I) if src.get("include_regex") else PEPITES_NEED_RE
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for ch in chunks:
        ch = ch.split("</a>", 1)[0]
        href = re.search(r'href="(/opportunites/([^"/?#]+))"', ch)
        title = re.search(r"<h3>(.*?)</h3>", ch, re.S)
        if not href or not title or href.group(2) in seen:
            continue
        seen.add(href.group(2))

        def part(pattern: str, ch: str = ch) -> str:
            m = re.search(pattern, ch, re.S)
            return clean_html(m.group(1), limit=160) if m else ""

        category = part(r'class="an-tag-cat"[^>]*>(.*?)</span>')
        excerpt = part(r"</h3>\s*<p>(.*?)</p>")
        title_txt = clean_html(title.group(1), limit=200)
        if PEPITES_SKIP_CATEGORY_RE.search(category) or not need.search(f"{title_txt}\n{excerpt}"):
            continue
        sector = part(r'class="an-tag-sect"[^>]*>(.*?)</span>')
        place = part(r'class="an-loc"[^>]*>(.*?)</span>')
        budget = part(r'class="an-price">(.*?)</div>')
        if re.search(r"d[ée]finir|^n\.?c\.?$|non pr[ée]cis", budget, re.I):
            budget = ""  # « À définir » n'est pas un budget : l'écrire ferait croire à une annonce chiffrée
        url = PEPITES_BASE + href.group(1)
        published, desc, site = "", excerpt, ""
        try:
            page = http_get_page(url, max_age_hours=24 * 14, timeout=20)
            d = re.search(r'article:published_time"\s+content="([^"]+)"', page)
            published = parse_dt_iso(d.group(1)) if d else ""
            full = re.search(r'class="an-dcard an-desc">\s*<h2>.*?</h2>(.*?)</div>', page, re.S)
            if full:
                desc = full.group(1)
            s = re.search(r'class="an-sortant" href="([^"]+)"', page)
            site = html.unescape(s.group(1)) if s else ""
        except Exception as e:  # la liste suffit si la page d'une annonce ne répond pas
            log.debug("Les Pépites Tech %s : %s", href.group(2), e)
        body = (
            f"Rubrique : {category or 'Non précisée'}\n"
            f"Secteur : {sector or 'Non précisé'}\n"
            f"Lieu : {place or 'Non précisé'}\n"
            + (f"Budget annoncé : {budget}\n" if budget else "")
            + (f"Site : {site}\n" if site else "")
            + f"\n{desc}"
        )
        items.append(
            build_lead(
                src,
                external_key=href.group(2),
                url=url,
                title=title_txt,
                body=body,
                published_at=published,
                tags=["Les Pépites Tech", category, place],
                meta={"budget": budget, "site": site},
            )
        )
        if len(items) >= limit:
            break
    return items


FREPUBLIK_URL = "https://www.freelancerepublik.com/freelance"
REMOTE_PLACE_RE = re.compile(r"t[ée]l[ée]travail|remote|distance", re.I)


def fetch_freelancerepublik(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Missions freelance de FreelanceRepublik : métiers du développement web, en télétravail par défaut
    (presque tout le reste est en présence partielle chez le client, en France)."""
    limit = int(src.get("limit", 15))
    remote_only = bool(src.get("remote_only", True))
    raw = http_get_page(FREPUBLIK_URL, max_age_hours=float(src.get("min_interval_hours", 20)))
    cards = re.findall(r'<a href="(/missions/([^"/?#]+))" class="jobboard-card[^"]*">(.*?)</a>', raw, re.S)
    if not cards:
        raise _page_changed("FreelanceRepublik")
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path, slug, ch in cards:
        if slug in seen:
            continue
        seen.add(slug)

        def tag(name: str, ch: str = ch) -> str:
            m = re.search(rf'data-jb="{name}"[^>]*>(.*?)</div>', ch, re.S)
            return clean_html(m.group(1), limit=80) if m else ""

        title = re.search(r'class="jobboard-card-title">(.*?)</h3>', ch, re.S)
        if not title:
            continue
        title_txt = clean_html(title.group(1), limit=200)
        mode, place = tag("lieu"), tag("localisation")
        if remote_only and not REMOTE_PLACE_RE.search(mode):
            continue
        excerpt = re.search(r'class="jobboard-card-excerpt">(.*?)</p>', ch, re.S)
        excerpt_txt = clean_html(excerpt.group(1), limit=600) if excerpt else ""
        if not (WEB_DEV_ROLE_RE.search(title_txt) or WEB_STRICT_RE.search(f"{title_txt}\n{excerpt_txt}")):
            continue
        body = (
            f"Mode de travail : {mode or 'Non précisé'}\n"
            f"Lieu : {place or 'Non précisé'}\n"
            f"Rythme : {tag('contrat') or 'Non précisé'}\n\n{excerpt_txt}"
        )
        items.append(
            build_lead(
                src,
                external_key=slug,
                url="https://www.freelancerepublik.com" + path,
                title=title_txt,
                body=body,
                published_at=_fr_absolute_date(tag("date")),
                tags=["FreelanceRepublik", mode, place],
            )
        )
        if len(items) >= limit:
            break
    return items


NOVENTA_NOVE_BASE = "https://www.99freelas.com.br"
_99_CARD_RE = re.compile(r'<li class="[^"]*result-item[^"]*"\s+data-id="(\d+)"(.*?)</li>', re.S)


def fetch_99freelas(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Projets de 99Freelas (Brésil), lus dans la liste publique d'une catégorie, page par page
    (10 projets par page). Un projet « exclusivo » n'est ouvert qu'aux comptes payants pendant
    ses premières heures : c'est indiqué dans le texte."""
    limit = int(src.get("limit", 30))
    pages = max(1, int(src.get("pages", 3)))
    category = str(src.get("category") or "web-mobile-e-software")
    max_age = float(src.get("min_interval_hours", 3))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(1, pages + 1):
        url = f"{NOVENTA_NOVE_BASE}/projects?categoria={urllib.parse.quote(category)}"
        if page > 1:
            url += f"&page={page}"
        raw = http_get_page(url, max_age_hours=max_age)
        cards = _99_CARD_RE.findall(raw)
        if not cards:
            if page == 1:
                raise _page_changed("99Freelas")
            break
        for pid, ch in cards:
            if pid in seen:
                continue
            seen.add(pid)
            link = re.search(r'<h1 class="title">.*?<a href="([^"]+)"[^>]*>(.*?)</a>', ch, re.S)
            if not link:
                continue
            path = link.group(1).split("?", 1)[0]
            title_txt = clean_html(link.group(2), limit=200)
            info = re.search(r'<p class="item-text information">(.*?)Publicado', ch, re.S)
            info_parts = [p.strip() for p in clean_html(info.group(1), limit=200).split("|") if p.strip()] if info else []
            published = ""
            ts = re.search(r'class="datetime" cp-datetime="(\d+)"', ch)
            if ts:
                published = datetime.fromtimestamp(int(ts.group(1)) / 1000, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            proposals = re.search(r"Propostas:\s*<b>(\d+)</b>", ch)
            desc = re.search(r'data-content="([^"]*)"', ch, re.S)
            desc_txt = clean_html(desc.group(1), limit=2000) if desc else ""
            exclusive = "flat_project_exclusive" in ch
            body = (
                f"Catégorie : {info_parts[0] if info_parts else 'Non précisée'}\n"
                f"Niveau demandé : {info_parts[1] if len(info_parts) > 1 else 'Non précisé'}\n"
                f"Propositions déjà reçues : {proposals.group(1) if proposals else '?'}\n"
                + ("Projet exclusif : réservé aux comptes payants pendant ses premières heures.\n" if exclusive else "")
                + f"\n{desc_txt}"
            )
            items.append(
                build_lead(
                    src,
                    external_key=pid,
                    url=NOVENTA_NOVE_BASE + path,
                    title=title_txt,
                    body=body,
                    published_at=published,
                    tags=["99Freelas"] + info_parts[:1],
                )
            )
            if len(items) >= limit:
                return items
    return items


COLLECTIVE_BASE = "https://www.collective.work"
_COLLECTIVE_WORK_LABELS = {"REMOTE": "Télétravail", "HYBRID": "Hybride", "ON_SITE": "Sur site"}


def fetch_collective(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Offres de Collective.work, lues dans les données que la page embarque : missions freelance de
    développement web, en télétravail par défaut."""
    limit = int(src.get("limit", 15))
    pages = int(src.get("pages", 2))
    lang = src.get("lang", "fr")
    remote_only = bool(src.get("remote_only", True))
    freelance_only = bool(src.get("freelance_only", True))
    projects: list[dict[str, Any]] = []
    for page in range(1, pages + 1):
        url = f"{COLLECTIVE_BASE}/jobs/{lang}" + (f"?page={page}" if page > 1 else "")
        raw = http_get_page(url, max_age_hours=float(src.get("min_interval_hours", 20)))
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', raw, re.S)
        found: list[dict[str, Any]] = []
        if m:
            try:
                queries = json.loads(m.group(1))["props"]["pageProps"]["dehydratedState"]["queries"]
            except (ValueError, KeyError, TypeError):
                queries = []
            for q in queries:
                try:
                    listing = q["state"]["data"]["results"]["projects"]
                except (KeyError, TypeError):
                    continue
                if isinstance(listing, list):
                    found = [p for p in listing if isinstance(p, dict)]
                    break
        if not found:
            if page == 1:
                raise _page_changed("Collective.work")
            break
        projects.extend(found)
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for p in projects:
        slug = str(p.get("slug") or "")
        if not slug or slug in seen:
            continue
        seen.add(slug)
        contracts = [str(c) for c in (p.get("contractTypes") or [])]
        work = [str(w) for w in (p.get("workPreferences") or [])]
        if freelance_only and "FREELANCE" not in contracts:
            continue
        if remote_only and "REMOTE" not in work:
            continue
        title = str(p.get("name") or "")
        desc = str(p.get("description") or "")
        if not (WEB_DEV_ROLE_RE.search(title) or WEB_STRICT_RE.search(f"{title}\n{clean_html(desc, limit=600)}")):
            continue
        company = str((p.get("company") or {}).get("name") or "")
        place = str((p.get("location") or {}).get("fullNameFrench") or (p.get("location") or {}).get("fullNameEnglish") or "")
        budget = str(p.get("budgetBrief") or "")
        body = (
            f"Entreprise : {company or 'Non précisée'}\n"
            f"Mode de travail : {', '.join(_COLLECTIVE_WORK_LABELS.get(w, w) for w in work) or 'Non précisé'}\n"
            f"Lieu : {place or 'Non précisé'}\n"
            + (f"Budget ou TJM indiqué : {budget}\n" if budget else "")
            + f"\n{desc}"
        )
        items.append(
            build_lead(
                src,
                external_key=slug,
                url=f"{COLLECTIVE_BASE}/jobs/{p.get('language') or lang}/{slug}",
                title=title,
                body=body,
                author=company,
                published_at=parse_dt_iso(p.get("publishedAt")) if p.get("publishedAt") else "",
                tags=["Collective.work", company, place],
                meta={"budget": budget},
            )
        )
        if len(items) >= limit:
            break
    return items


# --------------------------------------------------------------------------- Pages de recherche d'offres d'emploi
# Chaque source liste ses recherches dans "searches" : la partie après « ? » de l'URL de recherche du site,
# telle qu'on la copie depuis le navigateur. Seule la première page de chaque recherche est lue.


def _rel_date(txt: str) -> str:
    """Date relative FR / ES / PT (« il y a 3 jours », « Hace 5 días », « Ayer », « hoje ») → ISO approximative."""
    t = html.unescape(txt or "").strip().lower()
    now = datetime.now(timezone.utc)
    if re.search(r"aujourd|\bhoy\b|\bhoje\b|à l'instant", t):
        return now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if re.search(r"\bhier\b|\bayer\b|\bontem\b", t):
        return (now - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    if re.search(r"plus de|más de|mais de", t):
        return (now - timedelta(days=31)).strftime("%Y-%m-%dT%H:%M:%SZ")
    m = re.search(r"(\d+)\s*(minut|heure|hora|jour|d[ií]a|semaine|semana|mois|mes)", t)
    if not m:
        return ""
    unit = m.group(2)
    secs = 60 if unit.startswith("minut") else 3600 if unit in ("heure", "hora") else 7 * 86400 if unit.startswith("sem") else 30 * 86400 if unit in ("mois", "mes") else 86400
    return (now - timedelta(seconds=int(m.group(1)) * secs)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _searches(src: dict[str, Any], default: list[str]) -> list[str]:
    return [s.lstrip("?") for s in (src.get("searches") or default) if s]


def _skip_contract(src: dict[str, Any], contract: str) -> bool:
    """Types de contrat écartés par la source (alternance, stage…), comparés sans tenir compte de la casse."""
    c = (contract or "").lower()
    return any(x.lower() in c for x in src.get("exclude_contracts") or [])


FRANCETRAVAIL_BASE = "https://candidat.francetravail.fr"


def fetch_francetravail(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Offres de France Travail (première page de chaque recherche, 20 offres). Les résultats contiennent aussi
    les offres des sites partenaires (Indeed, Hellowork, DirectEmploi…), dont l'origine est indiquée."""
    limit = int(src.get("limit", 40))
    max_age = float(src.get("min_interval_hours", 6))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for qs in _searches(src, ["motsCles=wordpress&tri=1"]):
        raw = http_get_page(f"{FRANCETRAVAIL_BASE}/offres/recherche?{qs}", max_age_hours=max_age)
        cards = re.findall(r'<li data-id-offre="([^"]+)" class="result">(.*?)</li>', raw, re.S)
        if not cards:
            if "aucune offre" in raw.lower() or "0 offre" in raw.lower():
                continue
            raise _page_changed("France Travail")
        for oid, ch in cards:
            if oid in seen:
                continue
            seen.add(oid)
            title = re.search(r'<span class="media-heading-title">(.*?)</span>', ch, re.S)
            if not title:
                continue
            # « ENTREPRISE - <span>69 - Lieu</span> », séparés par des espaces insécables
            sub = re.search(r'<p translate="no" class="subtext">(.*?)<span>(.*?)</span>', ch, re.S)
            company = re.sub(r"[\s\xa0-]+$", "", clean_html(sub.group(1), limit=150).replace("\xa0", " ")) if sub else ""
            place = clean_html(sub.group(2), limit=100) if sub else ""
            contract = re.search(r'<p class="contrat visible-xs">(.*?)</p>', ch, re.S)
            contract_txt = WS_RE.sub(" ", clean_html(contract.group(1), limit=80).replace("\xa0", " ")).strip() if contract else ""
            if _skip_contract(src, contract_txt):
                continue
            desc = re.search(r'<p class="description">(.*?)</p>', ch, re.S)
            origin = re.search(r'alt="Origine de l\'offre : ([^"]+)"', ch)
            origin_txt = html.unescape(origin.group(1)).strip() if origin else "France Travail"
            date = re.search(r'<p class="date">(.*?)</p>', ch, re.S)
            body = (
                f"Entreprise : {company.strip() or 'Non précisée'}\nLieu : {place.strip() or 'Non précisé'}\n"
                f"Contrat : {contract_txt or 'Non précisé'}\nPubliée sur : {origin_txt}\n\n"
                + (clean_html(desc.group(1), limit=1500) if desc else "")
            )
            items.append(
                build_lead(
                    src,
                    external_key=oid,
                    url=f"{FRANCETRAVAIL_BASE}/offres/recherche/detail/{oid}",
                    title=clean_html(title.group(1), limit=200),
                    body=body,
                    author=company.strip(),
                    published_at=_rel_date(clean_html(date.group(1), limit=60)) if date else "",
                    tags=["France Travail", origin_txt, contract_txt.split(" - ")[0], place.strip()],
                )
            )
            if len(items) >= limit:
                return items
    return items


HELLOWORK_BASE = "https://www.hellowork.com"


def fetch_hellowork(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Offres Hellowork : première page (une trentaine d'offres) de chaque recherche."""
    limit = int(src.get("limit", 40))
    max_age = float(src.get("min_interval_hours", 6))
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for qs in _searches(src, ["k=wordpress&d=w"]):
        raw = http_get_page(f"{HELLOWORK_BASE}/fr-fr/emploi/recherche.html?{qs}", max_age_hours=max_age)
        cards = re.findall(r'<li data-id-storage-target="item"[^>]*data-id-storage-item-id="(\d+)"(.*?)</li>', raw, re.S)
        if not cards:
            if 'data-cy="serpCard"' not in raw and "aucune offre" in raw.lower():
                continue
            raise _page_changed("Hellowork")
        for oid, ch in cards:
            if oid in seen:
                continue
            seen.add(oid)
            link = re.search(r'href="(/fr-fr/emplois/\d+\.html)"[^>]*data-cy="offerTitle"\s+aria-label="([^"]*)"', ch, re.S)
            title = re.search(r'<input type="hidden" name="title" value="([^"]*)"', ch)
            if not link or not title:
                continue
            company = re.search(r'<input type="hidden" name="company" value="([^"]*)"', ch)
            company_txt = html.unescape(company.group(1)).strip() if company else ""

            def tag(cy: str, ch: str = ch) -> str:
                m = re.search(rf'data-cy="{cy}"\s*>(.*?)</div>', ch, re.S)
                return clean_html(m.group(1), limit=80) if m else ""

            contract = tag("contractCard")
            if _skip_contract(src, contract):
                continue
            date = re.search(r'<div class="typo-s text-grey-500[^"]*">(.*?)</div>', ch, re.S)
            # Le libellé du lien résume l'offre : lieu, contrat, salaire, temps de travail, télétravail
            summary = html.unescape(link.group(2)).replace("Voir offre de ", "", 1)
            items.append(
                build_lead(
                    src,
                    external_key=oid,
                    url=HELLOWORK_BASE + link.group(1),
                    title=html.unescape(title.group(1)),
                    body=f"{summary}\n\nEntreprise : {company_txt or 'Non précisée'}\nContrat : {contract or 'Non précisé'}",
                    author=company_txt,
                    published_at=_rel_date(clean_html(date.group(1), limit=40)) if date else "",
                    tags=["Hellowork", contract, tag("localisationCard"), tag("contractTag")],
                )
            )
            if len(items) >= limit:
                return items
    return items


COMPUTRABAJO_BASE = "https://cl.computrabajo.com"


def fetch_computrabajo(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Offres Computrabajo (Chili par défaut, `base_url` pour un autre pays) : première page de chaque recherche,
    gardées si le titre est un métier du web (`title_regex`, sinon DEV_TITLE_RE) : le moteur du site renvoie
    aussi des métiers sans rapport (agent de sécurité, électronicien…)."""
    base = (src.get("base_url") or COMPUTRABAJO_BASE).rstrip("/")
    limit = int(src.get("limit", 40))
    max_age = float(src.get("min_interval_hours", 6))
    title_rx = re.compile(src["title_regex"], re.I) if src.get("title_regex") else DEV_TITLE_RE
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for path in src.get("searches") or ["trabajo-de-desarrollador-web?pubdate=7"]:
        raw = http_get_page(f"{base}/{path.lstrip('/')}", max_age_hours=max_age)
        cards = re.findall(r"<article class=\"box_offer[^\"]*\" data-id='([0-9A-F]+)'(.*?)</article>", raw, re.S)
        if not cards:
            if "box_offer" not in raw and re.search(r"no (hay|hemos encontrado|se encontraron)", raw, re.I):
                continue
            raise _page_changed("Computrabajo")
        for oid, ch in cards:
            if oid in seen:
                continue
            seen.add(oid)
            link = re.search(r'<a class="js-o-link[^"]*" href="([^"#]+)[^"]*">(.*?)</a>', ch, re.S)
            if not link:
                continue
            title = clean_html(link.group(2), limit=200)
            if title_rx and not title_rx.search(title):
                continue
            company = re.search(r"offer-grid-article-company-url>(.*?)</a>", ch, re.S)
            company_txt = clean_html(company.group(1), limit=100) if company else ""
            place = re.search(r'<p class="fs16 fc_base mt5">\s*<span class="mr10">(.*?)</span>', ch, re.S)
            place_txt = clean_html(place.group(1), limit=100) if place else ""
            salary = re.search(r'<span class="icon i_salary"></span>(.*?)</span>', ch, re.S)
            salary_txt = clean_html(salary.group(1), limit=80) if salary else ""
            date = re.search(r'<p class="fs13 fc_aux mt15">(.*?)</p>', ch, re.S)
            items.append(
                build_lead(
                    src,
                    external_key=oid,
                    url=base + link.group(1),
                    title=title,
                    body=(
                        f"Empresa : {company_txt or 'No indicada'}\nLugar : {place_txt or 'No indicado'}\n"
                        + (f"Sueldo : {salary_txt}\n" if salary_txt else "")
                    ),
                    author=company_txt,
                    published_at=_rel_date(clean_html(date.group(1), limit=40)) if date else "",
                    tags=["Computrabajo", place_txt.split(",")[-1].strip(), salary_txt],
                )
            )
            if len(items) >= limit:
                return items
    return items


PROGRAMATHOR_BASE = "https://programathor.com.br"


def fetch_programathor(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Dernières offres de ProgramaThor (Brésil). Le site ignore la recherche par mot-clé : on lit les premières
    pages de la liste et on garde les offres dont le titre, les technologies ou le contrat correspondent à `match_regex`."""
    limit = int(src.get("limit", 30))
    pages = max(1, int(src.get("pages", 2)))
    max_age = float(src.get("min_interval_hours", 6))
    match_rx = re.compile(src["match_regex"], re.I) if src.get("match_regex") else None
    items: list[dict[str, Any]] = []
    seen: set[str] = set()
    for page in range(1, pages + 1):
        raw = http_get_page(f"{PROGRAMATHOR_BASE}/jobs" + (f"?page={page}" if page > 1 else ""), max_age_hours=max_age)
        cards = re.findall(r'<a href="/jobs/(\d+)-([^"]*)">(.*?)</a>', raw, re.S)
        if not cards:
            if page == 1:
                raise _page_changed("ProgramaThor")
            break
        for jid, slug, ch in cards:
            title = re.search(r'<h3 class="text-24[^"]*">(.*?)</h3>', ch, re.S)
            if jid in seen or not title:
                continue
            seen.add(jid)
            title_txt = clean_html(title.group(1), limit=200)
            facts = [clean_html(x, limit=80) for x in re.findall(r"<span><i class='[^']*'></i>(.*?)</span>", ch, re.S)]
            techs = [clean_html(x, limit=40) for x in re.findall(r"<span class='tag-list[^']*'>(.*?)</span>", ch, re.S)]
            external = "VAGA EXTERNA" in ch
            if match_rx and not match_rx.search(" ".join([title_txt, *facts, *techs])):
                continue
            labels = ["Entreprise", "Lieu", "Taille", "Salaire", "Niveau", "Contrat"]
            # L'ordre des informations est fixe, mais le salaire manque souvent : on repère chacune par son icône
            icons = re.findall(r"<span><i class='([^']*)'></i>", ch)
            by_icon = {"briefcase": "Entreprise", "map-marker": "Lieu", "building": "Taille", "money": "Salaire", "chart-bar": "Niveau", "file-alt": "Contrat"}
            lines = []
            for icon, val in zip(icons, facts):
                label = next((v for k, v in by_icon.items() if k in icon), "")
                if label in labels:
                    lines.append(f"{label} : {val}")
            body = "\n".join(lines) + (f"\nTechnologies : {', '.join(techs)}" if techs else "") + (
                "\nCandidature sur une plateforme externe." if external else ""
            )
            items.append(
                build_lead(
                    src,
                    external_key=jid,
                    url=f"{PROGRAMATHOR_BASE}/jobs/{jid}-{slug}",
                    title=title_txt,
                    body=body,
                    author=facts[0] if facts else "",
                    tags=["ProgramaThor", *techs[:4]],
                )
            )
            if len(items) >= limit:
                return items
    return items


ARC_BASE = "https://arc.dev"
ARC_NEXT_DATA_RE = re.compile(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', re.S)


def fetch_arc(src: dict[str, Any]) -> list[dict[str, Any]]:
    """Missions freelance « Arc Exclusive » d'Arc.dev. La page publique les embarque toutes (une trentaine, sans
    pagination) en JSON dans __NEXT_DATA__. On écarte les missions réservées à des pays où le freelance ne vit pas
    (`countries`) et les métiers hors développement (`roles`)."""
    raw = http_get_page(src.get("url") or f"{ARC_BASE}/remote-jobs?jobTypes=freelance", max_age_hours=float(src.get("min_interval_hours", 6)))
    m = ARC_NEXT_DATA_RE.search(raw)
    try:
        jobs = json.loads(m.group(1))["props"]["pageProps"]["arcJobs"] if m else None
    except (ValueError, KeyError, TypeError):
        jobs = None
    if not jobs:
        raise _page_changed("Arc.dev")
    countries = {c.upper() for c in src.get("countries", ["CL", "BR"])}
    roles = set(src.get("roles", ["engineering", "marketing"]))
    items: list[dict[str, Any]] = []
    for j in jobs[: int(src.get("limit", 40))]:
        key, slug, title = j.get("randomKey"), j.get("urlString"), j.get("title") or ""
        if not key or not slug or not title:
            continue
        required = j.get("requiredCountries") or []
        if required and countries and not countries & set(required):
            continue
        if roles and j.get("jobRole") not in roles:
            continue
        skills = [c.get("name", "") for c in j.get("categories") or [] if c.get("name")]
        lo, hi = j.get("minHourlyRate"), j.get("maxHourlyRate")
        lines = [f"Mission freelance (contrat) Arc.dev, niveau {j.get('experienceLevel') or '?'}."]
        if lo or hi:
            lines.append(f"Taux : {lo or '?'}–{hi or '?'} USD/h")
        open_to = [c for c in sorted(countries) if c in required]
        lines.append("Pays : " + (f"{len(required)} pays, dont {', '.join(open_to)}" if required else "monde entier"))
        tz = j.get("timeZone")
        if tz and tz != "no-preference":
            lines.append(f"Fuseau : {tz}" + (f", {j['overlapHours']} h de chevauchement" if j.get("overlapHours") else ""))
        if skills:
            lines.append("Technologies : " + ", ".join(skills))
        posted = j.get("postedAt")
        items.append(
            build_lead(
                src,
                external_key=key,
                url=f"{ARC_BASE}/remote-jobs/details/{slug}-{key}",
                title=title,
                body="\n".join(lines),
                author="Arc Exclusive",
                published_at=datetime.fromtimestamp(posted, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if posted else "",
                tags=["Arc.dev", *skills[:5]],
                meta={"min_rate_usd_h": lo, "max_rate_usd_h": hi, "countries": required},
            )
        )
    return items


FETCHERS = {
    "discourse": fetch_discourse,
    "hn_whoishiring": fetch_hn_whoishiring,
    "hn_search": fetch_hn_search,
    "getonbrd": fetch_getonbrd,
    "remotive": fetch_remotive,
    "jobicy": fetch_jobicy,
    "himalayas": fetch_himalayas,
    "arbeitnow": fetch_arbeitnow,
    "tabnews": fetch_tabnews,
    "boamp": fetch_boamp,
    "approch": fetch_approch,
    "404works": fetch_404works,
    "pepites_annonces": fetch_pepites_annonces,
    "freelancerepublik": fetch_freelancerepublik,
    "99freelas": fetch_99freelas,
    "collective": fetch_collective,
    "francetravail": fetch_francetravail,
    "hellowork": fetch_hellowork,
    "computrabajo": fetch_computrabajo,
    "programathor": fetch_programathor,
    "arc": fetch_arc,
    "simap": fetch_simap,
    "atexo": fetch_atexo,
    "ted": fetch_ted,
    "bosa": fetch_bosa,
    "seao": fetch_seao,
    "journal_monaco": fetch_journal_monaco,
    "upu": fetch_upu,
    "eitfood": fetch_eitfood,
    "ungm": fetch_ungm,
    "eitrawmaterials": fetch_eitrawmaterials,
    "eiturbanmobility": fetch_eiturbanmobility,
    "mercatorocean": fetch_mercatorocean,
    "iucn": fetch_iucn,
    "swissdevjobs": fetch_swissdevjobs,
    "mercadopublico": fetch_mercadopublico,
    "github_bounties": fetch_github_bounties,
    "github_issues": fetch_github_issues,
    "freework": fetch_freework,
    "workana": fetch_workana,
    "jobsch": fetch_jobsch,
    "adzuna": fetch_adzuna,
    "reddit": fetch_reddit,
    "rss": fetch_rss,
}


def apply_source_filters(src: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Filtres communs à toutes les sources : ancienneté maximale et titres à exclure."""
    max_age = src.get("max_age_days")
    if max_age:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=int(max_age))).strftime("%Y-%m-%dT%H:%M:%S")
        items = [it for it in items if (it.get("published_at") or "9999") >= cutoff]
    if src.get("exclude_regex"):
        rx = re.compile(src["exclude_regex"], re.I)
        items = [it for it in items if not rx.search(it.get("title") or "")]
    # Même annonce publiée plusieurs fois (reposts « -- 2 », offres identiques d'une même entreprise) :
    # même titre ET même début de texte, pour garder deux projets différents au titre générique.
    seen: set[tuple[str, str]] = set()
    unique: list[dict[str, Any]] = []
    for it in items:
        title = re.sub(r"\s*--\s*\d+\s*$", "", (it.get("title") or "").strip().lower())
        key = (re.sub(r"\s+", " ", title), re.sub(r"\s+", " ", (it.get("body") or "").lower())[:150])
        if key[0] and key in seen:
            continue
        seen.add(key)
        unique.append(it)
    return unique


def run_single_source(src: dict[str, Any], db: LeadDB, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    sid = src["id"]
    sname = src.get("name", sid)
    stype = src.get("type", "rss")
    fetcher = FETCHERS.get(stype)
    if fetcher is None:
        err = f"Type de source inconnu : {stype}"
        db.record_source_run(sid, sname, stype, "error", 0, 0, err)
        return {"source_id": sid, "name": sname, "status": "error", "fetched": 0, "new": 0, "error": err}

    try:
        items = apply_source_filters(src, fetcher(src, cfg) if stype == "reddit" else fetcher(src))
        fetched, new_count = db.upsert_leads(items)
        db.record_source_run(sid, sname, stype, "ok", fetched, new_count, "")
        log.info("Source %s : %d récupérés, %d nouveaux", sid, fetched, new_count)
        return {"source_id": sid, "name": sname, "status": "ok", "fetched": fetched, "new": new_count, "error": ""}
    except Exception as e:
        err = short_error(e)
        db.record_source_run(sid, sname, stype, "error", 0, 0, err)
        log.warning("Erreur source %s : %s", sid, err)
        return {"source_id": sid, "name": sname, "status": "error", "fetched": 0, "new": 0, "error": err}


def collect_all_sources(cfg: dict[str, Any], db: LeadDB, source_ids: list[str] | None = None) -> dict[str, Any]:
    sources = [s for s in cfg.get("sources", []) if s.get("enabled", True)]
    if source_ids:
        wanted = set(source_ids)
        sources = [s for s in cfg.get("sources", []) if s.get("id") in wanted]

    reddit_sources = [s for s in sources if s.get("type") == "reddit"]
    other_sources = [s for s in sources if s.get("type") != "reddit"]

    results: list[dict[str, Any]] = []

    def run_reddit_batch() -> list[dict[str, Any]]:
        out = []
        for idx, s in enumerate(reddit_sources):
            if idx > 0:
                time.sleep(0.8)
            out.append(run_single_source(s, db, cfg))
        return out

    with cf.ThreadPoolExecutor(max_workers=6) as pool:
        futs = [pool.submit(run_single_source, s, db, cfg) for s in other_sources]
        reddit_fut = pool.submit(run_reddit_batch) if reddit_sources else None
        for f in cf.as_completed(futs):
            results.append(f.result())
        if reddit_fut is not None:
            results.extend(reddit_fut.result())

    imap_cfg = cfg.get("imap") or {}
    if (imap_cfg.get("enabled") and not source_ids) or (source_ids and "imap-alerts" in source_ids):
        from .imap_ingestor import fetch_imap_alerts
        results.append(fetch_imap_alerts(imap_cfg, db))

    max_age = int(cfg.get("max_age_days", 21))
    pruned = db.prune_old(max_age_days=max(max_age, 14))

    total_fetched = sum(r["fetched"] for r in results)
    total_new = sum(r["new"] for r in results)
    ok_count = sum(1 for r in results if r["status"] == "ok")
    err_count = sum(1 for r in results if r["status"] != "ok")

    return {
        "at": utcnow_iso(),
        "sources_ok": ok_count,
        "sources_error": err_count,
        "total_fetched": total_fetched,
        "total_new": total_new,
        "pruned": pruned,
        "details": sorted(results, key=lambda r: (r["status"] != "ok", -r["new"], r["name"])),
    }
