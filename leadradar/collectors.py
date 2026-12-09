"""Collecteurs propres et officiels : Discourse, HN Algolia, Get on Brd, TabNews, Remotive, Jobicy, Himalayas, Arbeitnow, Reddit, RSS."""
from __future__ import annotations

import base64
import concurrent.futures as cf
import email.utils
import gzip
import html
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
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
    return utcnow_iso()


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
    )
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
    stories_url = f"https://hn.algolia.com/api/v1/search_by_date?tags=story,author_whoishiring&query={q}&hitsPerPage=3"
    stories = http_get_json(stories_url, timeout=20).get("hits") or []
    if not stories:
        return []

    story = stories[0]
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
            if "SEEKING WORK" in upper_head and "SEEKING FREELANCER" not in upper_head:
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
    url = f"https://www.getonbrd.com/api/v0/categories/{cat}/jobs?per_page={min(50, limit)}&page=1"
    rows = (http_get_json(url, timeout=20) or {}).get("data") or []
    items: list[dict[str, Any]] = []
    for r in rows:
        attr = r.get("attributes") or {}
        if src.get("remote_only", True) and not attr.get("remote"):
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
                tags=["Get on Brd", "Remote", attr.get("category_name") or cat],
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
    url = f"https://himalayas.app/jobs/api?limit={min(50, limit * 2)}"
    jobs = (http_get_json(url, timeout=20) or {}).get("jobs") or []
    items: list[dict[str, Any]] = []
    for j in jobs:
        title = j.get("title") or ""
        cats = " ".join(j.get("categories") or [])
        if not TECH_ROLE_RE.search(f"{title} {cats}"):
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
    where = (
        '(search(objet,"site internet") OR search(objet,"site web") OR search(objet,"application web") '
        'OR search(objet,"plateforme web") OR search(objet,"refonte du site") OR search(objet,"développement web") '
        'OR search(objet,"accessibilité numérique") OR search(objet,"portail web")) AND nature="APPEL_OFFRE"'
    )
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
            cats = [c.attrib.get("term", "") for c in e.findall(f"{ns_atom}category") if c.attrib.get("term")]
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


def fetch_rss(src: dict[str, Any]) -> list[dict[str, Any]]:
    url = src["url"]
    limit = int(src.get("limit", 25))
    kw_filter = src.get("keyword_filter")
    raw = http_get(url, timeout=20)
    entries = _parse_atom_rss_entries(raw)
    items: list[dict[str, Any]] = []
    for e in entries:
        title = e.get("title") or ""
        body = e.get("body") or ""
        if kw_filter == "funding" and not FUNDING_RE.search(f"{title}\n{clean_html(body, limit=600)}"):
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
    "github_bounties": fetch_github_bounties,
    "reddit": fetch_reddit,
    "rss": fetch_rss,
}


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
        items = fetcher(src, cfg) if stype == "reddit" else fetcher(src)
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
