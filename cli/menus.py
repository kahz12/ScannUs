"""
cli/menus.py — Root interactive TUI menus and AI provider picker for ScannUs.

The URL/results browser lives in :mod:`cli.results_menu` and the Findings Hub
pivot loop in :mod:`cli.hub_menu`; both are re-exported here so callers can
continue importing the menu surface from ``cli.menus``.

Heavy analysis/scraping/export dependencies are imported lazily inside each
runner so starting the CLI stays fast.
"""

import os
from types import SimpleNamespace

from cli.ui import (
    console, THEME,
    ask, confirm, select_menu,
    header_bar, status_footer, panel,
    print_success, print_error, print_warn, print_info,
    make_table, run_guarded,
)
from cli.results_menu import (
    PAGE_SIZE,
    _MEDIA_CHOICES,
    _URL_ACTION_CHOICES,
    _agent_label,
    _current_case_label,
    _record_evidence,
    _render_results_page,
    _run_wayback_menu,
    _show_evidence,
    interactive_analysis_menu,
    process_selected_url,
)
from cli.hub_menu import (
    _ENUM_BACKEND_CHOICES,
    _offer_hub,
    _phone_footprint_followup,
    findings_hub_menu,
)
from core import state
from core.findings import get_hub
from core.case_manager import delete_case_prompt, load_case
from core.config import env_config, has_env_file, openai_config


# ---------------------------------------------------------------------------
# Common selection helpers
# ---------------------------------------------------------------------------

_ENGINE_CHOICES = [
    ("DuckDuckGo",  "duckduckgo", "privacy-friendly · default"),
    ("Brave",       "brave",      "independent index · API key"),
    ("Tavily",      "tavily",     "free monthly credits · API key"),
    ("Exa",         "exa",        "semantic search · free monthly credit · API key"),
]


def _select_engine(default: str = "duckduckgo") -> str:
    """Arrow-key engine picker with safe fallback."""
    return select_menu(
        "Select search engine",
        _ENGINE_CHOICES,
        default=default,
    ) or default


# ---------------------------------------------------------------------------
# AI agent selection
# ---------------------------------------------------------------------------

def select_ia_agent():
    """Arrow-key picker for the AI provider, returning an initialised IAAgent."""
    from core.ai_agent import (
        IAAgent, GeminiGenerator, OpenAIGenerator,
        AnthropicGenerator, OllamaGenerator,
    )
    header_bar("AI Provider", "Pick the LLM used for summarisation and dorking")

    gemini_model = os.getenv("GEMINI_MODEL") or GeminiGenerator.DEFAULT_MODEL
    openai_model = os.getenv("OPENAI_MODEL") or OpenAIGenerator.DEFAULT_MODEL
    claude_model = os.getenv("ANTHROPIC_MODEL") or AnthropicGenerator.DEFAULT_MODEL
    choice = select_menu(
        "Select AI provider",
        [
            ("Google Gemini",     "ge",     f"{gemini_model} · free tier"),
            ("OpenAI",            "op",     f"{openai_model} · paid"),
            ("Anthropic Claude",  "claude", f"{claude_model} · paid"),
            ("Ollama (local)",    "ollama", "free · runs on your machine"),
            ("Cancel",            "cancel", ""),
        ],
        default="ge",
    )

    if choice in (None, "cancel"):
        return None

    if choice == "ge":
        if not os.getenv("GOOGLE_API_KEY_FOR_GEMINI"):
            print_error("GOOGLE_API_KEY_FOR_GEMINI is missing from .env — configure it first.")
            return None
        print_success("Gemini selected.")
        return IAAgent(GeminiGenerator())

    if choice == "op":
        if not os.getenv("OPENAI_API_KEY"):
            print_warn("OpenAI API key not configured — launching setup…")
            openai_config()
        print_success(f"OpenAI selected ({openai_model}).")
        return IAAgent(OpenAIGenerator())

    if choice == "claude":
        if not os.getenv("ANTHROPIC_API_KEY"):
            print_error("ANTHROPIC_API_KEY is missing from .env — run `python main.py -c`.")
            return None
        try:
            gen = AnthropicGenerator()
        except RuntimeError as e:
            print_error(str(e))
            return None
        print_success(f"Claude selected ({gen.model_name}).")
        return IAAgent(gen)

    if choice == "ollama":
        try:
            gen = OllamaGenerator()
        except Exception as e:
            print_error(f"Ollama init failed: {e}")
            return None
        if not gen._ping():
            print_error(f"Ollama daemon not reachable at {gen.host}. "
                        f"Start it with `ollama serve` or set OLLAMA_HOST.")
            return None
        configured = gen.model_name
        if not gen.use_installed_model():
            print_error(f"Ollama has no model yet. Pull one with `ollama pull {configured}`.")
            return None
        if gen.model_name != configured:
            print_warn(f"Model '{configured}' is not pulled; using '{gen.model_name}'.")
        print_success(f"Ollama selected ({gen.model_name} @ {gen.host}).")
        return IAAgent(gen)

    return None


