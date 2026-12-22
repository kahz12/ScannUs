import sys

from core.config import load_environment, env_config, openai_config, init_directories
from core.logging_setup import setup_logging, get_logger
from core.net_safety import set_allow_private
from cli.ui import console, print_startup_banner
from cli.parser import get_parser, show_custom_help
from cli.menus import show_main_menu, select_ia_agent
from search.reverse_image import do_reverse_image_search
from core.case_manager import load_case, save_case_as, list_cases, delete_case_by_name
from utils.file_download import FileDownload
from utils.media_downloader import download_media
from utils.results_parse import ResultsParser, export_report_json
from core import state

def _auto_select_ia_agent():
    """
    Non-interactive AI agent selector for CLI flags like ``--identity-graph --ai``.
    Picks the first configured cloud provider (Gemini → OpenAI → Anthropic)
    without prompting; returns ``None`` with a warning when none is configured.
    """
    import os
    from cli.ui import print_warn
    from core.ai_agent import (
        AnthropicGenerator,
        GeminiGenerator,
        IAAgent,
        OpenAIGenerator,
    )

    for env_var, factory in (
        ("GOOGLE_API_KEY_FOR_GEMINI", GeminiGenerator),
        ("OPENAI_API_KEY",            OpenAIGenerator),
        ("ANTHROPIC_API_KEY",         AnthropicGenerator),
    ):
        if os.getenv(env_var):
            try:
                return IAAgent(factory())
            except Exception as e:
                print_warn(f"Could not initialise {factory.__name__}: {e}")
    print_warn("No AI provider API key found in .env — running without AI enrichment.")
    return None


def _export_results(args, results: list, evidence: list | None) -> None:
    """Writes the export files requested on the command line."""
    rparser = ResultsParser(results, extracted=evidence)
    if args.html: rparser.export_html(args.html)
    if args.json: rparser.export_json(args.json)
    if args.csv: rparser.export_csv(args.csv)
    if args.excel: rparser.export_excel(args.excel)


