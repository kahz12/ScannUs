"""
analysis/tech_scanner.py — Web technology fingerprinting.

Engine priority:
  1. ``wappalyzer`` (s0md3v/wappalyzer-next) — maintained signature database.
       Its "full" mode loads the page in Playwright's Chromium and sees what
       scripts render; without a browser the scan drops to the "balanced"
       HTTP mode, which also reads DNS records and robots.txt.
  2. ``WebTech`` — fallback when wappalyzer is not installed or finds nothing.

Public API:
  ``tech_scan(url)``                 — print a styled Rich table.
  ``detect_technologies(url)``       — return a list of ``(name, version, category)``.
"""

import importlib.util
import os
import sys
import warnings

import requests

from cli.ui import console, THEME, print_info, print_warn, print_error, make_table
from core.net_safety import UnsafeURLError, validate_target_url


# ---------------------------------------------------------------------------
# Optional backends — detected once at import time
# ---------------------------------------------------------------------------

# wappalyzer pulls in Playwright, so it is imported only when a scan runs.
_HAS_WAPPALYZER = importlib.util.find_spec("wappalyzer") is not None

try:
    # On import, webtech creates its data folder but not the parent folders,
    # which a new Linux system may not have yet.
    if sys.platform not in ("win32", "darwin"):
        os.makedirs(os.getenv("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
                    exist_ok=True)
    from webtech import WebTech  # type: ignore
    _HAS_WEBTECH = True
except Exception:
    _HAS_WEBTECH = False


_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    )
}


# ---------------------------------------------------------------------------
# Detection backends
# ---------------------------------------------------------------------------

def _tls_check(url: str) -> None:
    """
    Warns when *url* fails certificate verification. The wappalyzer package
    turns verification off in every mode, so this is the only check the scan
    gets; the scan itself goes ahead either way.
    """
    if not url.lower().startswith("https://"):
        return
    try:
        requests.head(url, headers=_HEADERS, timeout=12, allow_redirects=True, verify=True)
    except requests.exceptions.SSLError:
        print_warn(f"TLS verification failed for {url} — the scan continues "
                   "without certificate checks.")
    except requests.exceptions.RequestException:
        pass


def _wappalyzer_scan(url: str, mode: str) -> list[tuple[str, str, str]]:
    """Runs one wappalyzer scan mode and returns ``(name, version, category)`` rows."""
    import urllib3
    import wappalyzer

    with warnings.catch_warnings():
        # The package requests pages with verify=False; _tls_check reports that once.
        warnings.simplefilter("ignore", urllib3.exceptions.InsecureRequestWarning)
        result = wappalyzer.analyze(url, scan_type=mode, timeout=30) or {}
    # Results are keyed by URL, the final one after redirects when it differs.
    payload = result.get(url) or (next(iter(result.values())) if result else {})
    return [
        (name, str((meta or {}).get("version") or ""),
         ", ".join(str(c) for c in (meta or {}).get("categories") or []))
        for name, meta in (payload or {}).items()
    ]


def _detect_wappalyzer(url: str) -> tuple[str, list[tuple[str, str, str]]]:
    """
    Fingerprints *url* with the browser scan, or the HTTP scan when no browser
    can start. Returns the mode used and the technologies found.
    """
    _tls_check(url)
    try:
        return "full", _wappalyzer_scan(url, "full")
    except Exception as e:
        print_warn(f"Browser scan unavailable ({str(e).splitlines()[0][:120]}) — "
                   "using the HTTP scan. `playwright install chromium` enables it.")
    try:
        return "balanced", _wappalyzer_scan(url, "balanced")
    except Exception as e:
        print_warn(f"Wappalyzer scan failed: {e}")
        return "balanced", []


def _detect_webtech(url: str) -> list[tuple[str, str, str]]:
    """Fingerprint via WebTech (legacy fallback)."""
    if not _HAS_WEBTECH:
        return []
    try:
        # Without "json", WebTech returns a plain-text report.
        wt = WebTech(options={"timeout": 12, "json": True})
        report = wt.start_from_url(url, timeout=12)
    except Exception as e:
        print_warn(f"WebTech error: {e}")
        return []

    return _parse_webtech_report(report)