def provider_switcher(ia_agent):
    """
    Builds the callback the planner calls when its model declines a step or
    does not answer. It offers every other provider that can answer now, each
    once, says whether the goal would leave this machine, and returns the
    chosen generator, or None to stop.
    """
    from rich.markup import escape
    from core.ai_agent import (
        GeminiGenerator, OpenAIGenerator, AnthropicGenerator, OllamaGenerator,
    )

    tried = {type(ia_agent.generator).__name__}

    def local_model():
        try:
            gen = OllamaGenerator()
        except Exception:
            return None
        return gen if gen.use_installed_model() else None

    def candidates():
        found = []
        if "GeminiGenerator" not in tried and os.getenv("GOOGLE_API_KEY_FOR_GEMINI"):
            found.append(("Google Gemini", "ge", "cloud · the goal is sent to Google"))
        if "OpenAIGenerator" not in tried and os.getenv("OPENAI_API_KEY"):
            found.append(("OpenAI", "op", "cloud · the goal is sent to OpenAI"))
        if "AnthropicGenerator" not in tried and os.getenv("ANTHROPIC_API_KEY"):
            found.append(("Anthropic Claude", "claude", "cloud · the goal is sent to Anthropic"))
        if "OllamaGenerator" not in tried:
            gen = local_model()
            if gen:
                found.append((f"Ollama · {gen.model_name}", "ollama",
                              "local · nothing leaves this machine"))
        return found

    def switch(reason: str):
        options = candidates()
        if not options:
            return None
        print_warn(f"{_agent_label(ia_agent)} could not plan the next step: {escape(reason)}")
        choice = select_menu(
            "Continue with another AI provider?",
            options + [("No, stop here", "stop", "")],
            default=options[0][1],
        )
        if choice in (None, "stop"):
            return None
        try:
            generator = {
                "ge":     GeminiGenerator,
                "op":     OpenAIGenerator,
                "claude": AnthropicGenerator,
                "ollama": local_model,
            }[choice]()
        except Exception as e:
            print_error(f"Could not start that provider: {escape(str(e))}")
            return None
        if generator is None:
            return None
        tried.add(type(generator).__name__)
        print_success(f"Continuing with {_agent_label(SimpleNamespace(generator=generator))}.")
        return generator

    return switch


# ---------------------------------------------------------------------------
# Main menu & tool runners
# ---------------------------------------------------------------------------

