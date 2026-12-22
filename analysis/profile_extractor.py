"""
analysis/profile_extractor.py — Universal HTML/HTTP profile metadata, avatar
fingerprinting, Wayback link archaeology and SERP mention extraction.

Deliberately avoids platform-specific API scrapers so upstream endpoint changes
cannot break the identity graph. Instead, it relies on open web standards:

  - HTTP redirects (301/302/307/308) and ``<link rel="canonical">``
  - OpenGraph (``og:*``, ``profile:username``) and Twitter Cards
  - ``<link rel="me">`` / ``<a rel="me">`` and JSON-LD (``sameAs``, ``alternateName``)
  - Outbound social profile links, personal domains and hard PII selectors
  - Avatar SHA-256 + optional 64-bit perceptual ``dHash`` (via Pillow)
  - Wayback Machine historical link comparison for handle transitions
  - Cross-engine SERP mention dorks and morphological handle similarity
"""

from __future__ import annotations

import difflib
import hashlib
import io
import json
import re
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from core import cache as _cache_mod
from core.cache import cached_call
from core.logging_setup import get_logger
from core.net_safety import (
    MAX_HTML_BYTES,
    UnsafeURLError,
    read_bounded_bytes,
    read_bounded_text,
    safe_requests_get,
    validate_target_url,
)
from search.smart_search import extract_information

_log = get_logger(__name__)

MAX_AVATAR_BYTES = 2 * 1024 * 1024  # 2 MiB ceiling for avatar downloads
DHASH_MAX_DISTANCE = 8              # max Hamming distance (of 64 bits) for visual match

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en;q=0.9, es;q=0.8",
}


# ---------------------------------------------------------------------------
# Universal social profile URL parsing
# ---------------------------------------------------------------------------

# Maps canonical domain (without www.) -> (platform_name, path_style)
# path_style:
#   "first"   -> /<handle>
#   "at"      -> /@<handle>
#   "user"    -> /user/<handle> or /u/<handle>
#   "in"      -> /in/<handle>
#   "id"      -> /id/<handle>
#   "profile" -> /profile/<handle>
_SOCIAL_DOMAINS: dict[str, tuple[str, str]] = {
    "github.com":         ("github", "first"),
    "gitlab.com":         ("gitlab", "first"),
    "bitbucket.org":      ("bitbucket", "first"),
    "x.com":              ("twitter", "first"),
    "twitter.com":        ("twitter", "first"),
    "instagram.com":      ("instagram", "first"),
    "t.me":               ("telegram", "first"),
    "telegram.me":        ("telegram", "first"),
    "tiktok.com":         ("tiktok", "at"),
    "youtube.com":        ("youtube", "at"),
    "reddit.com":         ("reddit", "user"),
    "old.reddit.com":     ("reddit", "user"),
    "linkedin.com":       ("linkedin", "in"),
    "twitch.tv":          ("twitch", "first"),
    "keybase.io":         ("keybase", "first"),
    "steamcommunity.com": ("steam", "id"),
    "medium.com":         ("medium", "at"),
    "threads.net":        ("threads", "at"),
    "bsky.app":           ("bluesky", "profile"),
    "linktr.ee":          ("linktree", "first"),
    "about.me":           ("aboutme", "first"),
    "bento.me":           ("bento", "first"),
    "solo.to":            ("soloto", "first"),
    "carrd.co":           ("carrd", "first"),
    "pinterest.com":      ("pinterest", "first"),
    "facebook.com":       ("facebook", "first"),
    "soundcloud.com":     ("soundcloud", "first"),
    "dev.to":             ("devto", "first"),
    "kaggle.com":         ("kaggle", "first"),
    "behance.net":        ("behance", "first"),
    "dribbble.com":       ("dribbble", "first"),
    "patreon.com":        ("patreon", "first"),
    "ko-fi.com":          ("kofi", "first"),
}

# Link-in-bio / hub domains especially valuable for Wayback historical comparison
HUB_PLATFORMS = frozenset({"linktree", "aboutme", "bento", "soloto", "carrd"})

# Generic infrastructure/CDN/social hosts that are NOT a user's personal domain
_NON_PERSONAL_DOMAINS = frozenset({
    *_SOCIAL_DOMAINS.keys(),
    "google.com", "gstatic.com", "googleapis.com", "googleusercontent.com",
    "cloudflare.com", "cloudfront.net", "amazonaws.com", "fastly.net",
    "akamaihd.net", "jsdelivr.net", "cdnjs.cloudflare.com", "unpkg.com",
    "w3.org", "schema.org", "ogp.me", "gravatar.com", "wp.com", "wordpress.org",
    "youtube-nocookie.com", "youtu.be", "bit.ly", "t.co", "tinyurl.com",
    "web.archive.org", "archive.org", "discord.gg", "discord.com", "spotify.com",
    "apple.com", "microsoft.com", "mozilla.org", "wikipedia.org", "wikimedia.org",
})