def _parse_webtech_report(report) -> list[tuple[str, str, str]]:
    """Normalise WebTech's varied output shapes into (name, version, category)."""
    if report is None:
        return []

    if hasattr(report, "tech"):
        out: list[tuple[str, str, str]] = []
        for t in report.tech:
            name = getattr(t, "name", str(t))
            version = getattr(t, "version", "") or ""
            cats = getattr(t, "cats", None) or getattr(t, "categories", [])
            out.append((name, version, _resolve_webtech_category(cats)))
        return out

    if isinstance(report, dict):
        # WebTech's JSON report: {"tech": [{"name": ..., "version": ...}], "headers": [...]}
        if isinstance(report.get("tech"), list):
            return [
                (t["name"], str(t.get("version") or ""), _infer_category_from_name(t["name"]))
                for t in report["tech"]
                if isinstance(t, dict) and t.get("name")
            ]
        return [(name, str(v or ""), _infer_category_from_name(name)) for name, v in report.items()]

    return []


_WEBTECH_CAT_MAP = {
    1: "CMS", 2: "Message Boards", 3: "Database Manager",
    4: "Documentation", 5: "Widget", 6: "Ecommerce",
    7: "Photo Gallery", 8: "Wiki", 9: "Hosting Panels",
    10: "Analytics", 11: "Blog", 12: "JavaScript Framework",
    13: "Issue Tracker", 14: "Video", 22: "Web Framework",
    23: "Web Server", 24: "Cache", 25: "Rich Text Editor",
    26: "JavaScript Graphics", 31: "CDN", 34: "Database",
    41: "Search Engines", 42: "Web Mail", 58: "Security",
    62: "Programming Language",
}


def _resolve_webtech_category(cats) -> str:
    if not cats:
        return ""
    first = cats[0] if isinstance(cats, (list, tuple)) else cats
    if isinstance(first, int):
        return _WEBTECH_CAT_MAP.get(first, f"Cat {first}")
    return str(first)


def _infer_category_from_name(name: str) -> str:
    name_lower = name.lower()
    if any(k in name_lower for k in ("apache", "nginx", "iis", "caddy", "lighttpd")):
        return "Web Server"
    if any(k in name_lower for k in ("wordpress", "joomla", "drupal", "magento", "shopify")):
        return "CMS"
    if any(k in name_lower for k in ("react", "vue", "angular", "jquery", "bootstrap")):
        return "JavaScript Framework"
    if any(k in name_lower for k in ("php", "python", "ruby", "java", "node")):
        return "Programming Language"
    if any(k in name_lower for k in ("google analytics", "hotjar", "mixpanel", "segment")):
        return "Analytics"
    if any(k in name_lower for k in ("cloudflare", "akamai", "fastly", "cdn")):
        return "CDN"
    return "Technology"


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def detect_technologies(url: str) -> tuple[str, list[tuple[str, str, str]]]:
    """
    Returns a tuple ``(backend_name, technologies)`` where ``technologies`` is
    a list of ``(name, version, category)`` entries.
    """
    try:
        url = validate_target_url(url)
    except UnsafeURLError as e:
        print_error(f"Technology scan blocked: {e}")
        return ("none", [])

    if _HAS_WAPPALYZER:
        mode, techs = _detect_wappalyzer(url)
        if techs:
            return (f"Wappalyzer ({mode})", techs)

    if _HAS_WEBTECH:
        techs = _detect_webtech(url)
        if techs:
            return ("WebTech", techs)

    return ("none", [])


def tech_scan(url: str) -> tuple[str, list[tuple[str, str, str]]]:
    """
    Fingerprints a URL, renders the result as a styled Rich table, and returns
    what :func:`detect_technologies` found.
    """
    if not (_HAS_WAPPALYZER or _HAS_WEBTECH):
        print_error("No fingerprinting backend available. "
                    "Install one of: 'wappalyzer' or 'webtech'.")
        return ("none", [])

    print_info(f"Scanning technology stack: {url}")

    backend, technologies = detect_technologies(url)
    if not technologies:
        print_warn("No technologies detected — the site may block fingerprinting.")
        return (backend, technologies)

    tbl = make_table(
        f"Technology Stack  [{THEME['DIM']}]{url} · via {backend}[/]",
        ("Technology", THEME["PRIMARY"]),
        ("Version",    "green"),
        ("Category",   THEME["DIM"]),
        show_lines=False,
    )
    for name, version, category in sorted(technologies, key=lambda x: (x[2] or "zzz", x[0].lower())):
        tbl.add_row(name, version or "—", category or "Unknown")

    console.print()
    console.print(tbl)
    console.print(f"  [{THEME['DIM']}]Total: {len(technologies)} technologies detected · backend: {backend}[/]")
    return (backend, technologies)