_MAIN_MENU_CHOICES = [
    ("Guided Search",          "guided",     "Name · Username · Email · Phone"),
    ("Direct Search",          "direct",     "Raw query or dork"),
    ("AI Dork Generator",      "dork",       "LLM-assisted dork creation"),
    ("AI Query Planner",       "planner",    "ReAct-style multi-tool plan"),
    ("Findings Hub",           "hub",        "Pivot discovered URLs/domains/emails onward"),
    ("Reverse Image Lookup",   "reverse",    "TinEye · Bing · Yandex · manual URLs"),
    ("Visual Intelligence",    "vision",     "Local PDQ · Face biometrics · CLIP search · EXIF"),
    ("Web Technology Scan",    "tech",       "Tech stack fingerprinting"),
    ("Username Enumeration",   "user-enum",      "Sherlock · 400+ sites"),
    ("Identity Graph",         "identity-graph", "Deep alias & username-change correlation"),
    ("Email Enumeration",      "email-enum",     "Holehe · ~120 services"),
    ("Phone Intelligence",     "phone-osint","Carrier · region · line type · footprint"),
    ("Domain Recon",           "recon",      "WHOIS · DNS · TLS · headers · subdomains"),
    ("Breach & Leak Check",    "hibp",       "Have I Been Pwned: accounts · domains · passwords"),
    ("Load Saved Case",        "load",       "Resume a previous investigation"),
    ("Delete Saved Case",      "del-case",   "Remove a saved investigation from SQLite"),
    ("Configure API Keys",     "config",     "Edit .env credentials"),
    ("Exit",                   "exit",       ""),
]

_HIBP_CHOICES = [
    ("Check email",         "email",    "Breaches + pastes containing this address"),
    ("Check domain",        "domain",   "Breaches affecting a domain (free)"),
    ("Breach details",      "breach",   "Full metadata for one named breach"),
    ("Check password",      "password", "Pwned Passwords k-anonymity (free, safe)"),
    ("Back",                "back",     ""),
]


_VISION_CHOICES = [
    ("Web face & photo hunt",      "web-hunt",   "Find where target faces/photos appear on the web"),
    ("Compare two photos (1:1)",   "compare",    "PDQ Dihedral · ArcFace matrix · bounding boxes"),
    ("Social associates",          "associates", "Who co-appears with a cluster/photo across events"),
    ("Domain / RSS face crawl",    "crawl",      "Scan a website or RSS/Atom feed for target faces"),
    ("Watchlist & curation",       "watchlist",  "Pin targets · review alerts · merge/exclude clusters"),
    ("Find near-duplicates",       "dupes",      "Non-destructive PDQ + D4 mirror repost groups"),
    ("Maintenance (prune / merge)", "maintain",  "Clean orphaned rows or merge external vision.db"),
    ("Ingest file / folder / URL", "ingest",     "SHA-256 · EXIF · PDQ · Faces · CLIP"),
    ("Semantic text search",       "text",     "CLIP natural-language search across local media"),
    ("Biometric face search",      "face",     "Find matching faces (high / review required)"),
    ("Hybrid image search",        "image",    "SHA-256 · PDQ · CLIP visual lookup"),
    ("Face clusters",              "clusters", "List recurring persons across cases"),
    ("Drain pending AI queues",    "process",  "Run Tier 3A Faces -> Tier 3B CLIP sequentially"),
    ("Export HTML visual report",  "report",   "Offline auditable report in outputs/reports/"),
    ("Status & capabilities",      "status",   "Counts · queues · installed vision extras"),
    ("Pull & verify ONNX models",  "pull",     "Download SHA-256 verified weights"),
    ("Back",                       "back",     ""),
]


