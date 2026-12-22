"""
core/planner.py — the tools of the OSINT investigation loop.

Contains the step model (:class:`PlanStep`), the whitelist of read-only tools
the loop in :meth:`core.ai_agent.IAAgent.investigate` may choose from
(``TOOL_CATALOG``), and the per-tool dispatchers that actually execute a step
(``TOOL_DISPATCH``).

Each dispatcher returns ``{status, summary, data}``. ``data`` is what the model
reads before choosing the next step, so it has to carry the useful result of
the tool. Sensitive values stay out of it in two layers: extracted evidence
goes through :func:`_evidence_digest`, and
:meth:`core.ai_agent.IAAgent._run_tool` then replaces any card number, national
ID or secret still present in the text with ``[withheld: <category>]``.

This module is intentionally decoupled from the LLM providers and from
:class:`~core.ai_agent.IAAgent`: every dispatcher receives the agent instance
as a parameter (``ia_agent``) rather than importing it, and all heavy /
circular-prone imports are done lazily inside each dispatcher.
"""

from dataclasses import asdict, dataclass, field
from typing import Any, Callable

from core import state
from core.findings import EVIDENCE_KINDS, get_hub


# ---------------------------------------------------------------------------
# Step model
# ---------------------------------------------------------------------------

@dataclass
class PlanStep:
    """One tool call chosen by the model."""
    tool: str
    args: dict = field(default_factory=dict)
    rationale: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "PlanStep":
        raw_args = d.get("args")
        return cls(
            tool=str(d.get("tool", "")).strip(),
            args=dict(raw_args) if isinstance(raw_args, dict) else {},
            rationale=str(d.get("rationale", "")).strip(),
        )


# ---------------------------------------------------------------------------
# OR in search queries (shared with search.engines.query_ops)
# ---------------------------------------------------------------------------

from search.engines.query_ops import (
    MAX_OR_SEARCHES as _MAX_OR_SEARCHES,
    OR_EXPANSION_LIMIT as _OR_EXPANSION_LIMIT,  # noqa: F401
    or_alternatives as _or_alternatives,
    query_tokens as _query_tokens,  # noqa: F401
)


def _or_note(queries: list[str], ran: list[str], failed: int) -> str:
    """Tells the model how an ``OR`` query was split, and what did not run."""
    if len(queries) == 1:
        return ""
    note = f"OR split into {len(ran)} separate searches"
    if failed:
        note += f", {failed} failed"
    skipped = queries[len(ran):]
    if skipped:
        note += "; not run: " + " | ".join(_truncate(q, 60) for q in skipped)
    return note


# ---------------------------------------------------------------------------
# What the model is allowed to see
# ---------------------------------------------------------------------------

# Evidence categories shown to the model in full, because they are what the
# next step pivots on. Every other category (cards, bank accounts, national IDs,
# leaked secrets, wallets…) stays in the local case and reaches the model
# provider only as a count in ``withheld_counts``.
_SHAREABLE_CATEGORIES = frozenset(EVIDENCE_KINDS) | {"presidio_person", "presidio_location"}
_DIGEST_LIMIT = 40


def _evidence_digest(records: list[dict]) -> dict:
    """Summarises evidence for the model, withholding sensitive values."""
    shared = [r for r in records if r["category"] in _SHAREABLE_CATEGORIES]
    withheld: dict[str, int] = {}
    for record in records:
        if record["category"] not in _SHAREABLE_CATEGORIES:
            withheld[record["category"]] = withheld.get(record["category"], 0) + 1
    return {
        "total": len(records),
        "findings": [
            {key: record[key] for key in ("category", "value", "confidence", "source")}
            for record in shared[:_DIGEST_LIMIT]
        ],
        "withheld_counts": withheld,
    }


def _recon_digest(report: dict) -> dict:
    """Keeps the parts of a recon report that can lead to the next step."""
    whois = report.get("whois") or {}
    return {
        "target":     report.get("target"),
        "registrar":  whois.get("registrar"),
        "emails":     whois.get("emails"),
        "dns":        report.get("dns"),
        "tls_names":  (report.get("tls") or {}).get("san"),
        "subdomains": (report.get("subdomains") or [])[:30],
    }


