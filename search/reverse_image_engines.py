"""
search/reverse_image_engines.py — Multi-engine reverse image search with
graceful fallbacks.

Tiered fallback order — each engine is independent and silently skipped if
its prerequisite (API key, browser, network) is missing:

  1. TinEye API (HMAC-signed)         — requires TINEYE_PUBLIC_KEY + TINEYE_PRIVATE_KEY
  2. Bing Visual Search (Azure CS)    — requires BING_VISUAL_SEARCH_KEY
  3. Yandex (Selenium scraper)        — requires Firefox + geckodriver
  4. Manual lookup URLs               — always returns; no deps, no auth

The orchestrator (``reverse_image_aggregate``) runs every enabled engine
and returns a flat list of ``{title, link, description, engine}`` entries.
The manual-URL tier guarantees that the user always has *something* to act
on, even when every programmatic engine has failed or is unconfigured.
"""

import hashlib
import hmac
import json as _json
import os
import re
import time
from urllib.parse import parse_qsl, quote, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup

from core.logging_setup import get_logger
from search.engines import is_temporarily_blocked, mark_temporarily_blocked

_log = get_logger(__name__)

_TIMEOUT = 12
_UPLOAD_TIMEOUT = 25
_UA = "Mozilla/5.0 (compatible; ScannUs/1.0; +OSINT-reverse-image)"
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

_YANDEX_CAPTCHA_MARKERS = (
    "/showcaptcha",
    "smartcaptcha",
    "checkboxcaptcha",
    "are you not a robot",
    "confirm that you are not a robot",
)


# ============================================================================
# TinEye API (HMAC-signed REST endpoint), first in the fallback order
# ============================================================================

def tineye_search(image_url: str, public_key: str | None = None,
                  private_key: str | None = None, limit: int = 20) -> list[dict]:
    """
    Query the commercial TinEye REST API.

    Returns an empty list when keys are missing or the request fails — TinEye
    is opt-in and must never block the fallback chain.
    """
    public_key  = public_key  or os.getenv("TINEYE_PUBLIC_KEY")
    private_key = private_key or os.getenv("TINEYE_PRIVATE_KEY")
    if not (public_key and private_key):
        return []

    api_url = "https://api.tineye.com/rest/search/"
    nonce   = f"scannus{int(time.time() * 1000)}"
    date    = str(int(time.time()))
    params  = {
        "image_url": image_url,
        "api_key":   public_key,
        "date":      date,
        "nonce":     nonce,
        "offset":    "0",
        "limit":     str(limit),
        "sort":      "score",
        "order":     "desc",
    }
    sorted_params = "&".join(
        f"{k}={quote(str(v), safe='')}" for k, v in sorted(params.items())
    )
    to_sign = f"{private_key}GETimage/jpeg{date}{nonce}{api_url}{sorted_params}"
    params["api_sig"] = hmac.new(
        private_key.encode(), to_sign.encode(), hashlib.sha256
    ).hexdigest()

    try:
        r = requests.get(api_url, params=params, timeout=_TIMEOUT,
                         headers={"User-Agent": _UA})
        r.raise_for_status()
        data = r.json()
    except Exception:
        return []

    matches = (data.get("results") or {}).get("matches") or []
    out: list[dict] = []
    for m in matches:
        backlinks = m.get("backlinks") or []
        if not backlinks:
            continue
        bl    = backlinks[0]
        score = m.get("score", "?")
        out.append({
            "title":       bl.get("backlink_label") or bl.get("backlink") or "TinEye match",
            "link":        bl.get("backlink") or bl.get("url") or "",
            "description": f"[TinEye · score {score}] {bl.get('crawl_date', '')}".strip(),
            "engine":      "tineye",
        })
    return out


# ============================================================================
# Bing Visual Search (Azure Cognitive Services)
# ============================================================================

def _parse_bing_visual_payload(data: dict, count: int) -> list[dict]:
    out: list[dict] = []
    for tag in data.get("tags", []):
        for action in tag.get("actions", []):
            if action.get("actionType") not in ("PagesIncluding", "VisualSearch"):
                continue
            items = ((action.get("data") or {}).get("value") or [])[:count]
            for item in items:
                host = item.get("hostPageDisplayUrl") or item.get("hostPageUrl") or ""
                link = item.get("hostPageUrl") or item.get("contentUrl") or ""
                if not link:
                    continue
                out.append({
                    "title":         item.get("name") or "Bing match",
                    "link":          link,
                    "image_url":     item.get("contentUrl") or "",
                    "thumbnail_url": item.get("thumbnailUrl") or "",
                    "description":   f"[Bing] {host}",
                    "engine":        "bing",
                })
            if out:
                return out
    return out