def _run_vision_menu() -> None:
    """Sub-menu for local-first Visual Intelligence workflows."""
    from analysis.vision.cli_actions import (
        run_vision_associates,
        run_vision_cluster_curation,
        run_vision_clusters,
        run_vision_compare,
        run_vision_crawl_domain,
        run_vision_crawl_rss,
        run_vision_dupes,
        run_vision_ingest,
        run_vision_merge,
        run_vision_process,
        run_vision_prune,
        run_vision_pull_models,
        run_vision_report,
        run_vision_search_face,
        run_vision_search_image,
        run_vision_search_text,
        run_vision_status,
        run_vision_watch_add,
        run_vision_watch_list,
        run_vision_web_search,
    )

    while True:
        header_bar("Visual Intelligence", "Local-first PDQ · Faces · CLIP · EXIF", glyph="👁")
        action = select_menu("Pick a visual action", _VISION_CHOICES, default="web-hunt")
        if action in (None, "back"):
            break
        case_name = (
            state.CURRENT_CASE.get("name", "")
            if isinstance(state.CURRENT_CASE, dict)
            else ""
        )
        if action == "web-hunt":
            target = ask("Photo path, folder, public URL, or cluster:<id>")
            if not target:
                print_error("Target cannot be empty.")
                continue
            hint = ask("Optional OSINT hint (name, @handle, domain — blank to skip)", default="")
            rep = ask("HTML report filename (blank to skip)", default="web_face_hunt.html")
            res = run_vision_web_search(
                target, hint=hint or "", report_file=rep or "", include_hub=True, case_name=case_name
            )
            if res and (res.get("matches") or res.get("discovered_handles")):
                _offer_hub()
        elif action == "compare":
            img_a = ask("First image path or public URL")
            img_b = ask("Second image path or public URL")
            if not img_a or not img_b:
                print_error("Both images are required.")
                continue
            rep = ask("HTML report filename (blank to skip)", default="vision_compare.html")
            run_vision_compare(img_a, img_b, report_file=rep or "")
        elif action == "associates":
            target = ask("Target cluster:<id> or reference photo path")
            if not target:
                print_error("Target cannot be empty.")
                continue
            rep = ask("HTML report filename (blank to skip)", default="vision_associates.html")
            run_vision_associates(target, case_name=case_name, report_file=rep or "")
        elif action == "crawl":
            src = ask("Start domain URL or RSS/Atom feed URL/file")
            if not src:
                print_error("URL or feed path cannot be empty.")
                continue
            target = ask("Optional target photo/folder/cluster:<id> (blank = index mode)", default="")
            if src.lower().endswith((".xml", ".rss", ".atom", ".txt")) or os.path.isfile(src):
                run_vision_crawl_rss(src, target=target or "", case_name=case_name)
            else:
                run_vision_crawl_domain(src, target=target or "", case_name=case_name)
        elif action == "watchlist":
            run_vision_watch_list()
            add_t = ask("Pin new target (cluster:<id> or path, blank to skip)", default="")
            if add_t:
                lbl = ask("Alias / label", default="")
                run_vision_watch_add(add_t, label=lbl or "")
            lbl_cid = ask("Optional cluster ID to rename (blank to skip)", default="")
            if lbl_cid.isdigit():
                new_lbl = ask("New cluster label")
                if new_lbl:
                    run_vision_cluster_curation(label_args=[lbl_cid, new_lbl])
        elif action == "dupes":
            thr = ask("PDQ threshold (% or bits, e.g. 90% or 25b)", default="90%") or "90%"
            rep = ask("HTML report filename (blank to skip)", default="vision_dupes.html")
            run_vision_dupes(threshold=thr, dihedral=True, case_name=case_name, report_file=rep or "")
        elif action == "maintain":
            if confirm("Prune orphaned vision.db rows for missing files?", default=True):
                run_vision_prune()
            ext_db = ask("Optional external vision.db path to merge (blank to skip)", default="")
            if ext_db:
                run_vision_merge(ext_db)
        elif action == "ingest":
            target = ask("Local path, folder, or image URL")
            if not target:
                print_error("Target cannot be empty.")
                continue
            run_now = confirm("Run neural face/CLIP workers after ingestion?", default=True)
            run_vision_ingest(target, case_name=case_name, process=run_now)
        elif action == "text":
            q = ask("Visual description (e.g. 'red motorcycle', 'passport')")
            if not q:
                print_error("Query cannot be empty.")
                continue
            run_vision_search_text(q, case_name=case_name)
        elif action == "face":
            target = ask("Query face image path or URL")
            if not target:
                print_error("Target cannot be empty.")
                continue
            run_vision_search_face(target, case_name=case_name)
        elif action == "image":
            target = ask("Query image path or URL")
            if not target:
                print_error("Target cannot be empty.")
                continue
            run_vision_search_image(target, case_name=case_name)
        elif action == "clusters":
            run_vision_clusters(case_name=case_name)
        elif action == "process":
            run_vision_process()
        elif action == "report":
            fname = ask("Report filename", default="vision_report.html") or "vision_report.html"
            run_vision_report(fname, case_name=case_name)
        elif action == "status":
            run_vision_status(case_name=case_name)
        elif action == "pull":
            high_prec = confirm("Also download high-precision ArcFace ResNet-50?", default=False)
            run_vision_pull_models(include_high_precision=high_prec)


