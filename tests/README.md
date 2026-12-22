# Tests

Fast, network-free unit and integration tests covering ScannUs's core logic —
PII/secret extractors, checksum validators, SQLite cache and cases, outbound
SSRF guards, AI providers and planner dispatch, scripted TUI menus, Identity
Graph correlation, local-first Visual Intelligence, and results exporters. No
API keys, no live sites, no Selenium browsers required.

## Running

From the repository root, install the runtime dependencies plus the `dev` extra
(and optionally `vision` to run all Visual Intelligence tests with full binary
dependencies), then run the suite:

```bash
pip install -e ".[dev,vision]"
pytest
```

Run with coverage (enforced at `>= 93%` in `pyproject.toml`):

```bash
pytest -q --cov
```

`pyproject.toml` sets `pythonpath = ["."]` (under `[tool.pytest.ini_options]`),
so tests import `analysis`, `cli`, `core`, `search`, and `utils` directly.

Run a single module or test:

```bash
pytest tests/test_pii_extraction.py
pytest tests/test_cache.py::TestExpiry -q
```

## Layout

### Core, Security & CLI

| File | Covers |
|---|---|
| `test_cache.py` | `SQLiteCache` round-trip, namespace isolation, TTL expiry, purge, clear, stats, disable switch, and key building |
| `test_case_prompts.py` | Saving, loading, and deleting cases through interactive prompts on a real SQLite database |
| `test_env_file.py` | Keyless commands running without `.env`, and `.env` setup wizard behaviour |
| `test_evidence.py` | Evidence provenance, saved case persistence, hub restoration, and schema upgrades |
| `test_exit_codes.py` | CLI exit codes across commands and `--recon --json` output |
| `test_feedback_fixes.py` | Edge-case coverage for `-i` TUI launch, `--list-cases`/`--delete-case`, hub clearing, chunk boundaries, HTML escaping, CSV formula neutralization, media downloads, and lazy startup imports |
| `test_imports.py` | Backward-compatible `core.ai_agent` facade exports and `TOOL_CATALOG`/`TOOL_DISPATCH` parity |
| `test_logging_setup.py` | `setup_logging` file/console handlers, `--debug` verbosity, namespacing, and reconfiguration |
| `test_main_routes.py` | Command-line routes of `main.main()` beyond exit-code smoke tests |
| `test_menu_guard.py` | Crash and `KeyboardInterrupt` isolation returning to menus with Findings Hub and case intact |
| `test_menus_hub.py` | Findings Hub pivot loop driven through a scripted terminal |
| `test_menus_main.py` | Main TUI menu and tool runners driven through a scripted terminal |
| `test_menus_results.py` | Paginated results browser and per-URL analysis menu via scripted terminal |
| `test_net_safety.py` | Outbound URL safety (SSRF/scheme guards, `--allow-private`) and bounded HTTP streaming |
| `test_private_files.py` | Setup wizard key preservation and owner-only permissions (`0o700`/`0o600`) on `.env` and `outputs/` |
| `test_remaining_paths.py` | CLI helper actions, custom Rich help rendering, and residual branch coverage |
| `test_review_regressions.py` | Download filename collision, interrupted transfer cleanup, and streaming safety |
| `test_ui_prompts.py` | `cli.ui` interactive prompts in both `questionary` and plain-stdin modes |

### AI Providers, Planner & Prompt Safety

| File | Covers |
|---|---|
| `test_gemini_provider.py` | Gemini model resolution (`GEMINI_MODEL`, default, explicit override) and menu label |
| `test_investigation.py` | ReAct investigation loop with a scripted model: step visibility, limits, failures, untrusted content, redaction, reports, and saved cases |
| `test_page_analysis.py` | `analysis.web_analyzer` text extraction, AI summaries, and entity-graph parsing |
| `test_page_prompts.py` | Untrusted page text framed as data in summary/analysis/graph prompts with sensitive values withheld |
| `test_planner_dispatch.py` | Every planner tool dispatcher: argument validation, failure paths, and result digests |
| `test_provider_errors.py` | `ProviderError` raising across all providers, including mid-stream interruptions |
| `test_redaction.py` | Sensitive values (cards, IBANs, national IDs, secrets) replaced with `[withheld: …]` before reaching AI providers |

### Search, Enumeration, OSINT & Extraction

