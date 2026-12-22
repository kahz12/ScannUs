"""
cli/parser.py — Argument parser and styled help renderer for ScannUs CLI.

show_custom_help() renders each argparse group as its own Rich Panel (using the
shared THEME tokens for consistency with the TUI) and lists usage examples in a
two-column grid.
"""

import argparse
from rich.panel import Panel
from rich.table import Table
from rich.columns import Columns

from cli.ui import console, THEME
from search.engines import SEARCH_ENGINES


# ---------------------------------------------------------------------------
# Custom help renderer
# ---------------------------------------------------------------------------

def show_custom_help(parser: argparse.ArgumentParser) -> None:
    """
    Renders a structured, theme-consistent help screen using Rich.

    Each argparse group becomes its own Panel with a table of options.
    Common usage examples are shown in a two-column grid at the bottom.
    """
    console.print()
    console.print(
        Panel(
            f"[{THEME['DIM']}]Advanced OSINT search and analysis framework[/]",
            title=f"[{THEME['PRIMARY']}]⬡  ScannUs — Help[/]",
            subtitle=f"[{THEME['DIM']}]Use -i to enter interactive TUI mode[/]",
            border_style="bright_black",
            padding=(0, 2),
        )
    )
    console.print()

    # One styled panel per argument group
    for group in parser._action_groups:
        actions = [a for a in group._group_actions if a.option_strings]
        if not actions:
            continue

        tbl = Table(box=None, show_header=True, header_style=THEME["DIM"],
                    padding=(0, 1), border_style="bright_black")
        tbl.add_column("Flag",        style=THEME["PRIMARY"], no_wrap=True, min_width=22)
        tbl.add_column("Description", style="white")
        tbl.add_column("Value",       style=THEME["ACCENT"], no_wrap=True)

        for action in actions:
            opts     = ", ".join(action.option_strings)
            raw_mv   = action.metavar
            if isinstance(raw_mv, tuple):
                metavar = " ".join(str(x) for x in raw_mv)
            else:
                metavar = raw_mv or ("FLAG" if action.nargs == 0 else "VALUE")
            tbl.add_row(opts, action.help or "", metavar)

        console.print(
            Panel(
                tbl,
                title=f"[{THEME['ACCENT']}]{group.title}[/]",
                border_style="bright_black",
                padding=(0, 1),
            )
        )

    # Usage examples in a two-column layout
    console.print()
    console.rule(f"[{THEME['PRIMARY']}]Usage Examples[/]")
    console.print()

    examples = [
        ("Basic search query",
         'python main.py -q "site:.gov filetype:pdf"'),
        ("Multi-engine with pagination",
         'python main.py -q "OSINT tools" --engine brave --pages 2'),
        ("AI Dork generation",
         'python main.py -gd "Find Excel price lists of tech companies"'),
        ("Guided multi-parameter search",
         'python main.py -n "John Doe" -u "jdoe88" --engine brave'),
        ("Media scraper pipeline",
         'python main.py --media-scrape "https://example.com/gallery" --index-vision'),
        ("Local visual semantic search",
         'python main.py --vision-search-text "red motorcycle"'),
        ("Web facial discovery + local verification",
         'python main.py --vision-web-search ./photos --vision-hint "Jane Doe" --vision-report hunt.html'),
        ("Interactive TUI mode",
         'python main.py -i'),
        ("Deep extraction + Excel export",
         'python main.py -q "target@corp.com" --deep --excel results.xlsx'),
        ("Load saved case",
         'python main.py --load-case'),
        ("Domain recon (WHOIS+DNS+TLS+headers+subs)",
         'python main.py --recon example.com'),
        ("Breach lookup for an email",
         'python main.py --hibp-account target@example.com'),
        ("Pwned-password check (interactive)",
         'python main.py --hibp-password'),
    ]

    panels = []
    for title, cmd in examples:
        panels.append(
            Panel(
                f"[{THEME['LINK']}]{cmd}[/]",
                title=f"[{THEME['DIM']}]{title}[/]",
                border_style="bright_black",
                padding=(0, 1),
            )
        )

    # Render in a two-column Columns layout
    console.print(Columns(panels, equal=True, expand=True))
    console.print()