# Whitelisted, read-only OSINT tools the investigation loop may choose from.
TOOL_CATALOG: dict[str, dict] = {
    "search": {
        "desc": "Run a SERP search and return the list of titles/URLs/snippets.",
        "args": {
            "query":  "str (required) — search string, dork operators welcome; "
                      f"each OR alternative runs as its own search (at most {_MAX_OR_SEARCHES})",
            "engine": "str — duckduckgo | brave | tavily | exa (default: duckduckgo)",
            "pages":  "int — SERP pages to retrieve (default: 1)",
        },
    },
    "deep_search": {
        "desc": "Search, then crawl each URL and extract PII + leaked secrets "
                "(emails, phones, IBANs, credit cards, DNIs, CUITs, RFCs, SSNs, "
                "CPF, SIN, Colombian CC/TI/CE and NIT, "
                "AWS/GitHub/Slack/Stripe/Google API keys, JWTs, "
                "private keys, BTC/ETH wallets, public IPs).",
        "args": {
            "query":  "str (required) — each OR alternative runs as its own deep "
                      f"search (at most {_MAX_OR_SEARCHES})",
            "engine": "str — duckduckgo | brave | tavily | exa (default: duckduckgo)",
        },
    },
    "extract_pii": {
        "desc": "Fetch a single URL and extract identifiers + leaked secrets "
                "(emails, phones, IBANs, credit cards, DNIs, CUITs, RFCs, SSNs, "
                "CPF, SIN, Colombian CC/TI/CE and NIT, "
                "AWS/GitHub/Slack/Stripe/Google API keys, JWTs, "
                "private keys, BTC/ETH wallets, public IPs).",
        "args": {"url": "str (required)"},
    },
    "tech_scan": {
        "desc": "Fingerprint the web-technology stack of a URL (CMS, frameworks, "
                "analytics, CDNs).",
        "args": {"url": "str (required)"},
    },
    "username_enum": {
        "desc": "Enumerate social-network accounts for a handle via Sherlock/Maigret "
                "(400+ sites).",
        "args": {
            "username": "str (required)",
            "backend":  "str — auto | sherlock | maigret (default: auto)",
        },
    },
    "identity_graph": {
        "desc": "Deep username correlation and handle-change detection: inspects "
                "profile redirects, canonical/rel=me/JSON-LD links, avatar hashes, "
                "Wayback historical link swaps and SERP mentions to surface related "
                "or renamed usernames with auditable confidence scores.",
        "args": {
            "username":    "str (required)",
            "backend":     "str — auto | sherlock | maigret (default: auto)",
            "engine":      "str — duckduckgo | brave | tavily | exa (default: duckduckgo)",
            "max_pivots":  "int — max candidate aliases to expand (0..3, default: 1)",
            "cross_cases": "bool — also check overlaps in other saved cases (default: false)",
        },
    },
    "email_enum": {
        # Complements hibp_account: HIBP says where an email LEAKED;
        # email_enum says where it's currently REGISTERED on live services.
        "desc": "Enumerate service registrations for an email via Holehe "
                "(~120 sites: Instagram, Twitter, Pinterest, Spotify, etc.). "
                "Complements hibp_account — HIBP surfaces leaks, email_enum "
                "surfaces current registrations.",
        "args": {
            "email":     "str (required)",
            "only_used": "bool — show only claimed accounts (default: true)",
        },
    },
    "phone_osint": {
        # Offline, keyless, instant — backed by libphonenumber metadata.
        "desc": "Resolve offline intelligence for a phone number via libphonenumber: "
                "validity, country/region, geographic location, carrier, time zones "
                "and line type (mobile/fixed/VoIP). Also returns an OSINT footprint "
                "(search dorks + lookup links). No network call, no API key.",
        "args": {
            "phone":  "str (required) — ideally E.164, e.g. +14155552671",
            "region": "str — optional ISO-3166 hint (e.g. US) for national-format numbers",
        },
    },
    "screenshot": {
        "desc": "Capture a full-page screenshot of a URL using a headless browser.",
        "args": {"url": "str (required)"},
    },
    "wayback": {
        "desc": "Look up the URL's history on the Wayback Machine (CDX timeline).",
        "args": {"url": "str (required)"},
    },
    "wayback_fetch": {
        "desc": "Fetch the raw archived content of a URL at a specific Wayback "
                "snapshot. Returns the visible text along with status/MIME/size.",
        "args": {
            "url":       "str (required)",
            "timestamp": "str — CDX timestamp or 'latest'|'earliest'|YYYY|YYYY-MM",
        },
    },
    "wayback_extract": {
        "desc": "Fetch a Wayback snapshot and run the full PII/secret extractor "
                "on it. Surfaces identifiers/credentials that may have been "
                "scrubbed from the live site.",
        "args": {
            "url":       "str (required)",
            "timestamp": "str — CDX timestamp or 'latest'|'earliest'|YYYY|YYYY-MM",
        },
    },
    "wayback_diff": {
        "desc": "Diff two Wayback snapshots of a URL by their visible text. "
                "Returns added/removed line counts plus a unified diff.",
        "args": {
            "url":  "str (required)",
            "ts_a": "str (required) — CDX timestamp or fuzzy spec",
            "ts_b": "str (required) — CDX timestamp or fuzzy spec",
        },
    },
    "summarize_url": {
        "desc": "Fetch a URL's main content and ask the LLM to summarise it.",
        "args": {"url": "str (required)"},
    },
    "domain_recon": {
        "desc": "Full domain recon: WHOIS + DNS + email auth + TLS + HTTP "
                "security headers + subdomains (crt.sh) [+ Shodan if key set].",
        "args": {"target": "str (required) — domain or URL"},
    },
    "whois": {
        "desc": "WHOIS lookup: registrar, creation/expiry dates, nameservers, contacts.",
        "args": {"domain": "str (required)"},
    },
    "dns_records": {
        "desc": "DNS records (A, AAAA, MX, NS, TXT, SOA, CNAME, CAA).",
        "args": {"domain": "str (required)"},
    },
    "tls_certificate": {
        "desc": "Inspect the TLS certificate of a host: subject, SANs, validity.",
        "args": {"host": "str (required)", "port": "int (default 443)"},
    },
    "http_security_headers": {
        "desc": "Report which HTTP hardening headers are present/missing on a URL.",
        "args": {"url": "str (required)"},
    },
    "subdomains": {
        "desc": "Passive subdomain enumeration via Certificate Transparency (crt.sh).",
        "args": {"domain": "str (required)"},
    },
    "reverse_image": {
        "desc": "Multi-engine reverse image search (TinEye API + Bing Visual "
                "Search API + Yandex scraping + manual lookup URLs). Every "
                "engine is independent; the manual-URL tier always returns.",
        "args": {
            "url":     "str (required) — public URL of the target image",
            "engines": "list[str] — optional whitelist: tineye | bing | yandex | manual",
        },
    },
    # --- HIBP tools ----------------------------------------------------------
    # Have I Been Pwned lookups. Only hibp_account needs HIBP_API_KEY; the
    # domain, breach and password lookups are free. Results are cached (see
    # analysis.hibp), so a repeated call does not spend another request.
    "hibp_account": {
        "desc": "Have I Been Pwned: list every breach (and optionally pastes) "
                "containing a target email address. Requires HIBP_API_KEY.",
        "args": {
            "email":          "str (required)",
            "include_pastes": "bool — default true",
        },
    },
    "hibp_domain": {
        # Free endpoint — no API key needed, so it suits an early step, before
        # the paid per-account lookup.
        "desc": "Have I Been Pwned: list breaches affecting a domain. "
                "Free endpoint, no API key required.",
        "args": {"domain": "str (required)"},
    },
    "hibp_breach": {
        # A follow-up to hibp_account: once a breach name is known, its full
        # metadata (data classes, verification status, size) shows what was
        # exposed.
        "desc": "Have I Been Pwned: detailed metadata for a single named "
                "breach (size, data classes, verified flag, description).",
        "args": {"name": "str (required) — e.g. 'Adobe', 'LinkedIn'"},
    },
    "hibp_password": {
        # Only the hash is offered: a cleartext password would pass through the
        # model provider and appear in the steps shown on screen.
        "desc": "Pwned Passwords k-anonymity lookup: returns how many times "
                "a password hash has been seen across known breaches. Only the "
                "first 5 chars of the SHA-1 are sent.",
        "args": {
            "sha1": "str (required) — pre-computed 40-char SHA-1 hex",
        },
    },
    # --- Local Visual Intelligence tools (read-only, privacy-preserving) -----
    "vision_search_text": {
        "desc": "Search locally indexed visual intelligence (scraped images & "
                "video keyframes) by natural-language description using local "
                "CLIP embeddings. Returns only redacted metadata digests — "
                "no image bytes or biometric vectors leave the host.",
        "args": {
            "query":     "str (required) — visual description (e.g. 'passport', 'red motorcycle')",
            "top_k":     "int — max results to return (1..20, default: 8)",
            "case_name": "str — optional saved case filter",
        },
    },
    "vision_case_summary": {
        "desc": "Summarise locally indexed visual intelligence (media count, "
                "recurring face clusters, GPS-tagged assets, queue status) "
                "for a case or globally. Read-only, fully local.",
        "args": {
            "case_name": "str — optional case filter (blank for global summary)",
        },
    },
    "vision_web_face_search": {
        "desc": "Search the web for where a PUBLIC image URL's photo or face "
                "appears online, then verify every candidate locally using "
                "ArcFace biometrics + 256-bit PDQ to filter out false positives. "
                "Accepts ONLY public http(s) URLs (never uploads local disk files).",
        "args": {
            "image_url": "str (required) — public http(s) URL of the target image/avatar",
            "hint":      "str — optional name/handle/domain hint to broaden image discovery",
            "case_name": "str — optional case tag for recorded sightings",
        },
    },
    "vision_crawl_domain_faces": {
        "desc": "Crawl a single public http(s) domain (respecting robots.txt, "
                "sitemap.xml, and 14-day no-face cache) to hunt for a target "
                "cluster:<id> or public reference image URL, returning only "
                "redacted match digests.",
        "args": {
            "url":       "str (required) — public http(s) start URL of the domain",
            "target":    "str — optional cluster:<id> or public http(s) reference image URL",
            "max_depth": "int — max link depth (0..2, default: 1)",
            "max_pages": "int — max pages to crawl (1..25, default: 15)",
            "case_name": "str — optional saved case tag",
        },
    },
}