| File | Covers |
|---|---|
| `test_advanced_osint_paths.py` | `analysis.advanced_osint` with stand-ins for Playwright, Selenium, and Wayback endpoints |
| `test_api_engines.py` | Tavily and Exa request formatting, pagination, `site:` domain filters, credit limits, and fallback selection |
| `test_domain_osint.py` | Target normalisation, WHOIS/DNS/crt.sh caching and retries, TLS parsing, security headers, Shodan, and `domain_recon` |
| `test_domain_osint_paths.py` | `analysis.domain_osint` branch paths with stand-ins for `dnspython`, `aiohttp`, and sockets |
| `test_duckduckgo.py` | Anti-bot captcha detection, empty-result cache bypass, partial pagination, and CLI/planner error propagation |
| `test_email_enum.py` | In-process Holehe execution, unchecked-service accounting, zero-response failure handling, and caching |
| `test_extractor_precision.py` | Precision against lookalike numbers, confidence scoring, and evidence records |
| `test_hibp_and_phone.py` | HIBP k-anonymity SHA-1 prefix isolation, caching, offline `phone_osint`, and `core.unified` converters |
| `test_hibp_paths.py` | `analysis.hibp` response parsing, error handling, and terminal renderers |
| `test_identity_graph.py` | `analysis.profile_extractor`, weighted Noisy-OR `IdentityGraph` scoring, handle-change detection, and cross-case persistence |
| `test_lookup_backends.py` | `search.username_enum` backend selection (`auto`/`sherlock`/`maigret`), failure handling, and reporting |
| `test_pii_extraction.py` | Emails (including obfuscation), phones, IBAN, cards, CUIT/DNI/RFC/SSN/CPF/SIN, Colombian CC/TI/CE & NIT, IPv4/IPv6/MAC, and `extract_information` |
| `test_presidio_loading.py` | Lazy Presidio initialisation and graceful fallback when spaCy models are absent |
| `test_search_engines.py` | Engine selection, DuckDuckGo-to-Brave fallback, Brave pagination limits, and shared dork prompts |
| `test_search_exports.py` | End-to-end `main()` exports and downloads in standard and `--deep` modes |
| `test_secret_extraction.py` | AWS/GitHub/GitLab/Slack/Stripe/Google/Telegram tokens, PEM keys, JWT headers, and BTC/ETH checksums |
| `test_smart_search_local.py` | `search.smart_search` helper paths outside page extractors (Presidio fallback, formatting, helpers) |
| `test_tech_scanner.py` | Lazy Wappalyzer loading, offline HTTP stack detection, WebTech parsing, and backend fallback |
| `test_throttle_and_wayback.py` | `TokenBucket`, sync/async retry and `Retry-After`, reverse-image engines, and Wayback CDX/snapshot/diff |
| `test_tool_output_contracts.py` | Contract tests parsing real report formats generated offline by installed Sherlock, Maigret, and Holehe code |
| `test_username_enum.py` | Control-handle false-positive filtering across menus, reports, planner, and Findings Hub |

### Media, Files & Exports

| File | Covers |
|---|---|
| `test_file_download.py` | PDF metadata extraction, including corrupt files |
| `test_file_metadata.py` | `utils.file_download` streaming without overwrites and Office/image metadata extraction |
| `test_media_downloader_paths.py` | `utils.media_downloader` MIME mapping, HTML/Selenium extraction, ZIP packaging, and content store |
| `test_media_retry.py` | Retryable vs permanent HTTP failure classification during media downloads |
| `test_results_parse.py` | JSON/CSV/HTML/Excel exporters, extracted deep-search records, and untrusted field escaping |

### Local-First Visual Intelligence & Web Facial Discovery

| File | Covers |
|---|---|
| `test_vision_core.py` | `VisionConfig`, content-addressed storage, EXIF/GPS forensics, `PDQ` & `MIH256`, keyframe helpers, and model SHA-256 verification |
| `test_vision_pipeline.py` | `VisionStore` (`sqlite-vec`), centroid-guarded face clustering, worker pipelines, offline HTML reports, and cross-case visual matching |
| `test_vision_integrations.py` | CLI flags, TUI submenu wiring, `--media-scrape --index-vision`, `IdentityGraph` visual signals, and AI planner visual tools |
| `test_vision_web_search.py` | Web facial discovery (SerpApi Lens, Yandex CBIR, Bing, TinEye, contextual search), CSS `background-image` & HTML context extraction, and multi-layer local verification |
| `test_vision_sociometrics_compare.py` | Logical-event sociometric co-occurrence, collage separation, crowd attenuation, `IdentityGraph` enrichment, and 1:1 forensic comparison |
| `test_vision_crawler_watchlist.py` | Bounded domain/RSS crawler (`robots.txt`, XXE-safe XML, 14-day `no-face` cache), persistent Watchlist targets/alerts, and cluster curation (`label`/`merge`/`exclude`) |
| `test_vision_dupes_dihedral.py` | `PDQ` Dihedral D4 hashing, medoid anti-chaining near-duplicate clustering, `--vision-prune`, and `--vision-merge` |

## Notes

- Checksum tests use canonical real-world vectors (the `GB82WEST...` IBAN, the
  Visa `4111...` card, the Bitcoin genesis address, and the EIP-55 reference
  Ethereum address) so they assert *correct* behaviour rather than snapshots.
- TTL expiry is tested by monkeypatching `core.cache.time.time`, so the suite
  never sleeps.
- Exporter and vision tests redirect outputs to `tmp_path`; nothing is written
  outside the sandbox.
