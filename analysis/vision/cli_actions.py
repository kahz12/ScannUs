"""
analysis/vision/cli_actions.py — Rich-rendered CLI & TUI runners for ScannUs's
local-first Visual Intelligence subsystem.
"""

from __future__ import annotations

import os
from typing import Any

from analysis.vision import missing_vision_deps, vision_capabilities
from analysis.vision.config import VisionConfig
from analysis.vision.models import pull_all_models
from analysis.vision.pipeline import VisionPipeline
from analysis.vision.store import VisionStore
from cli.ui import (
    THEME,
    console,
    make_table,
    print_error,
    print_info,
    print_success,
    print_warn,
)


def build_vision_config(
    *,
    enable_clip: bool = True,
    enable_faces: bool = True,
    det_size: int = 640,
    face_profile: str = "fast",
) -> VisionConfig:
    """Create a :class:`VisionConfig` from CLI/TUI options."""
    ds = max(160, int(det_size or 640))
    prof = face_profile if face_profile in ("fast", "high_precision") else "fast"
    return VisionConfig(
        enable_clip=bool(enable_clip),
        enable_faces=bool(enable_faces),
        det_size=(ds, ds),
        face_profile=prof,
    )


def _format_source(src: str, limit: int = 56) -> str:
    """Keep URLs head-visible and local filesystem paths tail-visible (showing filename)."""
    if not src:
        return "—"
    if src.startswith(("http://", "https://")):
        return src if len(src) <= limit else src[: limit - 1] + "…"
    parent = os.path.basename(os.path.dirname(src))
    base = os.path.basename(src)
    compact = f"{parent}/{base}" if parent else base
    return compact if len(compact) <= limit else "…" + compact[-(limit - 1):]


def _warn_missing_deps(required: tuple[str, ...]) -> bool:
    missing = missing_vision_deps(required)
    if missing:
        print_warn(
            "Optional vision package(s) not installed: "
            + ", ".join(missing)
            + ' — install with: pip install -e ".\\[vision]"'
        )
        return True
    return False


def run_vision_ingest(
    target: str,
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
    source_handle: str = "",
    process: bool = True,
) -> bool:
    """Ingest a file, directory, or URL and optionally drain Tier 3 queues."""
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        res = pipe.ingest_path_or_url(
            target, case_name=case_name, source_handle=source_handle
        )
    except Exception as exc:
        print_error(f"Vision ingest failed: {exc}")
        return False

    ingested = res.get("ingested") or []
    errors = res.get("errors") or []
    print_success(
        f"Ingested {len(ingested)} item(s)"
        + (f" ({len(errors)} error(s))" if errors else "")
    )
    for err in errors[:5]:
        print_warn(err)

    if process and (cfg.enable_faces or cfg.enable_clip):
        return run_vision_process(config=cfg)
    return True


def run_vision_process(*, config: VisionConfig | None = None) -> bool:
    """Drain pending Tier 3A (Faces) and Tier 3B (CLIP) queues sequentially."""
    cfg = config or VisionConfig()
    req: list[str] = []
    if cfg.enable_faces:
        req.extend(["onnxruntime", "numpy", "PIL"])
    if cfg.enable_clip:
        req.append("fastembed")
    if req and _warn_missing_deps(tuple(dict.fromkeys(req))):
        return False

    pipe = VisionPipeline(cfg)
    try:
        stats = pipe.process_queues()
    except Exception as exc:
        print_error(f"Vision queue processing failed: {exc}")
        return False

    f = stats["face"]
    c = stats["clip"]
    print_success(
        f"Tier 3A Faces: {f['processed']} image(s), {f['faces_found']} face(s), {f['errors']} error(s) · "
        f"Tier 3B CLIP: {c['processed']} image(s), {c['errors']} error(s)"
    )
    return True