def _truncate(value: Any, limit: int = 220) -> str:
    text = str(value)
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _format_catalog_for_prompt() -> str:
    """
    Human-readable tool catalog embedded into the planner prompt.

    The ``engine`` argument lists only the engines that can search right now,
    so the model does not spend a step on one without a key or credit.
    """
    from search.engines import available_engines
    engines = "str — " + " | ".join(available_engines()) + " (default: duckduckgo)"
    lines: list[str] = []
    for name, meta in TOOL_CATALOG.items():
        lines.append(f"- {name}: {meta['desc']}")
        for arg_name, arg_desc in meta["args"].items():
            lines.append(f"    · {arg_name}: {engines if arg_name == 'engine' else arg_desc}")
    return "\n".join(lines)


def _unusable_engine(engine: str, tool: str) -> dict | None:
    """A failed step result when *engine* cannot search now, naming the engines that can."""
    import os
    from search.engines import API_KEY_VARS, available_engines, unavailable_engines
    available = available_engines()
    if engine in available:
        return None
    reason = unavailable_engines().get(engine)
    if not reason and engine in API_KEY_VARS and not os.getenv(API_KEY_VARS[engine]):
        reason = f"{API_KEY_VARS[engine]} is not set"
    why = f" ({reason})" if reason else ""
    return {"status":  "error",
            "summary": f"{tool}: engine '{engine}' cannot search now{why}; "
                       f"use one of: {', '.join(available)}"}


# ---------------------------------------------------------------------------
# Tool dispatchers — lazy imports to avoid circular deps at import-time
# ---------------------------------------------------------------------------

def _dispatch_search(args: dict, ia_agent) -> dict:
    from cli.actions import get_search_engine
    query = (args.get("query") or "").strip()
    if not query:
        return {"status": "error", "summary": "search: missing 'query'"}
    engine = (args.get("engine") or "duckduckgo").lower()
    unusable = _unusable_engine(engine, "search")
    if unusable:
        return unusable
    try:
        pages = int(args.get("pages") or 1)
    except (TypeError, ValueError):
        pages = 1
    queries = _or_alternatives(query)
    ran = queries[:_MAX_OR_SEARCHES]
    results: list[dict] = []
    seen_links: set[str] = set()
    failures: list[str] = []
    for q in ran:
        try:
            hits = get_search_engine(engine, pages, 1, q) or []
        except Exception as e:
            failures.append(f"search failed: {e}")
            continue
        for hit in hits:
            link = hit.get("link")
            if link and link in seen_links:
                continue
            if link:
                seen_links.add(link)
            results.append(hit)
    if len(failures) == len(ran):
        return {"status": "error", "summary": failures[0]}
    state.add_results(results)
    get_hub().ingest_results(results, source="planner")
    top = [r.get("title", "") for r in results[:5]]
    summary = f"{len(results)} hits · top: " + " | ".join(_truncate(t, 60) for t in top)
    if engine == "duckduckgo":
        from search.engines import API_KEY_VARS, available_engines, is_temporarily_blocked
        if is_temporarily_blocked("duckduckgo"):
            fb = next((n for n in available_engines() if n in API_KEY_VARS), None)
            if fb:
                summary = f"[via {fb}; duckduckgo blocked] {summary}"
    note = _or_note(queries, ran, len(failures))
    return {
        "status":  "ok",
        "summary": f"{note} · {summary}" if note else summary,
        "data":    {"results": [
            {key: r.get(key) for key in ("title", "link", "description")}
            for r in results[:10]
        ]},
    }


def _dispatch_deep_search(args: dict, ia_agent) -> dict:
    from cli.actions import do_deep_search
    query = (args.get("query") or "").strip()
    if not query:
        return {"status": "error", "summary": "deep_search: missing 'query'"}
    engine = (args.get("engine") or "duckduckgo").lower()
    unusable = _unusable_engine(engine, "deep_search")
    if unusable:
        return unusable
    evidence = state.CURRENT_CASE.setdefault("evidence", [])
    known = len(evidence)
    queries = _or_alternatives(query)
    ran = queries[:_MAX_OR_SEARCHES]
    count = 0
    failures: list[str] = []
    crawled: set[str] = set()   # alternatives often share results
    for q in ran:
        try:
            results = do_deep_search(q, engine, pages=1, start_page=1, skip_links=crawled)
        except Exception as e:
            failures.append(f"deep_search failed: {e}")
            continue
        if results is None:
            failures.append("deep search failed")
        else:
            count += len(results)
    if len(failures) == len(ran):
        return {"status": "error", "summary": failures[0]}
    found = evidence[known:]
    summary = f"deep search over {count} URLs: {len(found)} new value(s)"
    note = _or_note(queries, ran, len(failures))
    return {
        "status":  "ok",
        "summary": f"{note} · {summary}" if note else summary,
        "data":    {"count": count, **_evidence_digest(found)},
    }


