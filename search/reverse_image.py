"""
search/reverse_image.py — Multi-engine reverse image search entry point.

For public image URLs, runs the tiered fallback chain (TinEye API, Bing Visual
Search API, Yandex via Selenium, manual lookup URLs) through
:func:`search.reverse_image_engines.reverse_image_aggregate`.

When given a local image path or folder on disk, upgrades cleanly to local
multipart upload discovery (with optional ONNX biometric face verification
when ``.[vision]`` is installed).
"""

import os

from cli.ui import console, THEME, print_info, print_error, print_warn
from core.findings import get_hub
from search.reverse_image_engines import (
    discover_reverse_image_candidates,
    reverse_image_aggregate,
)
from utils.results_parse import ResultsParser


def do_reverse_image_search(image_url: str | None = None) -> bool:
    """
    Run the full reverse-image fallback chain for a public URL or local file
    and render the aggregated results. Prompts if not supplied.
    """
    if not image_url:
        image_url = console.input(
            f"  [{THEME['DIM']}]Image URL or local file path for reverse search:[/] "
            f"[{THEME['INPUT']}]❯[/] "
        ).strip()

    if not image_url:
        print_error("Image URL or local path cannot be empty.")
        return False

    # Local path or directory -> run local upload / biometric web hunt
    if os.path.exists(image_url):
        from analysis.vision import has_vision_deps
        if has_vision_deps(("onnxruntime", "numpy", "PIL")):
            from analysis.vision.cli_actions import run_vision_web_search
            return run_vision_web_search(image_url)

        if os.path.isdir(image_url):
            print_warn(
                'Directory targets require vision extras (pip install -e ".\\[vision]") '
                "to select target probes and verify faces."
            )
            return False

        print_info(f"Starting local-file reverse image search for: {image_url}")
        results, notes = discover_reverse_image_candidates(image_path=image_url)
        for note in notes:
            print_info(f"  {note}")
        if not results:
            print_warn("No results found across configured local-upload engines.")
            return False
        get_hub().ingest_results(results, source="reverse-image")
        console.print(ResultsParser(results).to_table())
        return True

    print_info(f"Starting reverse image search for: {image_url}")

    try:
        with console.status(
            f"[{THEME['PRIMARY']}]Querying TinEye → Bing → Yandex → manual URLs…[/]",
            spinner="dots2",
        ):
            results = reverse_image_aggregate(image_url)

        if not results:
            print_warn("No results found across any engine.")
            return False

        # Tally per-engine hits so the user can see which tier produced what
        by_engine: dict[str, int] = {}
        for r in results:
            by_engine[r.get("engine", "?")] = by_engine.get(r.get("engine", "?"), 0) + 1
        breakdown = ", ".join(f"{eng}×{n}" for eng, n in by_engine.items())

        # Pool non-manual match URLs into the Findings Hub for follow-up pivots
        live_hits = [r for r in results if r.get("engine") != "manual"]
        if live_hits:
            get_hub().ingest_results(live_hits, source="reverse-image")

        console.print(
            f"  [{THEME['SUCCESS']}]✔[/]  {len(results)} result(s) "
            f"[{THEME['DIM']}]({breakdown})[/]"
        )
        rparser = ResultsParser(results)
        console.print(rparser.to_table())
        return True

    except Exception as e:
        print_error(f"Reverse image search failed: {e}")
        return False