def run_vision_search_text(
    query: str,
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
    top_k: int = 10,
) -> bool:
    """Run natural-language CLIP search and render a Rich table."""
    if not (query or "").strip():
        print_error("Search query cannot be empty.")
        return False
    if _warn_missing_deps(("fastembed",)):
        return False

    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        hits = pipe.search_text(query, top_k=top_k, case_name=case_name)
    except Exception as exc:
        print_error(f"Semantic text search failed: {exc}")
        return False

    if not hits:
        print_warn(f"No visual matches found for '{query}'.")
        return True

    tbl = make_table(
        f"Semantic Visual Search  [{THEME['DIM']}]\"{query}\" ({len(hits)} hit(s))[/]",
        ("#",          THEME["DIM"]),
        ("Similarity", THEME["SUCCESS"]),
        ("Media",      THEME["PRIMARY"]),
        ("Cases",      THEME["ACCENT"]),
        ("Source",     "white"),
        show_lines=False,
    )
    for i, h in enumerate(hits, 1):
        sightings = h.get("sightings") or []
        cases = ", ".join(sorted({s["case_name"] for s in sightings if s.get("case_name")})) or "—"
        src = (
            sightings[0].get("source_url") or sightings[0].get("origin_path") or h["store_path"]
            if sightings
            else h["store_path"]
        )
        tbl.add_row(
            str(i), f"{h['similarity'] * 100:.1f}%", f"#{h['media_id']}", cases, _format_source(src)
        )
    console.print()
    console.print(tbl)
    return True


def run_vision_search_image(
    target: str,
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
    top_k: int = 10,
) -> bool:
    """Run hybrid SHA-256 + PDQ + CLIP image lookup and render matches."""
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        res = pipe.search_image(target, top_k=top_k, case_name=case_name)
    except Exception as exc:
        print_error(f"Image search failed: {exc}")
        return False

    total = len(res["exact"]) + len(res["pdq"]) + len(res["semantic"])
    if total == 0:
        print_warn("No matching images found in the local store.")
        return True

    tbl = make_table(
        f"Hybrid Visual Search  [{THEME['DIM']}]({total} match(es))[/]",
        ("Tier",   THEME["ACCENT"]),
        ("Score",  THEME["SUCCESS"]),
        ("Media",  THEME["PRIMARY"]),
        ("Cases",  THEME["DIM"]),
        ("Source", "white"),
        show_lines=False,
    )

    def _row_meta(h: dict[str, Any]) -> tuple[str, str]:
        sightings = h.get("sightings") or []
        cases = ", ".join(sorted({s["case_name"] for s in sightings if s.get("case_name")})) or "—"
        src = (
            sightings[0].get("source_url") or sightings[0].get("origin_path") or h["store_path"]
            if sightings
            else h["store_path"]
        )
        return cases, _format_source(src)

    for h in res["exact"]:
        cases, src = _row_meta(h)
        tbl.add_row("SHA-256", "100%", f"#{h['media_id']}", cases, src)
    for h in res["pdq"]:
        cases, src = _row_meta(h)
        tbl.add_row("PDQ", f"dist {h['distance']}/256", f"#{h['media_id']}", cases, src)
    for h in res["semantic"]:
        cases, src = _row_meta(h)
        tbl.add_row("CLIP", f"{h['similarity'] * 100:.1f}%", f"#{h['media_id']}", cases, src)
    console.print()
    console.print(tbl)
    return True


