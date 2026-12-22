"""
analysis/vision/report_html.py — Self-contained offline HTML Visual Intelligence
report (zero external CDN calls, ``0o600`` permissions, inline 112x112 crops).
"""

from __future__ import annotations

import base64
import html as _html
import os
import re
from datetime import datetime, timezone
from typing import Any

from analysis.vision.config import chmod_private_file, ensure_private_dir
from analysis.vision.store import VisionStore

_MAX_INLINE_CROP_BYTES = 128 * 1024


def _inline_image_data_uri(path: str) -> str:
    """Encode a small local JPEG/PNG crop into a base64 data URI, or return empty string."""
    if not path or not os.path.isfile(path):
        return ""
    try:
        if os.path.getsize(path) > _MAX_INLINE_CROP_BYTES:
            return ""
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return ""
    ext = os.path.splitext(path)[1].lower()
    mime = "image/png" if ext == ".png" else "image/jpeg"
    return f"data:{mime};base64,{base64.b64encode(raw).decode('ascii')}"


def _esc(val: Any) -> str:
    return _html.escape("" if val is None else str(val), quote=True)


def _format_ts_ms(ts_ms: int | None) -> str:
    if ts_ms is None or ts_ms < 0:
        return "—"
    secs = ts_ms / 1000.0
    mins, rem = divmod(secs, 60.0)
    return f"{int(mins):02d}:{rem:05.2f}"