def _dispatch_extract_pii(args: dict, ia_agent) -> dict:
    from analysis.web_analyzer import get_text_from_url
    from search.smart_search import build_evidence, extract_information, flatten_extracted
    url = (args.get("url") or "").strip()
    if not url:
        return {"status": "error", "summary": "extract_pii: missing 'url'"}
    text = get_text_from_url(url)
    if not text:
        return {"status": "error", "summary": f"could not fetch {url}"}
    data = extract_information(text)
    if not data:
        return {"status": "ok", "summary": f"{url}: no identifiers found", "data": {}}
    records = build_evidence(data, text, url, "planner:extract_pii")
    state.add_evidence(records)
    get_hub().ingest_evidence(records)
    counts = {k: len(v) for k, v in flatten_extracted(data).items()}
    return {
        "status":  "ok",
        "summary": "extracted: " + ", ".join(f"{k}×{n}" for k, n in counts.items()),
        "data":    _evidence_digest(records),
    }


def _dispatch_tech_scan(args: dict, ia_agent) -> dict:
    from analysis.tech_scanner import tech_scan
    url = (args.get("url") or "").strip()
    if not url:
        return {"status": "error", "summary": "tech_scan: missing 'url'"}
    try:
        backend, technologies = tech_scan(url)
    except Exception as e:
        return {"status": "error", "summary": f"tech_scan failed: {e}"}
    names = ", ".join(name for name, _, _ in technologies[:8]) or "nothing detected"
    return {
        "status":  "ok",
        "summary": f"tech_scan {url}: {len(technologies)} technologies ({names})",
        "data":    {"backend": backend, "technologies": [
            {"name": name, "version": version, "category": category}
            for name, version, category in technologies
        ]},
    }


def _dispatch_username_enum(args: dict, ia_agent) -> dict:
    from search.username_enum import username_enum
    from core.unified import from_username_enum
    username = (args.get("username") or "").strip()
    if not username:
        return {"status": "error", "summary": "username_enum: missing 'username'"}
    backend = (args.get("backend") or "auto").lower()
    try:
        results = username_enum(username, backend=backend)
    except Exception as e:
        return {"status": "error", "summary": f"username_enum failed: {e}"}
    if results is None:
        return {"status": "error",
                "summary": "username_enum: no backend installed or empty input"}
    get_hub().ingest_username_enum(results, source="planner")
    records = from_username_enum(username, results)
    return {
        "status":  "ok",
        "summary": f"username_enum: {len(records)} claimed account(s) for @{username}",
        "data":    {"count": len(records), "records": records},
    }


def _dispatch_identity_graph(args: dict, ia_agent) -> dict:
    from analysis.identity_graph import investigate_username_identity
    username = (args.get("username") or "").strip().lstrip("@")
    if not username:
        return {"status": "error", "summary": "identity_graph: missing 'username'"}
    engine = (args.get("engine") or "duckduckgo").lower()
    unusable = _unusable_engine(engine, "identity_graph")
    if unusable:
        return unusable
    backend = (args.get("backend") or "auto").lower()
    try:
        max_pivots = max(0, min(3, int(args.get("max_pivots", 1))))
    except (TypeError, ValueError):
        max_pivots = 1
    cross_cases = args.get("cross_cases", False)
    if isinstance(cross_cases, str):
        cross_cases = cross_cases.strip().lower() in ("1", "true", "yes")
    try:
        report = investigate_username_identity(
            username,
            backend=backend,
            engine=engine,
            max_pivots=max_pivots,
            cross_cases=bool(cross_cases),
            ia_agent=None,
        )
    except Exception as e:
        return {"status": "error", "summary": f"identity_graph failed: {e}"}
    if not report:
        return {"status": "error", "summary": f"identity_graph: could not analyse @{username}"}
    candidates = report.get("candidates") or []
    nodes = report.get("nodes") or []
    profiles = [n["value"] for n in nodes if n.get("kind") == "profile"]
    avatars = [
        {"sha256": (n.get("meta") or {}).get("sha256") or n.get("value"),
         "dhash":  (n.get("meta") or {}).get("dhash")}
        for n in nodes if n.get("kind") == "avatar"
    ]
    selectors = {
        kind: [n["value"] for n in nodes if n.get("kind") == kind]
        for kind in ("email", "domain", "phone", "wallet")
    }
    selectors = {k: v for k, v in selectors.items() if v}
    skipped_fps = report.get("skipped_false_positives") or []

    top = ", ".join(
        f"@{c['handle']} ({int(c['score'] * 100)}% {c['relation']})"
        for c in candidates[:5]
    ) or "no related aliases found"
    parts = [f"identity_graph @{username}: {len(profiles)} verified profile(s)"]
    if profiles:
        parts.append("(" + ", ".join(profiles[:6]) + ")")
    if avatars:
        parts.append(f"· {len(avatars)} avatar(s) hashed")
    if skipped_fps:
        fp_urls = ", ".join(f"{fp.get('url')} -> {fp.get('canonical_url')}" for fp in skipped_fps[:3])
        parts.append(f"· {len(skipped_fps)} false-positive route(s) discarded ({fp_urls})")
    parts.append(f"· {len(candidates)} alias candidate(s): {top}")
    return {
        "status":  "ok",
        "summary": " ".join(parts),
        "data":    {
            "seed_handle":             report.get("seed_handle"),
            "expanded_handles":        report.get("expanded_handles"),
            "verified_profiles":       profiles[:20],
            "avatars_hashed":          avatars[:10],
            "selectors":               selectors,
            "skipped_false_positives": skipped_fps[:10],
            "candidates":              candidates[:15],
            "cross_case_matches":      report.get("cross_case_matches") or [],
            "html_path":               report.get("html_path"),
        },
    }


def _dispatch_email_enum(args: dict, ia_agent) -> dict:
    from search.email_enum import email_enum, HOLEHE_AVAILABLE
    from core.unified import from_email_enum
    email = (args.get("email") or "").strip()
    if not email:
        return {"status": "error", "summary": "email_enum: missing 'email'"}
    if not HOLEHE_AVAILABLE:
        return {"status": "error",
                "summary": "email_enum: holehe not installed (pip install holehe)"}
    only_used = bool(args.get("only_used", True))
    try:
        results = email_enum(email, only_used=only_used)
    except Exception as e:
        return {"status": "error", "summary": f"email_enum failed: {e}"}
    if results is None:
        return {"status": "error",
                "summary": f"email_enum: holehe could not check any service for {email}"}
    get_hub().ingest_email_enum(results, source="planner")
    records = from_email_enum(email, results)
    claimed = [r for r in records if r["status"] == "claimed"]
    unchecked = sum(1 for r in records if r["status"] in ("rate_limited", "error"))
    summary = f"email_enum: {len(claimed)} service registration(s) found for {email}"
    if unchecked:
        summary += (f" · {unchecked} of {len(records)} service(s) could not be checked,"
                    " so the email may be registered there too")
    return {
        "status":  "ok",
        "summary": summary,
        "data":    {"claimed": len(claimed), "unchecked": unchecked, "total": len(records),
                    "records": claimed if only_used else records},
    }