def run_vision_search_face(
    target: str,
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
    top_k: int = 10,
) -> bool:
    """Run biometric face search and render calibrated High / Review-Required matches."""
    if _warn_missing_deps(("onnxruntime", "numpy", "PIL")):
        return False
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        res = pipe.search_face(target, top_k=top_k, case_name=case_name)
    except Exception as exc:
        print_error(f"Face search failed: {exc}")
        return False

    if res["faces_found"] == 0:
        print_warn("No faces detected in the query image.")
        return True

    shown = 0
    for qf in res["results"]:
        matches = qf["matches"]
        if not matches:
            continue
        shown += len(matches)
        tbl = make_table(
            f"Face Search · Query Face #{qf['query_face_index'] + 1} "
            f"[{THEME['DIM']}](det={qf['det_score']:.2f})[/]",
            ("Similarity", "white"),
            ("Band",       THEME["ACCENT"]),
            ("Cluster",    THEME["PRIMARY"]),
            ("Cases",      "white"),
            ("Source",     THEME["DIM"]),
            show_lines=False,
        )
        for m in matches:
            band_txt = (
                "[bold green]HIGH[/]"
                if m["confidence"] == "high"
                else "[bold yellow]MEDIUM (review required)[/]"
            )
            sightings = m.get("sightings") or []
            cases = ", ".join(sorted({s["case_name"] for s in sightings if s.get("case_name")})) or "—"
            src = (
                sightings[0].get("source_url") or sightings[0].get("origin_path") or m["store_path"]
                if sightings
                else m["store_path"]
            )
            tbl.add_row(
                f"{m['similarity'] * 100:.1f}%",
                band_txt,
                f"#{m['cluster_id']}" if m.get("cluster_id") else "—",
                cases,
                _format_source(src),
            )
        console.print()
        console.print(tbl)

    if shown == 0:
        print_info(f"Detected {res['faces_found']} face(s), but no matches >= {cfg.face_medium_sim:.0%}.")
    return True


def run_vision_clusters(
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
    min_members: int = 1,
) -> bool:
    """Render a Rich table of indexed face clusters."""
    cfg = config or VisionConfig()
    clusters = VisionStore(cfg.db_path, config=cfg).list_clusters(
        case_name=case_name, min_members=min_members
    )
    if not clusters:
        print_info("No face clusters indexed yet.")
        return True

    tbl = make_table(
        f"Face Clusters  [{THEME['DIM']}]({len(clusters)} cluster(s))[/]",
        ("Cluster", THEME["PRIMARY"]),
        ("Faces",   THEME["SUCCESS"]),
        ("Cases",   THEME["ACCENT"]),
        ("Handles", "white"),
        ("Sample Source", THEME["DIM"]),
        show_lines=False,
    )
    for cl in clusters:
        tbl.add_row(
            cl["label"],
            str(cl["member_count"]),
            ", ".join(cl["cases"]) or "—",
            ", ".join(f"@{h}" for h in cl["handles"]) or "—",
            (cl["sample_urls"][0][:70] if cl["sample_urls"] else "—"),
        )
    console.print()
    console.print(tbl)
    return True


def run_vision_report(
    filename: str = "vision_report.html",
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
) -> bool:
    """Export an offline self-contained HTML Visual Intelligence report."""
    cfg = config or VisionConfig()
    try:
        out_path = VisionPipeline(cfg).export_report(filename, case_name=case_name)
    except Exception as exc:
        print_error(f"Could not generate HTML visual report: {exc}")
        return False
    print_success(f"Visual Intelligence HTML report → {out_path}")
    return True


def run_vision_pull_models(
    *,
    config: VisionConfig | None = None,
    include_high_precision: bool = False,
    include_clip: bool = True,
) -> bool:
    """Pre-download and SHA-256-verify ONNX weights into outputs/cache/models/."""
    cfg = config or VisionConfig()
    try:
        pulled = pull_all_models(
            cfg,
            include_high_precision=include_high_precision,
            include_clip=include_clip,
        )
    except Exception as exc:
        print_error(f"Model download/verification failed: {exc}")
        return False
    for name, val in pulled.items():
        print_success(f"Model '{name}' ready: {val}")
    return True