def render_visual_report_html(
    store: VisionStore,
    output_path: str,
    *,
    case_name: str = "",
    title: str = "ScannUs Visual Intelligence Report",
    search_results: list[dict[str, Any]] | None = None,
) -> str:
    """
    Generate a self-contained offline HTML report summarising indexed visual
    intelligence, recurring face clusters (with inline 112x112 crops), GPS/EXIF
    forensics, and optional face/semantic match audit rows.
    """
    safe_base = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(output_path) or "vision_report.html")
    if not safe_base.lower().endswith(".html"):
        safe_base += ".html"
    parent = os.path.dirname(os.path.abspath(output_path))
    ensure_private_dir(parent)
    final_path = os.path.join(parent, safe_base)

    stats = store.stats(case_name=case_name)
    clusters = store.list_clusters(case_name=case_name, min_members=1)
    gps_media = store.list_gps_media(case_name=case_name)
    watchlist_hits = store.list_watchlist_hits(include_dismissed=False)
    if case_name:
        watchlist_hits = [h for h in watchlist_hits if not h.get("case_name") or h["case_name"] == case_name]
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    cluster_cards: list[str] = []
    for cl in clusters:
        crops_html: list[str] = []
        for f in cl["faces"][:8]:
            uri = _inline_image_data_uri(f.get("crop_path", ""))
            if uri:
                crops_html.append(
                    f'<img class="crop" src="{uri}" alt="face #{f["id"]}" '
                    f'title="face #{f["id"]} · det={f["det_score"]:.2f}">'
                )
            else:
                crops_html.append(f'<div class="crop-placeholder">#{f["id"]}</div>')
        handles_str = ", ".join(f"@{h}" for h in cl["handles"]) or "—"
        cases_str = ", ".join(cl["cases"]) or "global"
        urls_html = "".join(
            f'<div class="url-item">{_esc(u[:90])}</div>' for u in cl["sample_urls"][:4]
        )
        badge = '<span class="badge high">RECURRING</span>' if cl["member_count"] >= 2 else (
            '<span class="badge neutral">SINGLE</span>'
        )
        cluster_cards.append(
            f"""
            <div class="card">
              <div class="card-head">
                <strong>{_esc(cl['label'])}</strong>
                <span>{badge} · {cl['member_count']} face(s)</span>
              </div>
              <div class="crop-strip">{''.join(crops_html)}</div>
              <div class="meta"><b>Cases:</b> {_esc(cases_str)}</div>
              <div class="meta"><b>Handles:</b> {_esc(handles_str)}</div>
              {urls_html}
            </div>
            """
        )

    matches_section = ""
    if search_results:
        rows_html: list[str] = []
        for hit in search_results:
            conf = hit.get("confidence", "info")
            review = bool(hit.get("review_required", False))
            if conf == "high":
                badge = '<span class="badge high">HIGH</span>'
            elif conf == "medium":
                badge = '<span class="badge warn">MEDIUM · REVIEW REQUIRED</span>'
            else:
                badge = f'<span class="badge neutral">{_esc(conf.upper())}</span>'
            if review and conf not in ("high", "medium"):
                badge += ' <span class="badge warn">REVIEW</span>'
            uri = _inline_image_data_uri(hit.get("crop_path", ""))
            thumb = f'<img class="crop-sm" src="{uri}" alt="match">' if uri else "—"
            sightings = hit.get("sightings") or []
            src_str = ", ".join(
                (s.get("source_url") or s.get("origin_path") or "")[:70]
                for s in sightings[:3]
                if s.get("source_url") or s.get("origin_path")
            ) or _esc(hit.get("store_path", ""))
            ts_str = ", ".join(
                _format_ts_ms(s.get("timestamp_ms"))
                for s in sightings
                if s.get("timestamp_ms") is not None
            ) or "—"
            sim_pct = f"{float(hit.get('similarity', 0.0)) * 100:.1f}%"
            rows_html.append(
                f"<tr><td>{thumb}</td><td>{sim_pct}</td><td>{badge}</td>"
                f"<td>{_esc(hit.get('cluster_id') or '—')}</td>"
                f"<td>{_esc(src_str)}</td><td>{_esc(ts_str)}</td></tr>"
            )
        matches_section = f"""
        <section>
          <h2>Visual / Biometric Match Audit ({len(search_results)})</h2>
          <table>
            <thead>
              <tr><th>Crop</th><th>Similarity</th><th>Confidence</th><th>Cluster</th>
                  <th>Sources</th><th>Video TS</th></tr>
            </thead>
            <tbody>{''.join(rows_html)}</tbody>
          </table>
        </section>
        """

    gps_rows: list[str] = []
    for item in gps_media:
        sightings = item.get("sightings") or []
        src = (
            sightings[0].get("source_url") or sightings[0].get("origin_path") or item["store_path"]
            if sightings
            else item["store_path"]
        )
        gps_rows.append(
            f"<tr><td>#{item['id']}</td>"
            f"<td>{item['gps_lat']:.6f}, {item['gps_lon']:.6f}</td>"
            f"<td>{_esc(item.get('exif_datetime') or '—')}</td>"
            f"<td>{_esc(item.get('camera_model') or '—')}</td>"
            f"<td>{_esc(src[:90])}</td></tr>"
        )

    gps_section = (
        f"""
        <section>
          <h2>EXIF / GPS Forensics ({len(gps_media)})</h2>
          <table>
            <thead>
              <tr><th>Media</th><th>GPS (Lat, Lon)</th><th>Timestamp</th>
                  <th>Camera</th><th>Source</th></tr>
            </thead>
            <tbody>{''.join(gps_rows)}</tbody>
          </table>
        </section>
        """
        if gps_rows
        else "<section><h2>EXIF / GPS Forensics</h2><p class='muted'>No GPS-tagged media indexed.</p></section>"
    )

    wl_section = ""
    if watchlist_hits:
        wl_rows = "".join(
            f"<tr><td>#{h['id']}</td><td><b>{_esc(h.get('target_label', ''))}</b></td>"
            f"<td><span class='badge {'high' if h['match_band'] == 'CONFIRMED' else 'warn'}'>"
            f"{_esc(h['match_band'])}</span></td>"
            f"<td>{float(h['similarity']) * 100:.1f}%</td>"
            f"<td>{_esc(h.get('review_status', 'UNREVIEWED'))}</td>"
            f"<td>{_esc((h.get('source_url') or h.get('media_sha256', '')[:16])[:85])}</td></tr>"
            for h in watchlist_hits[:25]
        )
        wl_section = f"""
        <section style="border:1px solid #f85149;border-radius:8px;padding:14px;background:#1c1214;">
          <h2 style="color:#ff7b72;">Watchlist Alerts ({len(watchlist_hits)})</h2>
          <table>
            <thead><tr><th>Hit</th><th>Watchlist Target</th><th>Band</th><th>Similarity</th><th>Status</th><th>Source</th></tr></thead>
            <tbody>{wl_rows}</tbody>
          </table>
        </section>
        """

    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{_esc(title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0d1117; color: #e6edf3;
            margin: 0; padding: 24px; line-height: 1.45; }}
    h1, h2 {{ color: #58a6ff; margin-top: 0; }}
    .sub {{ color: #8b949e; margin-bottom: 20px; font-size: 0.9rem; }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
             gap: 12px; margin-bottom: 24px; }}
    .kpi {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 12px; }}
    .kpi .num {{ font-size: 1.6rem; font-weight: 700; color: #79c0ff; }}
    .kpi .lbl {{ font-size: 0.8rem; color: #8b949e; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(300px, 1fr)); gap: 16px; }}
    .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 14px; }}
    .card-head {{ display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }}
    .crop-strip {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 10px; }}
    .crop {{ width: 72px; height: 72px; object-fit: cover; border-radius: 6px; border: 1px solid #30363d; }}
    .crop-sm {{ width: 48px; height: 48px; object-fit: cover; border-radius: 4px; }}
    .crop-placeholder {{ width: 72px; height: 72px; display: flex; align-items: center;
                         justify-content: center; background: #21262d; border-radius: 6px; color: #8b949e; }}
    .meta {{ font-size: 0.85rem; color: #c9d1d9; margin-bottom: 4px; }}
    .url-item {{ font-size: 0.78rem; color: #8b949e; word-break: break-all; }}
    .badge {{ display: inline-block; padding: 2px 7px; border-radius: 12px; font-size: 0.72rem; font-weight: 700; }}
    .badge.high {{ background: #238636; color: #fff; }}
    .badge.warn {{ background: #9e6a03; color: #fff; }}
    .badge.neutral {{ background: #30363d; color: #c9d1d9; }}
    table {{ width: 100%; border-collapse: collapse; margin-top: 10px; background: #161b22; }}
    th, td {{ border: 1px solid #30363d; padding: 8px 10px; text-align: left; font-size: 0.85rem; }}
    th {{ background: #21262d; color: #79c0ff; }}
    section {{ margin-bottom: 28px; }}
    .muted {{ color: #8b949e; }}
  </style>
</head>
<body>
  <h1>{_esc(title)}</h1>
  <div class="sub">Generated {_esc(now_str)} · Scope: {_esc(case_name or 'All Cases')} · Offline self-contained report</div>

  <div class="kpis">
    <div class="kpi"><div class="num">{stats['media_total']}</div><div class="lbl">Canonical Media</div></div>
    <div class="kpi"><div class="num">{stats['sightings_total']}</div><div class="lbl">Sightings</div></div>
    <div class="kpi"><div class="num">{stats['faces_total']}</div><div class="lbl">Faces Indexed</div></div>
    <div class="kpi"><div class="num">{stats['recurring_clusters']}</div><div class="lbl">Recurring Clusters</div></div>
    <div class="kpi"><div class="num">{stats['gps_tagged_media']}</div><div class="lbl">GPS-Tagged Media</div></div>
  </div>

  {wl_section}

  {matches_section}

  <section>
    <h2>Face Clusters ({len(clusters)})</h2>
    {'<div class="grid">' + ''.join(cluster_cards) + '</div>' if cluster_cards else '<p class="muted">No face clusters indexed yet.</p>'}
  </section>

  {gps_section}
</body>
</html>
"""

    with open(final_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    chmod_private_file(final_path)
    return final_path


def render_web_hunt_report_html(
    hunt_report: dict[str, Any],
    output_path: str,
    *,
    title: str = "ScannUs Web Face Hunt Report",
) -> str:
    """
    Render a self-contained offline side-by-side HTML audit report comparing
    reference face crops against verified web face/repost discoveries.
    """
    safe_base = re.sub(
        r"[^A-Za-z0-9._-]+", "_", os.path.basename(output_path) or "web_face_hunt.html"
    )
    if not safe_base.lower().endswith(".html"):
        safe_base += ".html"
    parent = os.path.dirname(os.path.abspath(output_path))
    ensure_private_dir(parent)
    final_path = os.path.join(parent, safe_base)

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    matches = hunt_report.get("matches") or []
    notes = hunt_report.get("engine_notes") or []
    handles = hunt_report.get("discovered_handles") or []

    rows_html: list[str] = []
    for m in matches:
        mtype = m.get("match_type", "MATCH")
        if mtype == "EXACT_REPOST":
            badge = '<span class="badge exact">EXACT REPOST</span>'
        elif mtype == "CONFIRMED_FACE":
            badge = '<span class="badge high">CONFIRMED FACE</span>'
        else:
            badge = '<span class="badge warn">CANDIDATE · REVIEW REQUIRED</span>'

        ref_uri = _inline_image_data_uri(m.get("ref_crop_path", ""))
        cand_uri = _inline_image_data_uri(m.get("cand_crop_path", ""))
        ref_img = f'<img class="crop" src="{ref_uri}" alt="reference">' if ref_uri else "—"
        cand_img = f'<img class="crop" src="{cand_uri}" alt="web match">' if cand_uri else "—"
        sim_txt = f"{float(m.get('similarity', 0.0)) * 100:.1f}%" if m.get("similarity") else "—"
        pdq_txt = (
            f"{m['pdq_distance']}/256"
            + (f" ({m['pdq_transform']})" if m.get("pdq_transform") and m["pdq_transform"] != "orig" else "")
            if m.get("pdq_distance") is not None
            else "—"
        )
        handle_txt = f"{m['platform']}/@{m['handle']}" if m.get("handle") else "—"
        page_url = m.get("page_url", "")
        link_html = (
            f'<a href="{_esc(page_url)}" target="_blank" rel="noopener noreferrer">'
            f"{_esc(page_url[:95])}</a>"
            if page_url
            else "—"
        )
        ctx_bits = [b for b in (m.get("published_at"), m.get("caption")) if b]
        if ctx_bits:
            link_html += f'<div class="muted" style="font-size:0.75rem;margin-top:3px">{_esc(" · ".join(ctx_bits)[:140])}</div>'
        rows_html.append(
            f"<tr><td>{ref_img}</td><td>{cand_img}</td><td>{badge}</td>"
            f"<td>{sim_txt}</td><td>{pdq_txt}</td><td>{_esc(m.get('engine', ''))}</td>"
            f"<td>{_esc(handle_txt)}</td><td>{link_html}</td></tr>"
        )

    handles_html = (
        "<ul>"
        + "".join(
            f"<li><b>{_esc(h['platform'])}/@{_esc(h['handle'])}</b> — {_esc(h['url'][:95])}</li>"
            for h in handles
        )
        + "</ul>"
        if handles
        else '<p class="muted">No social handles extracted from verified URLs.</p>'
    )
    notes_html = "".join(f"<span class='chip'>{_esc(n)}</span>" for n in notes)

    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{_esc(title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0d1117; color: #e6edf3;
            margin: 0; padding: 24px; line-height: 1.45; }}
    h1, h2 {{ color: #58a6ff; margin-top: 0; }}
    a {{ color: #79c0ff; word-break: break-all; }}
    .sub {{ color: #8b949e; margin-bottom: 18px; font-size: 0.9rem; }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr));
             gap: 10px; margin-bottom: 20px; }}
    .kpi {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 12px; }}
    .kpi .num {{ font-size: 1.5rem; font-weight: 700; color: #79c0ff; }}
    .kpi .lbl {{ font-size: 0.78rem; color: #8b949e; }}
    .chips {{ display: flex; flex-wrap: wrap; gap: 6px; margin-bottom: 20px; }}
    .chip {{ background: #21262d; border: 1px solid #30363d; border-radius: 14px;
             padding: 3px 10px; font-size: 0.78rem; color: #c9d1d9; }}
    .crop {{ width: 68px; height: 68px; object-fit: cover; border-radius: 6px; border: 1px solid #30363d; }}
    .badge {{ display: inline-block; padding: 3px 8px; border-radius: 12px; font-size: 0.72rem; font-weight: 700; }}
    .badge.exact {{ background: #1f6feb; color: #fff; }}
    .badge.high {{ background: #238636; color: #fff; }}
    .badge.warn {{ background: #9e6a03; color: #fff; }}
    table {{ width: 100%; border-collapse: collapse; background: #161b22; }}
    th, td {{ border: 1px solid #30363d; padding: 8px 10px; text-align: left; font-size: 0.84rem; vertical-align: middle; }}
    th {{ background: #21262d; color: #79c0ff; }}
    section {{ margin-bottom: 26px; }}
    .muted {{ color: #8b949e; }}
  </style>
</head>
<body>
  <h1>{_esc(title)}</h1>
  <div class="sub">Generated {_esc(now_str)} · Target: {_esc(hunt_report.get('target', ''))} · Hint: {_esc(hunt_report.get('hint') or 'none')} · Offline self-contained report</div>

  <div class="kpis">
    <div class="kpi"><div class="num">{hunt_report.get('reference_photos', 0)}</div><div class="lbl">Reference Photos</div></div>
    <div class="kpi"><div class="num">{hunt_report.get('candidates_discovered', 0)}</div><div class="lbl">Web Candidates</div></div>
    <div class="kpi"><div class="num">{hunt_report.get('images_inspected', 0)}</div><div class="lbl">Images Verified</div></div>
    <div class="kpi"><div class="num">{hunt_report.get('discarded_false_positives', 0)}</div><div class="lbl">False Positives Filtered</div></div>
    <div class="kpi"><div class="num">{hunt_report.get('exact_reposts', 0)}</div><div class="lbl">Exact Reposts</div></div>
    <div class="kpi"><div class="num">{hunt_report.get('confirmed_faces', 0)}</div><div class="lbl">Confirmed Faces (HIGH)</div></div>
    <div class="kpi"><div class="num">{hunt_report.get('candidate_faces', 0)}</div><div class="lbl">Review Required</div></div>
  </div>

  <div class="chips">{notes_html}</div>

  <section>
    <h2>Side-by-Side Verified Web Matches ({len(matches)})</h2>
    {'<table><thead><tr><th>Reference</th><th>Web Match</th><th>Verdict</th><th>Face Sim</th><th>PDQ Dist</th><th>Engine</th><th>Handle</th><th>Page URL</th></tr></thead><tbody>' + ''.join(rows_html) + '</tbody></table>' if rows_html else '<p class="muted">No verified biometric or perceptual web matches found.</p>'}
  </section>

  <section>
    <h2>Extracted Social Handles ({len(handles)})</h2>
    {handles_html}
  </section>
</body>
</html>
"""
    with open(final_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    chmod_private_file(final_path)
    return final_path


def _safe_report_path(output_path: str, default_name: str) -> str:
    safe_base = re.sub(r"[^A-Za-z0-9._-]+", "_", os.path.basename(output_path) or default_name)
    if not safe_base.lower().endswith(".html"):
        safe_base += ".html"
    parent = os.path.dirname(os.path.abspath(output_path))
    ensure_private_dir(parent)
    return os.path.join(parent, safe_base)


def render_associates_report_html(
    report: dict[str, Any],
    output_path: str,
    *,
    title: str = "ScannUs Sociometric Associates Report",
) -> str:
    """
    Render a self-contained offline HTML report detailing logical-event
    physical co-appearances vs multi-panel collage mentions.
    """
    final_path = _safe_report_path(output_path, "vision_associates.html")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    def _render_cards(items: list[dict[str, Any]], badge_cls: str, badge_txt: str) -> str:
        if not items:
            return '<p class="muted">None detected.</p>'
        cards: list[str] = []
        for a in items:
            crop_uri = _inline_image_data_uri(a.get("representative_crop", ""))
            crop_html = f'<img class="crop" src="{crop_uri}" alt="associate">' if crop_uri else '<div class="crop-ph">?</div>'
            scenes_html = "".join(
                f'<img class="scene" src="{uri}" alt="shared scene">'
                for sp in (a.get("scene_paths") or [])[:3]
                if (uri := _inline_image_data_uri(sp))
            )
            handles = ", ".join(f"@{h}" for h in (a.get("handles") or [])) or "—"
            dates = ", ".join(a.get("exif_dates") or []) or "—"
            gps = ", ".join(f"{lat:.4f},{lon:.4f}" for lat, lon in (a.get("gps_points") or [])) or "—"
            cards.append(
                f"""
                <div class="card">
                  <div class="head">{crop_html}
                    <div>
                      <div class="name">{_esc(a.get('associate_label', ''))}</div>
                      <span class="badge {badge_cls}">{badge_txt}</span>
                      <span class="score">{float(a.get('score', 0.0)) * 100:.1f}%</span>
                    </div>
                  </div>
                  <div class="meta"><b>Physical events:</b> {a.get('physical_events', 0)} · <b>Collages:</b> {a.get('collage_events', 0)} · <b>Media:</b> {a.get('shared_media_count', 0)}</div>
                  <div class="meta"><b>Handles:</b> {_esc(handles)}</div>
                  <div class="meta"><b>EXIF dates:</b> {_esc(dates)} · <b>GPS:</b> {_esc(gps)}</div>
                  <div class="scenes">{scenes_html}</div>
                </div>
                """
            )
        return '<div class="grid">' + "".join(cards) + "</div>"

    phys = report.get("associates") or []
    coll = report.get("collage_associates") or []
    target_uri = _inline_image_data_uri(report.get("target_crop", ""))
    target_img = f'<img class="crop" src="{target_uri}" alt="target">' if target_uri else ""

    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{_esc(title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0d1117; color: #e6edf3; margin: 0; padding: 24px; }}
    h1, h2 {{ color: #58a6ff; margin-top: 0; }}
    .sub {{ color: #8b949e; margin-bottom: 18px; font-size: 0.9rem; display: flex; align-items: center; gap: 12px; }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 22px; }}
    .kpi {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 12px; }}
    .kpi .num {{ font-size: 1.5rem; font-weight: 700; color: #79c0ff; }}
    .kpi .lbl {{ font-size: 0.78rem; color: #8b949e; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(310px, 1fr)); gap: 14px; }}
    .card {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 14px; }}
    .head {{ display: flex; gap: 12px; align-items: center; margin-bottom: 10px; }}
    .name {{ font-weight: 700; font-size: 1.02rem; margin-bottom: 4px; }}
    .score {{ font-weight: 700; color: #79c0ff; margin-left: 6px; }}
    .crop {{ width: 64px; height: 64px; object-fit: cover; border-radius: 8px; border: 1px solid #30363d; }}
    .crop-ph {{ width: 64px; height: 64px; display: flex; align-items: center; justify-content: center; background: #21262d; border-radius: 8px; }}
    .scenes {{ display: flex; gap: 6px; margin-top: 8px; flex-wrap: wrap; }}
    .scene {{ width: 78px; height: 54px; object-fit: cover; border-radius: 4px; border: 1px solid #30363d; }}
    .meta {{ font-size: 0.82rem; color: #c9d1d9; margin-bottom: 4px; }}
    .badge {{ display: inline-block; padding: 2px 8px; border-radius: 12px; font-size: 0.7rem; font-weight: 700; }}
    .badge.phys {{ background: #238636; color: #fff; }}
    .badge.coll {{ background: #9e6a03; color: #fff; }}
    section {{ margin-bottom: 26px; }}
    .muted {{ color: #8b949e; }}
  </style>
</head>
<body>
  <h1>{_esc(title)}</h1>
  <div class="sub">{target_img}<div>Generated {_esc(now_str)} · Target: <b>{_esc(report.get('target_label', ''))}</b> · Scope: {_esc(report.get('case_name') or 'All Cases')}</div></div>
  <div class="kpis">
    <div class="kpi"><div class="num">{report.get('target_media_count', 0)}</div><div class="lbl">Target Media</div></div>
    <div class="kpi"><div class="num">{report.get('logical_events_count', 0)}</div><div class="lbl">Logical Events</div></div>
    <div class="kpi"><div class="num">{len(phys)}</div><div class="lbl">Physical Associates</div></div>
    <div class="kpi"><div class="num">{len(coll)}</div><div class="lbl">Collage Co-mentions</div></div>
  </div>
  <section>
    <h2>Physical Co-Appearances ({len(phys)})</h2>
    {_render_cards(phys, 'phys', 'PHYSICAL CO-OCCURRENCE')}
  </section>
  <section>
    <h2>Multi-Panel Collage Co-Mentions ({len(coll)})</h2>
    {_render_cards(coll, 'coll', 'COLLAGE CO-OCCURRENCE')}
  </section>
</body>
</html>
"""
    with open(final_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    chmod_private_file(final_path)
    return final_path


def render_face_comparison_html(
    report: dict[str, Any],
    output_path: str,
    *,
    title: str = "ScannUs 1:1 Forensic Visual Comparison",
) -> str:
    """
    Render a self-contained offline 1:1 HTML report with side-by-side
    bounding-box overlays, pairwise ArcFace matrix, PDQ Dihedral distance,
    and optional sequential CLIP score.
    """
    final_path = _safe_report_path(output_path, "vision_compare.html")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    rows: list[str] = []
    for p in report.get("pairs") or []:
        bcls = "high" if p["confidence"] == "high" else ("warn" if p["confidence"] == "medium" else "low")
        rows.append(
            f"<tr><td><img class='crop' src='{p['crop_a_uri']}' alt='A'> {_esc(p['face_a'])}</td>"
            f"<td><img class='crop' src='{p['crop_b_uri']}' alt='B'> {_esc(p['face_b'])}</td>"
            f"<td><b>{float(p['similarity']) * 100:.1f}%</b></td>"
            f"<td><span class='badge {bcls}'>{_esc(p['verdict'])}</span></td></tr>"
        )

    pdq_s = (
        f"{report['pdq_distance']}/256 ({report.get('pdq_transform', 'orig')})"
        if report.get("pdq_distance") is not None
        else "—"
    )
    clip_s = (
        f"{float(report['clip_similarity']) * 100:.1f}% ({report.get('clip_verdict', '')})"
        if report.get("clip_similarity") is not None
        else "—"
    )

    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{_esc(title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0d1117; color: #e6edf3; margin: 0; padding: 24px; }}
    h1, h2 {{ color: #58a6ff; margin-top: 0; }}
    .sub {{ color: #8b949e; margin-bottom: 18px; font-size: 0.9rem; }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(160px, 1fr)); gap: 10px; margin-bottom: 20px; }}
    .kpi {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 12px; }}
    .kpi .num {{ font-size: 1.25rem; font-weight: 700; color: #79c0ff; }}
    .kpi .lbl {{ font-size: 0.78rem; color: #8b949e; }}
    .side {{ display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 24px; }}
    .panel {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 12px; }}
    .panel img.full {{ width: 100%; max-height: 460px; object-fit: contain; border-radius: 6px; }}
    .crop {{ width: 54px; height: 54px; object-fit: cover; border-radius: 6px; vertical-align: middle; margin-right: 8px; }}
    .badge {{ display: inline-block; padding: 3px 8px; border-radius: 12px; font-size: 0.72rem; font-weight: 700; }}
    .badge.high {{ background: #238636; color: #fff; }}
    .badge.warn {{ background: #9e6a03; color: #fff; }}
    .badge.low {{ background: #30363d; color: #c9d1d9; }}
    table {{ width: 100%; border-collapse: collapse; background: #161b22; }}
    th, td {{ border: 1px solid #30363d; padding: 8px 10px; text-align: left; font-size: 0.85rem; }}
    th {{ background: #21262d; color: #79c0ff; }}
    .muted {{ color: #8b949e; }}
  </style>
</head>
<body>
  <h1>{_esc(title)}</h1>
  <div class="sub">Generated {_esc(now_str)} · Overall Verdict: <b>{_esc(report.get('overall_verdict', ''))}</b></div>
  <div class="kpis">
    <div class="kpi"><div class="num">{_esc(report.get('overall_verdict', ''))}</div><div class="lbl">Verdict</div></div>
    <div class="kpi"><div class="num">{'YES' if report.get('exact_sha256') else 'NO'}</div><div class="lbl">Exact SHA-256</div></div>
    <div class="kpi"><div class="num">{_esc(pdq_s)}</div><div class="lbl">PDQ Dihedral D4</div></div>
    <div class="kpi"><div class="num">{report.get('faces_a_count', 0)} × {report.get('faces_b_count', 0)}</div><div class="lbl">Faces Detected (A × B)</div></div>
    <div class="kpi"><div class="num">{_esc(clip_s)}</div><div class="lbl">CLIP Fallback (0-face)</div></div>
  </div>
  <div class="side">
    <div class="panel"><h3>Image A · {_esc(os.path.basename(report.get('target_a', '')))}</h3><img class="full" src="{report.get('annotated_a_uri', '')}" alt="Image A"></div>
    <div class="panel"><h3>Image B · {_esc(os.path.basename(report.get('target_b', '')))}</h3><img class="full" src="{report.get('annotated_b_uri', '')}" alt="Image B"></div>
  </div>
  <section>
    <h2>Pairwise Face Biometric Matrix ({len(rows)})</h2>
    {'<table><thead><tr><th>Face A</th><th>Face B</th><th>ArcFace Similarity</th><th>Verdict</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table>' if rows else '<p class="muted">No face pairs available (see PDQ Dihedral / CLIP metrics above).</p>'}
  </section>
</body>
</html>
"""
    with open(final_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    chmod_private_file(final_path)
    return final_path


def render_dupes_report_html(
    report: dict[str, Any],
    output_path: str,
    *,
    title: str = "ScannUs Perceptual Near-Duplicates Report",
) -> str:
    """
    Render a self-contained offline non-destructive forensic HTML report of
    medoid-guarded PDQ near-duplicate & mirror/rotated repost clusters.
    """
    final_path = _safe_report_path(output_path, "vision_dupes.html")
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    groups = report.get("groups") or []
    sections: list[str] = []
    for g in groups:
        m_rows: list[str] = []
        for m in g.get("members") or []:
            thumb_uri = _inline_image_data_uri(m.get("store_path", ""))
            thumb = f'<img class="crop" src="{thumb_uri}" alt="media">' if thumb_uri else "—"
            role = (
                '<span class="badge high">CANONICAL</span>'
                if m.get("is_canonical")
                else f'<span class="badge exact">{_esc(m.get("transform", "orig").upper())}</span>'
            )
            handles = ", ".join(f"@{h}" for h in (m.get("handles") or [])) or "—"
            srcs = ", ".join((m.get("sources") or [])[:2]) or os.path.basename(m.get("store_path", ""))
            m_rows.append(
                f"<tr><td>{thumb}</td><td>#{m['media_id']} {role}</td>"
                f"<td>{m['width']}×{m['height']}</td>"
                f"<td>{m['distance']}/256 ({float(m['similarity']) * 100:.1f}%)</td>"
                f"<td>{_esc(handles)}</td><td>{_esc(srcs[:85])}</td></tr>"
            )
        sections.append(
            f"""
            <section>
              <h2>Duplicate Group #{g['group_id']} ({g['member_count']} files)</h2>
              <table>
                <thead><tr><th>Preview</th><th>Media</th><th>Resolution</th><th>PDQ Dist</th><th>Handles</th><th>Sources</th></tr></thead>
                <tbody>{''.join(m_rows)}</tbody>
              </table>
            </section>
            """
        )

    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>{_esc(title)}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0d1117; color: #e6edf3; margin: 0; padding: 24px; }}
    h1, h2 {{ color: #58a6ff; margin-top: 0; }}
    .sub {{ color: #8b949e; margin-bottom: 18px; font-size: 0.9rem; }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; margin-bottom: 20px; }}
    .kpi {{ background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 12px; }}
    .kpi .num {{ font-size: 1.4rem; font-weight: 700; color: #79c0ff; }}
    .kpi .lbl {{ font-size: 0.78rem; color: #8b949e; }}
    .crop {{ width: 64px; height: 64px; object-fit: cover; border-radius: 6px; border: 1px solid #30363d; }}
    .badge {{ display: inline-block; padding: 2px 7px; border-radius: 10px; font-size: 0.7rem; font-weight: 700; }}
    .badge.high {{ background: #238636; color: #fff; }}
    .badge.exact {{ background: #1f6feb; color: #fff; }}
    table {{ width: 100%; border-collapse: collapse; background: #161b22; margin-bottom: 20px; }}
    th, td {{ border: 1px solid #30363d; padding: 8px 10px; text-align: left; font-size: 0.84rem; vertical-align: middle; }}
    th {{ background: #21262d; color: #79c0ff; }}
    .muted {{ color: #8b949e; }}
  </style>
</head>
<body>
  <h1>{_esc(title)}</h1>
  <div class="sub">Generated {_esc(now_str)} · Threshold: {_esc(report.get('threshold_spec', '90%'))} ({report.get('threshold_bits', 25)}b) · Dihedral D4: {'ON' if report.get('dihedral') else 'OFF'} · Non-destructive forensic report</div>
  <div class="kpis">
    <div class="kpi"><div class="num">{report.get('media_evaluated', 0)}</div><div class="lbl">Media Evaluated</div></div>
    <div class="kpi"><div class="num">{report.get('groups_count', 0)}</div><div class="lbl">Duplicate Groups</div></div>
    <div class="kpi"><div class="num">{report.get('duplicates_total', 0)}</div><div class="lbl">Near-Duplicate Copies</div></div>
    <div class="kpi"><div class="num">{len(report.get('handle_pairs') or [])}</div><div class="lbl">Cross-Handle Links</div></div>
  </div>
  {''.join(sections) if sections else '<p class="muted">No perceptual near-duplicates found at this threshold.</p>'}
</body>
</html>
"""
    with open(final_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    chmod_private_file(final_path)
    return final_path