def _dispatch_phone_osint(args: dict, ia_agent) -> dict:
    from search.phone_osint import phone_lookup
    from core.unified import from_phone_osint
    phone = (args.get("phone") or "").strip()
    if not phone:
        return {"status": "error", "summary": "phone_osint: missing 'phone'"}
    region = (args.get("region") or "").strip().upper() or None
    try:
        report = phone_lookup(phone, region=region)
    except Exception as e:
        return {"status": "error", "summary": f"phone_osint failed: {e}"}
    if report is None:
        return {"status": "error",
                "summary": f"phone_osint: could not parse '{phone}' as a number"}
    records = from_phone_osint(phone, report)
    get_hub().add_phone(report["e164"], source="planner:phone")
    validity = "valid" if report["valid"] else "invalid"
    return {
        "status":  "ok",
        "summary": (f"phone_osint: {report['e164']} is {validity} — "
                    f"{report.get('carrier') or 'unknown carrier'}, "
                    f"{report.get('location') or report.get('region_code') or '?'}, "
                    f"{report['line_type']}"),
        "data":    {"report": report, "records": records},
    }


def _dispatch_screenshot(args: dict, ia_agent) -> dict:
    from analysis.advanced_osint import take_screenshot
    url = (args.get("url") or "").strip()
    if not url:
        return {"status": "error", "summary": "screenshot: missing 'url'"}
    try:
        path = take_screenshot(url)
    except Exception as e:
        return {"status": "error", "summary": f"screenshot failed: {e}"}
    if not path:
        return {"status": "error", "summary": f"screenshot failed for {url}"}
    return {"status": "ok", "summary": f"screenshot captured for {url}", "data": {"path": path}}


def _dispatch_wayback(args: dict, ia_agent) -> dict:
    from analysis.advanced_osint import check_wayback_machine
    url = (args.get("url") or "").strip()
    if not url:
        return {"status": "error", "summary": "wayback: missing 'url'"}
    try:
        snapshots = check_wayback_machine(url)
    except Exception as e:
        return {"status": "error", "summary": f"wayback failed: {e}"}
    if snapshots is None:
        return {"status": "error", "summary": f"wayback lookup failed for {url}"}
    if not snapshots:
        return {"status": "ok", "summary": f"wayback: no snapshots of {url}", "data": {}}
    return {
        "status":  "ok",
        "summary": f"wayback: {len(snapshots)} snapshots of {url}, "
                   f"newest {snapshots[0]['date']}, oldest {snapshots[-1]['date']}",
        "data":    {"snapshots": len(snapshots), "newest": snapshots[:5]},
    }


def _dispatch_domain_recon(args: dict, ia_agent) -> dict:
    from analysis.domain_osint import domain_recon
    target = (args.get("target") or args.get("domain") or args.get("url") or "").strip()
    if not target:
        return {"status": "error", "summary": "domain_recon: missing 'target'"}
    try:
        report = domain_recon(target)
    except Exception as e:
        return {"status": "error", "summary": f"domain_recon failed: {e}"}
    get_hub().ingest_recon(report, source="planner:recon")
    subs = len(report.get("subdomains") or [])
    hdr  = (report.get("headers") or {}).get("score", "?")
    return {
        "status":  "ok",
        "summary": f"recon complete · {subs} subdomains · headers {hdr}",
        "data":    _recon_digest(report),
    }


def _dispatch_whois(args: dict, ia_agent) -> dict:
    from analysis.domain_osint import whois_lookup
    domain = (args.get("domain") or args.get("target") or "").strip()
    if not domain:
        return {"status": "error", "summary": "whois: missing 'domain'"}
    info = whois_lookup(domain)
    if not info:
        return {"status": "error", "summary": f"whois: no data for {domain}"}
    get_hub().ingest_recon({"whois": info}, source="planner:whois")
    return {"status": "ok",
            "summary": f"whois {domain}: registrar={info.get('registrar') or '?'}, "
                       f"expires={info.get('expires') or '?'}",
            "data":    info}


def _dispatch_dns_records(args: dict, ia_agent) -> dict:
    from analysis.domain_osint import dns_records
    domain = (args.get("domain") or args.get("target") or "").strip()
    if not domain:
        return {"status": "error", "summary": "dns_records: missing 'domain'"}
    rec = dns_records(domain)
    if not rec:
        return {"status": "error", "summary": f"dns: no records for {domain}"}
    get_hub().ingest_recon({"dns": rec}, source="planner:dns")
    summary = "dns " + ", ".join(f"{k}×{len(v)}" for k, v in rec.items())
    return {"status": "ok", "summary": summary, "data": rec}


def _dispatch_tls_certificate(args: dict, ia_agent) -> dict:
    from analysis.domain_osint import tls_certificate
    host = (args.get("host") or args.get("domain") or "").strip()
    if not host:
        return {"status": "error", "summary": "tls_certificate: missing 'host'"}
    try:
        port = int(args.get("port") or 443)
    except (TypeError, ValueError):
        port = 443
    cert = tls_certificate(host, port=port)
    if not cert:
        return {"status": "error", "summary": f"tls: handshake failed for {host}:{port}"}
    get_hub().ingest_recon({"tls": cert}, source="planner:tls")
    return {"status":  "ok",
            "summary": f"tls {host}:{port} · expires in "
                       f"{cert.get('days_left')} days · {cert.get('tls_version')}",
            "data":    cert}


def _dispatch_http_security_headers(args: dict, ia_agent) -> dict:
    from analysis.domain_osint import http_security_headers
    url = (args.get("url") or args.get("target") or "").strip()
    if not url:
        return {"status": "error", "summary": "http_security_headers: missing 'url'"}
    data = http_security_headers(url)
    if not data:
        return {"status": "error", "summary": f"headers: request failed for {url}"}
    return {"status":  "ok",
            "summary": f"headers {data.get('score')} present",
            "data":    data}