def run_vision_status(*, config: VisionConfig | None = None, case_name: str = "") -> dict[str, Any]:
    """Render database stats and installed optional vision capabilities."""
    cfg = config or VisionConfig()
    store = VisionStore(cfg.db_path, config=cfg)
    st = store.stats(case_name=case_name)
    caps = vision_capabilities()
    ready = [k for k, ok in caps.items() if ok]
    missing = [k for k, ok in caps.items() if not ok]

    tbl = make_table(
        "Visual Intelligence Status",
        ("Metric", THEME["PRIMARY"]),
        ("Value",  "white"),
        show_lines=False,
    )
    tbl.add_row("Database", cfg.db_path)
    tbl.add_row("sqlite-vec", "enabled" if st["vec_enabled"] else "fallback (NumPy cosine)")
    tbl.add_row("Canonical Media", str(st["media_total"]))
    tbl.add_row("Sightings", str(st["sightings_total"]))
    tbl.add_row("Faces Indexed", str(st["faces_total"]))
    tbl.add_row("Recurring Clusters", str(st["recurring_clusters"]))
    tbl.add_row("GPS-Tagged Media", str(st["gps_tagged_media"]))
    tbl.add_row("Queues", ", ".join(f"{k}={v}" for k, v in st["status_counts"].items()) or "empty")
    tbl.add_row("Installed Modules", ", ".join(ready) or "none")
    if missing:
        tbl.add_row("Missing Optional", ", ".join(missing))
    console.print()
    console.print(tbl)
    return st


def run_vision_web_search(
    target: str,
    *,
    hint: str = "",
    max_probes: int = 3,
    max_pages: int = 25,
    include_hub: bool = False,
    report_file: str = "",
    config: VisionConfig | None = None,
    case_name: str = "",
) -> dict[str, Any] | None:
    """
    Search the web for a local photo, directory, URL, or ``cluster:<id>`` and
    verify every web candidate locally using ArcFace biometrics + 256-bit PDQ.
    """
    if _warn_missing_deps(("onnxruntime", "numpy", "PIL")):
        return None
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)

    try:
        with console.status(
            f"[{THEME['PRIMARY']}]Discovering web candidates & verifying faces locally…[/]",
            spinner="dots2",
        ):
            report = pipe.search_web_faces(
                target,
                hint=hint,
                max_probes=max(1, int(max_probes or 3)),
                max_pages=max(1, int(max_pages or 25)),
                include_hub=include_hub,
                case_name=case_name,
                report_file=report_file,
            )
    except Exception as exc:
        print_error(f"Web face hunt failed: {exc}")
        return None

    print_info(
        f"Reference: {report['reference_photos']} photo(s), {report['reference_faces']} face(s) · "
        f"Web candidates: {report['candidates_discovered']} · "
        f"Images verified: {report['images_inspected']} · "
        f"False positives discarded: {report['discarded_false_positives']}"
    )
    from rich.markup import escape as _rich_escape
    for note in report.get("engine_notes") or []:
        console.print(f"    [{THEME['DIM']}]• {_rich_escape(str(note))}[/]")

    matches = report.get("matches") or []
    if matches:
        tbl = make_table(
            f"Verified Web Face & Photo Matches  [{THEME['DIM']}]({len(matches)} hit(s))[/]",
            ("Verdict",    THEME["ACCENT"]),
            ("Face Sim",   "white"),
            ("PDQ",        THEME["DIM"]),
            ("Engine",     THEME["PRIMARY"]),
            ("Handle",     "white"),
            ("Source URL", THEME["LINK"]),
            show_lines=False,
        )
        for m in matches:
            mt = m["match_type"]
            if mt == "EXACT_REPOST":
                verdict = "[bold cyan]EXACT REPOST[/]"
            elif mt == "CONFIRMED_FACE":
                verdict = "[bold green]CONFIRMED FACE[/]"
            else:
                verdict = "[bold yellow]CANDIDATE (review)[/]"
            sim_s = f"{m['similarity'] * 100:.1f}%" if m.get("similarity") else "—"
            pdq_s = f"{m['pdq_distance']}/256" if m.get("pdq_distance") is not None else "—"
            handle_s = f"{m['platform']}/@{m['handle']}" if m.get("handle") else "—"
            tbl.add_row(verdict, sim_s, pdq_s, m["engine"], handle_s, _format_source(m["page_url"], 60))
        console.print()
        console.print(tbl)
    else:
        print_warn(
            "No verified biometric or perceptual web matches found "
            "(try adding --vision-hint with a name/handle or configuring SERPAPI_API_KEY / BING_VISUAL_SEARCH_KEY)."
        )

    handles = report.get("discovered_handles") or []
    if handles:
        print_success(
            "Extracted handles (added to Findings Hub): "
            + ", ".join(f"{h['platform']}/@{h['handle']}" for h in handles[:8])
        )
    if report.get("report_path"):
        print_success(f"Side-by-side HTML Web Face Hunt report → {report['report_path']}")
    return report