def _run_hibp_menu() -> None:
    """Sub-menu for Have I Been Pwned breach + leak checks."""
    while True:
        header_bar("Breach & Leak Check", "Have I Been Pwned", glyph="🔒")
        action = select_menu("Pick a HIBP lookup", _HIBP_CHOICES, default="email")
        if action in (None, "back"):
            break

        if action == "email":
            from analysis.hibp import check_account
            email = ask("Email address")
            if not email:
                print_error("Email cannot be empty.")
                continue
            include_pastes = confirm("Also check pastes?", default=True)
            check_account(email, include_pastes=include_pastes)
            get_hub().add_email(email, source="hibp")

        elif action == "domain":
            from analysis.hibp import check_domain
            domain = ask("Domain (e.g. example.com)")
            if not domain:
                print_error("Domain cannot be empty.")
                continue
            check_domain(domain)
            get_hub().add_domain(domain, source="hibp")

        elif action == "breach":
            from analysis.hibp import hibp_breach
            name = ask("Breach name (e.g. Adobe, LinkedIn)")
            if not name:
                print_error("Breach name cannot be empty.")
                continue
            info = hibp_breach(name)
            if not info:
                print_error(f"No record for '{name}'.")
                continue
            tbl = make_table(
                f"Breach: {info.get('Name')}",
                ("Field", THEME["PRIMARY"]),
                ("Value", "white"),
                show_lines=False,
            )
            tbl.add_row("Date",         str(info.get("BreachDate") or "?"))
            tbl.add_row("Domain",       str(info.get("Domain") or "?"))
            tbl.add_row("Accounts",     f"{int(info.get('PwnCount', 0)):,}")
            tbl.add_row("Verified",     "yes" if info.get("IsVerified") else "no")
            tbl.add_row("Sensitive",    "yes" if info.get("IsSensitive") else "no")
            tbl.add_row("Data classes", ", ".join(info.get("DataClasses") or []))
            console.print(tbl)
            desc = (info.get("Description") or "").strip()
            if desc:
                panel(desc, title="Description", border="cyan")

        elif action == "password":
            import getpass
            from analysis.hibp import check_password
            try:
                pw = getpass.getpass("  Password (hidden): ")
            except (KeyboardInterrupt, EOFError):
                print_warn("Cancelled.")
                continue
            if not pw:
                print_error("Password cannot be empty.")
                continue
            check_password(pw)

    _offer_hub()


_RECON_CHOICES = [
    ("Full recon (all tools)",      "full",       "WHOIS+DNS+TLS+headers+subdomains"),
    ("WHOIS",                       "whois",      "registrar · dates · contacts"),
    ("DNS records",                 "dns",        "A · AAAA · MX · NS · TXT · SOA · CAA"),
    ("Email security (SPF/DMARC)",  "email-sec",  "DKIM selector hints included"),
    ("TLS certificate",             "tls",        "subject · SAN · validity · cipher"),
    ("HTTP security headers",       "headers",    "HSTS · CSP · COOP · COEP · CORP"),
    ("Subdomains (crt.sh)",         "subs",       "passive CT-log enumeration"),
    ("Shodan host lookup",          "shodan",     "needs SHODAN_API_KEY"),
    ("Back",                        "back",       ""),
]