def _dispatch_subdomains(args: dict, ia_agent) -> dict:
    from analysis.domain_osint import subdomains_crtsh
    domain = (args.get("domain") or args.get("target") or "").strip()
    if not domain:
        return {"status": "error", "summary": "subdomains: missing 'domain'"}
    subs = subdomains_crtsh(domain)
    get_hub().ingest_recon({"subdomains": subs}, source="planner:crt.sh")
    return {"status":  "ok",
            "summary": f"{len(subs)} subdomain(s) from crt.sh",
            "data":    {"subdomains": subs}}


def _dispatch_wayback_fetch(args: dict, ia_agent) -> dict:
    from analysis.advanced_osint import wayback_fetch_snapshot
    url = (args.get("url") or "").strip()
    if not url:
        return {"status": "error", "summary": "wayback_fetch: missing 'url'"}
    ts = (args.get("timestamp") or "latest").strip()
    snap = wayback_fetch_snapshot(url, ts)
    if not snap:
        return {"status": "error", "summary": f"wayback_fetch: no snapshot for {url}"}
    return {
        "status":  "ok",
        "summary": f"snapshot {snap['date']} · {snap['mime']} · {snap['size']} bytes",
        "data":    {
            "timestamp":   snap["timestamp"],
            "date":        snap["date"],
            "archive_url": snap["archive_url"],
            "mime":        snap["mime"],
            "size":        snap["size"],
            "text":        _truncate(snap.get("text") or "", 4000),
        },
    }


def _dispatch_wayback_extract(args: dict, ia_agent) -> dict:
    from analysis.advanced_osint import wayback_extract_pii
    url = (args.get("url") or "").strip()
    if not url:
        return {"status": "error", "summary": "wayback_extract: missing 'url'"}
    ts = (args.get("timestamp") or "latest").strip()
    result = wayback_extract_pii(url, ts)
    if not result:
        return {"status": "error",
                "summary": f"wayback_extract: no content for {url} @ {ts}"}
    counts = result.get("counts") or {}
    summary = ("extracted from " + result["date"] + ": " +
               (", ".join(f"{k}×{v}" for k, v in counts.items()) or "no identifiers"))
    return {
        "status":  "ok",
        "summary": summary,
        "data":    {"date": result["date"], "archive_url": result["archive_url"],
                    **_evidence_digest(result["evidence"])},
    }


def _dispatch_wayback_diff(args: dict, ia_agent) -> dict:
    from analysis.advanced_osint import wayback_diff
    url = (args.get("url") or "").strip()
    ts_a = (args.get("ts_a") or "").strip()
    ts_b = (args.get("ts_b") or "").strip()
    if not (url and ts_a and ts_b):
        return {"status": "error",
                "summary": "wayback_diff: requires 'url', 'ts_a', 'ts_b'"}
    result = wayback_diff(url, ts_a, ts_b)
    if not result:
        return {"status": "error",
                "summary": "wayback_diff: could not fetch one or both snapshots"}
    return {
        "status":  "ok",
        "summary": f"{result['date_a']} -> {result['date_b']}: "
                   f"+{result['added_count']} -{result['removed_count']}"
                   + (" (identical)" if result["identical"] else ""),
        "data":    result,
    }


def _dispatch_reverse_image(args: dict, ia_agent) -> dict:
    from search.reverse_image_engines import reverse_image_aggregate
    url = (args.get("url") or args.get("image_url") or "").strip()
    if not url:
        return {"status": "error", "summary": "reverse_image: missing 'url'"}
    engines = args.get("engines")
    if isinstance(engines, str):
        engines = [e.strip() for e in engines.split(",") if e.strip()]
    try:
        results = reverse_image_aggregate(url, engines=engines)
    except Exception as e:
        return {"status": "error", "summary": f"reverse_image failed: {e}"}
    by_engine: dict[str, int] = {}
    for r in results:
        by_engine[r.get("engine", "?")] = by_engine.get(r.get("engine", "?"), 0) + 1
    breakdown = ", ".join(f"{k}×{v}" for k, v in by_engine.items()) or "no results"
    return {
        "status":  "ok",
        "summary": f"reverse_image: {len(results)} entries ({breakdown})",
        "data":    {"results": results, "by_engine": by_engine},
    }


def _dispatch_summarize_url(args: dict, ia_agent) -> dict:
    from analysis.web_analyzer import get_text_from_url, summarize_text_with_ia
    url = (args.get("url") or "").strip()
    if not url:
        return {"status": "error", "summary": "summarize_url: missing 'url'"}
    if ia_agent is None:
        return {"status": "error", "summary": "summarize_url: no AI agent available"}
    text = get_text_from_url(url)
    if not text:
        return {"status": "error", "summary": f"could not fetch {url}"}
    try:
        summary = summarize_text_with_ia(text, ia_agent)
    except Exception as e:
        return {"status": "error", "summary": f"summarize failed: {e}"}
    return {"status": "ok", "summary": _truncate(summary, 240), "data": {"full": summary}}


def _dispatch_hibp_account(args: dict, ia_agent) -> dict:
    """AI plan dispatcher for the hibp_account tool.

    Validates args, calls the data + render functions, and packages
    the result into the standard {status, summary, data} shape that
    :meth:`core.ai_agent.IAAgent.investigate` reads. The ``include_pastes``
    arg accepts truthy strings ("true", "yes", "1") as well as booleans,
    because models sometimes write a boolean as a string.
    """
    from analysis.hibp import (hibp_breached_account, hibp_pastes_for_account,
                               render_breached_account, render_pastes_for_account)
    from core.unified import from_hibp_breaches, from_hibp_pastes
    email = (args.get("email") or "").strip()
    if not email:
        # Can't look up an account with no email; the summary explains why.
        return {"status": "error", "summary": "hibp_account: missing 'email'"}
    include_pastes = args.get("include_pastes", True)
    # Handle the case where the LLM passes "false" as a string instead of False.
    if isinstance(include_pastes, str):
        include_pastes = include_pastes.strip().lower() not in ("0", "false", "no", "")
    breaches = hibp_breached_account(email)
    if breaches is None:
        # None means the API key is absent or the request failed — not just "no results".
        return {"status": "error",
                "summary": "hibp_account: API key missing or request failed"}
    render_breached_account(email, breaches)
    pastes: list[dict] = []
    if include_pastes:
        pastes_raw = hibp_pastes_for_account(email)
        if pastes_raw is None:
            pastes_raw = []  # API key issue for pastes; breaches still valid above
        render_pastes_for_account(email, pastes_raw)
        pastes = pastes_raw
    records = from_hibp_breaches(email, breaches) + from_hibp_pastes(email, pastes)
    get_hub().add_email(email, source="planner:hibp")
    return {
        "status":  "ok",
        "summary": f"{email}: {len(breaches)} breach(es), {len(pastes)} paste(s)",
        "data":    {
            "email":        email,
            "breaches":     breaches,
            "pastes":       pastes,
            "breach_count": len(breaches),
            "paste_count":  len(pastes),
            "records":      records,
        },
    }