def run_vision_associates(
    target: str,
    *,
    config: VisionConfig | None = None,
    case_name: str = "",
    min_shared: int = 1,
    report_file: str = "",
) -> dict[str, Any] | None:
    """Run logical-event sociometric co-occurrence analysis and render table."""
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        report = pipe.analyze_associates(
            target, case_name=case_name, min_shared=min_shared, report_file=report_file
        )
    except Exception as exc:
        print_error(f"Sociometric associates analysis failed: {exc}")
        return None

    phys = report.get("associates") or []
    coll = report.get("collage_associates") or []
    print_info(
        f"Target: {report['target_label']} · Media: {report['target_media_count']} · "
        f"Logical events: {report['logical_events_count']} · "
        f"Physical associates: {len(phys)} · Collage co-mentions: {len(coll)}"
    )
    all_rows = phys + coll
    if all_rows:
        tbl = make_table(
            f"Sociometric Associates  [{THEME['DIM']}]({len(all_rows)} person(s))[/]",
            ("Associate", THEME["PRIMARY"]),
            ("Type",      THEME["ACCENT"]),
            ("Score",     "white"),
            ("Events",    "white"),
            ("Handles",   THEME["DIM"]),
            ("Sources",   THEME["LINK"]),
            show_lines=False,
        )
        for a in all_rows:
            rtype = (
                "[bold green]PHYSICAL[/]"
                if a["relation_type"] == "PHYSICAL_COOCCURRENCE"
                else "[bold yellow]COLLAGE[/]"
            )
            ev_s = f"{a['physical_events']} phys / {a['collage_events']} coll"
            handles_s = ", ".join(f"@{h}" for h in (a.get("handles") or [])[:3]) or "—"
            src_s = _format_source((a.get("sample_sources") or [""])[0], 45)
            tbl.add_row(a["associate_label"], rtype, f"{a['score'] * 100:.1f}%", ev_s, handles_s, src_s)
        console.print()
        console.print(tbl)
    else:
        print_warn("No co-occurring associates found for this target.")

    if report.get("report_path"):
        print_success(f"Sociometric Associates HTML report → {report['report_path']}")
    return report


def run_vision_compare(
    target_a: str,
    target_b: str,
    *,
    config: VisionConfig | None = None,
    report_file: str = "",
) -> dict[str, Any] | None:
    """Run direct 1:1 forensic visual comparison and render pairwise matrix."""
    if _warn_missing_deps(("onnxruntime", "numpy", "PIL")):
        return None
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        report = pipe.compare_images(target_a, target_b, report_file=report_file)
    except Exception as exc:
        print_error(f"1:1 visual comparison failed: {exc}")
        return None

    pdq_s = (
        f"{report['pdq_distance']}/256 ({report.get('pdq_transform', 'orig')})"
        if report.get("pdq_distance") is not None
        else "—"
    )
    clip_s = (
        f" · CLIP: {report['clip_similarity'] * 100:.1f}% ({report['clip_verdict']})"
        if report.get("clip_similarity") is not None
        else ""
    )
    print_info(
        f"Verdict: {report['overall_verdict']} · Exact SHA-256: {'yes' if report['exact_sha256'] else 'no'} · "
        f"PDQ Dihedral: {pdq_s} · Faces: {report['faces_a_count']}×{report['faces_b_count']}{clip_s}"
    )

    pairs = report.get("pairs") or []
    if pairs:
        tbl = make_table(
            f"1:1 Biometric Face Matrix  [{THEME['DIM']}]({len(pairs)} pair(s))[/]",
            ("Face A",     THEME["PRIMARY"]),
            ("Face B",     THEME["PRIMARY"]),
            ("Similarity", "white"),
            ("Verdict",    THEME["ACCENT"]),
            show_lines=False,
        )
        for p in pairs[:15]:
            badge = (
                "[bold green]CONFIRMED SAME[/]"
                if p["confidence"] == "high"
                else ("[bold yellow]CANDIDATE (review)[/]" if p["confidence"] == "medium" else f"[{THEME['DIM']}]DIFFERENT[/]")
            )
            tbl.add_row(p["face_a"], p["face_b"], f"{p['similarity'] * 100:.1f}%", badge)
        console.print()
        console.print(tbl)

    if report.get("report_path"):
        print_success(f"1:1 Comparison HTML report → {report['report_path']}")
    return report