def main():
    """
    Main entry point for the ScannUs application.
    Bootstraps the environment, parses CLI arguments, and dispatches to the correct module.
    """
    # Initialize workspace scaffold and required directory structure
    init_directories()

    # Configure logging before anything else does real work. We read --debug
    # straight from argv here because it must be live for both the CLI path
    # (parsed below) and the interactive TUI path (which never reaches parse).
    setup_logging(debug="--debug" in sys.argv)
    set_allow_private("--allow-private" in sys.argv)
    log = get_logger(__name__)
    log.info("ScannUs starting (argv=%s)", sys.argv[1:])

    # Load environment variables (API keys, etc.) and verify core requirements
    google_api_key_found = load_environment()
    print_startup_banner(bool(google_api_key_found))
    
    parser = get_parser()

    # Intercept custom help flag to render the rich-formatted help screen
    if '-h' in sys.argv or '--help' in sys.argv:
        show_custom_help(parser)
        sys.exit(0)
    
    # Drop into interactive TUI if no command-line arguments are provided
    if len(sys.argv) == 1:
        show_main_menu()
        sys.exit(0)

    args = parser.parse_args()

    # Drop into interactive TUI when -i / --interactive is passed on its own
    # (no query or standalone subcommand flags).
    _has_action_or_query = any([
        args.configure,
        getattr(args, "cache_stats", False),
        getattr(args, "cache_clear", None),
        getattr(args, "hibp_account", None),
        getattr(args, "hibp_domain", None),
        getattr(args, "hibp_breach", None),
        getattr(args, "hibp_password", False),
        args.reverse,
        getattr(args, "recon", None),
        getattr(args, "username_enum", None),
        getattr(args, "identity_graph", None),
        getattr(args, "email_enum", None),
        getattr(args, "phone_osint", None),
        getattr(args, "plan", None),
        args.media_scrape,
        getattr(args, "vision_ingest", None),
        getattr(args, "vision_process", False),
        getattr(args, "vision_search_text", None),
        getattr(args, "vision_search_image", None),
        getattr(args, "vision_search_face", None),
        getattr(args, "vision_web_search", None),
        getattr(args, "vision_clusters", False),
        getattr(args, "vision_report", None),
        getattr(args, "vision_pull_models", False),
        args.load_case,
        getattr(args, "list_cases", False),
        getattr(args, "delete_case", None),
        args.google_dorks,
        args.query,
        args.name,
        args.username,
        args.email,
        args.phone,
        args.search,
    ])
    if args.interactive and not _has_action_or_query:
        show_main_menu()
        sys.exit(0)

    # --- Configuration ---
    # .env is optional: each feature that needs a key says so when it runs.
    if args.configure:
        print("Initializing environment configuration...")
        env_config()
        openai_config()
        print("\n.env configured successfully.")
        # Exit gracefully if -c was the only flag passed
        if all(a in ("-c", "--configure") for a in sys.argv[1:]):
            sys.exit(0)

    # Route: Cache management
    if getattr(args, "cache_stats", False):
        from core.cache import get_cache
        stats = get_cache().stats()
        console.print("  [bold]Cache stats[/bold]")
        for k, v in stats.items():
            console.print(f"    {k}: {v}")
        sys.exit(0)
    if getattr(args, "cache_clear", None):
        from core.cache import get_cache
        ns = None if args.cache_clear == "__ALL__" else args.cache_clear
        n = get_cache().clear(ns)
        label = "everything" if ns is None else f"namespace '{ns}'"
        console.print(f"  Cleared {label}: {n} row(s) removed.")
        sys.exit(0)

    # Route: Saved case listing / deletion
    if getattr(args, "list_cases", False):
        list_cases()
        sys.exit(0)
    if getattr(args, "delete_case", None):
        sys.exit(0 if delete_case_by_name(args.delete_case) else 1)

    # Route: HIBP breach & leak checks
    # Each of the four --hibp-* flags maps to a specific analysis.hibp function.
    # They're checked in order of "most likely to be useful first": account is the
    # richest query, domain is the free overview, breach drills into one event,
    # and password is the interactive k-anon check.

    if getattr(args, "hibp_account", None):
        # --hibp-account EMAIL: fetch + render breaches and pastes for an email.
        # check_account() calls hibp_breached_account + hibp_pastes_for_account
        # and renders both tables in one shot. Needs HIBP_API_KEY.
        from analysis.hibp import check_account
        sys.exit(0 if check_account(args.hibp_account)["checked"] else 1)

    if getattr(args, "hibp_domain", None):
        # --hibp-domain DOMAIN: free endpoint, no API key needed.
        # Good for a quick "has this company been breached?" check.
        from analysis.hibp import check_domain
        sys.exit(0 if check_domain(args.hibp_domain) is not None else 1)

    if getattr(args, "hibp_breach", None):
        # --hibp-breach NAME: dump full metadata for a single named breach.
        # The breach "Name" is HIBP's internal ID (usually the company name).
        # We render it inline here rather than delegating to a renderer
        # because the CLI wants a simple key:value display, not a Rich table.
        from analysis.hibp import hibp_breach
        info = hibp_breach(args.hibp_breach)
        if not info:
            console.print(f"[bold red]No record for breach '{args.hibp_breach}'.[/bold red]")
            sys.exit(1)
        console.print(
            f"\n[bold]{info.get('Name')}[/bold]  ({info.get('BreachDate')})"
        )
        console.print(f"  domain      : {info.get('Domain')}")
        console.print(f"  accounts    : {info.get('PwnCount', 0):,}")
        console.print(f"  data classes: {', '.join(info.get('DataClasses') or [])}")
        console.print(f"  verified    : {info.get('IsVerified')}")
        desc = (info.get('Description') or '').strip()
        if desc:
            console.print(f"\n{desc}\n")
        sys.exit(0)

    if getattr(args, "hibp_password", False):
        # --hibp-password: interactive hidden prompt + k-anonymity check.
        # We use getpass (which suppresses echo) so the password never appears
        # on screen, in shell history, or in process listings (/proc/cmdline).
        # The plaintext also never hits the network — see analysis/hibp.py for
        # the k-anon design details.
        import getpass
        from analysis.hibp import check_password
        try:
            pw = getpass.getpass("  Password (hidden): ")
        except (KeyboardInterrupt, EOFError):
            # User hit Ctrl+C or Ctrl+D — exit cleanly, no stack trace.
            console.print("\n[yellow]Cancelled.[/yellow]")
            sys.exit(1)
        if not pw:
            console.print("[bold red]Password cannot be empty.[/bold red]")
            sys.exit(1)
        sys.exit(0 if check_password(pw) is not None else 1)

    # Route: Reverse Image Search payload processing
    if args.reverse:
        sys.exit(0 if do_reverse_image_search(args.reverse) else 1)

    # Route: Domain / network OSINT recon
    if getattr(args, "recon", None):
        from analysis.domain_osint import domain_recon
        report = domain_recon(args.recon)
        if args.json:
            export_report_json(report, args.json)
        sys.exit(0)

    # Route: Username enumeration via Sherlock / Maigret (400+ sites)
    if getattr(args, "username_enum", None):
        from search.username_enum import username_enum
        found = username_enum(args.username_enum,
                              backend=getattr(args, "enum_backend", "auto"))
        sys.exit(0 if found is not None else 1)

    # Route: Deep username correlation & handle-change identity graph
    if getattr(args, "identity_graph", None):
        from analysis.identity_graph import investigate_username_identity
        ia_agent = _auto_select_ia_agent() if getattr(args, "ai", False) else None
        report = investigate_username_identity(
            args.identity_graph,
            backend=getattr(args, "enum_backend", "auto"),
            engine=args.engine,
            max_pivots=max(0, getattr(args, "max_pivots", 2)),
            cross_cases=getattr(args, "cross_cases", False),
            ia_agent=ia_agent,
        )
        if report is None:
            sys.exit(1)
        if args.json:
            export_report_json(report, args.json)
        if args.save_case and not save_case_as(args.save_case):
            sys.exit(1)
        sys.exit(0)

    # Route: Email enumeration via Holehe (~120 services)
    if getattr(args, "email_enum", None):
        from search.email_enum import email_enum
        found = email_enum(args.email_enum,
                           only_used=not getattr(args, "email_enum_all", False))
        sys.exit(0 if found is not None else 1)

    # Route: Phone intelligence via libphonenumber (offline metadata + footprint)
    if getattr(args, "phone_osint", None):
        from search.phone_osint import phone_osint
        sys.exit(0 if phone_osint(args.phone_osint) is not None else 1)

    # Route: LLM-based query planner (multi-step ReAct investigation)
    if getattr(args, "plan", None):
        from cli.actions import do_query_planner
        investigation = do_query_planner(args.plan)
        if investigation is None or not investigation["steps"]:
            sys.exit(1)
        _export_results(args, state.CURRENT_CASE["results"], state.CURRENT_CASE["evidence"])
        if args.save_case and not save_case_as(args.save_case):
            sys.exit(1)
        sys.exit(0)

    # Route: Media scraping from a target URL
    if args.media_scrape:
        want_zip = bool(getattr(args, "zip", False))
        zip_file_name = "downloaded_media.zip" if want_zip else None
        sys.exit(
            0
            if download_media(
                args.media_scrape,
                zip_file_name,
                persist_store=True,
                create_zip=want_zip,
                index_vision=bool(getattr(args, "index_vision", False)),
                case_name=getattr(args, "vision_case", "") or "",
            )
            else 1
        )

    # Route: Local-first Visual Intelligence commands
    if any([
        getattr(args, "vision_pull_models", False),
        getattr(args, "vision_ingest", None),
        getattr(args, "vision_process", False),
        getattr(args, "vision_search_text", None),
        getattr(args, "vision_search_image", None),
        getattr(args, "vision_search_face", None),
        getattr(args, "vision_web_search", None),
        getattr(args, "vision_associates", None),
        getattr(args, "vision_compare", None),
        getattr(args, "vision_crawl_domain", None),
        getattr(args, "vision_crawl_rss", None),
        getattr(args, "vision_watch_add", None),
        getattr(args, "vision_watch_list", False),
        getattr(args, "vision_watch_remove", None) is not None,
        getattr(args, "vision_watch_review", None),
        getattr(args, "vision_cluster_label", None),
        getattr(args, "vision_cluster_merge", None),
        getattr(args, "vision_cluster_exclude", None) is not None,
        getattr(args, "vision_dupes", False),
        getattr(args, "vision_prune", False),
        getattr(args, "vision_merge", None),
        getattr(args, "vision_clusters", False),
        getattr(args, "vision_report", None),
    ]):
        from analysis.vision.cli_actions import (
            build_vision_config,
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
            run_vision_watch_add,
            run_vision_watch_list,
            run_vision_watch_remove,
            run_vision_watch_review,
            run_vision_web_search,
        )

        vcfg = build_vision_config(
            enable_clip=not getattr(args, "no_clip", False),
            enable_faces=not getattr(args, "no_faces", False),
            det_size=getattr(args, "det_size", 640),
            face_profile=getattr(args, "face_profile", "fast"),
        )
        vcase = getattr(args, "vision_case", "") or ""
        ok = True
        web_report_handled = False
        if getattr(args, "vision_pull_models", False):
            ok = run_vision_pull_models(
                config=vcfg,
                include_high_precision=(vcfg.face_profile == "high_precision"),
                include_clip=vcfg.enable_clip,
            ) and ok
        if getattr(args, "vision_ingest", None):
            ok = run_vision_ingest(
                args.vision_ingest,
                config=vcfg,
                case_name=vcase,
                process=not getattr(args, "vision_process", False),
            ) and ok
        if getattr(args, "vision_process", False):
            ok = run_vision_process(config=vcfg) and ok
        if getattr(args, "vision_search_text", None):
            ok = run_vision_search_text(args.vision_search_text, config=vcfg, case_name=vcase) and ok
        if getattr(args, "vision_search_image", None):
            ok = run_vision_search_image(args.vision_search_image, config=vcfg, case_name=vcase) and ok
        if getattr(args, "vision_search_face", None):
            ok = run_vision_search_face(args.vision_search_face, config=vcfg, case_name=vcase) and ok
        if getattr(args, "vision_web_search", None):
            wrep = run_vision_web_search(
                args.vision_web_search,
                hint=getattr(args, "vision_hint", "") or "",
                max_probes=getattr(args, "vision_max_probes", 3),
                report_file=getattr(args, "vision_report", "") or "",
                config=vcfg,
                case_name=vcase,
            )
            web_report_handled = bool(getattr(args, "vision_report", None))
            ok = (wrep is not None) and ok
            if wrep is not None and args.json:
                export_report_json(wrep, args.json)
            if wrep is not None and args.save_case and not save_case_as(args.save_case):
                ok = False
        if getattr(args, "vision_associates", None):
            arep = run_vision_associates(
                args.vision_associates,
                config=vcfg,
                case_name=vcase,
                report_file=getattr(args, "vision_report", "") or "",
            )
            web_report_handled = web_report_handled or bool(getattr(args, "vision_report", None))
            ok = (arep is not None) and ok
            if arep is not None and args.json:
                export_report_json(arep, args.json)
        if getattr(args, "vision_compare", None):
            img_a, img_b = args.vision_compare
            crep = run_vision_compare(
                img_a,
                img_b,
                config=vcfg,
                report_file=getattr(args, "vision_report", "") or "",
            )
            web_report_handled = web_report_handled or bool(getattr(args, "vision_report", None))
            ok = (crep is not None) and ok
            if crep is not None and args.json:
                export_report_json(crep, args.json)
        if getattr(args, "vision_crawl_domain", None):
            drep = run_vision_crawl_domain(
                args.vision_crawl_domain,
                target=getattr(args, "vision_target", "") or "",
                max_depth=getattr(args, "vision_max_depth", 2),
                max_pages=getattr(args, "vision_max_pages", 30),
                include_subdomains=getattr(args, "include_subdomains", False),
                ignore_robots=getattr(args, "ignore_robots", False),
                report_file=getattr(args, "vision_report", "") or "",
                config=vcfg,
                case_name=vcase,
            )
            web_report_handled = web_report_handled or bool(getattr(args, "vision_report", None))
            ok = (drep is not None) and ok
            if drep is not None and args.json:
                export_report_json(drep, args.json)
        if getattr(args, "vision_crawl_rss", None):
            rrep = run_vision_crawl_rss(
                args.vision_crawl_rss,
                target=getattr(args, "vision_target", "") or "",
                report_file=getattr(args, "vision_report", "") or "",
                config=vcfg,
                case_name=vcase,
            )
            web_report_handled = web_report_handled or bool(getattr(args, "vision_report", None))
            ok = (rrep is not None) and ok
            if rrep is not None and args.json:
                export_report_json(rrep, args.json)
        if getattr(args, "vision_watch_add", None):
            ok = (
                run_vision_watch_add(
                    args.vision_watch_add,
                    label=getattr(args, "vision_watch_label", "") or "",
                    config=vcfg,
                ) is not None
            ) and ok
        if getattr(args, "vision_watch_remove", None) is not None:
            ok = run_vision_watch_remove(int(args.vision_watch_remove), config=vcfg) and ok
        if getattr(args, "vision_watch_review", None):
            hid, dec = args.vision_watch_review
            ok = run_vision_watch_review(int(hid), dec, config=vcfg) and ok
        if getattr(args, "vision_watch_list", False):
            wl_data = run_vision_watch_list(config=vcfg)
            if args.json:
                export_report_json(
                    {"targets": [{k: v for k, v in t.items() if k != "centroid"} for t in wl_data["targets"]],
                     "hits": wl_data["hits"]},
                    args.json,
                )
        if any([
            getattr(args, "vision_cluster_label", None),
            getattr(args, "vision_cluster_merge", None),
            getattr(args, "vision_cluster_exclude", None) is not None,
        ]):
            ok = run_vision_cluster_curation(
                label_args=getattr(args, "vision_cluster_label", None),
                merge_args=getattr(args, "vision_cluster_merge", None),
                exclude_face_id=getattr(args, "vision_cluster_exclude", None),
                config=vcfg,
            ) and ok
        if getattr(args, "vision_dupes", False):
            dupes_rep = run_vision_dupes(
                threshold=getattr(args, "pdq_threshold", "90%") or "90%",
                dihedral=not getattr(args, "no_dihedral", False),
                case_name=vcase,
                report_file=getattr(args, "vision_report", "") or "",
                config=vcfg,
            )
            web_report_handled = web_report_handled or bool(getattr(args, "vision_report", None))
            ok = (dupes_rep is not None) and ok
            if dupes_rep is not None and args.json:
                export_report_json(dupes_rep, args.json)
        if getattr(args, "vision_prune", False):
            run_vision_prune(config=vcfg)
        if getattr(args, "vision_merge", None):
            ok = (run_vision_merge(args.vision_merge, config=vcfg) is not None) and ok
        if getattr(args, "vision_clusters", False):
            ok = run_vision_clusters(config=vcfg, case_name=vcase) and ok
        if getattr(args, "vision_report", None) and not web_report_handled:
            ok = run_vision_report(args.vision_report, config=vcfg, case_name=vcase) and ok
        sys.exit(0 if ok else 1)

    # Route: Reload serialized state from previous investigations (no AI required;
    # AI-only actions prompt on demand inside the interactive views).
    if args.load_case:
        case_name = None if args.load_case == "__PROMPT__" else args.load_case
        loaded = load_case() if case_name is None else load_case(case_name)
        if not loaded:
            sys.exit(1)
        from cli.menus import open_loaded_case
        open_loaded_case(None)
        sys.exit(0)

    # Lazily initialize AI agent only when an AI-only CLI action is requested.
    # Interactive search (-i) prompts for an AI agent lazily if needed.
    ia_agent = None
    if args.google_dorks:
        ia_agent = select_ia_agent()
        if not ia_agent:
            console.print("[bold red]An AI agent is required for this action, but initialization failed.[/bold red]")
            sys.exit(1)


    # Route: LLM-based dork generation
    if args.google_dorks:
        console.print(f"Generating dork for description: '{args.google_dorks}'", style="yellow")
        dork_generado = ia_agent.generate_gdork(args.google_dorks)
        if dork_generado:
            console.print("\n✅ Dork Generated:", style="bold green")
            console.print(dork_generado.strip())
            sys.exit(0)
        console.print("\n❌ Failed to generate the dork.", style="bold red")
        sys.exit(1)

    # Build the final search query string based on provided flags
    query = args.query
    if not query:
        guided_parts = []
        if args.name:     guided_parts.append(f'"{args.name}"')
        if args.username: guided_parts.append(f'"{args.username}"')
        if args.email:    guided_parts.append(f'"{args.email}"')
        if args.phone:    guided_parts.append(f'"{args.phone}"')
        if args.search:   guided_parts.append(f'"{args.search}"')
        
        # Aggregate parameters with implicit space-AND so every engine handles them
        if guided_parts:
            query = " ".join(guided_parts)

    # Validate that at least one search parameter or query is present
    if not query:
        console.print("[bold red]Error: You must provide a query via -q or use guided search arguments (-n, -u, -b, -e, -t).[/bold red]")
        sys.exit(1)

    # cli.actions is already loaded through cli.menus; these two names are
    # imported here only because this search route is their sole user.
    from cli.actions import do_search, do_deep_search

    # Dispatch to appropriate search engine or deep analysis pipeline
    deep = bool(args.deep or args.email or args.phone)
    if deep:
        results = do_deep_search(query, args.engine, args.pages, args.start_page)
    else:
        results = do_search(query, args.engine, args.pages, args.start_page, args.interactive, ia_agent)

    if results is None:
        sys.exit(1)

    # The interactive menu opened by do_search() handles its own exports.
    if args.interactive and not deep:
        return

    _export_results(args, results, state.CURRENT_CASE["evidence"] if deep else None)

    # Execute automated file downloads and metadata extraction
    if args.download:
        file_types = [ft.strip() for ft in args.download.split(',')]
        urls = [r['link'] for r in results]
        fdownloader = FileDownload()
        for url in urls:
            # Filter by file extension or process all if 'all' wildcard is used
            if any(url.lower().endswith(f".{file_type}") for file_type in file_types) or "all" in file_types:
                fdownloader.download_file(url, args.metadata)

    if args.save_case and not save_case_as(args.save_case):
        sys.exit(1)

if __name__ == "__main__":
    main()