def _dispatch_hibp_domain(args: dict, ia_agent) -> dict:
    """AI plan dispatcher for the hibp_domain tool.

    The free HIBP domain endpoint, so no API key gating here.
    The planner can use this to check whether a target domain has
    ever suffered a recorded breach without needing credentials.
    """
    from analysis.hibp import hibp_breaches_for_domain, render_breaches_for_domain
    domain = (args.get("domain") or "").strip()
    if not domain:
        return {"status": "error", "summary": "hibp_domain: missing 'domain'"}
    breaches = hibp_breaches_for_domain(domain)
    render_breaches_for_domain(domain, breaches)
    if breaches is None:
        return {"status": "error", "summary": f"hibp_domain: lookup failed for {domain}"}
    get_hub().add_domain(domain, source="planner:hibp")
    return {
        "status":  "ok",
        "summary": f"{domain}: {len(breaches)} breach(es) recorded",
        "data":    {"domain": domain, "breaches": breaches},
    }


def _dispatch_hibp_breach(args: dict, ia_agent) -> dict:
    """AI plan dispatcher for the hibp_breach tool.

    Fetches the full metadata for a single named breach. Useful when
    the planner has spotted a breach name (e.g. from hibp_account results)
    and wants to understand what data classes were exposed before deciding
    the next investigation step.
    """
    from analysis.hibp import hibp_breach
    name = (args.get("name") or "").strip()
    if not name:
        return {"status": "error", "summary": "hibp_breach: missing 'name'"}
    info = hibp_breach(name)
    if not info:
        # hibp_breach returns None both for an unknown name and for a failed
        # request; the two cannot be told apart here.
        return {"status": "error", "summary": f"hibp_breach: no record for '{name}'"}
    return {
        "status":  "ok",
        # One line for the step list on screen; the full metadata is in "data".
        "summary": (f"{info.get('Name')} ({info.get('BreachDate')}): "
                    f"{info.get('PwnCount', 0):,} accounts, "
                    f"data classes: {', '.join(info.get('DataClasses') or [])[:80]}"),
        "data":    info,
    }


def _dispatch_hibp_password(args: dict, ia_agent) -> dict:
    """AI plan dispatcher for the hibp_password tool.

    Accepts a pre-computed ``sha1`` hex string. A ``password`` is also accepted
    and hashed locally before any network call, though the tool catalog does not
    offer it, and :func:`core.ai_agent.IAAgent.investigate` masks it in every
    step it shows or stores. The ``via`` field in the returned data records which
    path was taken, useful for audit logs.
    """
    from analysis.hibp import (hibp_password_pwned, hibp_password_pwned_hash,
                               render_password_pwned)
    password = args.get("password") or ""
    sha1 = (args.get("sha1") or "").strip()
    if not (password or sha1):
        # Neither argument provided; the summary says one of them is needed.
        return {"status": "error",
                "summary": "hibp_password: provide either 'password' or 'sha1'"}
    # sha1 takes priority when supplied (no re-hashing, safer in log contexts).
    count = (hibp_password_pwned_hash(sha1) if sha1
             else hibp_password_pwned(password))
    render_password_pwned(count)
    if count is None:
        return {"status": "error", "summary": "hibp_password: lookup failed"}
    return {
        "status":  "ok",
        "summary": (f"password seen {count:,} time(s) in HIBP corpus"
                    if count else "password not in any known HIBP breach"),
        "data":    {"count": count, "via": "sha1" if sha1 else "password"},
    }


def _dispatch_vision_search_text(args: dict, ia_agent) -> dict:
    """Read-only local CLIP text-to-image search returning redacted metadata digests."""
    query = (args.get("query") or "").strip()
    if not query:
        return {"status": "error", "summary": "vision_search_text: missing 'query'"}
    try:
        top_k = max(1, min(20, int(args.get("top_k") or 8)))
    except (TypeError, ValueError):
        top_k = 8
    case_name = (args.get("case_name") or "").strip()
    try:
        from analysis.vision.pipeline import VisionPipeline
        hits = VisionPipeline().search_text(query, top_k=top_k, case_name=case_name)
    except ImportError:
        return {
            "status":  "error",
            "summary": "vision_search_text: vision extras not installed (pip install -e '.[vision]')",
        }
    except Exception as e:
        return {"status": "error", "summary": f"vision_search_text failed: {e}"}

    digest = []
    for h in hits:
        sightings = h.get("sightings") or []
        urls = [s["source_url"] for s in sightings if s.get("source_url")][:4]
        handles = sorted({s["source_handle"] for s in sightings if s.get("source_handle")})
        cases = sorted({s["case_name"] for s in sightings if s.get("case_name")})
        timestamps = [s["timestamp_ms"] for s in sightings if s.get("timestamp_ms") is not None]
        digest.append({
            "media_id":     h["media_id"],
            "similarity":   h["similarity"],
            "source_urls":  urls,
            "handles":      handles,
            "cases":        cases,
            "gps_present":  h.get("gps_lat") is not None and h.get("gps_lon") is not None,
            "camera_model": h.get("camera_model"),
            "timestamps_ms": timestamps[:4],
        })
    return {
        "status":  "ok",
        "summary": f"vision_search_text '{_truncate(query, 60)}': {len(digest)} match(es)",
        "data":    {"query": query, "case_name": case_name, "matches": digest},
    }