def run_vision_crawl_domain(
    url: str,
    *,
    target: str = "",
    max_depth: int = 2,
    max_pages: int = 30,
    include_subdomains: bool = False,
    ignore_robots: bool = False,
    report_file: str = "",
    config: VisionConfig | None = None,
    case_name: str = "",
) -> dict[str, Any] | None:
    """Crawl a domain (robots/sitemap/BFS) to hunt or index faces."""
    if _warn_missing_deps(("onnxruntime", "numpy", "PIL")):
        return None
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        with console.status(
            f"[{THEME['PRIMARY']}]Crawling {url} & verifying discovered images locally…[/]",
            spinner="dots2",
        ):
            rep = pipe.crawl_domain_faces(
                url,
                target=target,
                max_depth=max_depth,
                max_pages=max_pages,
                include_subdomains=include_subdomains,
                ignore_robots=ignore_robots,
                case_name=case_name,
                report_file=report_file,
            )
    except Exception as exc:
        print_error(f"Domain face crawl failed: {exc}")
        return None

    _render_crawl_summary(rep, f"Domain {rep.get('root_domain', url)}")
    return rep


def run_vision_crawl_rss(
    feed_url_or_file: str,
    *,
    target: str = "",
    report_file: str = "",
    config: VisionConfig | None = None,
    case_name: str = "",
) -> dict[str, Any] | None:
    """Crawl RSS/Atom feed(s) to hunt for a target or index discovered faces."""
    if _warn_missing_deps(("onnxruntime", "numpy", "PIL")):
        return None
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        with console.status(
            f"[{THEME['PRIMARY']}]Scanning RSS/Atom feeds & verifying faces locally…[/]",
            spinner="dots2",
        ):
            rep = pipe.crawl_rss_faces(
                feed_url_or_file,
                target=target,
                case_name=case_name,
                report_file=report_file,
            )
    except Exception as exc:
        print_error(f"RSS face crawl failed: {exc}")
        return None

    _render_crawl_summary(rep, f"RSS ({rep.get('feeds_processed', 0)} feed(s))")
    return rep


def _render_crawl_summary(rep: dict[str, Any], label: str) -> None:
    if rep.get("mode") == "hunt":
        print_info(
            f"{label} · Pages: {rep.get('pages_crawled', 0)} · "
            f"Candidates: {rep.get('candidates_discovered', 0)} · "
            f"Cache skipped (no-face): {rep.get('cache_skipped_no_face', 0)} · "
            f"Reused faces: {rep.get('cache_reused_faces', 0)} · "
            f"Matches: {len(rep.get('matches') or [])}"
        )
        matches = rep.get("matches") or []
        if matches:
            tbl = make_table(
                f"Crawl Verified Matches  [{THEME['DIM']}]({len(matches)} hit(s))[/]",
                ("Verdict", THEME["ACCENT"]),
                ("Sim",     "white"),
                ("Source",  THEME["LINK"]),
                show_lines=False,
            )
            for m in matches[:20]:
                tbl.add_row(m["match_type"], f"{m.get('similarity', 0.0) * 100:.1f}%", _format_source(m["page_url"], 65))
            console.print(tbl)
        else:
            print_warn("No verified biometric matches found during crawl.")
    else:
        print_info(
            f"{label} (Index mode) · Pages: {rep.get('pages_crawled', 0)} · "
            f"Indexed media: {rep.get('media_indexed', 0)} · "
            f"Faces indexed: {rep.get('faces_indexed', 0)} · "
            f"Cache skipped: {rep.get('cache_skipped_no_face', 0)}"
        )
        alerts = rep.get("watchlist_alerts") or []
        if alerts:
            print_warn(f"WATCHLIST ALERT: {len(alerts)} match(es) detected during crawl!")
            for a in alerts[:10]:
                print_warn(f"  [{a['match_band']}] {a['target_label']} ({a['similarity'] * 100:.1f}%) → {a['source_url']}")

    if rep.get("report_path"):
        print_success(f"Crawl HTML report → {rep['report_path']}")


