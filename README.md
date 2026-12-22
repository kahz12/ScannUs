<div align="center">

```
 ____                        _   _
/ ___|  ___ __ _ _ __  _ __ | | | |___
\___ \ / __/ _` | '_ \| '_ \| | | / __|
 ___) | (_| (_| | | | | | | | |_| \__ \
|____/ \___\__,_|_| |_|_| |_|\___/|___/
```

**Advanced OSINT & Web Intelligence Framework**

[![Python](https://img.shields.io/badge/Python-3.11%2B-blue?style=flat-square&logo=python)](https://python.org)
[![License](https://img.shields.io/badge/License-MIT-green?style=flat-square)](LICENSE)
[![Status](https://img.shields.io/badge/Status-Active-brightgreen?style=flat-square)]()
[![Platforms](https://img.shields.io/badge/Platforms-Linux%20%7C%20macOS%20%7C%20Windows%20%7C%20Termux-orange?style=flat-square)]()

📖 **User Guide:** [English](docs/USER_GUIDE_EN.md) · [Español](docs/USER_GUIDE_ES.md)

</div>

---

## Overview

**ScannUs** turns a raw lead — an email, a handle, a domain, or a photograph — into a structured, reproducible investigation. Multi-engine search, AI-assisted planning, explainable identity graphs, local-first visual intelligence & web facial discovery, breach intelligence, domain recon, deep PII extraction, and evidence collection, all behind a single interactive terminal.

### Highlights

| Capability | What you get |
|---|---|
| **Multi-engine search** | DuckDuckGo · Brave · Tavily · Exa, with automatic fallback — persistent SQLite cache |
| **Four AI providers** | Gemini · GPT-4o · Claude Sonnet 4.6 · local Ollama — token-streamed |
| **AI Query Planner** | Step-by-step investigations that build on each result, with a sourced final report, using 29 whitelisted tools |
| **Privacy toward the AI** | Card numbers, bank accounts, national IDs and leaked secrets in the formats ScannUs recognises reach the AI provider only as counts or `[withheld: …]`; visual tools emit redacted metadata digests only (no raw images or biometric vectors); page text is sent as data, and pages that try to instruct the AI are named in the report |
| **Evidence & outbound safety** | Every finding keeps its source, tool, date, content hash and confidence, saved with the case; outbound fetches block private/loopback/link-local addresses by default (`--allow-private` opt-in) |
| **Identity Graph** | Weighted Noisy-OR username correlation & handle-change detection (HTTP redirects · `rel="me"`/`sameAs` · Wayback link swaps · avatar/biometric/PDQ matches · sociometric co-occurrence · cross-case pivots · Pyvis HTML graph) |
| **Visual Intelligence (local-first)** | Content-addressed `SHA-256` store · EXIF/GPS forensics · 256-bit `PDQ` Dihedral D4 & `MIH256` · `ONNX` SCRFD/ArcFace biometrics & clustering · `CLIP` semantic text/image search · `ffmpeg` video keyframes · 1:1 forensic compare · sociometric associates · persistent Watchlist & cluster curation · perceptual near-duplicates & DB prune/merge · offline HTML reports |
| **Web Facial Discovery** | Multi-source image hunting (SerpApi Google Lens · Yandex CBIR · Bing · TinEye · Tavily/Exa/Brave/DDG) & bounded domain/RSS visual crawler — every candidate verified locally via `PDQ` Dihedral D4 + ArcFace flip-augmentation + 0-face `CLIP` fallback |
| **Breach intelligence** | HIBP — accounts, domains, breaches, k-anon passwords |
| **Domain recon** | WHOIS · DNS · TLS · security headers · crt.sh subdomains · Shodan |
| **PII & secret extraction** | 25+ identifiers: cloud keys · JWTs · BTC/ETH · IBAN · SSN/CPF/SIN · Colombian CC/TI/NIT |
| **Username enumeration** | Sherlock / Maigret — 400+ social sites; sites that also "find" a made-up handle of the same shape are left out as false positives |
| **Email enumeration** | Holehe — ~120 services (where an email is *registered*); services it could not check are reported as unchecked, not as absent |
| **Phone intelligence** | Offline libphonenumber lookup — validity, country, carrier, line type — plus ready-to-run search dorks |
| **Wayback Machine** | Snapshot fetch · PII extraction · unified-diff between dates |
| **Reverse image search** | SerpApi Google Lens · TinEye · Bing Visual · Yandex · manual fallbacks (public URLs & local uploads) |
| **Export** | Excel · CSV · JSON · HTML — clickable, styled |

---

## Screenshots

Captured from real runs against public targets (`example.com`, `adobe.com` and a sample phone number).

<p align="center">
  <img src="docs/images/main-menu.png" alt="ScannUs startup screen and main menu" width="820">
</p>

**AI Query Planner** — the model picks one tool at a time, says why, and builds on each result:

<p align="center">
  <img src="docs/images/ai-planner-steps.png" alt="AI Query Planner choosing and running the TLS and security-header tools" width="820">
</p>

<details>
<summary><b>Final report</b> — confirmed facts with their source step, leads to check, and what could not be determined</summary>
<p align="center">
  <img src="docs/images/ai-planner-report.png" alt="AI Query Planner final report for example.com" width="820">
</p>
</details>

<details>
<summary><b>Domain recon</b> — WHOIS · DNS · email auth · TLS · security headers · crt.sh subdomains, probed in parallel</summary>
<p align="center">
  <img src="docs/images/domain-recon.png" alt="Domain recon of example.com" width="820">
</p>
</details>

**Breach intelligence (HIBP)** and **phone intelligence**:

<p align="center">
  <img src="docs/images/hibp-domain.png" alt="Breaches affecting adobe.com" width="820">
</p>
<p align="center">
  <img src="docs/images/phone-osint.png" alt="Offline phone intelligence and OSINT footprint" width="820">
</p>

---

## Quick Start

```bash
git clone https://github.com/kahz12/scannus.git
cd scannus
python3 -m venv venv && source venv/bin/activate
pip install -e .
python -m spacy download en_core_web_lg   # language model for PII detection (401 MB)

# Optional: enable Local-First Visual Intelligence & Web Facial Discovery
pip install -e ".[vision]"
python main.py --vision-pull-models       # download & SHA-256-verify ONNX face + CLIP models

python main.py -c          # configure .env (interactive wizard)
python main.py             # launch interactive TUI
```

**Requirements:** Python 3.11 to 3.14, Firefox (for Selenium features). Optional: Playwright Chromium (`playwright install chromium`), `ffmpeg` (for video keyframe extraction in Visual Intelligence), and Ollama daemon for local LLM. Python 3.15 cannot install the dependencies yet: presidio-analyzer, sherlock-project and google-genai cap numpy, pandas and websockets below the first releases with 3.15 wheels. CI runs a non-blocking 3.15 job that passes once they do.

Sherlock and Maigret are command-line tools: ScannUs looks for them on `PATH` and next to the Python interpreter of the virtual environment. Holehe runs inside ScannUs, so its command line, which upgrades itself with pip on every launch, never starts and the pinned version stays in place.

> ScannUs works with **zero API keys** (DuckDuckGo + free HIBP endpoints + crt.sh + Wayback + Sherlock). Add Gemini for free AI features.

---

## Usage

```bash
# Guided / direct search
python main.py -n "John Doe" -u "jdoe88" -e "john@corp.com"
python main.py -q 'site:linkedin.com "project manager"'

# AI Query Planner — multi-step investigation
python main.py -p "Investigate breaches affecting acme.com"

# Domain recon
python main.py --recon example.com

# Breach intelligence (HIBP)
python main.py --hibp-account target@example.com
python main.py --hibp-password         # interactive, hidden input

# Username / email / phone enumeration · identity graph · reverse image
python main.py --username-enum jdoe88
python main.py --identity-graph jdoe88 --max-pivots 2 --cross-cases
python main.py --email-enum target@example.com    # where the email is registered (Holehe)
python main.py --phone-osint +14155552671         # offline number intelligence + dorks
python main.py -rev https://example.com/photo.jpg

# Media scraping + Local-First Visual Intelligence
python main.py --media-scrape "https://example.com/gallery" --index-vision
python main.py --vision-ingest ./photos --vision-case acme
python main.py --vision-search-text "red motorcycle"
python main.py --vision-search-face ./probe.jpg
python main.py --vision-compare ./photo_a.jpg ./photo_b.jpg --vision-report compare.html
python main.py --vision-associates cluster:1 --vision-report associates.html
python main.py --vision-dupes --pdq-threshold 90%

# Web facial discovery · bounded domain/RSS visual crawler · Watchlist
python main.py --vision-web-search ./photos --vision-hint "Jane Doe" --vision-report hunt.html
python main.py --vision-crawl-domain https://example.org --vision-target cluster:1 --vision-max-depth 2
python main.py --vision-crawl-rss https://example.org/feed.xml --vision-target ./probe.jpg
python main.py --vision-watch-add cluster:1 --vision-watch-label "Subject A"
python main.py --vision-watch-list

# Cache management · export
python main.py --cache-stats
python main.py -q "query" --excel out.xlsx --json out.json

# Verbose diagnostics (engine hits, cache hit/miss, source failures)
python main.py --debug -q "query"     # logs to stderr + outputs/logs/scannus.log
```

**Full CLI reference, configuration details, investigation recipes, troubleshooting and FAQ:** see the [User Guide](docs/USER_GUIDE_EN.md) ([ES](docs/USER_GUIDE_ES.md)).

---

## Platform Support

| Platform | Status |
|---|---|
| **Linux / Windows / macOS** | Primary — all features available |
| **Termux / Android (aarch64)** | Alternative — Maigret unavailable; Sherlock works |

---

## Project Layout

```
ScannUs/
├── main.py                  # Entry point
├── cli/                     # Parser · TUI menus · Findings Hub · UI theme · action handlers
├── core/                    # Config · AI providers · ReAct planner · SSRF guard · cache · cases
├── search/                  # Engines · PII extraction · reverse image · web image discovery · username / email / phone
├── analysis/
│   ├── identity_graph.py    # Explainable Noisy-OR alias & handle-change graph
│   ├── vision/              # Local-first visual cascade · web face hunt · domain/RSS crawler · sociometrics · compare · watchlist · dupes · offline HTML reports
│   └── ...                  # Web analyzer · tech scanner · domain OSINT · HIBP · Wayback
├── utils/                   # Media downloader · file downloader · export
└── docs/
    ├── USER_GUIDE_EN.md     # Full English user guide
    └── USER_GUIDE_ES.md     # Guía de usuario en español
```

---

## Documentation

| Topic | Location |
|---|---|
| Full feature walkthrough | [docs/USER_GUIDE_EN.md](docs/USER_GUIDE_EN.md) · [docs/USER_GUIDE_ES.md](docs/USER_GUIDE_ES.md) |
| Configuration wizard | User Guide §1.3 |
| AI Query Planner & tool catalog (29 tools) | User Guide §4 |
| Reverse image search | User Guide §6 |
| Username, email, phone & Identity Graph | User Guide §7 |
| HIBP & breach intelligence | User Guide §9 |
| Visual Intelligence & Web Facial Discovery | User Guide §13 |
| Investigation recipes | User Guide §17 |
| Troubleshooting · FAQ · Glossary | User Guide §18–§20 |

---

## Disclaimer

ScannUs is intended strictly for **educational purposes, authorised security research, and lawful open-source intelligence gathering**. Users assume full responsibility for compliance with all applicable local, national, and international laws.

**Do not use ScannUs against systems, accounts, or data for which you do not have explicit authorisation.**

---

<div align="center">

Developed by **Ale**

</div>