def _dispatch_vision_case_summary(args: dict, ia_agent) -> dict:
    """Read-only summary of locally indexed visual assets, clusters, and GPS media."""
    case_name = (args.get("case_name") or "").strip()
    try:
        from analysis.vision.store import VisionStore
        store = VisionStore()
        stats = store.stats(case_name=case_name)
        recurring = store.list_clusters(case_name=case_name, min_members=2)[:10]
    except Exception as e:
        return {"status": "error", "summary": f"vision_case_summary failed: {e}"}

    cluster_digest = [
        {
            "cluster_id":   c["cluster_id"],
            "label":        c["label"],
            "member_count": c["member_count"],
            "cases":        c["cases"],
            "handles":      c["handles"],
            "sample_urls":  c["sample_urls"][:4],
        }
        for c in recurring
    ]
    scope = case_name or "all cases"
    summary = (
        f"vision ({scope}): {stats['media_total']} media · {stats['faces_total']} face(s) · "
        f"{stats['recurring_clusters']} recurring cluster(s) · {stats['gps_tagged_media']} GPS-tagged"
    )
    return {
        "status":  "ok",
        "summary": summary,
        "data":    {"stats": stats, "recurring_clusters": cluster_digest},
    }


def _dispatch_vision_web_face_search(args: dict, ia_agent) -> dict:
    """Web face search restricted to public http(s) URLs, returning redacted digests."""
    image_url = (args.get("image_url") or args.get("url") or "").strip()
    if not image_url:
        return {"status": "error", "summary": "vision_web_face_search: missing 'image_url'"}
    if not image_url.lower().startswith(("http://", "https://")):
        return {
            "status":  "error",
            "summary": "vision_web_face_search: only public http(s) URLs are allowed in planner",
        }
    hint = (args.get("hint") or "").strip()
    case_name = (args.get("case_name") or "").strip()
    try:
        from analysis.vision.pipeline import VisionPipeline
        report = VisionPipeline().search_web_faces(
            image_url,
            hint=hint,
            max_probes=1,
            max_pages=15,
            case_name=case_name,
        )
    except ImportError:
        return {
            "status":  "error",
            "summary": "vision_web_face_search: vision extras not installed (pip install -e '.[vision]')",
        }
    except Exception as e:
        return {"status": "error", "summary": f"vision_web_face_search failed: {e}"}

    digest = [
        {
            "match_type":      m["match_type"],
            "confidence":      m["confidence"],
            "review_required": m["review_required"],
            "similarity":      m["similarity"],
            "pdq_distance":    m["pdq_distance"],
            "page_url":        m["page_url"],
            "engine":          m["engine"],
            "platform":        m["platform"],
            "handle":          m["handle"],
        }
        for m in (report.get("matches") or [])[:15]
    ]
    return {
        "status":  "ok",
        "summary": (
            f"vision_web_face_search: {len(digest)} verified match(es) "
            f"({report.get('discarded_false_positives', 0)} false positives discarded)"
        ),
        "data": {
            "image_url":                 image_url,
            "candidates_discovered":     report.get("candidates_discovered", 0),
            "images_inspected":          report.get("images_inspected", 0),
            "discarded_false_positives": report.get("discarded_false_positives", 0),
            "discovered_handles":        report.get("discovered_handles") or [],
            "matches":                   digest,
        },
    }


def _dispatch_vision_crawl_domain_faces(args: dict, ia_agent) -> dict:
    """Bounded domain visual crawl for planner (strictly public URLs, robots respected)."""
    url = (args.get("url") or "").strip()
    if not url or not url.lower().startswith(("http://", "https://")):
        return {
            "status":  "error",
            "summary": "vision_crawl_domain_faces: 'url' must be a public http(s) URL",
        }
    target = (args.get("target") or "").strip()
    if target and not (
        target.lower().startswith(("http://", "https://", "cluster:"))
    ):
        return {
            "status":  "error",
            "summary": "vision_crawl_domain_faces: target must be cluster:<id> or a public http(s) URL",
        }
    max_depth = max(0, min(2, int(args.get("max_depth", 1) or 1)))
    max_pages = max(1, min(25, int(args.get("max_pages", 15) or 15)))
    case_name = (args.get("case_name") or "").strip()
    try:
        from analysis.vision.pipeline import VisionPipeline
        rep = VisionPipeline().crawl_domain_faces(
            url,
            target=target,
            max_depth=max_depth,
            max_pages=max_pages,
            ignore_robots=False,
            case_name=case_name,
        )
    except Exception as e:
        return {"status": "error", "summary": f"vision_crawl_domain_faces failed: {e}"}

    digest = [
        {
            "match_type": m["match_type"],
            "similarity": m["similarity"],
            "page_url":   m["page_url"],
            "caption":    m.get("caption", ""),
        }
        for m in (rep.get("matches") or [])[:15]
    ]
    return {
        "status":  "ok",
        "summary": (
            f"vision_crawl_domain_faces ({rep.get('root_domain', url)}): "
            f"{rep.get('pages_crawled', 0)} page(s), {len(digest)} match(es)"
        ),
        "data": {
            "root_domain":           rep.get("root_domain", ""),
            "pages_crawled":         rep.get("pages_crawled", 0),
            "robots_skipped":        rep.get("robots_skipped", 0),
            "cache_skipped_no_face": rep.get("cache_skipped_no_face", 0),
            "matches":               digest,
        },
    }


TOOL_DISPATCH: dict[str, Callable[..., dict]] = {
    "search":                _dispatch_search,
    "deep_search":           _dispatch_deep_search,
    "extract_pii":           _dispatch_extract_pii,
    "tech_scan":             _dispatch_tech_scan,
    "username_enum":         _dispatch_username_enum,
    "identity_graph":        _dispatch_identity_graph,
    "email_enum":            _dispatch_email_enum,
    "phone_osint":           _dispatch_phone_osint,
    "screenshot":            _dispatch_screenshot,
    "wayback":               _dispatch_wayback,
    "wayback_fetch":         _dispatch_wayback_fetch,
    "wayback_extract":       _dispatch_wayback_extract,
    "wayback_diff":          _dispatch_wayback_diff,
    "summarize_url":         _dispatch_summarize_url,
    "domain_recon":          _dispatch_domain_recon,
    "whois":                 _dispatch_whois,
    "dns_records":           _dispatch_dns_records,
    "tls_certificate":       _dispatch_tls_certificate,
    "http_security_headers": _dispatch_http_security_headers,
    "subdomains":            _dispatch_subdomains,
    "reverse_image":         _dispatch_reverse_image,
    "hibp_account":          _dispatch_hibp_account,
    "hibp_domain":           _dispatch_hibp_domain,
    "hibp_breach":           _dispatch_hibp_breach,
    "hibp_password":         _dispatch_hibp_password,
    "vision_search_text":    _dispatch_vision_search_text,
    "vision_case_summary":   _dispatch_vision_case_summary,
    "vision_web_face_search":    _dispatch_vision_web_face_search,
    "vision_crawl_domain_faces": _dispatch_vision_crawl_domain_faces,
}