def run_vision_watch_add(
    target: str,
    *,
    label: str = "",
    notes: str = "",
    config: VisionConfig | None = None,
) -> dict[str, Any] | None:
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        res = pipe.watch_add(target, label=label, notes=notes)
    except Exception as exc:
        print_error(f"Could not add watchlist target: {exc}")
        return None
    print_success(
        f"Watchlist target #{res['target_id']} '{res['label']}' saved "
        f"({res['embedding_count']} face embedding(s), {res['pdq_count']} PDQ hash(es))."
    )
    return res


def run_vision_watch_list(
    *,
    config: VisionConfig | None = None,
    include_dismissed: bool = False,
) -> dict[str, Any]:
    cfg = config or VisionConfig()
    data = VisionPipeline(cfg).watch_list(include_dismissed=include_dismissed)
    targets = data["targets"]
    hits = data["hits"]
    if targets:
        tbl = make_table(
            f"Biometric Watchlist Targets  [{THEME['DIM']}]({len(targets)})[/]",
            ("ID",         THEME["PRIMARY"]),
            ("Label",      "white"),
            ("Embeddings", THEME["DIM"]),
            ("Notes",      THEME["DIM"]),
            show_lines=False,
        )
        for t in targets:
            tbl.add_row(f"#{t['id']}", t["label"], str(len(t.get("gallery_embeddings") or [])), t.get("notes") or "—")
        console.print(tbl)
    else:
        print_warn("Watchlist is empty. Use --vision-watch-add <cluster:ID|PATH>.")

    if hits:
        htbl = make_table(
            f"Watchlist Alerts  [{THEME['DIM']}]({len(hits)})[/]",
            ("Hit ID", THEME["PRIMARY"]),
            ("Target", "white"),
            ("Band",   THEME["ACCENT"]),
            ("Sim",    "white"),
            ("Status", THEME["DIM"]),
            ("Source", THEME["LINK"]),
            show_lines=False,
        )
        for h in hits[:25]:
            htbl.add_row(
                f"#{h['id']}", h["target_label"], h["match_band"],
                f"{float(h['similarity']) * 100:.1f}%", h["review_status"],
                _format_source(h.get("source_url") or h.get("media_sha256", "")[:16], 50),
            )
        console.print(htbl)
    return data


def run_vision_watch_remove(target_id: int, *, config: VisionConfig | None = None) -> bool:
    ok = VisionPipeline(config or VisionConfig()).watch_remove(target_id)
    if ok:
        print_success(f"Removed watchlist target #{target_id}.")
    else:
        print_warn(f"Watchlist target #{target_id} not found.")
    return ok


def run_vision_watch_review(hit_id: int, decision: str, *, config: VisionConfig | None = None) -> bool:
    try:
        ok = VisionPipeline(config or VisionConfig()).watch_review(hit_id, decision)
    except Exception as exc:
        print_error(f"Watchlist review failed: {exc}")
        return False
    if ok:
        print_success(f"Watchlist hit #{hit_id} marked as {decision.upper()}.")
    else:
        print_warn(f"Watchlist hit #{hit_id} not found.")
    return ok