# Path segments that are platform chrome/routes rather than user handles
_RESERVED_SEGMENTS = frozenset({
    "about", "account", "accounts", "ads", "advertise", "api", "app", "apps",
    "assets", "auth", "badges", "blog", "business", "c", "careers",
    "challenges", "channel", "channels", "code-of-conduct", "commissions",
    "community", "contact", "cookies", "credits", "css", "developers",
    "discover", "docs", "donate", "download", "embed", "enter", "enterprise",
    "explore", "faq", "features", "feed", "forum", "groups", "guides",
    "hashtag", "hashtags", "help", "home", "i", "images", "img", "intent",
    "issues", "jobs", "join", "js", "leaderboard", "legal", "listings",
    "live", "login", "logout", "marketplace", "media", "membership",
    "memberships", "messages", "notifications", "oauth", "onboarding",
    "organizations", "orgs", "p", "pages", "podcasts", "policies", "policy",
    "post", "posts", "press", "pricing", "privacy", "profile", "promote",
    "pulls", "readings", "reel", "reels", "register", "robots", "rules", "s",
    "safety", "search", "security", "settings", "share", "shop", "signin",
    "signup", "site", "sitemap", "sponsors", "static", "status", "stories",
    "streaks", "support", "tag", "tags", "team", "terms", "topics", "tos",
    "trending", "u", "user", "users", "v", "verify", "video", "videos",
    "watch", "wiki",
})

_VALID_HANDLE_RE = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9._-]{0,38}[A-Za-z0-9_])?$")
_URL_IN_TEXT_RE = re.compile(r"https?://[^\s<>'\"()\[\]]+", re.IGNORECASE)

# Explicit rename / alias phrasing in English and Spanish bios or SERP snippets
_RENAME_MENTION_PATTERNS = (
    re.compile(
        r"\b(?:formerly|previously|used\s+to\s+be|old\s+(?:account|handle|user(?:name)?)|"
        r"ex[-\s]?account|antes\s+(?:era|como)?|cuenta\s+anterior|"
        r"moved\s+to|new\s+(?:account|handle|user(?:name)?)|now\s+at|"
        r"nueva\s+cuenta|ahora\s+(?:en|soy)|me\s+mud[ée]\s+a|"
        r"a\.?k\.?a\.?|also\s+known\s+as|tambi[ée]n\s+(?:como|en))"
        r"[\s:,-]*@([A-Za-z0-9][A-Za-z0-9._-]{1,38})",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:formerly|previously|moved\s+to|new\s+(?:account|handle)|"
        r"antes\s+era|nueva\s+cuenta|me\s+mud[ée]\s+a|a\.?k\.?a\.?)"
        r"[\s:,-]+([A-Za-z0-9][A-Za-z0-9._-]{2,38})\b",
        re.IGNORECASE,
    ),
)

_MENTION_STOPWORDS = frozenset({
    "the", "and", "for", "with", "from", "this", "that", "here", "there",
    "new", "old", "account", "handle", "user", "username", "twitter", "github",
    "instagram", "reddit", "telegram", "cuenta", "usuario", "perfil", "ahora",
    "antes", "como", "para", "con", "por", "una", "uno", "los", "las", "del",
})

_PLAIN_AT_HANDLE_RE = re.compile(r"(?<![\w.@/])@([A-Za-z0-9][A-Za-z0-9._-]{2,38})\b")


def _clean_host(netloc: str) -> str:
    host = (netloc or "").split("@")[-1].split(":")[0].strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


_MULTI_PART_TLDS = frozenset({
    "co.uk", "org.uk", "ac.uk", "com.au", "com.br", "com.ar",
    "com.mx", "com.co", "co.jp", "co.nz", "co.za", "com.sg",
})