def _run_domain_recon() -> None:
    from analysis.domain_osint import (
        domain_recon,
        whois_lookup, dns_records, email_security,
        tls_certificate, http_security_headers,
        subdomains_crtsh, shodan_host, _normalize_target, _resolve_first_ip,
    )
    header_bar("Domain Recon", "Pick a primitive or run the full sweep", glyph="🛰")
    target = ask("Target domain or URL")
    if not target:
        print_error("Target cannot be empty.")
        return
    domain, url = _normalize_target(target)
    if not domain:
        print_error("Could not parse a domain from the input.")
        return

    hub = get_hub()
    hub.add_domain(domain, source="recon-input")

    while True:
        action = select_menu(f"Recon tool for {domain}", _RECON_CHOICES, default="full")
        if action in (None, "back"):
            break
        if action == "full":
            hub.ingest_recon(domain_recon(domain), source="recon")
        elif action == "whois":
            hub.ingest_recon({"whois": whois_lookup(domain)}, source="recon")
        elif action == "dns":
            hub.ingest_recon({"dns": dns_records(domain)}, source="recon")
        elif action == "email-sec":
            email_security(domain)
        elif action == "tls":
            hub.ingest_recon({"tls": tls_certificate(domain)}, source="recon")
        elif action == "headers":
            http_security_headers(url or f"https://{domain}")
        elif action == "subs":
            hub.ingest_recon({"subdomains": subdomains_crtsh(domain)}, source="recon")
        elif action == "shodan":
            ip = _resolve_first_ip(domain)
            if ip:
                hub.add_ip(ip, source="recon")
                hub.ingest_recon({"shodan": shodan_host(ip)}, source="recon")
            else:
                print_error("Could not resolve target to an IP.")

    _offer_hub()


def _run_guided_search() -> None:
    import cli.actions
    header_bar("Guided Search", "Compose an AND-query from target attributes")
    full_name   = ask("Full name         (optional)")
    username    = ask("Username / handle (optional)")
    email       = ask("Email address     (optional)")
    phone       = ask("Phone number      (optional)")
    search_term = ask("General term      (optional)")

    parts = []
    if full_name:    parts.append(f'"{full_name}"')
    if username:     parts.append(f'"{username}"')
    if email:        parts.append(f'"{email}"')
    if phone:        parts.append(f'"{phone}"')
    if search_term:  parts.append(f'"{search_term}"')

    if not parts:
        print_error("At least one search term is required.")
        return

    hub = get_hub()
    if username: hub.add_username(username, source="guided")
    if email:    hub.add_email(email, source="guided")
    if phone:    hub.add_phone(phone, source="guided")

    query  = " ".join(parts)
    engine = _select_engine()

    if email or phone:
        print_info("PII detected — switching to deep extraction mode…")
        cli.actions.do_deep_search(query, engine, pages=1, start_page=1)
        _offer_hub()
    else:
        cli.actions.do_search(query, engine, pages=1, start_page=1,
                              interactive=False, ia_agent=None)
        if state.LAST_RESULTS:
            interactive_analysis_menu(state.LAST_RESULTS, ia_agent=None)


def _run_direct_search() -> None:
    import cli.actions
    header_bar("Direct Search", "Raw query or dork")
    query = ask("Search query / dork")
    if not query:
        print_error("Query cannot be empty.")
        return
    engine = _select_engine()
    cli.actions.do_search(query, engine, pages=1, start_page=1,
                          interactive=False, ia_agent=None)
    if state.LAST_RESULTS:
        interactive_analysis_menu(state.LAST_RESULTS, ia_agent=None)


def _run_tech_scan() -> None:
    from analysis.tech_scanner import tech_scan
    header_bar("Web Technology Scan", "Fingerprint the target's stack")
    url = ask("Target URL")
    if url:
        tech_scan(url)
        hub = get_hub()
        hub.add_url(url, source="tech-scan")
        hub.add_domain(url, source="tech-scan")
        _offer_hub()
    else:
        print_error("URL cannot be empty.")