def run_vision_cluster_curation(
    *,
    label_args: list[str] | None = None,
    merge_args: list[int] | None = None,
    exclude_face_id: int | None = None,
    config: VisionConfig | None = None,
) -> bool:
    pipe = VisionPipeline(config or VisionConfig())
    ok = True
    try:
        if label_args and len(label_args) == 2:
            cid = int(label_args[0])
            if pipe.label_cluster(cid, label_args[1]):
                print_success(f"Cluster #{cid} labeled '{label_args[1]}'.")
            else:
                print_warn(f"Cluster #{cid} not found.")
                ok = False
        if merge_args and len(merge_args) == 2:
            res = pipe.merge_clusters(int(merge_args[0]), int(merge_args[1]))
            print_success(
                f"Merged cluster #{res['merged_from']} into #{res['cluster_id']} "
                f"({res['member_count']} member(s))."
            )
        if exclude_face_id is not None:
            res = pipe.exclude_face(int(exclude_face_id))
            print_success(
                f"Excluded face #{res['face_id']} into new cluster #{res['new_cluster_id']} "
                f"({res['constraints_added']} CANNOT_LINK constraint(s) persisted)."
            )
    except Exception as exc:
        print_error(f"Cluster curation failed: {exc}")
        return False
    return ok


def run_vision_dupes(
    *,
    threshold: str = "90%",
    dihedral: bool = True,
    case_name: str = "",
    report_file: str = "",
    config: VisionConfig | None = None,
) -> dict[str, Any] | None:
    """Run non-destructive forensic perceptual near-duplicate clustering."""
    cfg = config or VisionConfig()
    pipe = VisionPipeline(cfg)
    try:
        rep = pipe.find_near_duplicates(
            threshold=threshold,
            dihedral=dihedral,
            case_name=case_name,
            report_file=report_file,
        )
    except Exception as exc:
        print_error(f"Near-duplicate scan failed: {exc}")
        return None

    print_info(
        f"Evaluated: {rep['media_evaluated']} media · Threshold: {rep['threshold_spec']} ({rep['threshold_bits']}b) · "
        f"Dihedral D4: {'ON' if rep['dihedral'] else 'OFF'} · "
        f"Duplicate groups: {rep['groups_count']} ({rep['duplicates_total']} variant(s))"
    )
    groups = rep.get("groups") or []
    if groups:
        tbl = make_table(
            f"Perceptual Near-Duplicate Groups  [{THEME['DIM']}]({len(groups)} group(s))[/]",
            ("Group",     THEME["PRIMARY"]),
            ("Members",   "white"),
            ("Transform", THEME["ACCENT"]),
            ("Handles",   THEME["DIM"]),
            ("Canonical", THEME["LINK"]),
            show_lines=False,
        )
        for g in groups[:20]:
            tr_set = sorted({m["transform"] for m in g["members"] if m["transform"] != "orig"}) or ["orig"]
            handles_s = ", ".join(f"@{h}" for h in (g.get("handles") or [])[:4]) or "—"
            canon = g["members"][0]
            src_s = (canon.get("sources") or [os.path.basename(canon["store_path"])])[0]
            tbl.add_row(f"#{g['group_id']}", str(g["member_count"]), ", ".join(tr_set), handles_s, _format_source(src_s, 50))
        console.print(tbl)
    else:
        print_warn("No perceptual near-duplicates found at this threshold.")

    if rep.get("report_path"):
        print_success(f"Near-Duplicates HTML report → {rep['report_path']}")
    return rep


def run_vision_prune(*, config: VisionConfig | None = None) -> dict[str, int]:
    res = VisionPipeline(config or VisionConfig()).prune_missing_media()
    print_success(
        f"Pruned {res['media_removed']} orphaned media row(s), "
        f"removed {res['clusters_removed']} empty cluster(s), updated {res['clusters_updated']}."
    )
    return res


def run_vision_merge(src_db_path: str, *, config: VisionConfig | None = None) -> dict[str, int] | None:
    try:
        res = VisionPipeline(config or VisionConfig()).merge_external_db(src_db_path)
    except Exception as exc:
        print_error(f"vision.db merge failed: {exc}")
        return None
    print_success(
        f"Merged {src_db_path}: +{res['media_imported']} media ({res['media_deduplicated']} dedup, "
        f"{res['hardlinks_used']} hardlink(s), {res['copies_used']} copy), "
        f"+{res['faces_imported']} face(s), +{res['watchlist_merged']} watchlist target(s)."
    )
    return res