def bing_visual_search(image_url: str, api_key: str | None = None,
                       count: int = 15) -> list[dict]:
    """
    Query the Bing Visual Search v7 endpoint via Azure Cognitive Services.

    Returns an empty list when the key is missing or the request fails.
    """
    api_key = (api_key or os.getenv("BING_VISUAL_SEARCH_KEY")
               or os.getenv("BING_SEARCH_KEY"))
    if not api_key:
        return []

    endpoint = "https://api.bing.microsoft.com/v7.0/images/visualsearch"
    knowledge_req = {"imageInfo": {"url": image_url}}
    files = {"knowledgeRequest": (None, _json.dumps(knowledge_req))}
    headers = {"Ocp-Apim-Subscription-Key": api_key, "User-Agent": _UA}

    try:
        r = requests.post(endpoint, headers=headers, files=files, timeout=_TIMEOUT)
        r.raise_for_status()
        data = r.json()
    except Exception:
        return []

    return _parse_bing_visual_payload(data, count)


def bing_upload_search(image_path: str, api_key: str | None = None,
                       count: int = 20) -> list[dict]:
    """Upload a local image file to Bing Visual Search v7 via multipart POST."""
    api_key = (api_key or os.getenv("BING_VISUAL_SEARCH_KEY")
               or os.getenv("BING_SEARCH_KEY"))
    if not api_key or not os.path.isfile(image_path):
        return []

    endpoint = "https://api.bing.microsoft.com/v7.0/images/visualsearch"
    headers = {"Ocp-Apim-Subscription-Key": api_key, "User-Agent": _UA}
    try:
        with open(image_path, "rb") as fh:
            files = {"image": (os.path.basename(image_path) or "probe.jpg", fh, "image/jpeg")}
            r = requests.post(endpoint, headers=headers, files=files, timeout=_UPLOAD_TIMEOUT)
        r.raise_for_status()
        data = r.json()
    except Exception:
        return []
    return _parse_bing_visual_payload(data, count)


# ============================================================================
# TinEye local multipart upload (supports x-api-key and HMAC-signed accounts)
# ============================================================================

def tineye_upload_search(
    image_path: str,
    api_key: str | None = None,
    limit: int = 20,
) -> list[dict]:
    """
    Upload a local image file to the TinEye REST API via ``x-api-key`` header.
    Checks ``TINEYE_API_KEY`` or ``TINEYE_PRIVATE_KEY``.
    """
    key = api_key or os.getenv("TINEYE_API_KEY") or os.getenv("TINEYE_PRIVATE_KEY")
    if not key or not os.path.isfile(image_path):
        return []

    api_url = "https://api.tineye.com/rest/search/"
    headers = {"x-api-key": key, "User-Agent": _UA}
    data_fields = {"limit": str(limit), "sort": "score", "order": "desc"}
    try:
        with open(image_path, "rb") as fh:
            files = {"image_upload": (os.path.basename(image_path) or "probe.jpg", fh, "image/jpeg")}
            r = requests.post(
                api_url, headers=headers, data=data_fields, files=files, timeout=_UPLOAD_TIMEOUT
            )
        r.raise_for_status()
        payload = r.json()
    except Exception:
        return []

    matches = (payload.get("results") or {}).get("matches") or []
    out: list[dict] = []
    for m in matches:
        backlinks = m.get("backlinks") or []
        if not backlinks:
            continue
        bl = backlinks[0]
        score = m.get("score", "?")
        link = bl.get("backlink") or bl.get("url") or ""
        if not link:
            continue
        out.append({
            "title":         bl.get("backlink_label") or link,
            "link":          link,
            "image_url":     m.get("image_url") or bl.get("url") or "",
            "thumbnail_url": "",
            "description":   f"[TinEye · score {score}] {bl.get('crawl_date', '')}".strip(),
            "engine":        "tineye",
        })
    return out


# ============================================================================
# SerpApi Google Lens (pure requests REST — supports both URL & local file)
# ============================================================================