def _registrable_domain(host: str) -> str:
    parts = [p for p in (host or "").split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    tail2 = ".".join(parts[-2:])
    if tail2 in _MULTI_PART_TLDS and len(parts) >= 3:
        return ".".join(parts[-3:])
    return tail2


def _is_valid_handle(candidate: str) -> bool:
    cand = (candidate or "").strip().lstrip("@")
    if len(cand) < 2 or not any(c.isalnum() for c in cand):
        return False
    if cand.lower() in _RESERVED_SEGMENTS:
        return False
    if "." in cand and cand.rsplit(".", 1)[-1].lower() in (
        "html", "htm", "php", "asp", "aspx", "js", "css", "png", "jpg",
        "jpeg", "gif", "svg", "webp", "ico", "json", "xml", "pdf", "zip",
        "txt", "md", "csv", "yaml", "yml", "toml", "rss", "atom", "map",
        "woff", "woff2", "ttf",
    ):
        return False
    return bool(_VALID_HANDLE_RE.fullmatch(cand))


def extract_handle_from_url(url: str) -> tuple[str, str] | None:
    """
    Extracts ``(platform, handle)`` from a social or Fediverse profile URL.
    Returns ``None`` when the URL is not a recognisable user profile path.
    """
    try:
        parsed = urlparse(url)
    except ValueError:
        return None
    if parsed.scheme.lower() not in ("http", "https"):
        return None

    host = _clean_host(parsed.netloc)
    if not host:
        return None

    # Subdomain hubs like handle.carrd.co or handle.github.io (often path "/")
    if host.endswith(".carrd.co") and host.count(".") == 2:
        sub = host.split(".", 1)[0]
        return ("carrd", sub) if _is_valid_handle(sub) else None
    if host.endswith(".github.io") and host.count(".") == 2:
        sub = host.split(".", 1)[0]
        return ("github", sub) if _is_valid_handle(sub) else None

    segments = [s for s in parsed.path.split("/") if s]
    if not segments:
        return None

    # Generic Fediverse / Mastodon profile: https://any.instance/@handle
    if segments[0].startswith("@") and len(segments) == 1:
        platform = _SOCIAL_DOMAINS.get(host, (host, "at"))[0]
        cand = segments[0][1:]
        if _is_valid_handle(cand):
            return platform, cand
        return None

    spec = _SOCIAL_DOMAINS.get(host)
    if spec is None:
        return None

    platform, style = spec
    candidate = ""
    if style == "first":
        if len(segments) == 1:
            candidate = segments[0].lstrip("@")
    elif style == "at":
        if len(segments) == 1 and segments[0].startswith("@"):
            candidate = segments[0][1:]
    elif style == "user":
        if len(segments) >= 2 and segments[0].lower() in ("user", "u"):
            candidate = segments[1]
    elif style == "in":
        if len(segments) >= 2 and segments[0].lower() == "in":
            candidate = segments[1]
    elif style == "id":
        if len(segments) >= 2 and segments[0].lower() == "id":
            candidate = segments[1]
    elif style == "profile":
        if len(segments) >= 2 and segments[0].lower() == "profile":
            # Bluesky handles can be domain-shaped (e.g. alice.bsky.social)
            raw = segments[1].lstrip("@")
            candidate = raw.split(".", 1)[0] if raw.endswith(".bsky.social") else raw

    if candidate and _is_valid_handle(candidate):
        return platform, candidate
    return None


def extract_social_links(html: str, base_url: str = "") -> list[dict]:
    """
    Finds social profile links inside *html* (from ``<a href>``, ``<link href>``,
    and plain URLs in text). Returns deduplicated ``{platform, handle, url}`` dicts.
    """
    seen: set[tuple[str, str]] = set()
    found: list[dict] = []

    def consider(raw_url: str) -> None:
        if not raw_url:
            return
        full = urljoin(base_url, raw_url.strip()) if base_url else raw_url.strip()
        parsed = extract_handle_from_url(full)
        if not parsed:
            return
        platform, handle = parsed
        key = (platform, handle.lower())
        if key in seen:
            return
        seen.add(key)
        found.append({"platform": platform, "handle": handle, "url": full})

    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup.find_all(("a", "link"), href=True):
        consider(str(tag["href"]))
    for match in _URL_IN_TEXT_RE.finditer(html or ""):
        consider(match.group(0).rstrip(".,;:!?\"')]}"))
    return found


def extract_rename_mentions(text: str) -> list[dict]:
    """
    Extracts explicit username-change / alias mentions from bio or snippet text
    (e.g. ``"formerly @old_user"``, ``"nueva cuenta @nuevo"``).
    """
    if not text:
        return []
    seen: set[str] = set()
    out: list[dict] = []
    for pattern in _RENAME_MENTION_PATTERNS:
        for match in pattern.finditer(text):
            handle = match.group(1).strip().rstrip(".,;:!?")
            low = handle.lower()
            if low in seen or low in _MENTION_STOPWORDS or not _is_valid_handle(handle):
                continue
            seen.add(low)
            snippet = text[max(0, match.start() - 20):min(len(text), match.end() + 20)].strip()
            out.append({"handle": handle, "context": " ".join(snippet.split())})
    return out


# ---------------------------------------------------------------------------
# Universal HTML/HTTP profile fetcher
# ---------------------------------------------------------------------------

# Schema.org types that describe the hosting platform/website rather than a user
_NON_PERSON_SCHEMA_TYPES = frozenset({
    "organization", "corporation", "website", "brand", "publisher",
    "newsmediaorganization", "localbusiness", "softwareapplication",
    "product", "offer", "breadcrumblist", "searchaction", "faqpage",
    "itemlist", "store", "onlinebusiness", "ngo", "governmentorganization",
})


def _schema_types(obj: dict) -> set[str]:
    raw = obj.get("@type")
    if isinstance(raw, str):
        items = [raw]
    elif isinstance(raw, list):
        items = [str(x) for x in raw if isinstance(x, str)]
    else:
        return set()
    return {t.rsplit("/", 1)[-1].strip().lower() for t in items if t.strip()}


def _iter_json_ld_objects(node):
    if isinstance(node, dict):
        types = _schema_types(node)
        is_platform_entity = bool(types & _NON_PERSON_SCHEMA_TYPES)
        if not is_platform_entity:
            yield node
        if "@graph" in node:
            yield from _iter_json_ld_objects(node["@graph"])
        if not is_platform_entity:
            for key in ("mainEntity", "author", "creator"):
                if key in node:
                    yield from _iter_json_ld_objects(node[key])
    elif isinstance(node, list):
        for item in node:
            yield from _iter_json_ld_objects(item)


def _extract_json_ld(soup: BeautifulSoup) -> dict:
    """Pulls ``sameAs``, ``alternateName``, ``identifier``, ``image``, ``url`` from JSON-LD."""
    same_as: list[str] = []
    alt_names: list[str] = []
    identifiers: list[str] = []
    images: list[str] = []
    urls: list[str] = []

    for script in soup.find_all("script", type=re.compile(r"ld\+json", re.IGNORECASE)):
        raw = (script.string or script.get_text() or "").strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except ValueError:
            continue
        for obj in _iter_json_ld_objects(payload):
            val_same = obj.get("sameAs")
            if isinstance(val_same, str):
                same_as.append(val_same.strip())
            elif isinstance(val_same, list):
                same_as.extend(str(v).strip() for v in val_same if isinstance(v, str))

            alt = obj.get("alternateName")
            if isinstance(alt, str) and alt.strip():
                alt_names.append(alt.strip())
            elif isinstance(alt, list):
                alt_names.extend(str(v).strip() for v in alt if isinstance(v, str))

            ident = obj.get("identifier")
            if isinstance(ident, (str, int)) and str(ident).strip():
                identifiers.append(str(ident).strip())

            img = obj.get("image")
            if isinstance(img, str) and img.strip():
                images.append(img.strip())
            elif isinstance(img, dict) and isinstance(img.get("url"), str):
                images.append(img["url"].strip())

            u = obj.get("url")
            if isinstance(u, str) and u.strip():
                urls.append(u.strip())

    return {
        "same_as":     list(dict.fromkeys(same_as)),
        "alt_names":   list(dict.fromkeys(alt_names)),
        "identifiers": list(dict.fromkeys(identifiers)),
        "images":      list(dict.fromkeys(images)),
        "urls":        list(dict.fromkeys(urls)),
    }


def _meta_content(soup: BeautifulSoup, *names: str) -> str:
    for name in names:
        tag = soup.find("meta", attrs={"property": name}) or soup.find("meta", attrs={"name": name})
        if tag and tag.get("content"):
            val = str(tag["content"]).strip()
            if val:
                return val
    return ""


def _is_personal_domain(host: str) -> bool:
    if not host or "." not in host:
        return False
    if host in _NON_PERSONAL_DOMAINS:
        return False
    return not any(host.endswith(f".{d}") for d in _NON_PERSONAL_DOMAINS)


def _fetch_profile_with_redirects(url: str, timeout: float = 12.0) -> tuple[str, list[str], str] | None:
    """
    Fetches *url* hop-by-hop with SSRF protection, returning
    ``(final_url, redirect_chain, html_text)`` or ``None`` on failure/non-HTML.
    """
    chain: list[str] = []
    try:
        current = validate_target_url(url)
    except UnsafeURLError as e:
        _log.debug("profile fetch blocked (%s): %s", url, e)
        return None

    resp = None
    try:
        for _ in range(6):
            chain.append(current)
            resp = requests.get(
                current, headers=_HEADERS, timeout=timeout,
                stream=True, allow_redirects=False,
            )
            status = getattr(resp, "status_code", 200)
            headers = getattr(resp, "headers", None) or {}
            loc = headers.get("Location") or headers.get("location")
            if status in (301, 302, 303, 307, 308) and loc:
                if hasattr(resp, "close"):
                    resp.close()
                current = validate_target_url(urljoin(current, loc))
                continue
            break
        else:
            return None

        if getattr(resp, "status_code", 200) >= 400:
            return None

        ctype = (getattr(resp, "headers", None) or {}).get("content-type", "").lower()
        if not ctype:
            ctype = (getattr(resp, "headers", None) or {}).get("Content-Type", "").lower()
        if ctype and not any(t in ctype for t in ("text/html", "application/xhtml", "text/xml", "application/xml")):
            return None

        html = read_bounded_text(resp, MAX_HTML_BYTES)
        if not html:
            return None
        return current, chain, html
    except (requests.exceptions.RequestException, UnsafeURLError) as e:
        _log.debug("profile fetch failed (%s): %s", url, e)
        return None
    finally:
        if resp is not None and hasattr(resp, "close"):
            resp.close()


def parse_profile_html(
    url: str,
    html: str,
    *,
    final_url: str | None = None,
    redirect_chain: list[str] | None = None,
) -> dict:
    """
    Pure parser turning a profile page's HTML into structured identity signals.
    Separated from HTTP transport so it is directly unit-testable offline.
    """
    resolved_url = final_url or url
    soup = BeautifulSoup(html or "", "html.parser")

    canonical_tag = soup.find("link", rel=lambda r: r and "canonical" in (
        [r.lower()] if isinstance(r, str) else [x.lower() for x in r]
    ))
    canonical_url = (
        urljoin(resolved_url, str(canonical_tag["href"]).strip())
        if canonical_tag and canonical_tag.get("href")
        else ""
    )

    rel_me: list[str] = []
    for tag in soup.find_all(("link", "a"), href=True):
        rel = tag.get("rel") or []
        rel_tokens = [rel.lower()] if isinstance(rel, str) else [str(x).lower() for x in rel]
        if "me" in rel_tokens:
            rel_me.append(urljoin(resolved_url, str(tag["href"]).strip()))
    rel_me = list(dict.fromkeys(rel_me))

    og_title = _meta_content(soup, "og:title", "twitter:title")
    if not og_title and soup.title and soup.title.string:
        og_title = soup.title.string.strip()
    og_desc = _meta_content(soup, "og:description", "description", "twitter:description")
    og_image = _meta_content(soup, "og:image", "twitter:image")
    og_url = _meta_content(soup, "og:url")
    profile_username = _meta_content(soup, "profile:username", "twitter:creator")
    if profile_username:
        profile_username = profile_username.lstrip("@").strip()

    json_ld = _extract_json_ld(soup)

    avatar_url = og_image or (json_ld["images"][0] if json_ld["images"] else "")
    if avatar_url:
        avatar_url = urljoin(resolved_url, avatar_url)

    # Collect declared cross-links (rel="me" + JSON-LD sameAs)
    declared_urls = list(dict.fromkeys([*rel_me, *json_ld["same_as"]]))
    declared_profiles: list[dict] = []
    seen_declared: set[tuple[str, str]] = set()
    for link in declared_urls:
        parsed = extract_handle_from_url(link)
        if parsed:
            key = (parsed[0], parsed[1].lower())
            if key not in seen_declared:
                seen_declared.add(key)
                declared_profiles.append({"platform": parsed[0], "handle": parsed[1], "url": link})

    # Remove non-content elements (scripts, navigation, footers, sidebars —
    # and <header> when a primary <main>/<article> landmark is present) so
    # generic link/domain extraction reflects only the profile body. Explicit
    # <link rel="me"> and <a rel="me"> declarations are captured above first.
    for tag in soup(("script", "style", "noscript", "template", "nav", "footer", "aside")):
        tag.decompose()
    if soup.find(("main", "article")):
        for tag in soup("header"):
            tag.decompose()

    # Outbound social links across the profile content area
    social_links = extract_social_links(str(soup), resolved_url)

    # Personal domains from declared links and profile anchors (excluding
    # sibling subdomains of the hosting platform itself)
    personal_domains: list[str] = []
    source_host = _clean_host(urlparse(resolved_url).netloc)
    source_reg = _registrable_domain(source_host)
    for link in [*declared_urls, *(a["href"] for a in soup.find_all("a", href=True))]:
        full = urljoin(resolved_url, str(link).strip())
        host = _clean_host(urlparse(full).netloc)
        if (host and host != source_host
                and _registrable_domain(host) != source_reg
                and _is_personal_domain(host)
                and host not in personal_domains):
            personal_domains.append(host)

    # Visible text for hard-selector extraction & explicit rename phrases
    visible_text = " ".join(soup.get_text(separator=" ").split())[:20_000]
    bio_blob = "\n".join(p for p in (og_title, og_desc, visible_text[:4000]) if p)

    raw_extracted = extract_information(bio_blob)
    selectors = {
        key: raw_extracted[key]
        for key in ("emails", "phones", "btc_addresses", "eth_addresses")
        if raw_extracted.get(key)
    }

    rename_mentions = extract_rename_mentions(bio_blob)

    # Detect handle swaps via HTTP redirect or <link rel="canonical"> / og:url
    orig_parsed = extract_handle_from_url(url)
    final_parsed = extract_handle_from_url(resolved_url)
    canon_parsed = extract_handle_from_url(canonical_url) if canonical_url else None
    og_url_parsed = extract_handle_from_url(og_url) if og_url else None

    redirect_rename = None
    if (orig_parsed and final_parsed
            and orig_parsed[0] == final_parsed[0]
            and orig_parsed[1].lower() != final_parsed[1].lower()):
        redirect_rename = {
            "platform": orig_parsed[0],
            "from_handle": orig_parsed[1],
            "to_handle": final_parsed[1],
            "from_url": url,
            "to_url": resolved_url,
        }

    # Some frameworks (e.g. ASP.NET, Rails) treat a trailing ".ext" in a
    # single-segment path as a format specifier and serve HTTP 200 for the
    # stem account without redirecting, while declaring the stem as canonical.
    no_redirect = resolved_url.rstrip("/").lower() == url.rstrip("/").lower()
    is_dot_truncated_fp = False
    canonical_rename = None
    for target_parsed, target_url in ((canon_parsed, canonical_url), (og_url_parsed, og_url)):
        if (orig_parsed and target_parsed
                and orig_parsed[0] == target_parsed[0]
                and orig_parsed[1].lower() != target_parsed[1].lower()):
            if (no_redirect and "." in orig_parsed[1]
                    and orig_parsed[1].lower().startswith(target_parsed[1].lower() + ".")):
                is_dot_truncated_fp = True
                break
            canonical_rename = {
                "platform": orig_parsed[0],
                "from_handle": orig_parsed[1],
                "to_handle": target_parsed[1],
                "canonical_url": target_url,
            }
            break

    return {
        "url":                 url,
        "final_url":           resolved_url,
        "redirect_chain":      redirect_chain or [url],
        "canonical_url":       canonical_url,
        "platform":            (final_parsed or orig_parsed or ("web", ""))[0],
        "handle":              (final_parsed or orig_parsed or ("", ""))[1],
        "title":               og_title,
        "description":         og_desc,
        "avatar_url":          avatar_url,
        "profile_username":    profile_username,
        "rel_me":              rel_me,
        "declared_profiles":   declared_profiles,
        "social_links":        social_links,
        "personal_domains":    personal_domains[:10],
        "alt_names":           json_ld["alt_names"],
        "identifiers":         json_ld["identifiers"],
        "selectors":           selectors,
        "rename_mentions":     rename_mentions,
        "redirect_rename":     redirect_rename,
        "canonical_rename":    canonical_rename,
        "is_dot_truncated_fp": is_dot_truncated_fp,
        "bio_excerpt":         bio_blob[:1500],
    }


def fetch_profile_metadata(url: str) -> dict | None:
    """Cached wrapper around :func:`_fetch_profile_with_redirects` + :func:`parse_profile_html`."""
    def produce():
        fetched = _fetch_profile_with_redirects(url)
        if not fetched:
            return None
        final_url, chain, html = fetched
        return parse_profile_html(url, html, final_url=final_url, redirect_chain=chain)

    return cached_call("profile_meta", [url], produce)


# ---------------------------------------------------------------------------
# Avatar fingerprinting (SHA-256 + optional 64-bit perceptual dHash via Pillow)
# ---------------------------------------------------------------------------

def _compute_dhash_hex(image_bytes: bytes) -> str | None:
    """
    Computes a 64-bit horizontal difference hash (dHash) using Pillow if
    available. Returns a 16-character hex string, or ``None`` when Pillow is
    absent or the payload is not a raster image (e.g. SVG).
    """
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        return None
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            pixels = img.convert("L").resize((9, 8)).tobytes()
    except Exception:
        return None
    bits = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            bits = (bits << 1) | int(pixels[offset + col] > pixels[offset + col + 1])
    return f"{bits:016x}"


def hamming_distance(hex_a: str, hex_b: str) -> int:
    """Bitwise Hamming distance between two 64-bit hex perceptual hashes."""
    return (int(hex_a, 16) ^ int(hex_b, 16)).bit_count()


def _compute_pdq_from_bytes(image_bytes: bytes) -> tuple[str | None, int]:
    """
    Compute a 256-bit PDQ perceptual hash and quality score from *image_bytes*
    when ``pdqhash`` and Pillow are installed; returns ``(None, 0)`` otherwise.
    """
    try:
        import numpy as np  # type: ignore
        import pdqhash  # type: ignore
        from PIL import Image, ImageOps  # type: ignore
        from analysis.vision.hashing import normalize_pdq_hex
    except ImportError:
        return None, 0
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            if img.width > 512 or img.height > 512:
                img.thumbnail((512, 512), Image.Resampling.BILINEAR)
            arr = np.asarray(img, dtype=np.uint8)
        raw_hash, quality = pdqhash.compute(arr)
        return normalize_pdq_hex(raw_hash), int(round(float(quality)))
    except Exception:
        return None, 0


def compute_avatar_fingerprint(image_bytes: bytes) -> dict | None:
    """Returns ``{sha256, dhash, size}`` (+ ``pdq_hex``, ``pdq_quality`` when pdqhash is installed)."""
    if not image_bytes:
        return None
    fp: dict = {
        "sha256": hashlib.sha256(image_bytes).hexdigest(),
        "dhash":  _compute_dhash_hex(image_bytes),
        "size":   len(image_bytes),
    }
    pdq_hex, pdq_q = _compute_pdq_from_bytes(image_bytes)
    if pdq_hex:
        fp["pdq_hex"] = pdq_hex
        fp["pdq_quality"] = pdq_q
    return fp


def fetch_avatar_fingerprint(image_url: str) -> dict | None:
    """
    Downloads *image_url* (bounded to :data:`MAX_AVATAR_BYTES`) and returns its
    cached ``{url, sha256, dhash, size}`` fingerprint, or ``None`` on failure.
    Negative responses are cached for 6 hours so repeated lookups do not
    re-request unreachable or non-image URLs.
    """
    cache = _cache_mod.get_cache()
    key = cache.make_key(image_url)
    cached = cache.get("avatar_hash", key)
    if cached is not None:
        return None if cached.get("failed") else cached

    resp = None
    try:
        resp = safe_requests_get(
            requests.get, image_url, headers=_HEADERS, timeout=10, stream=True,
        )
        if getattr(resp, "status_code", 200) >= 400:
            cache.set("avatar_hash", key, {"failed": True}, ttl=6 * 60 * 60)
            return None
        headers = getattr(resp, "headers", None) or {}
        ctype = (headers.get("content-type") or headers.get("Content-Type") or "").lower()
        if ctype and not ctype.startswith("image/"):
            cache.set("avatar_hash", key, {"failed": True}, ttl=6 * 60 * 60)
            return None
        raw = read_bounded_bytes(resp, MAX_AVATAR_BYTES)
        fp = compute_avatar_fingerprint(raw) if raw else None
        if not fp:
            cache.set("avatar_hash", key, {"failed": True}, ttl=6 * 60 * 60)
            return None
        result = {"url": image_url, **fp}
        cache.set("avatar_hash", key, result)
        return result
    except (requests.exceptions.RequestException, UnsafeURLError):
        return None
    finally:
        if resp is not None and hasattr(resp, "close"):
            resp.close()


# ---------------------------------------------------------------------------
# Wayback Machine historical link archaeology
# ---------------------------------------------------------------------------

def _fetch_wayback_links(url: str, when: str = "earliest") -> dict | None:
    """
    Fetches an archived HTML snapshot of *url* from Wayback and extracts its
    outbound social links and rename mentions (cached under ``wayback``,
    including negative CDX misses for 24h so repeat runs stay instant).
    """
    from analysis.advanced_osint import (
        _format_cdx_timestamp,
        _wayback_raw_url,
        wayback_resolve_timestamp,
    )

    cache = _cache_mod.get_cache()
    key = cache.make_key(url, when, "identity-links")
    cached = cache.get("wayback", key)
    if cached is not None:
        return None if cached.get("found") is False else cached

    ts = wayback_resolve_timestamp(url, when)
    if not ts:
        cache.set("wayback", key, {"found": False}, ttl=24 * 60 * 60)
        return None

    archive_url = _wayback_raw_url(ts, url)
    resp = None
    try:
        resp = requests.get(
            archive_url, timeout=20, stream=True,
            headers={"User-Agent": "ScannUs/1.0 (OSINT)"},
        )
        resp.raise_for_status()
        html = read_bounded_text(resp, MAX_HTML_BYTES)
        if not html:
            return None
    except Exception:
        return None
    finally:
        if resp is not None and hasattr(resp, "close"):
            resp.close()

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(("script", "style", "noscript", "template", "nav", "footer", "aside")):
        tag.decompose()
    links = extract_social_links(str(soup), url)
    mentions = extract_rename_mentions(" ".join(soup.get_text(separator=" ").split())[:10_000])
    result = {
        "found":       True,
        "timestamp":   ts,
        "date":        _format_cdx_timestamp(ts),
        "archive_url": archive_url,
        "links":       links,
        "mentions":    mentions,
    }
    cache.set("wayback", key, result)
    return result


def compare_wayback_links(url: str, current_links: list[dict],
                          when: str = "earliest") -> dict | None:
    """
    Compares social links on *url* today against an earlier Wayback snapshot.

    When the same platform (e.g. ``twitter`` or ``github``) previously linked
    ``old_handle`` and now links ``new_handle``, records a handle transition.
    """
    archived = _fetch_wayback_links(url, when=when)
    if not archived:
        return None

    old_by_plat: dict[str, dict[str, str]] = {}
    for item in archived.get("links") or []:
        old_by_plat.setdefault(item["platform"], {})[item["handle"].lower()] = item["handle"]

    cur_by_plat: dict[str, dict[str, str]] = {}
    for item in current_links or []:
        cur_by_plat.setdefault(item["platform"], {})[item["handle"].lower()] = item["handle"]

    transitions: list[dict] = []
    historical_only: list[dict] = []

    for plat, old_map in old_by_plat.items():
        cur_map = cur_by_plat.get(plat, {})
        removed = [orig for low, orig in old_map.items() if low not in cur_map]
        added = [orig for low, orig in cur_map.items() if low not in old_map]
        if removed and added:
            for old_h in removed:
                for new_h in added:
                    transitions.append({
                        "platform":      plat,
                        "old_handle":    old_h,
                        "new_handle":    new_h,
                        "snapshot_date": archived["date"],
                        "archive_url":   archived["archive_url"],
                    })
        else:
            for old_h in removed:
                historical_only.append({
                    "platform":      plat,
                    "handle":        old_h,
                    "snapshot_date": archived["date"],
                    "archive_url":   archived["archive_url"],
                })

    return {
        "snapshot_date":   archived["date"],
        "archive_url":     archived["archive_url"],
        "transitions":     transitions,
        "historical_only": historical_only,
        "mentions":        archived.get("mentions") or [],
    }


# ---------------------------------------------------------------------------
# SERP mention dorks & morphological handle similarity
# ---------------------------------------------------------------------------

def build_mention_dorks(handle: str) -> list[str]:
    """Builds engine-safe SERP dorks that surface alias/rename mentions for *handle*."""
    cleaned = (handle or "").strip().lstrip("@")
    if not cleaned:
        return []
    return [
        f'"@{cleaned}"',
        f'"{cleaned}" ("formerly" OR "aka" OR "antes")',
    ]


def _contains_handle(text: str, handle: str) -> bool:
    """
    True when *handle* appears verbatim inside *text* with non-alphanumeric
    boundaries (so ``alejo.az`` matches ``@alejo.az`` or ``/alejo.az``, never
    unrelated pages that only mention ``Alejo``).
    """
    if not text or not handle:
        return False
    pattern = r"(?<![A-Za-z0-9._-])" + re.escape(handle.lower()) + r"(?![A-Za-z0-9_-])"
    return bool(re.search(pattern, text.lower()))


def search_handle_mentions(handle: str, engine: str = "duckduckgo") -> list[dict]:
    """
    Runs SERP dorks for *handle* and returns extracted rename mentions,
    verified co-occurring handles and exact-match profile URLs from search
    results. Hits that do not actually contain *handle* (common with semantic
    engines like Tavily/Exa) are discarded to prevent unrelated-person noise.
    """
    from cli.actions import _search_with_or
    from search.engines.duckduckgosearch import SearchBlockedError

    seed_low = handle.strip().lstrip("@").lower()
    leads: list[dict] = []
    seen: set[tuple[str, str]] = set()

    for query in build_mention_dorks(handle):
        try:
            hits = _search_with_or(engine, pages=1, start_page=1, query=query) or []
        except SearchBlockedError as e:
            _log.debug("SERP mention dorks halted (search blocked): %s", e)
            break
        except Exception as e:
            _log.debug("SERP mention dork failed (%s): %s", query, e)
            continue

        for hit in hits:
            link = (hit.get("link") or "").strip()
            snippet = " ".join(
                f"{hit.get('title') or ''} {hit.get('description') or ''}".split()
            )
            combined = f"{link} {snippet}"

            # Filter out fuzzy/semantic hits that do not actually contain the seed handle
            if not _contains_handle(combined, seed_low):
                continue

            # Explicit rename phrasing in title/snippet
            for mention in extract_rename_mentions(snippet):
                cand = mention["handle"]
                if cand.lower() == seed_low:
                    continue
                key = ("serp_mention", cand.lower())
                if key not in seen:
                    seen.add(key)
                    leads.append({
                        "handle":  cand,
                        "kind":    "serp_mention",
                        "source":  link,
                        "context": mention["context"],
                    })

            # Profile URLs returned directly by the search hit
            url_handle = extract_handle_from_url(link)
            if url_handle:
                if url_handle[1].lower() == seed_low:
                    key = ("serp_own_profile", link.lower())
                    if key not in seen:
                        seen.add(key)
                        leads.append({
                            "handle":   url_handle[1],
                            "platform": url_handle[0],
                            "kind":     "serp_own_profile",
                            "source":   link,
                            "context":  snippet[:160],
                        })
                else:
                    key = ("serp_profile", url_handle[1].lower())
                    if key not in seen:
                        seen.add(key)
                        leads.append({
                            "handle":   url_handle[1],
                            "platform": url_handle[0],
                            "kind":     "serp_profile",
                            "source":   link,
                            "context":  snippet[:160],
                        })

            # Co-occurring @handles in snippets mentioning the seed handle
            if _contains_handle(snippet, seed_low):
                for match in _PLAIN_AT_HANDLE_RE.finditer(snippet):
                    cand = match.group(1)
                    if cand.lower() == seed_low or not _is_valid_handle(cand):
                        continue
                    key = ("serp_cooccur", cand.lower())
                    if key not in seen:
                        seen.add(key)
                        leads.append({
                            "handle":  cand,
                            "kind":    "serp_cooccur",
                            "source":  link,
                            "context": snippet[:160],
                        })

    return leads


_SEP_RE = re.compile(r"[._-]+")
_TRAILING_DIGITS_RE = re.compile(r"\d+$")


def handle_similarity(handle_a: str, handle_b: str) -> float:
    """
    Morphological similarity between two handles in ``[0.0, 1.0]``.
    Strips separators (``.``, ``_``, ``-``) and compares both full normalised
    strings and digit-trimmed stems so ``juan.dev`` ↔ ``juandev_99`` scores high
    while unrelated handles stay low.
    """
    a = _SEP_RE.sub("", (handle_a or "").strip().lstrip("@").lower())
    b = _SEP_RE.sub("", (handle_b or "").strip().lstrip("@").lower())
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    full_ratio = difflib.SequenceMatcher(None, a, b).ratio()
    stem_a = _TRAILING_DIGITS_RE.sub("", a)
    stem_b = _TRAILING_DIGITS_RE.sub("", b)
    stem_ratio = (
        difflib.SequenceMatcher(None, stem_a, stem_b).ratio()
        if len(stem_a) >= 4 and len(stem_b) >= 4
        else 0.0
    )
    return round(max(full_ratio, stem_ratio * 0.92), 3)
