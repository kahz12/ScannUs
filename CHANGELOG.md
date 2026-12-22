# Changelog

Notable changes to ScannUs. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- **Explainable Identity Graph (`--identity-graph`):** pure-Python weighted
  Noisy-OR correlation engine for alias discovery and handle-change detection
  combining HTTP redirects, `rel="canonical"`/`rel="me"`/`sameAs` links,
  shared selectors, Wayback Machine historical hub link swaps, avatar exact and
  perceptual/biometric fingerprints, SERP rename dorks, sociometric visual
  co-occurrence, optional LLM free-text hints (`--ai`), cross-case overlap
  pivots (`--cross-cases`), configurable pivot depth (`--max-pivots`),
  interactive Pyvis HTML visualization, and the `identity_graph` AI planner
  tool.
- **Local-First Visual Intelligence (`pip install -e ".[vision]"`):**
  - Tiered local cascade (`SHA-256` content-addressed store under
    `outputs/media/store/` → EXIF/GPS forensics → 256-bit `PDQ` perceptual
    hashing with Multi-Index Hashing `MIH256` → `ONNX` SCRFD + ArcFace
    `fast`/`high_precision` face biometrics & agglomerative clustering →
    `FastEmbed` `CLIP` semantic text/image search → `ffmpeg` scene-change video
    keyframe sampling) persisted in SQLite + `sqlite-vec`
    (`outputs/vision/vision.db`).
  - Subprocess worker isolation (`spawn`) for sequential Tier 3A/3B draining
    with CPU thread and niceness throttling, SHA-256 model integrity checking
    (`--vision-pull-models`), `--media-scrape --index-vision`, cross-case
    visual duplicate/face matching, and self-contained offline HTML reports
    (`--vision-report`).
- **Web Facial Discovery (`--vision-web-search`):** discovers public web
  appearances for a local photo, folder, public URL, or `cluster:<id>` across
  SerpApi Google Lens (`SERPAPI_API_KEY`), Yandex CBIR (including Sites-tab
  expansion and SmartCaptcha cooldown), Bing Visual Search, TinEye, and
  contextual image discovery via Tavily/Exa/Brave/DuckDuckGo (`--vision-hint`).
  Extracts HTML forensic context (`alt`, `<figcaption>`, `published_at`, and
  inline/embedded CSS `background-image: url(...)`) and verifies every
  candidate locally using multi-layer anti-evasion (`PDQ` Dihedral D4, ArcFace
  flip-augmentation, and sequential 0-face `CLIP` fallback).
- **Sociometric Co-Occurrence & 1:1 Forensic Comparison:**
  - `--vision-associates`: logical-event co-occurrence ranking that separates
    multi-panel collages (`COLLAGE_COOCCURRENCE`), attenuates dense crowds
    (6+ faces), and enriches `IdentityGraph` with `visual_cooccurrence` edges.
  - `--vision-compare IMG_A IMG_B`: direct 1:1 comparison combining `SHA-256`,
    `PDQ` Dihedral D4, pairwise ArcFace matrices with flip-augmentation,
    bounding-box overlays, and sequential 0-face `CLIP` fallback.
- **Bounded Domain & RSS/Atom Visual Crawler (`--vision-crawl-domain`,
  `--vision-crawl-rss`):** root-domain BFS respecting `robots.txt` (`Sitemap:`,
  `Disallow`, `Crawl-delay`, opt-out via `--ignore-robots`), XXE-safe XML
  sitemap and RSS/Atom feed parsing, 14-day `no-face` image URL cache (reusing
  stored embeddings for face-bearing URLs), `--vision-target`,
  `--vision-max-depth`, `--vision-max-pages`, and `--include-subdomains`.
- **Persistent Biometric Watchlist & Cluster Curation:**
  - `--vision-watch-add`, `--vision-watch-label`, `--vision-watch-list`,
    `--vision-watch-remove`, `--vision-watch-review`: standalone
    `watchlist_targets` / `watchlist_hits` tables preserved across cluster
    rebuilds, automatic alert evaluation during background workers, crawlers,
    and web hunts, `confirm`/`dismiss` triage suppressing repeat hits, and a
    Watchlist alert banner in offline HTML reports.
  - `--vision-cluster-label`, `--vision-cluster-merge`,
    `--vision-cluster-exclude`: persistent alias assignment, manual cluster
    merging, and persistent `CANNOT_LINK` exclusion constraints.
- **Perceptual Near-Duplicates & Index Maintenance:**
  - `--vision-dupes` (`--pdq-threshold 90%|25b`, `--no-dihedral`):
    non-destructive `PDQ` + Dihedral D4 near-duplicate clustering using medoid
    anti-chaining over `MIH256` and incremental `new × all` repost lookup.
  - `--vision-prune`: removes orphaned `vision.db` rows while preserving pinned
    Watchlist targets.
  - `--vision-merge OTHER_VISION_DB`: merges external `vision.db` indexes in
    read-only mode with same-filesystem hardlinking (`0o600` atomic copy
    fallback) and zero re-inference.