def serpapi_google_lens_search(
    *,
    image_url: str = "",
    image_path: str = "",
    api_key: str | None = None,
    match_type: str = "all",
    limit: int = 25,
) -> list[dict]:
    """
    Query SerpApi's Google Lens endpoint using either a public ``image_url``
    or a local ``image_path`` uploaded via SerpApi's temporary Image API.
    """
    key = api_key or os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY")
    if not key:
        return []

    params: dict[str, str] = {
        "engine":  "google_lens",
        "type":    match_type,
        "hl":      "en",
        "api_key": key,
    }
    if image_url:
        params["url"] = image_url
    elif image_path and os.path.isfile(image_path):
        try:
            with open(image_path, "rb") as fh:
                up = requests.post(
                    "https://serpapi.com/images",
                    params={"api_key": key},
                    files={"file": (os.path.basename(image_path) or "probe.jpg", fh, "image/jpeg")},
                    headers={"User-Agent": _UA},
                    timeout=_UPLOAD_TIMEOUT,
                )
            up.raise_for_status()
            image_id = (up.json() or {}).get("image_id")
            if not image_id:
                return []
            params["image_id"] = str(image_id)
        except Exception:
            return []
    else:
        return []

    try:
        r = requests.get(
            "https://serpapi.com/search.json",
            params=params,
            headers={"User-Agent": _UA},
            timeout=_UPLOAD_TIMEOUT,
        )
        r.raise_for_status()
        data = r.json() or {}
    except Exception:
        return []

    out: list[dict] = []
    seen: set[str] = set()
    for bucket, label in (("exact_matches", "exact"), ("visual_matches", "visual")):
        for item in (data.get(bucket) or [])[:limit]:
            link = (item.get("link") or "").strip()
            img_u = (item.get("image") or item.get("thumbnail") or "").strip()
            if not (link or img_u):
                continue
            dedup_key = f"{link}|{img_u}"
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            source = item.get("source") or urlparse(link).netloc
            out.append({
                "title":         item.get("title") or source or "Google Lens match",
                "link":          link or img_u,
                "image_url":     img_u,
                "thumbnail_url": (item.get("thumbnail") or img_u).strip(),
                "description":   f"[Google Lens · {label}] {source}".strip(),
                "engine":        "serpapi_lens",
            })
            if len(out) >= limit:
                return out
    return out


# ============================================================================
# Yandex CBIR Upload (direct HTTP multipart + headless Firefox fallback)
# Aborts immediately and enters a session cooldown on SmartCaptcha challenges.
# ============================================================================

def _is_yandex_captcha(url: str, html: str) -> bool:
    low_url = (url or "").lower()
    low_html = (html or "")[:25_000].lower()
    return any(marker in low_url or marker in low_html for marker in _YANDEX_CAPTCHA_MARKERS)


def _strip_yandex_utm(url: str) -> str:
    parsed = urlparse(url)
    if not parsed.query:
        return url
    kept = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
    ]
    return urlunparse(parsed._replace(query=urlencode(kept)))