def _run_username_enum() -> None:
    from search.username_enum import username_enum
    header_bar("Username Enumeration", "Check 400+ social networks")
    handle = ask("Username / handle")
    if not handle:
        print_error("Username cannot be empty.")
        return
    backend = select_menu("Enumeration backend", _ENUM_BACKEND_CHOICES, default="auto") or "auto"
    timeout_str = ask("Per-site timeout in seconds", default="20")
    try:
        timeout = max(5, int(timeout_str))
    except ValueError:
        timeout = 20

    get_hub().add_username(handle, source="user-enum-input")
    results = username_enum(handle, backend=backend, timeout=timeout)
    get_hub().ingest_username_enum(results, source="user-enum")
    _offer_hub()


def _select_identity_pivots(candidates: list[dict]) -> list[str]:
    """Interactive picker letting the user choose which candidate aliases to expand."""
    if not candidates:
        return []
    chosen: list[str] = []
    remaining = list(candidates)
    while remaining:
        choices = [
            ("Auto-expand strong candidates (score >= 45%)", "__auto__", "up to 2 handles"),
        ]
        for cand in remaining[:12]:
            reason = (cand["reasons"][0][:55] if cand.get("reasons") else "")
            choices.append((
                f"@{cand['handle']} ({int(cand['score'] * 100)}% · {cand['relation']})",
                cand["handle"],
                reason,
            ))
        choices.append(("Done — stop expanding", "__done__", ""))
        pick = select_menu("Expand a related handle?", choices, default="__done__")
        if pick in (None, "__done__"):
            break
        if pick == "__auto__":
            for cand in remaining:
                if cand["score"] >= 0.45 and len(chosen) < 2:
                    chosen.append(cand["handle"])
            break
        chosen.append(pick)
        remaining = [c for c in remaining if c["handle"] != pick]
    return chosen


def _run_identity_graph() -> None:
    from analysis.identity_graph import investigate_username_identity
    header_bar("Identity Graph", "Detect related aliases & username changes", glyph="🕸")
    handle = ask("Seed username / handle")
    if not handle:
        print_error("Username cannot be empty.")
        return
    backend = select_menu("Enumeration backend", _ENUM_BACKEND_CHOICES, default="auto") or "auto"
    engine = _select_engine()
    cross_cases = confirm("Also check matches against other saved cases?", default=False)
    use_ai = confirm("Use AI for optional free-text rename hints & summary?", default=False)
    ia_agent = select_ia_agent() if use_ai else None

    investigate_username_identity(
        handle,
        backend=backend,
        engine=engine,
        select_pivots=_select_identity_pivots,
        ia_agent=ia_agent,
        cross_cases=cross_cases,
    )
    _offer_hub(ia_agent)


def _run_email_enum() -> None:
    from search.email_enum import email_enum
    header_bar("Email Enumeration", "Check ~120 services via Holehe")
    email = ask("Email address")
    if not email:
        print_error("Email cannot be empty.")
        return
    only_used = confirm("Show only services where the email is registered?", default=True)

    get_hub().add_email(email, source="email-enum-input")
    results = email_enum(email, only_used=only_used)
    get_hub().ingest_email_enum(results, source="email-enum")
    _offer_hub()


def _run_phone_osint() -> None:
    from search.phone_osint import phone_osint
    header_bar("Phone Intelligence", "Carrier · region · line type · OSINT footprint")
    phone = ask("Phone number  (international format preferred, e.g. +14155552671)")
    if not phone:
        print_error("Phone number cannot be empty.")
        return
    region = (ask("Region hint  (ISO-3166, optional, e.g. US)", default="") or "").strip().upper() or None

    get_hub().add_phone(phone, source="phone-osint-input")
    report = phone_osint(phone, region=region)
    if report:
        _phone_footprint_followup(report)
    _offer_hub()