# ---------------------------------------------------------------------------
# Parser factory
# ---------------------------------------------------------------------------

def get_parser() -> argparse.ArgumentParser:
    """
    Builds and returns the configured ArgumentParser for ScannUs CLI.
    Arguments are grouped into logical sections for clarity in the help screen.
    """
    parser = argparse.ArgumentParser(
        description="ScannUs: Advanced OSINT Search Orchestrator.",
        add_help=False,  # Suppress default help — we use show_custom_help()
    )

    # ── Main ──────────────────────────────────────────────────────────────
    general = parser.add_argument_group("Main Options")
    general.add_argument("-h", "--help",        action="store_true",
                         help="Display this help screen.")
    general.add_argument("-q", "--query",       type=str,
                         help="Primary search string or dork.")
    general.add_argument("-c", "--configure",   action="store_true",
                         help="Launch the .env API credential setup wizard.")
    general.add_argument("-i", "--interactive", action="store_true",
                         help="Enter the full interactive TUI investigation mode.")
    general.add_argument("--debug",             action="store_true",
                         help="Verbose debug logging to stderr + outputs/logs/scannus.log.")
    general.add_argument("--allow-private",     action="store_true",
                         help="Allow outbound fetches to private/loopback hosts (off by default).")

    # ── Case management ───────────────────────────────────────────────────
    cases = parser.add_argument_group("Case Management")
    cases.add_argument("--load-case", type=str, nargs="?", const="__PROMPT__",
                       metavar="NAME",
                       help="Restore session state from a previously saved case "
                            "(prompts if NAME is omitted).")
    cases.add_argument("--save-case", type=str, metavar="NAME",
                       help="Save the search or plan, with its findings and their origin, "
                            "as a new case.")
    cases.add_argument("--list-cases", action="store_true",
                       help="List all saved cases and exit.")
    cases.add_argument("--delete-case", type=str, metavar="NAME",
                       help="Delete a saved case (and its results/evidence) by name.")

    # ── Search parameters ─────────────────────────────────────────────────
    search = parser.add_argument_group("Search Parameters")
    search.add_argument("--engine",     type=str.lower, default="duckduckgo", metavar="ENGINE",
                        choices=SEARCH_ENGINES,
                        help="Search engine: duckduckgo | brave | tavily | exa  (default: duckduckgo). "
                             "A blocked DuckDuckGo search moves to the first of Brave, "
                             "Tavily or Exa with a key in .env.")
    search.add_argument("-n", "--name",     metavar="NAME",
                        help="Target's full legal name.")
    search.add_argument("-u", "--username", metavar="HANDLE",
                        help="Target's username or social handle.")
    search.add_argument("-b", "--search",   metavar="TERM",
                        help="Generic keyword or search topic.")
    search.add_argument("-e", "--email",    metavar="EMAIL",
                        help="Target's email address (triggers deep PII mode).")
    search.add_argument("-t", "--phone",    metavar="PHONE",
                        help="Target's phone number (triggers deep PII mode).")
    search.add_argument("--deep",           action="store_true",
                        help="Recursively analyse each result URL for PII.")
    search.add_argument("-rev", "--reverse", metavar="URL",
                        help="Multi-engine reverse image search "
                             "(TinEye → Bing → Yandex → manual URLs).")
    search.add_argument("--username-enum", metavar="HANDLE",
                        help="Enumerate accounts for a username via Sherlock/Maigret (400+ sites).")
    search.add_argument("--enum-backend", type=str, default="auto", metavar="ENGINE",
                        help="Username enumeration backend: auto | sherlock | maigret (default: auto).")
    search.add_argument("--identity-graph", metavar="HANDLE",
                        help="Deep username correlation & handle-change graph (universal metadata, "
                             "avatars, Wayback, SERP dorks + interactive Pyvis HTML).")
    search.add_argument("--max-pivots", type=int, default=2, metavar="N",
                        help="Max candidate handles to auto-expand in --identity-graph (default: 2).")
    search.add_argument("--cross-cases", action="store_true",
                        help="With --identity-graph, also check matches against other saved cases.")
    search.add_argument("--ai", action="store_true",
                        help="With --identity-graph, enrich alias hints & narrative summary using the configured LLM.")
    search.add_argument("--email-enum", metavar="EMAIL",
                        help="Enumerate service registrations for an email via Holehe (~120 sites).")
    search.add_argument("--email-enum-all", action="store_true",
                        help="With --email-enum, include services where the email is NOT registered.")
    search.add_argument("--phone-osint", metavar="PHONE",
                        help="Number intelligence via libphonenumber: carrier, region, "
                             "line type, time zones + OSINT footprint (offline, keyless).")
    search.add_argument("--start-page",    type=int, default=1, metavar="N",
                        help="Starting SERP page index (default: 1).")
    search.add_argument("--pages",         type=int, default=1, metavar="N",
                        help="Number of result pages to retrieve (default: 1).")

    # ── AI / NLP ──────────────────────────────────────────────────────────
    ia = parser.add_argument_group("AI & NLP Options")
    ia.add_argument("-gd", "--google-dorks", type=str, metavar='"DESCRIPTION"',
                    help="Generate a dork from a natural-language description via LLM.")
    ia.add_argument("-p", "--plan", type=str, metavar='"GOAL"',
                    help="LLM-based OSINT planner: generate + execute a multi-step investigation.")

    # ── Media ─────────────────────────────────────────────────────────────
    media = parser.add_argument_group("Media Processing")
    media.add_argument("--media-scrape", type=str, metavar="URL",
                       help="Scrape and persist all media assets from a remote URL into the content store.")
    media.add_argument("--zip", action="store_true",
                       help="With --media-scrape, also package downloaded assets into a .zip archive.")
    media.add_argument("--index-vision", action="store_true",
                       help="With --media-scrape, register downloaded media into the Visual Intelligence cascade.")

    # ── Visual Intelligence (local-first) ─────────────────────────────────
    vision = parser.add_argument_group("Visual Intelligence")
    vision.add_argument("--vision-ingest", type=str, metavar="PATH_OR_URL",
                        help="Ingest a file, directory, or URL into the visual cascade (SHA-256 → EXIF → PDQ → ONNX).")
    vision.add_argument("--vision-process", action="store_true",
                        help="Drain pending Tier 3A (Faces) and Tier 3B (CLIP) queues sequentially.")
    vision.add_argument("--vision-search-text", type=str, metavar='"QUERY"',
                        help="Natural-language CLIP semantic search across indexed local images/keyframes.")
    vision.add_argument("--vision-search-image", type=str, metavar="PATH_OR_URL",
                        help="Hybrid visual lookup (SHA-256 + PDQ + CLIP similarity) against local media.")
    vision.add_argument("--vision-search-face", type=str, metavar="PATH_OR_URL",
                        help="Biometric face lookup returning calibrated high/review-required matches.")
    vision.add_argument("--vision-web-search", type=str, metavar="TARGET",
                        help="Search the web for a local photo, folder, URL, or cluster:<id> and verify faces locally.")
    vision.add_argument("--vision-associates", type=str, metavar="CLUSTER_OR_PATH",
                        help="Logical-event sociometric co-occurrence analysis (who appears together with target).")
    vision.add_argument("--vision-compare", nargs=2, metavar=("IMG_A", "IMG_B"),
                        help="Direct 1:1 SHA-256 + PDQ Dihedral + ArcFace (+ 0-face CLIP) comparison with bounding boxes.")
    vision.add_argument("--vision-crawl-domain", type=str, metavar="URL",
                        help="Bounded root-domain visual crawler (robots.txt + sitemap.xml + BFS + 14d no-face cache).")
    vision.add_argument("--vision-crawl-rss", type=str, metavar="URL_OR_FILE",
                        help="Scan RSS/Atom feed(s) for target faces or index face-bearing images locally.")
    vision.add_argument("--vision-target", type=str, default="", metavar="TARGET",
                        help="With --vision-crawl-domain / --vision-crawl-rss, target photo/folder/cluster:<id> to hunt.")
    vision.add_argument("--vision-max-depth", type=int, default=2, metavar="N",
                        help="With --vision-crawl-domain, max BFS link depth (0..5, default: 2).")
    vision.add_argument("--vision-max-pages", type=int, default=30, metavar="N",
                        help="With --vision-crawl-domain, max pages to fetch (1..200, default: 30).")
    vision.add_argument("--include-subdomains", action="store_true",
                        help="With --vision-crawl-domain, follow links on subdomains of the root domain.")
    vision.add_argument("--ignore-robots", action="store_true",
                        help="With --vision-crawl-domain, ignore robots.txt Disallow rules (opt-in).")
    vision.add_argument("--vision-watch-add", type=str, metavar="TARGET",
                        help="Pin a cluster:<id>, photo, or folder to the persistent biometric Watchlist.")
    vision.add_argument("--vision-watch-label", type=str, default="", metavar='"ALIAS"',
                        help="With --vision-watch-add, human-readable label for the watchlist target.")
    vision.add_argument("--vision-watch-list", action="store_true",
                        help="List active Watchlist targets and unreviewed/confirmed alerts.")
    vision.add_argument("--vision-watch-remove", type=int, metavar="TARGET_ID",
                        help="Remove a target from the persistent Watchlist.")
    vision.add_argument("--vision-watch-review", nargs=2, metavar=("HIT_ID", "DECISION"),
                        help="Mark a watchlist hit as confirm or dismiss (suppresses repeat alerts).")
    vision.add_argument("--vision-cluster-label", nargs=2, metavar=("CLUSTER_ID", "LABEL"),
                        help="Assign a persistent human-readable alias to a face cluster.")
    vision.add_argument("--vision-cluster-merge", nargs=2, type=int, metavar=("KEEP_ID", "DROP_ID"),
                        help="Manually merge two split face clusters into KEEP_ID.")
    vision.add_argument("--vision-cluster-exclude", type=int, metavar="FACE_ID",
                        help="Split FACE_ID out of its cluster and record persistent CANNOT_LINK constraints.")
    vision.add_argument("--vision-dupes", action="store_true",
                        help="Non-destructive forensic clustering of perceptual near-duplicates & mirrored reposts.")
    vision.add_argument("--pdq-threshold", type=str, default="90%", metavar="PCT_OR_BITS",
                        help="With --vision-dupes, similarity threshold in %% or Hamming bits (e.g. '90%%' or '25b').")
    vision.add_argument("--no-dihedral", action="store_true",
                        help="With --vision-dupes, disable 8-way D4 mirror/rotation matching.")
    vision.add_argument("--vision-prune", action="store_true",
                        help="Purge orphaned vision.db rows whose stored media files no longer exist on disk.")
    vision.add_argument("--vision-merge", type=str, metavar="OTHER_VISION_DB",
                        help="Merge an external vision.db into the local index (hardlink-first, zero re-inference).")
    vision.add_argument("--vision-hint", type=str, default="", metavar='"TEXT"',
                        help="With --vision-web-search, optional name/handle/domain hint for Tavily/Exa/Brave/DDG image discovery.")
    vision.add_argument("--vision-max-probes", type=int, default=3, metavar="N",
                        help="With --vision-web-search, max reference photos to probe from a folder/cluster (default: 3).")
    vision.add_argument("--vision-clusters", action="store_true",
                        help="List recurring face clusters across indexed media.")
    vision.add_argument("--vision-report", type=str, metavar="FILE.html",
                        help="Export a self-contained offline HTML Visual Intelligence report.")
    vision.add_argument("--vision-pull-models", action="store_true",
                        help="Pre-download and SHA-256-verify ONNX face & CLIP models into outputs/cache/models/.")
    vision.add_argument("--vision-case", type=str, default="", metavar="NAME",
                        help="Optional case scope/tag for Visual Intelligence commands.")
    vision.add_argument("--no-clip", action="store_true",
                        help="Skip Tier 3B CLIP semantic indexing during --vision-ingest / --vision-process.")
    vision.add_argument("--no-faces", action="store_true",
                        help="Skip Tier 3A face biometrics during --vision-ingest / --vision-process.")
    vision.add_argument("--det-size", type=int, default=640, metavar="N",
                        help="SCRFD face detector resolution NxN (default: 640; e.g. 960 for crowd photos).")
    vision.add_argument("--face-profile", type=str, default="fast",
                        choices=["fast", "high_precision"], metavar="PROFILE",
                        help="Face embedder profile: fast (MobileFaceNet) | high_precision (ArcFace R50).")

    # ── Domain / Network OSINT ────────────────────────────────────────────
    domain = parser.add_argument_group("Domain & Network OSINT")
    domain.add_argument("--recon", type=str, metavar="DOMAIN|URL",
                        help="Full domain recon: WHOIS + DNS + TLS + headers + "
                             "subdomains (crt.sh) + optional Shodan.")

    # ── Breach & leak checks (HIBP) ───────────────────────────────────────
    # Four flags for Have I Been Pwned integration.
    # Two require a paid HIBP_API_KEY (account, pastes);
    # two are free (domain, breach metadata).
    # The password check uses k-anonymity so the plaintext is never sent anywhere
    # — which is why it's interactive (getpass) rather than a CLI argument: the
    # password stays out of shell history and process listings.
    hibp = parser.add_argument_group("Breach & Leak Checks (HIBP)")
    hibp.add_argument("--hibp-account", type=str, metavar="EMAIL",
                      help="List every Have I Been Pwned breach (and paste) "
                           "an email address appears in. Requires HIBP_API_KEY.")
    hibp.add_argument("--hibp-domain", type=str, metavar="DOMAIN",
                      help="List breaches affecting a domain (free endpoint).")
    hibp.add_argument("--hibp-breach", type=str, metavar="NAME",
                      help="Show detailed metadata for a single named breach.")
    hibp.add_argument("--hibp-password", action="store_true",
                      help="Interactively prompt for a password and check it "
                           "against Pwned Passwords via SHA-1 k-anonymity. "
                           "The plaintext never leaves the process.")

    # ── Cache management ──────────────────────────────────────────────────
    cache = parser.add_argument_group("Cache Management")
    cache.add_argument("--cache-stats", action="store_true",
                       help="Print persistent SQLite cache statistics and exit.")
    cache.add_argument("--cache-clear", type=str, nargs="?", const="__ALL__",
                       metavar="NAMESPACE",
                       help="Clear the persistent cache. Without an argument "
                            "wipes everything; with one (e.g. 'search', 'whois', "
                            "'dns', 'http_text', 'wayback') wipes just that "
                            "namespace.")

    # ── Export ────────────────────────────────────────────────────────────
    export = parser.add_argument_group("Export Options")
    export.add_argument("--json",     type=str, metavar="FILE.json",
                        help="Serialise results to a JSON file.")
    export.add_argument("--html",     type=str, metavar="FILE.html",
                        help="Generate a styled HTML report.")
    export.add_argument("--csv",      type=str, metavar="FILE.csv",
                        help="Export results to a flat CSV file.")
    export.add_argument("--excel",    type=str, metavar="FILE.xlsx",
                        help="Export results to a styled Excel workbook.")
    export.add_argument("--download", type=str, metavar="TYPES",
                        help="Batch-download file types from results (e.g. 'pdf,docx' or 'all').")
    export.add_argument("--metadata", action="store_true",
                        help="Extract metadata from downloaded files.")

    return parser