- **AI Query Planner Tools:** exposed `identity_graph`, `vision_search_text`,
  `vision_case_summary`, `vision_web_face_search`, and
  `vision_crawl_domain_faces` (29 whitelisted tools total), returning only
  redacted metadata digests to the LLM.
- **Outbound Fetch Hardening (`core/net_safety.py`, `--allow-private`):**
  SSRF and scheme protection blocking private, loopback, and link-local
  destinations by default alongside bounded streaming reads.
- **Setup Wizard:** added `SERPAPI_API_KEY` prompt for Google Lens reverse
  image search.

### Changed

- Consolidated pinned runtime dependencies directly into `pyproject.toml`
  (`[project].dependencies`, PEP 621) as the single dependency manifest.
- Decoupled AI provider implementations (`core/providers.py`) and tool
  dispatchers (`core/planner.py`) behind the `core/ai_agent.py` facade.
- Added persistent SQLite caching for username enumeration results and `MIH256`
  index acceleration for cross-case visual matching.
- Extended Reverse Image Search (`search/reverse_image_engines.py`) with local
  file upload support, SerpApi Google Lens integration, and Yandex SmartCaptcha
  cooldown tracking.

### Fixed

- Custom Rich CLI help renderer (`cli/parser.py`) now formats tuple `metavar`
  definitions cleanly for multi-argument options such as `--vision-compare`,
  `--vision-watch-review`, `--vision-cluster-label`, and
  `--vision-cluster-merge`.
- Corrected horizontal-flip `PDQ` Dihedral D4 hashing on even-width images by
  computing mirrored transforms directly over `np.fliplr`.
- Escaped Rich markup syntax in filenames printed during Visual Intelligence
  CLI summaries.

### Removed

- `requirements.txt` (runtime dependencies now live directly in `pyproject.toml`;
  install with `pip install -e .` or `pip install -e ".[vision]"`).

## 0.2.0 - 2026-11-20

This entry covers the work from late October 2026 onwards. Earlier changes since
0.1.0 are in the git history.

### Added

- **Search engines:** Tavily and Exa next to DuckDuckGo and Brave. When DuckDuckGo
  blocks a search, the first engine with a key takes over. An engine that rejects
  its key or has no credit left is left out for the rest of the session, and the
  AI planner is offered only the engines that can search.
- **AI planner:**
  - evidence tracking and a step-by-step loop in which each tool call sees the
    results of the earlier ones;
  - `OR` in a query runs each alternative as its own search (up to 3), so engines
    without an `OR` operator still cover them;
  - a search that reuses most words of an earlier successful one is skipped;
  - the report lists every domain, email address, phone number and @handle that
    no step result supports;
  - when the model declines a step or does not answer, the TUI offers the other
    configured providers, saying whether the goal would leave the machine.
- **Cases:** `--list-cases`, `--delete-case` and a "Delete Saved Case" menu entry.
- **Setup wizard:** Shodan key; keys already saved are kept.
- **Ollama:** a model that has been pulled is used when the configured one has not.
- **Tests:** contract tests that run the installed Sherlock, Maigret and Holehe
  code offline, and a scripted terminal for the interactive menus. Coverage is
  97 % and the Python 3.14 CI job reports it in the job summary.
- **CI:** a non-blocking Python 3.15 job. It cannot install the dependencies yet:
  presidio-analyzer, sherlock-project and google-genai cap numpy, pandas and
  websockets below the first releases with 3.15 wheels.

### Changed

- **Holehe** runs in-process. Its command line, which upgrades itself with pip on
  every launch, never starts, so the pinned version stays in place. Requests get a
  numeric 10-second timeout, a service that answers twice keeps its most definite
  answer, and a service that does not answer counts as unchecked.
- **Technology scan** uses the maintained `wappalyzer` package instead of
  `python-Wappalyzer` (last released in 2020). Its browser scan finds far more,
  for example 9 technologies on mozilla.org where the old package found 2. Without
  a browser it drops to an HTTP scan. The package does not verify certificates,
  so ScannUs checks the certificate first and warns when it fails.
- **AI providers** raise `ProviderError` instead of returning failure text, also
  when a stream breaks partway, so a partial reply is never taken for an answer.
  Planner and report rules go in the system prompt.
- **TUI:** a tool that crashes, or Ctrl+C, returns to the menu with the Findings
  Hub and the case intact; the traceback goes to `outputs/logs/scannus.log`.
- **Maigret 0.6** reports are read, where each site's status is an object.
- **Exit codes** report failed domain lookups and media scrapes.
- **Media downloads** retry in the async path, never overwrite a file with the
  same name, and stop at once on a permanent HTTP failure.
- **Exports** neutralise spreadsheet formulas in CSV cells and accept a folder in
  the output path.
- Sherlock and Maigret are found next to the virtual environment's interpreter, so
  the environment does not need to be activated.
- The startup screen shows the version from `pyproject.toml` and the configured
  AI providers.
- A deprecated API used from ScannUs's own packages fails the test suite.

### Removed

- The Google Search engine.
- The unused breach catalog.
- The `setuptools<82` pin, which only `python-Wappalyzer` needed.

## 0.1.0 - 2026-02-17

First public version.