def _parse_yandex_cbir_html(html: str, base_url: str = "https://yandex.com") -> list[dict]:
    """Extract candidate page URLs, full image links, and thumbnails from Yandex CBIR HTML."""
    soup = BeautifulSoup(html or "", "html.parser")
    out: list[dict] = []
    seen: set[str] = set()

    for container in soup.select("li.CbirSites-Item, div.CbirSites-Item"):
        # Yandex CbirSites-Item puts the direct full-resolution image URL in a.Thumb[href]
        # and the hosting webpage URL in a.CbirSites-ItemDomain / a.Link_view_default / a.CbirSites-ItemLink.
        thumb_link_el = container.select_one("a.Thumb[href]")
        full_img = ""
        if thumb_link_el and thumb_link_el.get("href"):
            cand_img = urljoin(base_url, str(thumb_link_el["href"]).strip())
            if cand_img.startswith(("http://", "https://")):
                full_img = cand_img

        page_el = container.select_one(
            "a.CbirSites-ItemLink[href], a.CbirSites-ItemDomain[href], a.Link_view_default[href]"
        )
        if not page_el:
            for a_el in container.select("a[href]"):
                classes = a_el.get("class") or []
                if "Thumb" not in classes:
                    page_el = a_el
                    break
        if not page_el:
            page_el = thumb_link_el
        if not page_el or not page_el.get("href"):
            continue

        link = _strip_yandex_utm(urljoin(base_url, str(page_el["href"]).strip()))
        if not link.startswith(("http://", "https://")) or link in seen:
            continue
        seen.add(link)

        title_el = container.select_one("div.CbirSites-ItemTitle, .CbirSites-ItemTitle, .CbirSites-ItemDomain")
        title = title_el.get_text(" ", strip=True) if title_el else urlparse(link).netloc
        img_el = container.select_one("img.Thumb-Image[src], img[src], img[data-src]")
        thumb = ""
        if img_el:
            raw_src = str(img_el.get("src") or img_el.get("data-src") or "").strip()
            if raw_src.startswith("//"):
                thumb = f"https:{raw_src}"
            elif raw_src.startswith(("http://", "https://")):
                thumb = raw_src
        out.append({
            "title":         title or "Yandex match",
            "link":          link,
            "image_url":     full_img or thumb,
            "thumbnail_url": thumb,
            "description":   f"[Yandex] {urlparse(link).netloc}",
            "engine":        "yandex",
        })

    # Secondary parse: Yandex SSR JSON data-state blobs often embed site URLs
    if not out:
        for m in re.finditer(
            r'"url"\s*:\s*"(https?:\\?/\\?/[^"]+)"[^}]{0,300}?"title"\s*:\s*"([^"\\]{2,160})"',
            html or "",
        ):
            link = _strip_yandex_utm(m.group(1).replace("\\/", "/"))
            host = urlparse(link).netloc.lower()
            if not host or "yandex." in host or "yastatic." in host or link in seen:
                continue
            seen.add(link)
            out.append({
                "title":         m.group(2),
                "link":          link,
                "image_url":     "",
                "thumbnail_url": "",
                "description":   f"[Yandex] {host}",
                "engine":        "yandex",
            })
            if len(out) >= 20:
                break
    return out


def _yandex_upload_via_browser(image_path: str) -> tuple[list[dict], bool]:
    """Headless Firefox file-input fallback for Yandex CBIR. Returns ``(items, blocked)``."""
    try:
        from selenium.webdriver.common.by import By
        from selenium.webdriver.support.ui import WebDriverWait
        from utils.browser import headless_firefox
    except ImportError:
        return [], False

    try:
        with headless_firefox(timeout=35) as driver:
            driver.get("https://yandex.com/images/")
            if _is_yandex_captcha(driver.current_url, driver.page_source):
                return [], True
            file_inputs = driver.find_elements(By.CSS_SELECTOR, "input[type='file']")
            if not file_inputs:
                return [], False
            inp = file_inputs[0]
            driver.execute_script("arguments[0].style.display = 'block';", inp)
            inp.send_keys(os.path.abspath(image_path))
            WebDriverWait(driver, 25).until(
                lambda d: (
                    _is_yandex_captcha(d.current_url, d.page_source)
                    or bool(d.find_elements(By.CSS_SELECTOR, "li.CbirSites-Item, div.CbirSites-Item"))
                )
            )
            if _is_yandex_captcha(driver.current_url, driver.page_source):
                return [], True

            items = _parse_yandex_cbir_html(driver.page_source)

            # Expand to the full "Sites" tab (up to ~20 results vs ~3 preview items)
            sites_links = driver.find_elements(
                By.CSS_SELECTOR,
                ".CbirNavigation-TabsItem_name_sites-page a[href], a[href*='cbir_page=sites']",
            )
            if sites_links:
                sites_href = sites_links[0].get_attribute("href")
                if sites_href and sites_href.startswith(("http://", "https://")):
                    driver.get(sites_href)
                    try:
                        WebDriverWait(driver, 10).until(
                            lambda d: (
                                _is_yandex_captcha(d.current_url, d.page_source)
                                or len(d.find_elements(By.CSS_SELECTOR, "li.CbirSites-Item, div.CbirSites-Item")) >= 4
                            )
                        )
                    except Exception:
                        pass
                    if _is_yandex_captcha(driver.current_url, driver.page_source):
                        return items, bool(not items)
                    seen_links = {it["link"] for it in items}
                    for extra in _parse_yandex_cbir_html(driver.page_source):
                        if extra["link"] not in seen_links:
                            seen_links.add(extra["link"])
                            items.append(extra)
            return items, False
    except Exception as exc:
        _log.debug("Yandex browser upload fallback failed: %s", exc)
        return [], False