def show_main_menu() -> None:
    """Root navigation menu for ScannUs."""
    while True:
        header_bar("ScannUs", "Advanced OSINT & Search Framework")
        hub = get_hub()
        env_present = has_env_file()
        status_footer([
            ("env",      ".env" if env_present else "missing",
                         "on" if env_present else "off"),
            ("case",     _current_case_label(),    "info"),
            ("findings", hub.summary_line(), "info" if not hub.is_empty() else "off"),
        ])

        choice = select_menu("Main menu", _MAIN_MENU_CHOICES, default="guided")

        if choice in (None, "exit"):
            console.print()
            panel(
                f"[{THEME['SUCCESS']}]Session closed. Stay curious.[/]",
                border="green",
                padding=(0, 4),
            )
            break

        labels = {value: label for label, value, *_ in _MAIN_MENU_CHOICES}
        run_guarded(_run_main_choice, choice, label=labels.get(choice, choice))


def open_loaded_case(ia_agent=None) -> None:
    """
    Opens the most useful interactive view for the currently loaded case:
    shows any saved investigation report or identity graph summary, then opens
    the results browser if the case has SERP results or the Findings Hub otherwise.
    """
    investigation = (state.CURRENT_CASE.get("investigation")
                     if isinstance(state.CURRENT_CASE, dict) else None)
    if isinstance(investigation, dict) and investigation.get("report"):
        from rich.markdown import Markdown
        console.print()
        panel(Markdown(investigation["report"]),
              title="Saved Investigation Report", border="green")
    saved_graph = (state.CURRENT_CASE.get("identity_graph")
                   if isinstance(state.CURRENT_CASE, dict) else None)
    if isinstance(saved_graph, dict) and saved_graph.get("seed_handle"):
        from analysis.identity_graph import IdentityGraph, render_identity_report
        render_identity_report(IdentityGraph.from_dict(saved_graph))
    if state.LAST_RESULTS:
        interactive_analysis_menu(state.LAST_RESULTS, ia_agent)
    else:
        findings_hub_menu(ia_agent)


def _run_main_choice(choice: str) -> None:
    """Runs the tool picked in the main menu."""
    if choice == "guided":
        _run_guided_search()
    elif choice == "direct":
        _run_direct_search()
    elif choice == "dork":
        import cli.actions
        header_bar("AI Dork Generator", "Turn a natural-language brief into a dork")
        cli.actions.do_generate_dork_ia()
    elif choice == "planner":
        import cli.actions
        cli.actions.do_query_planner()
    elif choice == "hub":
        findings_hub_menu()
    elif choice == "reverse":
        from search.reverse_image import do_reverse_image_search
        header_bar("Reverse Image Lookup", "TinEye · Bing · Yandex · manual URLs")
        if do_reverse_image_search():
            _offer_hub()
    elif choice == "vision":
        _run_vision_menu()
    elif choice == "tech":
        _run_tech_scan()
    elif choice == "user-enum":
        _run_username_enum()
    elif choice == "identity-graph":
        _run_identity_graph()
    elif choice == "email-enum":
        _run_email_enum()
    elif choice == "phone-osint":
        _run_phone_osint()
    elif choice == "recon":
        _run_domain_recon()
    elif choice == "hibp":
        _run_hibp_menu()
    elif choice == "load":
        header_bar("Load Case", "Restore a saved investigation")
        if load_case():
            open_loaded_case()
    elif choice == "del-case":
        header_bar("Delete Case", "Remove a saved investigation")
        delete_case_prompt()
    elif choice == "config":
        header_bar("API Credentials", "Update .env file")
        env_config()
        openai_config()


__all__ = [
    "PAGE_SIZE",
    "_ENGINE_CHOICES",
    "_ENUM_BACKEND_CHOICES",
    "_MEDIA_CHOICES",
    "_URL_ACTION_CHOICES",
    "_agent_label",
    "_offer_hub",
    "_record_evidence",
    "_render_results_page",
    "_run_wayback_menu",
    "_show_evidence",
    "findings_hub_menu",
    "get_hub",
    "interactive_analysis_menu",
    "open_loaded_case",
    "process_selected_url",
    "select_ia_agent",
    "show_main_menu",
]
