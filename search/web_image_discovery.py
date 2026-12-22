"""
search/web_image_discovery.py — Contextual web image & page-lead discovery
powered by ScannUs's configured search engines (Tavily ``include_images=True``,
Exa ``image`` field, Brave Image Search, DuckDuckGo SERP, and FindingsHub).

Produces normalized candidate dicts ``{title, link, image_url, thumbnail_url,
description, engine}`` ready for local biometric verification by
:mod:`analysis.vision.web_search`.
"""

from __future__ import annotations

import os
from urllib.parse import urlparse

import requests

from core.logging_setup import get_logger
from search.engines import is_temporarily_blocked, mark_temporarily_blocked
from search.engines.api_query import split_site_filters

_log = get_logger(__name__)

_TIMEOUT = 15
_UA = "Mozilla/5.0 (compatible; ScannUs/0.2; +OSINT-visual-discovery)"


def tavily_image_search(
    query: str,
    *,
    api_key: str | None = None,
    max_results: int = 12,
) -> list[dict]:
    """
    Query Tavily with ``include_images=True`` so a single API call returns
    both direct image URLs and candidate web pages for downstream HTML image
    extraction and local biometric verification.
    """
    key = api_key or os.getenv("TAVILY_API_KEY")
    if not key or not (query or "").strip():
        return []

    text, included, excluded = split_site_filters(query)
    payload: dict = {
        "query":                      text,
        "search_depth":               "basic",
        "max_results":                max(1, min(20, int(max_results))),
        "include_images":             True,
        "include_image_descriptions": True,
    }
    if included:
        payload["include_domains"] = included
    if excluded:
        payload["exclude_domains"] = excluded

    try:
        resp = requests.post(
            "https://api.tavily.com/search",
            headers={"Authorization": f"Bearer {key}", "User-Agent": _UA},
            json=payload,
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json() or {}
    except Exception as exc:
        _log.debug("Tavily image discovery failed: %s", exc)
        return []

    out: list[dict] = []
    seen: set[str] = set()

    for img in data.get("images") or []:
        if isinstance(img, str):
            img_url, desc = img.strip(), ""
        elif isinstance(img, dict):
            img_url = str(img.get("url") or "").strip()
            desc = str(img.get("description") or "").strip()
        else:
            continue
        if not img_url.startswith(("http://", "https://")) or img_url in seen:
            continue
        seen.add(img_url)
        out.append({
            "title":         desc[:100] or urlparse(img_url).netloc or "Tavily image",
            "link":          img_url,
            "image_url":     img_url,
            "thumbnail_url": img_url,
            "description":   f"[Tavily image] {desc[:120]}".strip(),
            "engine":        "tavily_images",
        })

    for res in data.get("results") or []:
        url = str(res.get("url") or "").strip()
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        out.append({
            "title":         str(res.get("title") or url),
            "link":          url,
            "image_url":     "",
            "thumbnail_url": "",
            "description":   f"[Tavily page] {str(res.get('content') or '')[:120]}".strip(),
            "engine":        "tavily_pages",
        })
    return out


def exa_image_search(
    query: str,
    *,
    api_key: str | None = None,
    max_results: int = 12,
) -> list[dict]:
    """Query Exa ``/search`` and harvest both page URLs and direct ``image`` fields."""
    key = api_key or os.getenv("EXA_API_KEY")
    if not key or not (query or "").strip():
        return []

    text, included, excluded = split_site_filters(query)
    payload: dict = {
        "query":      text,
        "type":       "auto",
        "numResults": max(1, min(25, int(max_results))),
    }
    if included:
        payload["includeDomains"] = included
    if excluded:
        payload["excludeDomains"] = excluded

    try:
        resp = requests.post(
            "https://api.exa.ai/search",
            headers={"x-api-key": key, "User-Agent": _UA},
            json=payload,
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json() or {}
    except Exception as exc:
        _log.debug("Exa image discovery failed: %s", exc)
        return []

    out: list[dict] = []
    seen: set[str] = set()
    for res in data.get("results") or []:
        url = str(res.get("url") or "").strip()
        img = str(res.get("image") or "").strip()
        if not url.startswith(("http://", "https://")) or url in seen:
            continue
        seen.add(url)
        out.append({
            "title":         str(res.get("title") or url),
            "link":          url,
            "image_url":     img if img.startswith(("http://", "https://")) else "",
            "thumbnail_url": img if img.startswith(("http://", "https://")) else "",
            "description":   f"[Exa] {urlparse(url).netloc}",
            "engine":        "exa",
        })
    return out


def brave_image_search(
    query: str,
    *,
    api_key: str | None = None,
    count: int = 20,
) -> list[dict]:
    """Query Brave Search's dedicated Image Search endpoint."""
    key = api_key or os.getenv("BRAVE_API_KEY")
    if not key or not (query or "").strip():
        return []

    try:
        resp = requests.get(
            "https://api.search.brave.com/res/v1/images/search",
            headers={
                "Accept":               "application/json",
                "X-Subscription-Token": key,
                "User-Agent":           _UA,
            },
            params={"q": query.strip(), "count": max(1, min(50, int(count)))},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        data = resp.json() or {}
    except Exception as exc:
        _log.debug("Brave image discovery failed: %s", exc)
        return []

    out: list[dict] = []
    for item in data.get("results") or []:
        page_url = str(item.get("url") or "").strip()
        img_url = str((item.get("properties") or {}).get("url") or "").strip()
        thumb_url = str((item.get("thumbnail") or {}).get("src") or img_url).strip()
        if not (page_url or img_url):
            continue
        out.append({
            "title":         str(item.get("title") or page_url or img_url),
            "link":          page_url or img_url,
            "image_url":     img_url,
            "thumbnail_url": thumb_url,
            "description":   f"[Brave images] {urlparse(page_url or img_url).netloc}",
            "engine":        "brave_images",
        })
    return out


def ddg_page_search(query: str, *, max_results: int = 12) -> list[dict]:
    """Run DuckDuckGo SERP search on *query* returning page leads for image extraction."""
    if not (query or "").strip() or is_temporarily_blocked("duckduckgo"):
        return []
    try:
        from search.engines.duckduckgosearch import DuckDuckGoSearch, SearchBlockedError
        rows = DuckDuckGoSearch().search(query, pages=1, start_page=1)
    except SearchBlockedError:
        mark_temporarily_blocked("duckduckgo", 300.0)
        return []
    except Exception as exc:
        _log.debug("DuckDuckGo discovery failed: %s", exc)
        return []

    return [
        {
            "title":         r.get("title") or r.get("link") or "",
            "link":          r["link"],
            "image_url":     "",
            "thumbnail_url": "",
            "description":   f"[DuckDuckGo] {r.get('description', '')[:100]}".strip(),
            "engine":        "duckduckgo",
        }
        for r in (rows or [])[:max_results]
        if r.get("link")
    ]


def candidates_from_findings_hub(hub) -> list[dict]:
    """Convert active ``FindingsHub`` URLs into candidate page leads."""
    if hub is None:
        return []
    return [
        {
            "title":         f.label or f.value,
            "link":          f.value,
            "image_url":     "",
            "thumbnail_url": "",
            "description":   f"[FindingsHub · {f.source or 'session'}]",
            "engine":        "findings_hub",
        }
        for f in hub.of_kind("url")
        if f.value.startswith(("http://", "https://"))
    ]


def discover_hint_image_candidates(
    hint_query: str,
    *,
    engines: list[str] | None = None,
    max_results_per_engine: int = 12,
    hub=None,
) -> tuple[list[dict], list[str]]:
    """
    Gather candidate web pages & images for an OSINT text hint across all
    available configured search engines. Returns ``(candidates, notes)``.
    """
    enabled = set(engines) if engines is not None else {"tavily", "exa", "brave", "duckduckgo"}
    candidates: list[dict] = []
    notes: list[str] = []

    q = (hint_query or "").strip()
    if q:
        if "tavily" in enabled and os.getenv("TAVILY_API_KEY"):
            hits = tavily_image_search(q, max_results=max_results_per_engine)
            candidates.extend(hits)
            notes.append(f"tavily: {len(hits)} candidate(s)")
        if "exa" in enabled and os.getenv("EXA_API_KEY"):
            hits = exa_image_search(q, max_results=max_results_per_engine)
            candidates.extend(hits)
            notes.append(f"exa: {len(hits)} candidate(s)")
        if "brave" in enabled and os.getenv("BRAVE_API_KEY"):
            hits = brave_image_search(q, count=max_results_per_engine)
            candidates.extend(hits)
            notes.append(f"brave_images: {len(hits)} candidate(s)")
        if "duckduckgo" in enabled:
            hits = ddg_page_search(q, max_results=max_results_per_engine)
            if hits:
                candidates.extend(hits)
                notes.append(f"duckduckgo: {len(hits)} page(s)")
            elif is_temporarily_blocked("duckduckgo"):
                notes.append("duckduckgo: temporarily blocked (cooldown)")

    if hub is not None:
        hub_hits = candidates_from_findings_hub(hub)
        if hub_hits:
            candidates.extend(hub_hits)
            notes.append(f"findings_hub: {len(hub_hits)} URL(s)")

    return candidates, notes