def yandex_upload_search(
    image_path: str,
    *,
    use_browser_fallback: bool = True,
) -> tuple[list[dict], str]:
    """
    Upload a local image to Yandex Images CBIR via multipart POST (with
    optional headless Firefox fallback). Aborts immediately and enters
    session cooldown if Yandex serves SmartCaptcha.

    Returns ``(results, status_note)``.
    """
    if not os.path.isfile(image_path):
        return [], "skipped (file not found)"
    if is_temporarily_blocked("yandex_cbir"):
        return [], "skipped (SmartCaptcha cooldown active)"

    search_url = "https://yandex.com/images/search"
    params = {
        "rpt":     "imageview",
        "format":  "json",
        "request": '{"blocks":[{"block":"b-page_type_search-by-image__link"}]}',
    }
    headers = {"User-Agent": _BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"}

    try:
        with open(image_path, "rb") as fh:
            files = {"upfile": ("blob", fh, "image/jpeg")}
            up = requests.post(
                search_url, params=params, files=files, headers=headers, timeout=_UPLOAD_TIMEOUT
            )
        if _is_yandex_captcha(up.url, up.text):
            mark_temporarily_blocked("yandex_cbir", 300.0)
            return [], "blocked by SmartCaptcha (cooldown active)"

        data = up.json() if up.ok else {}
        blocks = data.get("blocks") or []
        cbir_query = ((blocks[0].get("params") or {}).get("url") or "") if blocks else ""
        if cbir_query:
            cbir_url = (
                cbir_query
                if cbir_query.startswith("http")
                else f"{search_url}?{cbir_query.lstrip('?')}"
            )
            page = requests.get(cbir_url, headers=headers, timeout=_UPLOAD_TIMEOUT)
            if _is_yandex_captcha(page.url, page.text):
                mark_temporarily_blocked("yandex_cbir", 300.0)
                return [], "blocked by SmartCaptcha (cooldown active)"
            parsed = _parse_yandex_cbir_html(page.text)
            if parsed:
                return parsed, f"{len(parsed)} candidate(s) via HTTP CBIR"
    except Exception as exc:
        _log.debug("Yandex HTTP CBIR upload failed: %s", exc)

    if use_browser_fallback:
        items, blocked = _yandex_upload_via_browser(image_path)
        if blocked:
            mark_temporarily_blocked("yandex_cbir", 300.0)
            return [], "blocked by SmartCaptcha (cooldown active)"
        if items:
            return items, f"{len(items)} candidate(s) via headless browser"

    return [], "0 candidates"


# ============================================================================
# Yandex (Selenium scraper in search.smart_search.SmartSearch)
# ============================================================================

def yandex_search(image_url: str) -> list[dict]:
    """
    Delegate to ``SmartSearch.reverse_image_search``. Returns ``[]`` on any
    failure (missing browser, selector drift, network failure) so an
    unavailable Yandex tier does not interrupt the fallback chain.
    """
    try:
        from search.smart_search import SmartSearch
        results = SmartSearch().reverse_image_search(image_url) or []
    except Exception:
        return []
    for r in results:
        r["engine"] = "yandex"
        if "[Yandex]" not in r.get("description", ""):
            r["description"] = f"[Yandex] {r.get('description', '')}".strip()
    return results


# ============================================================================
# Manual lookup URLs (always available, zero deps), last in the fallback order
# ============================================================================

def manual_lookup_urls(image_url: str) -> list[dict]:
    """
    Build direct search URLs for the major reverse-image engines.

    No auth, no network, no scraping — these are simply the URLs the user
    would type into a browser. They exist so the fallback chain always
    surfaces at least *something* actionable.
    """
    encoded = quote(image_url, safe="")
    return [
        {
            "title":       "Google Lens",
            "link":        f"https://lens.google.com/uploadbyurl?url={encoded}",
            "description": "[manual · Google Lens] open in browser to inspect matches",
            "engine":      "manual",
        },
        {
            "title":       "Bing Visual Search",
            "link":        f"https://www.bing.com/images/search?q=imgurl:{encoded}"
                           f"&view=detailv2&iss=sbi",
            "description": "[manual · Bing] open in browser",
            "engine":      "manual",
        },
        {
            "title":       "Yandex Images",
            "link":        f"https://yandex.com/images/search?rpt=imageview&url={encoded}",
            "description": "[manual · Yandex] open in browser",
            "engine":      "manual",
        },
        {
            "title":       "TinEye",
            "link":        f"https://tineye.com/search?url={encoded}",
            "description": "[manual · TinEye] open in browser",
            "engine":      "manual",
        },
        {
            "title":       "SauceNAO",
            "link":        f"https://saucenao.com/search.php?url={encoded}",
            "description": "[manual · SauceNAO] anime/illustration-focused",
            "engine":      "manual",
        },
    ]


# ============================================================================
# Orchestrator
# ============================================================================

_VALID_ENGINES = ("tineye", "bing", "yandex", "manual")


def reverse_image_aggregate(image_url: str,
                            engines: list[str] | None = None,
                            include_manual: bool = True) -> list[dict]:
    """
    Run all enabled reverse-image engines and aggregate their results.

    Args:
        image_url: Public URL of the target image.
        engines:   Optional whitelist (subset of ``tineye``, ``bing``,
                   ``yandex``, ``manual``). Defaults to all.
        include_manual: Force-include the manual-URL tier so the caller
                   always gets *something* even if every programmatic engine
                   returned empty. Set False for headless/API contexts that
                   only want machine-actionable hits.

    Returns:
        Flat list of ``{title, link, description, engine}`` dicts.
    """
    enabled = set(engines) if engines else set(_VALID_ENGINES)
    out: list[dict] = []

    if "tineye" in enabled:
        out.extend(tineye_search(image_url))
    if "bing" in enabled:
        out.extend(bing_visual_search(image_url))
    if "yandex" in enabled:
        out.extend(yandex_search(image_url))
    if include_manual and "manual" in enabled:
        out.extend(manual_lookup_urls(image_url))

    return out


_LOCAL_ENGINES = ("serpapi_lens", "bing", "tineye", "yandex")


def discover_reverse_image_candidates(
    *,
    image_path: str = "",
    image_url: str = "",
    engines: list[str] | None = None,
    use_browser_fallback: bool = True,
) -> tuple[list[dict], list[str]]:
    """
    Query visual search backends for either a local ``image_path`` (multipart
    upload) or a public ``image_url``. Returns ``(candidates, status_notes)``.
    """
    enabled = set(engines) if engines is not None else set(_LOCAL_ENGINES)
    candidates: list[dict] = []
    notes: list[str] = []

    if "serpapi_lens" in enabled:
        hits = serpapi_google_lens_search(image_url=image_url, image_path=image_path)
        if hits:
            candidates.extend(hits)
            notes.append(f"serpapi_lens: {len(hits)} candidate(s)")
        elif os.getenv("SERPAPI_API_KEY") or os.getenv("SERPAPI_KEY"):
            notes.append("serpapi_lens: 0 candidates")

    if "bing" in enabled:
        hits = (
            bing_visual_search(image_url)
            if image_url
            else bing_upload_search(image_path)
        )
        if hits:
            candidates.extend(hits)
            notes.append(f"bing: {len(hits)} candidate(s)")
        elif os.getenv("BING_VISUAL_SEARCH_KEY") or os.getenv("BING_SEARCH_KEY"):
            notes.append("bing: 0 candidates")

    if "tineye" in enabled:
        hits = (
            tineye_search(image_url)
            if image_url
            else tineye_upload_search(image_path)
        )
        if hits:
            candidates.extend(hits)
            notes.append(f"tineye: {len(hits)} candidate(s)")
        elif os.getenv("TINEYE_API_KEY") or (
            os.getenv("TINEYE_PUBLIC_KEY") and os.getenv("TINEYE_PRIVATE_KEY")
        ):
            notes.append("tineye: 0 candidates")

    if "yandex" in enabled:
        if image_path and os.path.isfile(image_path):
            hits, note = yandex_upload_search(
                image_path, use_browser_fallback=use_browser_fallback
            )
            candidates.extend(hits)
            notes.append(f"yandex: {note}")
        elif image_url:
            hits = yandex_search(image_url)
            candidates.extend(hits)
            notes.append(f"yandex: {len(hits)} candidate(s)")

    return candidates, notes
