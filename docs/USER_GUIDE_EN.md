# ScannUs — User Guide

A comprehensive walkthrough of every feature, workflow, and configuration option in ScannUs.

---

## Table of Contents

1. [Getting Started](#1-getting-started)
   - 1.1 [Installation](#11-installation)
   - 1.2 [First Run](#12-first-run)
   - 1.3 [Configuration Wizard](#13-configuration-wizard)
2. [Core Concepts](#2-core-concepts)
   - 2.1 [Interactive Mode vs CLI Mode](#21-interactive-mode-vs-cli-mode)
   - 2.2 [Cases](#22-cases)
   - 2.3 [The Persistent Cache](#23-the-persistent-cache)
   - 2.4 [AI Providers](#24-ai-providers)
3. [Search](#3-search)
   - 3.1 [Direct Search](#31-direct-search)
   - 3.2 [Guided Search](#32-guided-search)
   - 3.3 [Engines Compared](#33-engines-compared)
   - 3.4 [Pagination](#34-pagination)
4. [AI Features](#4-ai-features)
   - 4.1 [Choosing a Provider](#41-choosing-a-provider)
   - 4.2 [AI Dork Generator](#42-ai-dork-generator)
   - 4.3 [AI Query Planner (ReAct)](#43-ai-query-planner-react)
   - 4.4 [The Tool Catalog](#44-the-tool-catalog)
5. [Per-URL Analysis](#5-per-url-analysis)
   - 5.1 [Summarise Content](#51-summarise-content)
   - 5.2 [Extract PII](#52-extract-pii)
   - 5.3 [Web Technology Scan](#53-web-technology-scan)
   - 5.4 [Download File](#54-download-file)
   - 5.5 [Download Media](#55-download-media)
   - 5.6 [Capture Screenshot](#56-capture-screenshot)
   - 5.7 [Wayback Machine](#57-wayback-machine)
   - 5.8 [Deep AI Analysis](#58-deep-ai-analysis)
   - 5.9 [Entity Relationship Graph](#59-entity-relationship-graph)
   - 5.10 [Deep Scraping (JavaScript Render)](#510-deep-scraping-javascript-render)
6. [Reverse Image Search](#6-reverse-image-search)
7. [Username Enumeration](#7-username-enumeration)
   - 7.1 [Email Enumeration (Holehe)](#71-email-enumeration-holehe)
   - 7.2 [Phone Intelligence (libphonenumber)](#72-phone-intelligence-libphonenumber)
   - 7.3 [Identity Graph (Alias & Handle-Change Correlation)](#73-identity-graph-alias--handle-change-correlation)
8. [Domain & Network OSINT](#8-domain--network-osint)
9. [Breach & Leak Intelligence (HIBP)](#9-breach--leak-intelligence-hibp)
10. [Wayback Machine Deep Dive](#10-wayback-machine-deep-dive)
11. [PII & Secret Extraction Reference](#11-pii--secret-extraction-reference)
12. [Media Downloader](#12-media-downloader)
13. [Visual Intelligence & Web Facial Discovery](#13-visual-intelligence--web-facial-discovery)
    - 13.1 [Setup, Hardware & Privacy Architecture](#131-setup-hardware--privacy-architecture)
    - 13.2 [Local Ingestion, Semantic Search & Face Lookup](#132-local-ingestion-semantic-search--face-lookup)
    - 13.3 [Web Facial Discovery](#133-web-facial-discovery)
    - 13.4 [Direct 1:1 Forensic Comparison](#134-direct-11-forensic-comparison)
    - 13.5 [Sociometric Co-Occurrence](#135-sociometric-co-occurrence)
    - 13.6 [Bounded Domain & RSS/Atom Visual Crawler](#136-bounded-domain--rssatom-visual-crawler)
    - 13.7 [Persistent Biometric Watchlist & Cluster Curation](#137-persistent-biometric-watchlist--cluster-curation)
    - 13.8 [Perceptual Near-Duplicates & Index Maintenance](#138-perceptual-near-duplicates--index-maintenance)
    - 13.9 [Offline HTML Reports & Interactive TUI](#139-offline-html-reports--interactive-tui)
14. [Case Management](#14-case-management)
15. [Export Formats](#15-export-formats)
16. [Cache Management](#16-cache-management)
17. [Investigation Recipes](#17-investigation-recipes)
18. [Troubleshooting](#18-troubleshooting)
19. [FAQ](#19-faq)
20. [Glossary](#20-glossary)

---

## 1. Getting Started

### 1.1 Installation

#### Linux / macOS / Windows

```bash
git clone https://github.com/kahz12/scannus.git
cd scannus
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install -e .
python -m spacy download en_core_web_lg   # language model for PII detection (401 MB)
```

#### Optional: Visual Intelligence extra

To enable local-first face biometrics, 256-bit `PDQ` perceptual hashing, `CLIP` semantic search, web facial discovery, 1:1 forensic comparison, sociometrics, and the bounded domain/RSS visual crawler:

```bash
pip install -e ".[vision]"
python main.py --vision-pull-models       # downloads & SHA-256-verifies ONNX models
```

#### Termux (Android)

ScannUs runs on Termux but with a few caveats:

```bash
pkg install python rust firefox
pip install -e .
```

| Module | Termux status |
|---|---|
| Sherlock | ✅ Pure Python, works |
| Maigret | ❌ Pins `aiohttp==3.8.x` with no aarch64-android wheel |
| Playwright | ❌ No Chromium for Android arm — falls back to Selenium |
| Selenium + geckodriver | ✅ `pkg install geckodriver` |
| pycryptodome | ✅ For EIP-55 Ethereum validation |

#### System dependencies

| Tool | Required for |
|---|---|
| **Firefox + geckodriver** | Selenium screenshots, deep scraping, reverse image, click-play media |
| **Chromium + Playwright** | Preferred screenshot & Wappalyzer engine (faster, more reliable) |
| **ffmpeg** (optional) | Video scene-change keyframe extraction in Visual Intelligence (`--vision-ingest`) |
| **ollama** (optional) | Local LLM provider — only if using `Ollama` AI backend |

Install Playwright browsers (optional but recommended):

```bash
playwright install chromium
```

### 1.2 First Run

```bash
python main.py
```

The first run will:

1. Create the `outputs/` directory tree.
2. Check for `.env` — if missing, prompt you to run the wizard.
3. Print the gradient banner showing which API keys it detected.
4. Drop you into the interactive TUI main menu.

If you'd rather configure first:

```bash
python main.py -c
```

### 1.3 Configuration Wizard

The wizard (`python main.py -c`) walks you through each credential section, prompting one key at a time. Press Enter to skip any field.

```
┌─ Google AI (Gemini) ─────────────────────────────
│   GOOGLE_API_KEY_FOR_GEMINI (from aistudio.google.com)
├─ Brave Search API ───────────────────────────────
│   BRAVE_API_KEY       (from api.search.brave.com)
├─ Tavily Search API ──────────────────────────────
│   TAVILY_API_KEY      (from app.tavily.com)
├─ Exa Search API ─────────────────────────────────
│   EXA_API_KEY         (from dashboard.exa.ai)
├─ Have I Been Pwned (HIBP) ───────────────────────
│   HIBP_API_KEY        (from haveibeenpwned.com/API/Key)
├─ Shodan ─────────────────────────────────────────
│   SHODAN_API_KEY      (from account.shodan.io)
├─ Anthropic Claude ───────────────────────────────
│   ANTHROPIC_API_KEY   (from console.anthropic.com)
├─ Ollama (local LLM) ─────────────────────────────
│   OLLAMA_HOST         (default: http://localhost:11434)
│   OLLAMA_MODEL        (default: llama3)
├─ SerpApi (Google Lens Reverse Search) ───────────
│   SERPAPI_API_KEY     (from serpapi.com)
└─ OpenAI (configured when selecting OpenAI) ──────
    OPENAI_API_KEY      (from platform.openai.com)
```

All values are written to `.env` in the project root. You can edit them by hand at any time (see `.env.example` for additional optional keys such as `TINEYE_PUBLIC_KEY`, `TINEYE_PRIVATE_KEY`, `BING_VISUAL_SEARCH_KEY`, `GEMINI_MODEL`, `OPENAI_MODEL`, and `ANTHROPIC_MODEL`).

Pressing Enter keeps the saved key; to remove one, edit `.env`.

ScannUs limits `.env` and `outputs/` to your user every time it starts, and new files are readable only by you (`0o700` directories, `0o600` files). Outbound HTTP fetches also block private, loopback, and link-local IP ranges by default to guard against SSRF; pass `--allow-private` only when intentionally targeting a local lab host. This does not cover files you copy out of `outputs/`, or file systems without Unix permissions, where ScannUs warns you if it cannot limit the folder.

#### Minimum viable configuration

You can use ScannUs with **zero API keys**:

- ✅ DuckDuckGo search
- ✅ HIBP password k-anonymity check (free)
- ✅ HIBP domain breaches (free)
- ✅ HIBP single breach lookup (free)
- ✅ crt.sh subdomain enumeration
- ✅ Wayback Machine
- ✅ WHOIS + DNS + TLS + HTTP headers
- ✅ Username enumeration via Sherlock & Identity Graph (`--identity-graph`)
- ✅ Phone intelligence via libphonenumber (offline)
- ✅ Web technology fingerprinting
- ✅ Reverse image — Yandex CBIR + manual fallback URLs
- ✅ Local-First Visual Intelligence (`EXIF`, `PDQ`, `ONNX` faces, `CLIP`, 1:1 compare, sociometrics, near-duplicates, bounded domain/RSS crawler, offline HTML reports)

To unlock the full power, add at minimum a Gemini key (free tier) and a key for one search engine. Tavily and Exa have a free monthly credit and ask for no card. Adding `SERPAPI_API_KEY` further unlocks Google Lens exact and visual matching during web facial discovery.

---

## 2. Core Concepts

### 2.1 Interactive Mode vs CLI Mode

ScannUs has two equally powerful interfaces:

**Interactive TUI** — best for investigations where each step informs the next:

```bash
python main.py            # default
python main.py -i         # explicit
```

**CLI mode** — best for scripting, automation, and one-off lookups:

```bash
python main.py --recon example.com --json out.json
python main.py --hibp-account target@example.com
```

Every CLI flag has an equivalent menu entry, and vice versa. The TUI internally dispatches to the same functions as the CLI.

#### Exit codes

A command ends with `0` when it could do its job, even if it found nothing, and with `1` when it could not, for example because a search was blocked or an API key is missing. With `--media-scrape`, a page without media ends with `0`; it ends with `1` if the page could not be read or if no file was saved because the downloads failed. If only some downloads fail, it ends with `0` and the summary shows how many.

### 2.2 Cases

A **case** is a named investigation: your query, its results, every finding with its origin, and the report of the planner if you ran one. Cases live in a SQLite database at `outputs/cases/cases.db`, readable by your user only, because they hold personal data.

#### Saving a case

After a search returns results, type `save` at the result prompt. You'll be asked for a name. If the name already exists, you'll be prompted to confirm overwrite.

From the command line, add `--save-case NAME` to a search or a plan:

```bash
python main.py -q "acme" --deep --save-case acme-recon
```

Here a name that already exists is refused, so nothing is overwritten by accident.

#### Loading a case

```bash
python main.py --load-case
```

Or from the main menu → "Load Saved Case". You'll see a list of cases; pick one to restore results and drop into the analysis menu.

#### Case schema

```sql
CREATE TABLE cases (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    name       TEXT    UNIQUE NOT NULL,
    query_data TEXT,             -- JSON: {"type": "direct", "value": "..."}
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    investigation TEXT           -- JSON: goal, steps and report of a planner run
);

CREATE TABLE results (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id     INTEGER NOT NULL,
    result_id   INTEGER,
    title       TEXT,
    description TEXT,
    link        TEXT,
    FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
);

CREATE TABLE evidence (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id        INTEGER NOT NULL,
    category       TEXT NOT NULL,   -- emails, ipv4, domain, presidio_person...
    value          TEXT NOT NULL,
    confidence     TEXT,            -- high, medium or low
    source         TEXT NOT NULL DEFAULT '',  -- page the value came from
    tool           TEXT,            -- deep-search, wayback, recon:dns...
    found_at       TEXT,            -- UTC time
    content_sha256 TEXT,            -- hash of the text the value came from
    UNIQUE (case_id, category, value, source),
    FOREIGN KEY (case_id) REFERENCES cases (id) ON DELETE CASCADE
);
```

Older databases gain the new table and column automatically the next time they are opened.

### 2.3 The Persistent Cache

Every expensive upstream call routes through a single SQLite cache at `outputs/cache/cache.db`. The cache:

- **Persists across sessions** — restart your terminal, the cache survives.
- **Uses WAL journal mode** — multiple processes can share it.
- **Has per-namespace TTLs** — different content types expire at different rates.
- **Stores JSON** — datetimes are stringified automatically.

#### Namespaces & TTLs

| Namespace | TTL | What's cached |
|---|---|---|
| `search` | 24h | SERP results from all engines |
| `http_text` | 6h | Cleaned page text |
| `whois` | 7d | Registrar metadata |
| `dns` | per-record-type | A/AAAA/CNAME 1h · TXT 3h · MX/NS/SOA/CAA 24h |
| `wayback` | 30d | Archive snapshots (immutable anyway) |
| `crtsh` | 7d | CT-log subdomain enumeration (logs are append-only) |
| `hibp_account` | 12h | Per-email breach + paste lookups |
| `hibp_breach` | 7d | Breach metadata, domain breaches, full catalog |
| `hibp_password` | 30d | k-anonymity SHA-1 ranges |

#### Bypassing the cache temporarily

```bash
SCANNUS_CACHE_DISABLE=1 python main.py --recon example.com
```

When disabled, all reads return `None` and writes are no-ops — useful for debugging.

#### Inspecting the cache

```bash
python main.py --cache-stats
```

Returns:

```
hits:        42
misses:      18
hit_ratio:   70.0%
rows:        103
by_namespace: {'search': 24, 'whois': 4, 'wayback': 41, ...}
db_path:     /path/to/outputs/cache/cache.db
db_size:     487424
disabled:    False
```

#### Clearing the cache

```bash
python main.py --cache-clear              # wipe everything
python main.py --cache-clear wayback      # one namespace only
python main.py --cache-clear hibp_account # invalidate breach lookups
```

### 2.4 AI Providers

ScannUs supports four AI providers, all behind a unified `generate(prompt)` + `stream(prompt)` contract:

| Provider | Model | Cost | Setup |
|---|---|---|---|
| **Google Gemini** | `gemini-3.6-flash` (configurable) | Free tier | `GOOGLE_API_KEY_FOR_GEMINI` |
| **OpenAI** | `gpt-4o` | Paid | `OPENAI_API_KEY` |
| **Anthropic** | `claude-sonnet-4-6` | Paid | `ANTHROPIC_API_KEY` |
| **Ollama** | `llama3` (configurable) | Free (local) | `OLLAMA_HOST` daemon |

Providers stream tokens — output appears incrementally rather than all-at-once at the end.

Override the Gemini, Anthropic or Ollama model via env var, or set it in `.env`:

```bash
GEMINI_MODEL=gemini-3.8-flash python main.py -i
ANTHROPIC_MODEL=claude-opus-4-7 python main.py -i
OLLAMA_MODEL=qwen2.5:7b python main.py -i
```

---

## 3. Search

### 3.1 Direct Search

The most common entry point. Pass any query string with `-q`:

```bash
python main.py -q "OSINT tools"
python main.py -q 'site:linkedin.com "project manager" "New York"'
python main.py -q 'filetype:xlsx "price list" "electronic products"'
```

Dork operators are passed to the engine verbatim. These work on both engines:

| Operator | Effect |
|---|---|
| `site:` | Restrict to a domain |
| `filetype:` | Restrict to file extension (DuckDuckGo: pdf, doc(x), xls(x), ppt(x), html) |
| `intitle:` | Match in `<title>` |
| `"exact phrase"` | Verbatim match |
| `-exclude` | Exclude terms |

`inurl:` is documented only by DuckDuckGo, and `AND` / `OR` / `NOT` only by Brave. Both engines warn that their operators are not fully reliable, and DuckDuckGo shows related results when a dork finds nothing, so check that results really match.

Tavily and Exa do not document these operators. ScannUs turns `site:` and `-site:` into their domain filters and, on Tavily, asks for an exact match when the query has quotes. The rest, such as `filetype:` or `intitle:`, arrive as plain text, and ScannUs warns you when that happens.

### 3.2 Guided Search

For people-OSINT, build a compound `AND` query interactively or via flags:

```bash
python main.py -n "John Doe" -u "jdoe88" -e "john@corp.com" -t "+1-555-0123"
```

The resulting query is:

```
"John Doe" AND "jdoe88" AND "john@corp.com" AND "+1-555-0123"
```

If `-e` or `-t` is present, ScannUs automatically switches to **deep extraction mode** — crawls each result URL and runs PII extraction on the content.

Available guided flags:

| Flag | Short | Purpose |
|---|---|---|
| `--name` | `-n` | Full legal name |
| `--username` | `-u` | Username / handle |
| `--email` | `-e` | Email (triggers `--deep`) |
| `--phone` | `-t` | Phone (triggers `--deep`) |
| `--search` | `-b` | Generic keyword |

### 3.3 Engines Compared

| Engine | Auth | Pros | Cons |
|---|---|---|---|
| **DuckDuckGo** | None | Free | HTML scraping — can break on layout changes, and an anti-bot check can block searches for a while |
| **Brave Search** | API key and card | Independent index, official API, also takes the `lang:` and `loc:` operators | Paid after the monthly free credit, 10 pages per query |
| **Tavily** | API key, no card | Official API, 1,000 free credits a month, a search spends 1 | No pagination, up to 20 results per query. Does not document `filetype:` or `intitle:` |
| **Exa** | API key, no card | Official API, semantic search, free credit every month | No pagination, up to 25 results per query. Does not document `filetype:` or `intitle:` |

Pick at runtime:

```bash
python main.py -q "query" --engine duckduckgo    # default
python main.py -q "query" --engine brave
python main.py -q "query" --engine tavily
python main.py -q "query" --engine exa
```

If DuckDuckGo blocks a search, ScannUs moves it to the first engine with a configured key, in this order: Brave, Tavily and Exa, and tells you. This spends that engine's credit. Without any key, you get an error explaining the block.

### 3.4 Pagination

```bash
python main.py -q "query" --pages 3              # fetch 3 pages
python main.py -q "query" --start-page 5         # start from page 5
```

To filter by language on Brave, add the operator to the query, for example `lang:es`.

Tavily and Exa have no pagination, so ScannUs treats every 10 results as a page and makes a single request. `--pages 2` asks for 20 results, and `--start-page 2` asks for them too and shows the last 10.

---

## 4. AI Features

### 4.1 Choosing a Provider

When the TUI needs an AI agent, it shows a picker. From the CLI, the provider is selected lazily — only the agent you need spins up.

**Decision matrix:**

| You need… | Pick |
|---|---|
| Best free option, fast iteration | Gemini |
| Highest analytical quality | Claude or GPT-4o |
| Air-gapped / privacy-sensitive | Ollama |
| Lowest cost per token at high quality | Claude Sonnet 4.6 |
| Strongest tool-use / structured-output | Claude or GPT-4o |

### 4.2 AI Dork Generator

Converts plain English into a precise dork that works on both engines:

```bash
python main.py -gd "Find Excel price lists of electronics companies"
```

Streams the dork live to your terminal:

```
filetype:xlsx "price list" "electronic" OR "electronics"
```

Or via TUI: Main menu → **AI Dork Generator**.

**Tips for good descriptions:**

- Mention file types explicitly: "PDFs of contracts", "Excel price lists"
- Mention domains/TLDs: ".gov", ".edu.co"
- Mention exclusions: "exclude marketing sites"

### 4.3 AI Query Planner (ReAct)

The planner takes a natural-language goal and investigates it **one step at a time**. The model picks a whitelisted tool, ScannUs runs it, and the model sees the result before choosing the next step, so a domain or email found in one step can drive the next. When it has enough, it writes a final report with the sources of each fact.

```bash
python main.py -p "Investigate breaches affecting acme.com and find leaked PII"
```

A typical run looks like:

```
Ask before each step? [Y/n]

Step 1 · domain_recon
  why:   Establish baseline (WHOIS, DNS, TLS, headers, subdomains)
  args:  {'target': 'acme.com'}
Run this step? [Y/n]
  ✔  recon complete · 14 subdomains · headers 3/7

Step 2 · extract_pii
  why:   Read the contact page found on dev.acme.com
  args:  {'url': 'https://dev.acme.com/contact'}
Run this step? [Y/n]
  ...
```

You can:

- **Accept** a step → it runs, and the model reads the result.
- **Decline** a step → the model is told and looks for another way. After two skipped steps in a row, the investigation ends.
- **Stop asking** → answer no to the first question. Only do this on goals you trust, as explained below.

An investigation ends when the model finishes, after 12 steps, or when several steps in a row are skipped. If the model stops responding, ScannUs still produces a report listing the steps that ran.

The report is shown on screen and saved to `outputs/reports/investigation_<date>.md`. Everything found goes into the active case, so `--save-case`, `--json`, `--csv`, `--html` and `--excel` also work with `-p`.

#### What reaches the AI provider

The model reads the results of each step, including text from websites, so those pages reach your AI provider. Keep this in mind for your provider's data policy.

- **Withheld values:** card numbers, bank accounts, national IDs and leaked secrets reach the model only as counts or as `[withheld: <category>]`, including inside search results and page text. Their values stay in your local case. Only the formats in the [extraction reference](#11-pii--secret-extraction-reference) are withheld; names, emails, phones and the rest of the text, such as health details, do reach the model.
- **Passwords:** the planner offers `hibp_password` with a SHA-1 hash, and any cleartext password is masked in everything shown or stored.
- **Web content is untrusted:** a page could include text written to steer the model. ScannUs marks that text as data for the model, but no filter is perfect, which is why each step asks for confirmation by default.

### 4.4 The Tool Catalog

The planner can only call whitelisted tools. As of this guide, 29 tools are exposed:

| Tool | Purpose |
|---|---|
| `search` | Run a SERP search |
| `deep_search` | Search + crawl + extract PII |
| `extract_pii` | Crawl one URL and extract PII |
| `tech_scan` | Fingerprint web tech |
| `username_enum` | Sherlock/Maigret enumeration |
| `identity_graph` | Weighted Noisy-OR username correlation & handle-change graph |
| `email_enum` | Holehe ~120-service registration lookup |
| `phone_osint` | Offline number intelligence (carrier, region, line type) + footprint |
| `screenshot` | Full-page screenshot |
| `wayback` | Snapshot timeline |
| `wayback_fetch` | Fetch raw archived content |
| `wayback_extract` | PII extraction on a snapshot |
| `wayback_diff` | Diff two snapshots |
| `summarize_url` | AI summary of a URL |
| `domain_recon` | Full domain OSINT sweep |
| `whois` | WHOIS lookup |
| `dns_records` | DNS records |
| `tls_certificate` | TLS cert inspection |
| `http_security_headers` | HTTP hardening headers |
| `subdomains` | crt.sh CT-log enumeration |
| `reverse_image` | Multi-engine reverse image |
| `hibp_account` | HIBP account breach lookup |
| `hibp_domain` | HIBP domain breaches (free) |
| `hibp_breach` | Single breach metadata (free) |
| `hibp_password` | Pwned Passwords k-anon (free) |
| `vision_search_text` | Local CLIP semantic search over indexed images & video keyframes (redacted metadata only) |
| `vision_case_summary` | Local visual index summary: media counts, face clusters, GPS assets, queue state |
| `vision_web_face_search` | Hunt where a public `http(s)` image URL appears online and verify candidates locally via ArcFace + PDQ (never uploads local disk files) |
| `vision_crawl_domain_faces` | Bounded crawl of one public `http(s)` domain (respecting `robots.txt` & 14-day no-face cache) for a `cluster:<id>` or public image URL |

Each tool returns `{status, summary, data}`. The model reads the summary and the data of the last 8 steps, and only the summary of older ones, to choose the next step. Visual intelligence tools never transmit raw image bytes or biometric embeddings to external LLM providers — only redacted metadata digests.

---

## 5. Per-URL Analysis

After a search, you'll see a paginated table. Type a result's ID to open the **URL Analysis Sub-Menu**, which gives you 10 deep-dive options for that single URL.

### 5.1 Summarise Content

```
URL Analysis → Summarize content (AI)
```

Fetches the page, extracts clean text (trafilatura → readability → BeautifulSoup pipeline), chunks if needed (12 KB windows, 500-char overlap), and feeds each chunk through the selected AI provider. Output streams to terminal and is rendered in a green-bordered panel.

### 5.2 Extract PII

```
URL Analysis → Extract PII
```

Fetches the page and runs the **secret + PII regex battery** against the text. See [PII & Secret Extraction Reference](#11-pii--secret-extraction-reference) for the full list of detected categories.

Output:

```
╭──────────────────────────────────────────────────╮
│ Extracted PII                                    │
├──────────────────────────────────────────────────┤
│ Emails       │ alice@acme.com                    │
│              │ bob@acme.com                      │
│ Phones       │ +1-555-0123                       │
│ Iban         │ DE89370400440532013000            │
│ Aws_keys     │ AKIAIOSFODNN7EXAMPLE              │
│ Github_pat   │ ghp_aBcDeFgHiJ…                   │
│ Btc_wallets  │ 1A1zP1eP5QGefi2DMPTfTL5SLmv7…     │
╰──────────────────────────────────────────────────╯
```

### 5.3 Web Technology Scan

```
URL Analysis → Scan web technologies
```

Runs Wappalyzer (preferred) or webtech (fallback) against the URL and prints a categorised table. Wappalyzer
loads the page in Playwright's Chromium so it also sees what scripts render; run `playwright install chromium`
once to enable it. Without a browser it falls back to an HTTP scan that finds fewer technologies. The scan
itself does not verify certificates, so ScannUs checks the certificate first and warns when it fails:

```
CMS              WordPress 6.4
Framework        React 18.2
Web server       nginx 1.25
CDN              Cloudflare
Analytics        Google Analytics, Mixpanel
Tag managers     Google Tag Manager
```

Also available standalone:

```bash
python main.py -i    # then choose "Web Technology Scan"
```

### 5.4 Download File

```
URL Analysis → Download file
```

Direct HTTP download of the URL with automatic metadata extraction:

| File type | Metadata extracted |
|---|---|
| PDF | Title, author, creator, producer, creation date, page count |
| DOCX | Core properties (title, author, last-modified-by, etc.) |
| XLSX | Workbook properties |
| Images | EXIF (camera model, GPS, timestamp, software) |

Saved to `outputs/downloads/`.

### 5.5 Download Media

```
URL Analysis → Download media
```

Triggers the **three-tier media downloader** (see [Section 12](#12-media-downloader)). You'll be asked:

1. **Media type** — `all`, `images`, `videos`, or `audio`
2. **Use Selenium for JS-rendered pages?** — `y`/`N`

Output: a structured ZIP archive in `outputs/media/`.

### 5.6 Capture Screenshot

```
URL Analysis → Capture screenshot
```

Auto-selects screenshot engine:

1. **Playwright (Chromium)** — preferred. Most reliable; handles modern web.
2. **Selenium (Firefox headless)** — fallback. Resizes the window to full document height for a single-shot full-page PNG.

Saved to `outputs/screenshots/<host_slug>_<timestamp>.png`.

### 5.7 Wayback Machine

```
URL Analysis → Wayback Machine history
```

Queries the Internet Archive CDX API for the URL's snapshot timeline. Renders a table of timestamps + status codes + mime types.

For deeper Wayback workflows, see [Section 10](#10-wayback-machine-deep-dive).

### 5.8 Deep AI Analysis

```
URL Analysis → Deep AI analysis
```

Like Summarise, but with an OSINT-focused prompt. The AI is asked to extract:

- People, organisations, locations mentioned
- Implicit relationships ("X works for Y", "A reports to B")
- Investigation leads ("Y's email is mentioned — try the format pattern")
- Key intelligence points

Renders in a yellow-bordered panel.

### 5.9 Entity Relationship Graph

```
URL Analysis → Entity relationship graph
```

The AI extracts entities and their relationships in structured JSON; Pyvis renders an interactive HTML graph. Output: `outputs/graphs/graph_<host>.html`.

Open in any browser to explore, zoom, drag nodes.

### 5.10 Deep Scraping (JavaScript Render)

```
URL Analysis → Deep scraping
```

For Single-Page Applications and JS-heavy sites that static HTTP can't reach:

1. Spins up headless Firefox via Selenium.
2. Loads the URL, waits for `document.readyState === 'complete'`.
3. Scrolls to bottom (lazy-load triggers).
4. Extracts the rendered DOM text.
5. Runs PII extraction against the rendered text.

Slower than static fetching but reveals content that's otherwise invisible to scrapers.

---

## 6. Reverse Image Search

Multi-engine, multi-tier orchestrator. Always returns *something* because the manual-URL tier never fails.

```bash
python main.py -rev https://example.com/photo.jpg
```

Or via TUI: Main menu → **Reverse Image Lookup**.

For **local photos or folders** — and to automatically download candidate pages and verify faces locally with ArcFace + 256-bit `PDQ` (filtering out false positives) — use `--vision-web-search` (see [Section 13.3](#133-web-facial-discovery)).

### Tier breakdown

| Tier | Engine | Auth | What it returns |
|---|---|---|---|
| 1 | **SerpApi Google Lens** | `SERPAPI_API_KEY` | Exact and visual matches from Google Lens (used in `--vision-web-search` and reverse-image candidate discovery) |
| 2 | **TinEye** | `TINEYE_PUBLIC_KEY` + `TINEYE_PRIVATE_KEY` (or `TINEYE_API_KEY` for uploads) | Exact-match results, mirror domains, crawl dates |
| 3 | **Bing Visual Search** | `BING_VISUAL_SEARCH_KEY` | Visually similar images and hosting pages (supports URLs and local uploads) |
| 4 | **Yandex CBIR** | None (direct upload / HTML + Selenium fallback with SmartCaptcha cooldown) | Strong for face matching and broad site discovery (expands the *Sites* tab) |
| 5 | **Manual fallback** | None | URLs to Google Lens, Bing, Yandex, TinEye, SauceNAO with the image pre-filled |

### Sample output

```
Reverse image: 14 entries (tineye×2, bing×3, yandex×4, manual×5)
```

### Whitelisting engines

```bash
python main.py -rev https://example.com/photo.jpg
# (interactive — automatic)

# Or in a plan step:
{"tool": "reverse_image",
 "args": {"url": "https://example.com/photo.jpg",
          "engines": ["tineye", "yandex", "manual"]}}
```

---

## 7. Username Enumeration

Check a username against 400+ (Sherlock) or 3000+ (Maigret) social sites.

```bash
python main.py --username-enum jdoe88
python main.py --username-enum jdoe88 --enum-backend sherlock
python main.py --username-enum jdoe88 --enum-backend maigret    # Linux/macOS only
python main.py --username-enum jdoe88 --enum-backend auto       # prefer Sherlock
```

Or TUI: Main menu → **Username Enumeration**. You'll be prompted for:

1. The username/handle
2. Backend (auto/sherlock/maigret)
3. Per-site timeout (default 20s)

### Comparison

| Backend | Sites | Speed | Termux | Python 3.13 |
|---|---|---|---|---|
| **Sherlock** | ~400 | Fast (concurrent) | ✅ | ✅ |
| **Maigret** | ~3000 | Slower (more thorough) | ❌ | ⚠️ Pins aiohttp 3.8.x |

Results are rendered in a table:

```
╭─────────────┬───────────────────────────────────╮
│ Site        │ URL                               │
├─────────────┼───────────────────────────────────┤
│ GitHub      │ https://github.com/jdoe88         │
│ Twitter     │ https://twitter.com/jdoe88        │
│ Reddit      │ https://reddit.com/user/jdoe88    │
╰─────────────┴───────────────────────────────────╯
```

**False positives:** some sites answer "found" for any handle of a given shape (for example, any handle with a dot). Each lookup therefore also checks a made-up handle of the same shape (same length, same separators, digits and letters in the same places), and the sites that "find" it too are left out. ScannUs lists the ones it left out. Handles with fewer than 5 letters and digits run without a control, because a made-up handle that short is often a real account.

### 7.1 Email Enumeration (Holehe)

The email counterpart to Sherlock/Maigret. Given an email, **Holehe** probes
~120 services (Instagram, Twitter, Pinterest, Spotify, Adobe, Pornhub, …) via
their password-reset endpoints and reports where the address is registered —
*without sending any email to the target*.

```bash
python main.py --email-enum target@example.com           # claimed services only
python main.py --email-enum target@example.com --email-enum-all   # full report
```

TUI: Main menu → **Email Enumeration**.

**How it differs from related tools:**

| Tool | What it answers |
|---|---|
| `--hibp-account` | *Has this email been leaked in a known data breach?* |
| `--email-enum` (Holehe) | *Where is this email currently registered today?* |
| `-e/--email` (deep PII) | *What does the web say about this email — pages, mentions, PII?* |

Results cache for 12h under the `email_enum` namespace, so re-running on the
same address is instant. A run in which no service answered is not cached.

**Limitations:**

- Per-site detectors rot as services change their reset UX — expect occasional
  false negatives. Pin a known-good `holehe` version in `pyproject.toml`.
  ScannUs runs Holehe's checks inside its own process, so the `holehe`
  command, which upgrades itself with pip, never starts and the pin holds.
- Holehe reports a rate limit and a failed request the same way. ScannUs counts
  those services as **unchecked** and shows them apart in the total, since the
  email may still be registered there. When no service answers at all, the
  command fails (exit code 1) instead of reporting zero registrations. Re-run
  after a few minutes if a known account isn't surfaced.
- **Do not** use this for bulk enumeration: rate limits + captchas will block you.

**Install:** `pip install holehe`. If absent, `--email-enum` prints a friendly
install hint and exits cleanly.

### 7.2 Phone Intelligence (libphonenumber)

The phone counterpart to username/email enumeration. Given a number, ScannUs
resolves everything knowable **offline** from Google's libphonenumber metadata —
validity, country/region, geographic location, carrier, time zones and line type
(mobile / fixed / VoIP / toll-free) — then generates an **OSINT footprint**:
ready-to-run search dorks (across the number's written forms) plus number-lookup
links (Truecaller, WhatsApp `wa.me`, Sync.me).

```bash
python main.py --phone-osint "+14155552671"      # international format preferred
```

TUI: Main menu → **Phone Intelligence**. You'll be prompted for the number and an
optional ISO-3166 region hint (e.g. `US`) for numbers written in national format.

Sample output:

```
╭───────────────┬──────────────────────╮
│ Field         │ Value                │
├───────────────┼──────────────────────┤
│ Valid         │ yes                  │
│ E.164         │ +14155552671         │
│ Region        │ US                   │
│ Location      │ San Francisco, CA    │
│ Carrier       │ —                    │
│ Line type     │ fixed line or mobile │
│ Time zones    │ America/Los_Angeles  │
╰───────────────┴──────────────────────╯
```

**How it differs from related tools:**

| Flag | What it answers |
|---|---|
| `--phone-osint` | *What can I learn about this number itself — region, carrier, line type — and where do I look next?* |
| `-t/--phone` (deep PII) | *What does the web say about this number — pages, mentions, PII?* |

**Notes:**

- **Offline, keyless, instant.** libphonenumber bundles its own metadata, so there
  is no network call, no API key, and (unlike the enumerators) no cache or rate
  limit. It runs everywhere, including Termux.
- Carrier data is sparse for some regions (libphonenumber only ships carrier maps
  for mobile ranges in supported countries) — a blank carrier is normal.
- Invalid or unparseable input is reported with a warning and best-effort
  metadata rather than a crash.

**Footprint pivots** feed the Findings Hub: running a footprint search dork pools
its result URLs back into the session so you can chain
`phone → search → URLs → analyse / download`.

### 7.3 Identity Graph (Alias & Handle-Change Correlation)

People rename handles, split personas across platforms, or leave cross-links in
bios and historical snapshots. `--identity-graph` builds a **weighted,
explainable OSINT Identity Graph** in pure Python (runs everywhere, including
Termux) and exports an interactive Pyvis HTML graph to `outputs/graphs/`.

```bash
python main.py --identity-graph jdoe88
python main.py --identity-graph jdoe88 --max-pivots 3 --cross-cases --ai
```

TUI: Main menu → **Identity Graph**.

#### How edges are scored

Every edge between two handles stores auditable `EvidenceItem` records combined
with **Noisy-OR** probability aggregation:

```
score = 1 - prod(1 - w_i)
```

Multiple independent low-to-medium clues reinforce each other transparently
without opaque ML black boxes. Deterministic signal families include:

| Signal | Weight | Meaning |
|---|---|---|
| `redirect_rename` / `canonical_rename` | 0.90 | Platform HTTP redirect or `rel="canonical"` pointing from old handle to new handle |
| `declared_link` / `shared_selector` | 0.85 | `rel="me"` / JSON-LD `sameAs` declarations or shared email/wallet/domain |
| `wayback_rename` / `avatar_face_high` | 0.80 | Historical Wayback hub handle swap or high-confidence ArcFace avatar match |
| `avatar_exact` / `avatar_pdq` / `avatar_perceptual` | 0.75 / 0.70 / 0.65 | Identical SHA-256, 256-bit PDQ, or perceptual dHash avatar reuse |
| `shared_media_repost` | 0.60 | Reposted media matched across accounts via Visual Intelligence |
| `bio_link` / `bio_mention` / `serp_mention` / `ai_hint` | 0.55 / 0.45 | Cross-links, rename mentions ("formerly @…"), SERP dorks, or optional `--ai` free-text hints |
| `visual_cooccurrence` | 0.35 | Sociometric co-appearance in the same logical photo/video event (`--vision-associates`) |
| `serp_cooccur` / `handle_similarity` | 0.25 / 0.20 | Co-mention in search results or strong morphological handle similarity |

#### Flags

- `--max-pivots N` — max candidate aliases auto-expanded (default: `2`).
- `--cross-cases` — check handle, selector, and visual overlaps against other saved cases in `cases.db` / `vision.db`.
- `--ai` — enrich alias hints and add a narrative summary using the configured LLM.
- Also available inside the AI Query Planner as the `identity_graph` tool.

---

## 8. Domain & Network OSINT

```bash
python main.py --recon example.com
```

Runs the **full recon sweep** in one command:

```
┌─ WHOIS ─────────────────────────────────
│  Registrar: ICANN
│  Created:   1995-08-13
│  Expires:   2026-08-12
│  ...
├─ DNS records ──────────────────────────
│  A      →  93.184.216.34
│  AAAA   →  2606:2800:220:1:248:1893:25c8:1946
│  MX     →  10 mail.example.com
│  NS     →  a.iana-servers.net, b.iana-servers.net
│  ...
├─ Email security ───────────────────────
│  SPF       →  v=spf1 -all
│  DMARC     →  v=DMARC1; p=reject; rua=mailto:...
│  DKIM hint →  default._domainkey.example.com  (not found)
├─ TLS certificate ──────────────────────
│  Subject   →  www.example.com
│  SANs      →  www.example.com, example.com
│  Valid until: 2026-03-15  (245 days left)
│  Cipher    →  TLS_AES_256_GCM_SHA384  (TLSv1.3)
├─ HTTP security headers ────────────────
│  Score: 6/10
│  HSTS       ✓   max-age=31536000
│  CSP        ✓   present
│  COOP       ✗   missing
│  COEP       ✗   missing
│  X-Frame    ✓   SAMEORIGIN
│  ...
├─ Subdomains (crt.sh) ──────────────────
│  47 subdomains discovered
│  api.example.com, dev.example.com, staging…
└─ Shodan host lookup ───────────────────
   Ports: 80, 443, 8080
   Services: nginx, ssh
```

### Individual primitives

You can run each piece in isolation from the TUI:

| Menu entry | What it does |
|---|---|
| Full recon | All seven |
| WHOIS | Registrar metadata only |
| DNS records | All record types |
| Email security (SPF/DMARC) | Mail authentication |
| TLS certificate | Cert chain + validity |
| HTTP security headers | Hardening header scoring |
| Subdomains (crt.sh) | Passive CT-log enumeration |
| Shodan host lookup | Service banners (needs `SHODAN_API_KEY`) |

### Cache TTLs for recon

WHOIS rarely changes (7d cached). DNS changes frequently (1h cached). crt.sh appends only (24h cached).

---

## 9. Breach & Leak Intelligence (HIBP)

ScannUs integrates the full Have I Been Pwned API surface plus the free Pwned Passwords k-anonymity endpoint.

### 9.1 Account Lookup (paid)

```bash
python main.py --hibp-account target@example.com
```

Requires `HIBP_API_KEY`. Returns:

- **Breaches** containing this email
- **Pastes** referencing this email (Pastebin, GitHub Gist, etc.)

Sample output:

```
╭──────────────────────────────────────────────────────────────╮
│ Breaches for target@example.com  (3 hits)                    │
├──────────┬────────────┬──────────┬─────────────┬─────────────┤
│ Name     │ Domain     │ Date     │ Accounts    │ Data        │
├──────────┼────────────┼──────────┼─────────────┼─────────────┤
│ Adobe    │ adobe.com  │ 2013-10  │ 152,445,165 │ Email…      │
│ LinkedIn │ linkedin.. │ 2012-05  │ 164,611,595 │ Email…      │
│ Dropbox  │ dropbox..  │ 2012-07  │  68,648,009 │ Email…      │
╰──────────┴────────────┴──────────┴─────────────┴─────────────╯
```

### 9.2 Domain Lookup (free)

```bash
python main.py --hibp-domain example.com
```

No API key required. Lists every recorded breach affecting the domain. Great for a quick company-hygiene check.

### 9.3 Single Breach Details (free)

```bash
python main.py --hibp-breach Adobe
python main.py --hibp-breach LinkedIn
```

Returns full breach metadata including the description prose, sensitivity flag, and exact list of data classes that were leaked.

### 9.4 Pwned Passwords (free, safe)

```bash
python main.py --hibp-password
```

You'll be prompted for a password with **hidden input** (no terminal echo). The plaintext is hashed locally with SHA-1; only the first 5 hex characters of the hash are sent to `api.pwnedpasswords.com`. The full hash never leaves your process.

Sample outputs:

```
✔  Password not found in any known HIBP breach corpus.
```

```
⚠  Password seen in HIBP corpus: 3 time(s) — change it.
```

```
✘  Password seen in HIBP corpus: 9,999,999 time(s) — do NOT use it anywhere.
```

### 9.5 Privacy guarantee

| What never happens | What does happen |
|---|---|
| Plaintext password leaves your machine | SHA-1 hash computed locally |
| Full hash sent to HIBP | First 5 hex chars sent to HIBP |
| Plaintext logged anywhere | Plaintext discarded immediately after hashing |

You can verify this by running a packet sniffer (`tcpdump`, `wireshark`) while invoking `--hibp-password`. Only the prefix appears in outbound traffic.

---

## 10. Wayback Machine Deep Dive

### 10.1 Timeline lookup

```bash
python main.py -q "site:example.com"
# select a result → URL Analysis → Wayback Machine history
```

Returns a table of snapshots: timestamp, status code, MIME type.

### 10.2 Snapshot fetch

Available via the AI Query Planner with the `wayback_fetch` tool, or programmatically:

```python
from analysis.advanced_osint import wayback_fetch_snapshot
snap = wayback_fetch_snapshot("https://example.com", "20200615")
# {timestamp, date, archive_url, status, mime, size, text}
```

Accepted timestamp formats:

| Input | Meaning |
|---|---|
| `latest` | Most recent snapshot |
| `earliest` | First-ever snapshot |
| `2020` | Closest snapshot to year 2020 |
| `2020-06` | Closest to June 2020 |
| `20200615` | Date (YYYYMMDD) |
| `20200615120000` | Full 14-digit CDX timestamp |

### 10.3 Snapshot PII extraction

Tool: `wayback_extract`. Fetches a snapshot and runs the full PII/secret battery on it. Surfaces identifiers that have been scrubbed from the live site.

```
Plan step: {
  "tool": "wayback_extract",
  "args": {"url": "https://example.com/team", "timestamp": "2019"}
}
```

### 10.4 Snapshot diff

Tool: `wayback_diff`. Renders a unified diff between two snapshots:

```
{
  "tool": "wayback_diff",
  "args": {"url": "https://example.com/about",
           "ts_a": "2018", "ts_b": "latest"}
}
```

Output:

```
2018-01-15 -> 2024-08-03: +127 -83
+ Phone: +1-555-9090
+ Email: contact@newco.example
- Phone: +1-555-0123
- Office: 123 Old Street
```

Snapshots with identical content fingerprints (SHA-256) are flagged with `(identical)`.

---

## 11. PII & Secret Extraction Reference

ScannUs's extraction engine detects and validates **25+ identifier categories**. All validators check structure AND checksums where applicable.

### Standard PII

| Category | Validation |
|---|---|
| **Emails** | Regex + obfuscation decoding (`[at]`, `(dot)`, `&#64;`, spaced); false-positive filter excludes `noreply@*`, bots, test domains and asset names like `logo@2x.png` |
| **Phones** | libphonenumber (international, country-aware). Digits with no `+` or separators also need a nearby word like "phone" or "tel" |
| **Usernames** | A label such as `user:` or `login=`; plain prose like "the user agent" does not count |
| **People and places** | Presidio, when installed. A person needs at least two words |

### Government IDs

| Category | Validation |
|---|---|
| **US SSN** | Regex + rejects 000/666/9xx area, 00 group, 0000 serial |
| **Brazilian CPF** | Mod-11 two-digit checksum; rejects all-same digits |
| **Canadian SIN** | Luhn algorithm |
| **Argentine CUIT/CUIL** | Type prefix + mod-11 check digit. Eleven plain digits also need the word CUIT or CUIL nearby |
| **Argentine DNI** | Needs a `DNI` label |
| **Mexican RFC** | Structural |
| **Colombian CC, TI and CE** | Need a label in front (`C.C.`, `CC`, `cédula`, `T.I.`, `TI`, `tarjeta de identidad`, `C.E.`, `cédula de extranjería`) and 6 to 11 digits, with or without dots |
| **Colombian NIT** | Needs a `NIT` label. A written verification digit must pass the DIAN mod-11 check |

### Financial

| Category | Validation |
|---|---|
| **IBAN** | Regex by country code + checksum |
| **Credit cards** | Issuer prefix + length + Luhn. Numbers without card grouping also need a nearby word like "card" or an expiry date |

### Cloud & API secrets

| Category | Pattern |
|---|---|
| **AWS** | `AKIA…` / `ASIA…` + 16 chars |
| **GitHub PAT** | `ghp_` / `ghu_` / `gho_` / `ghr_` / `ghs_` + 36 chars; or `github_pat_` + 82 chars |
| **GitLab PAT** | `glpat-` + 20 chars |
| **Slack tokens** | `xoxa-` / `xoxb-` / `xoxp-` / `xoxr-` / `xoxs-` |
| **Stripe** | `(sk\|rk\|pk)_(live\|test)_…` |
| **Google API** | `AIza` + 35 chars |
| **Discord bot** | Token pattern |
| **Telegram bot** | `<digits>:<35 chars>` |
| **PEM private keys** | `-----BEGIN…PRIVATE KEY-----` |
| **JWTs** | Header decoded; requires valid `alg` field |

### Crypto wallets

| Category | Validation |
|---|---|
| **Bitcoin P2PKH/P2SH** | base58check decode + checksum |
| **Bitcoin Bech32** | Regex (`bc1q…`) |
| **Ethereum** | EIP-55 mixed-case Keccak-256 checksum (via pycryptodome) |

### Network

| Category | Validation |
|---|---|
| **Public IPv4** | stdlib `ipaddress`; filters private, loopback, link-local, multicast, and software versions like `Chrome/124.0.0.0` |
| **Public IPv6** | stdlib `ipaddress`; same filters |
| **MAC** | `XX:XX:XX:XX:XX:XX` or `XX-XX-…` |

### Confidence levels

Every saved finding has a confidence level:

| Level | Meaning | Examples |
|---|---|---|
| **high** | A checksum or a vendor prefix backs it | Emails, IBANs, cards, tax IDs, API keys, wallets |
| **medium** | It rests on format alone | Phones, usernames, IPs, MACs, SSNs, RFCs |
| **low** | A statistical guess, so treat it as a lead | People and places from Presidio |

### Example extraction output

```python
from search.smart_search import extract_information

text = """
Contact: alice@acme-corp.io or call +1 415 555 2671
AWS: AKIAIOSFODNN7EXAMPLE
BTC: 1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa
ETH: 0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed
"""

print(extract_information(text))
# {
#   "emails":          ["alice@acme-corp.io"],
#   "phones":          ["+1 415 555 2671"],
#   "btc_addresses":   ["1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa"],
#   "eth_addresses":   ["0x5aAeb6053F3E94C9b9A09f33669435E7Ef1BeAed"],
#   "aws_access_keys": ["AKIAIOSFODNN7EXAMPLE"],
# }
```

---

## 12. Media Downloader

Three-tier fallback strategy. Each tier is tried in order; if it fails, ScannUs moves to the next.

### Tier 1: yt-dlp (1000+ platforms)

The first attempt. Covers YouTube, Vimeo, TikTok, Twitter/X, Instagram, Twitch, Facebook, plus 1000+ niche sites. Handles HLS/DASH adaptive streams.

### Tier 2: Selenium click-play

For custom video players (proprietary CMS, paywalled players). ScannUs:

1. Spins up headless Firefox
2. Finds the `<video>` element
3. Clicks the play button
4. Waits 2 seconds for the `src` attribute to populate
5. Reads the resolved URL and downloads

### Tier 3: Static HTML

For pages with direct-linked `<video src="…">` that don't require JS. The simplest case.

### Usage

```bash
python main.py --media-scrape "https://example.com/gallery"
python main.py --media-scrape "https://example.com/gallery" --zip
python main.py --media-scrape "https://example.com/gallery" --index-vision
```

Or from the per-URL menu after a search → "Download media".

You'll be prompted:

1. **Media type** — `all`, `images`, `videos`, `audio`
2. **Use Selenium for JS-rendered pages?** — `y` if the site is JS-heavy

### Features

- **Concurrent** — `ThreadPoolExecutor` parallelises downloads
- **Content-addressed store** — assets persist deduplicated by SHA-256 under `outputs/media/store/`
- **Visual Intelligence hook (`--index-vision`)** — registers every downloaded image or video straight into `outputs/vision/vision.db` for EXIF, PDQ, face biometrics, and CLIP search (see [Section 13](#13-visual-intelligence--web-facial-discovery))
- **MIME-aware** — sorts into `images/`, `videos/`, `audio/` subdirectories
- **5 KB minimum** — filters out tracking pixels and empty responses
- **Retry with backoff** — 3 attempts with exponential delay (permanent HTTP failures stop immediately)
- **Optional ZIP packaging (`--zip`)** — bundles downloaded assets into one structured archive

---

## 13. Visual Intelligence & Web Facial Discovery

ScannUs includes a **local-first Visual Intelligence** subsystem (`analysis/vision/`) designed for privacy-sensitive investigations on modest hardware. All perceptual hashing, face biometrics, semantic embeddings, clustering, and watchlist evaluation execute **100% locally** via ONNX Runtime and SQLite (`sqlite-vec`) — no raw images or face embeddings are ever sent to LLM providers.

### 13.1 Setup, Hardware & Privacy Architecture

Install the optional `vision` extra and pre-download the SHA-256-verified ONNX models:

```bash
pip install -e ".[vision]"
python main.py --vision-pull-models
```

Optional system tool: install `ffmpeg` to enable scene-change keyframe sampling on ingested videos.

#### Storage & security model

- **Database:** `outputs/vision/vision.db` (SQLite WAL + `sqlite-vec`), restricted to owner read/write (`0o600`).
- **Content-addressed media store:** `outputs/media/store/` (`0o700`), deduplicated by `SHA-256` with image-bomb protection (`max_image_bytes = 32 MB`, `max_image_pixels = 40 MP`).
- **Face crops:** `outputs/vision/crops/` (`0o700`), aligned 112×112 crops for human verification and offline reports.
- **Model cache:** `outputs/cache/models/` (weights verified against pinned SHA-256 checksums).
- **Memory & CPU throttling:** Tier 3A (Face biometrics) and Tier 3B (CLIP semantic embeddings) drain **sequentially in isolated `spawn` worker subprocesses** so RAM returns to the OS between stages, with capped CPU intra-op threads and `nice +10` priority.

#### Shared runtime flags

| Flag | Default | Purpose |
|---|---|---|
| `--vision-case NAME` | `""` | Scope or tag visual commands to a specific saved case |
| `--face-profile PROFILE` | `fast` | Face embedder: `fast` (MobileFaceNet `w600k_mbf`) or `high_precision` (ArcFace `w600k_r50`) |
| `--det-size N` | `640` | SCRFD face detector resolution `N×N` (increase to `960` for dense crowd photos) |
| `--no-faces` | off | Skip Tier 3A face detection/embeddings during ingest or queue processing |
| `--no-clip` | off | Skip Tier 3B CLIP semantic indexing during ingest or queue processing |

### 13.2 Local Ingestion, Semantic Search & Face Lookup

The local pipeline processes every media asset through an ordered cascade:

1. **Tier 1 (Exact & Forensics):** `SHA-256` deduplication + EXIF metadata extraction (camera make/model, timestamps, GPS coordinates, software tags).
2. **Tier 2 (Perceptual):** 256-bit `PDQ` hash + `MIH256` (Multi-Index Hashing) for millisecond near-duplicate and repost matching.
3. **Tier 3A (Faces):** SCRFD detection + 5-point landmark alignment + ArcFace 512-D embeddings + incremental agglomerative clustering.
4. **Tier 3B (Semantic):** `FastEmbed` `CLIP ViT-B/32` image/text embeddings for zero-shot visual retrieval.
5. **Videos:** `ffmpeg` scene-change keyframe extraction (up to 25 keyframes per video, fallback every 5 s) fed through Tiers 2–3B.

```bash
# Ingest a file, directory, or public URL (optionally tagged to a case)
python main.py --vision-ingest ./evidence_photos --vision-case acme
python main.py --vision-ingest https://example.com/photo.jpg --det-size 960 --face-profile high_precision

# Drain pending Tier 3A / Tier 3B queues sequentially
python main.py --vision-process

# Natural-language CLIP semantic search across local images and video keyframes
python main.py --vision-search-text "red motorcycle" --vision-case acme

# Hybrid visual lookup (SHA-256 + PDQ + CLIP similarity)
python main.py --vision-search-image ./reference.jpg

# Biometric face lookup (calibrated similarity tiers: High >= 0.50, Review Required 0.38..0.49)
python main.py --vision-search-face ./portrait.jpg

# List recurring face clusters across indexed media
python main.py --vision-clusters
```

> **Analyst review guarantee:** Face matches are never presented as absolute proof. Scores are calibrated into **High** (`>= 0.50` cosine similarity) and **Review Required** (`0.38–0.49`) tiers with side-by-side aligned crops for human verification.

### 13.3 Web Facial Discovery

Find where a subject's photographs or face appear across the public web — and automatically verify every discovered candidate locally so visually unrelated false positives are filtered out:

```bash
# Search from a single photo, a reference folder, a public URL, or a local face cluster
python main.py --vision-web-search ./photos --vision-hint "Jane Doe" --vision-report hunt.html
python main.py --vision-web-search cluster:1 --vision-max-probes 3 --vision-case acme
```

#### How the hunter works

1. **Multi-probe reference building:** extracts aligned ArcFace embeddings, `PDQ` Dihedral D4 hashes, and (when needed) `CLIP` embeddings from up to `--vision-max-probes` (default `3`) representative photos.
2. **Multi-source candidate discovery:**
   - Reverse image engines: **SerpApi Google Lens** (`SERPAPI_API_KEY`), **Yandex CBIR** (including *Sites*-tab expansion and SmartCaptcha cooldown), **Bing Visual Search** (`BING_VISUAL_SEARCH_KEY`), and **TinEye** (`TINEYE_API_KEY`).
   - Contextual web image discovery (when `--vision-hint` is supplied): queries **Tavily**, **Exa**, **Brave**, and **DuckDuckGo**, extracting `<img>`, OpenGraph/Twitter meta tags, inline/embedded CSS `background-image: url(...)`, plus HTML forensic context (`alt`, `<figcaption>`, `published_at`).
3. **Multi-layer local anti-evasion verification:**
   - **Exact & Dihedral D4 `PDQ`:** catches exact reposts, crops, re-encodings, and horizontal mirrors/rotations.
   - **ArcFace flip-augmentation:** compares both the original and horizontally flipped face alignment so mirrored selfies still match.
   - **Sequential 0-face `CLIP` fallback:** when a probe or candidate has no detectable face (e.g. silhouette, back view, object/scene), evaluates visual similarity with local `CLIP` after freeing the face model.
4. **Findings Hub & Watchlist integration:** confirmed URLs, extracted social handles, and Watchlist alerts feed straight back into the session and offline HTML report.

### 13.4 Direct 1:1 Forensic Comparison

Compare any two photos (local files or public URLs) side by side without ingesting them into a full batch:

```bash
python main.py --vision-compare ./photo_a.jpg ./photo_b.jpg --vision-report compare.html
```

Produces:
- Exact `SHA-256` match check and EXIF comparison.
- `PDQ` **Dihedral D4** minimum Hamming distance across all 8 mirror/rotation orientations (reporting which transform matched).
- Pairwise **ArcFace** cosine similarity matrix across every detected face in both images (with horizontal-flip augmentation) plus annotated bounding-box overlays.
- Sequential 0-face **CLIP** visual similarity fallback when either image contains no detectable faces.

### 13.5 Sociometric Co-Occurrence

Discover which other recurring face clusters appear **in the same logical event** as a target cluster or reference photo:

```bash
python main.py --vision-associates cluster:1 --vision-case acme --vision-report associates.html
python main.py --vision-associates ./portrait.jpg
```

- **Logical-event grouping:** collapses video keyframes and duplicate reposts so one video clip does not artificially inflate an associate's score.
- **Collage separation:** detects multi-panel grid collages and classifies them separately as `COLLAGE_COOCCURRENCE` rather than physical co-presence.
- **Crowd attenuation:** scales down co-occurrence weight for crowded frames (6+ faces) so background bystanders do not outrank close associates.
- **Identity Graph enrichment:** verified co-appearances feed `visual_cooccurrence` edges (`w = 0.35`) into `IdentityGraph`.

### 13.6 Bounded Domain & RSS/Atom Visual Crawler

Actively scan a single website or RSS/Atom feed (or a file listing feed URLs) either in **hunt mode** (with `--vision-target`, recording only matches) or **index mode** (without `--vision-target`, indexing face-bearing imagery locally):

```bash
# Hunt for a face cluster across a news/org domain
python main.py --vision-crawl-domain https://example.org \
  --vision-target cluster:1 --vision-max-depth 2 --vision-max-pages 30

# Include subdomains or opt out of robots.txt Disallow rules explicitly
python main.py --vision-crawl-domain https://example.org \
  --vision-target ./probe.jpg --include-subdomains --ignore-robots

# Monitor an RSS/Atom feed or a newline-delimited list of feed URLs
python main.py --vision-crawl-rss https://example.org/feed.xml --vision-target cluster:1
```

Key safeguards and optimisations:
- **Polite by default:** parses `robots.txt` (`Sitemap:`, `Disallow`, `Crawl-delay`) and enforces SSRF guards (`core/net_safety.py`).
- **XXE-safe XML parsing:** strips `DOCTYPE`/`ENTITY` declarations before parsing sitemaps and RSS/Atom feeds.
- **14-day `no-face` cache:** image URLs verified to contain zero faces are cached for 14 days (`checked_web_images`) so recurring crawls skip re-downloading banners, icons, and landscapes; URLs that *do* contain faces reuse their persisted `vision.db` embeddings directly against any new `--vision-target`.

### 13.7 Persistent Biometric Watchlist & Cluster Curation

Pin high-priority subjects to a standalone **Watchlist** (`watchlist_targets` / `watchlist_hits`) that survives full face-cluster rebuilds (`reset_clusters()`), and manually curate clusters when needed:

```bash
# Pin a cluster, single photo, or folder to the persistent Watchlist
python main.py --vision-watch-add cluster:1 --vision-watch-label "Subject Alpha"

# View active Watchlist targets and pending/confirmed alerts
python main.py --vision-watch-list

# Triage an alert: confirm or dismiss (dismissed hits suppress repeat notifications)
python main.py --vision-watch-review 4 confirm
python main.py --vision-watch-review 5 dismiss

# Remove a target from the Watchlist
python main.py --vision-watch-remove 1

# Curate face clusters manually
python main.py --vision-cluster-label 1 "Jane Doe"
python main.py --vision-cluster-merge 1 7          # merge cluster 7 into cluster 1
python main.py --vision-cluster-exclude 42         # split face #42 out + store persistent CANNOT_LINK
```

Every newly ingested image, background worker batch, web facial hunt, and domain/RSS crawl automatically evaluates detected faces against active Watchlist targets and surfaces alerts in both the terminal and offline HTML reports.

### 13.8 Perceptual Near-Duplicates & Index Maintenance

#### Perceptual near-duplicate & mirrored repost clustering

```bash
# Non-destructive clustering of perceptual near-duplicates & D4 mirrors/rotations
python main.py --vision-dupes
python main.py --vision-dupes --pdq-threshold 90%
python main.py --vision-dupes --pdq-threshold 25b --no-dihedral
```

Uses **medoid anti-chaining** over `MIH256` so transitive chains of loosely similar images never collapse into one mega-group, never deletes any files, and accepts thresholds in either similarity percentage (`90%`) or Hamming bits (`25b`).

#### Database pruning & multi-machine merging

```bash
# Remove orphaned vision.db rows whose files no longer exist on disk (preserves Watchlist targets)
python main.py --vision-prune

# Merge an external vision.db from another workstation or investigation (zero re-inference)
python main.py --vision-merge /path/to/other_vision.db
```

`--vision-merge` opens the source database read-only, copies pre-computed `PDQ`, `ArcFace`, and `CLIP` embeddings directly (no model inference required), links media files via same-filesystem hardlinks (falling back to atomic `0o600` copies across filesystems), and rebuilds `MIH256` indexes automatically.

### 13.9 Offline HTML Reports & Interactive TUI

Generate a **self-contained offline HTML report** (zero external CDN calls, safe for air-gapped handoff) containing Watchlist alert banners, face cluster cards, aligned crops, EXIF/GPS tables, web sightings, sociometric associates, or 1:1 comparison bounding boxes:

```bash
python main.py --vision-report visual_case_report.html --vision-case acme
```

Every workflow above is also accessible interactively via Main menu → **Visual Intelligence** (`web-hunt`, `compare`, `associates`, `crawl`, `watchlist`, `dupes`, `maintain`, `ingest`, `text`, `face`, `image`, `clusters`, `process`, `report`, `status`, `pull`).

---

## 14. Case Management

### Saving

After running a search, type `save` at the results prompt:

```
> save
Enter case name: jdoe-investigation-2025-03
✓ Case 'jdoe-investigation-2025-03' saved (47 results)
```

If the name exists, you'll be asked to confirm overwrite:

```
Case 'jdoe-investigation-2025-03' already exists. Overwrite? [y/N]
```

From the command line, use `--save-case NAME`, which refuses a name that already exists.

A saved case holds the results, every finding from the session with its source, tool, date, content hash and confidence, and the planner report. Findings from recon, such as subdomains and IPs, and Identity Graph results are saved too. Visual media indexed with `--vision-case NAME` are tracked in `outputs/vision/vision.db` and support cross-case visual duplicate and face matching (`--cross-cases`).

### Listing & Reviewing the evidence

List all saved cases from the command line:

```bash
python main.py --list-cases
```

Type `evidence` at the results prompt to list what the session has found and where each value came from. The `excel` command includes the same data in an `Extracted` sheet.

### Loading

```bash
python main.py --load-case
python main.py --load-case jdoe-investigation-2025-03
```

Or main menu → **Load Saved Case**.

You'll see all cases with timestamps:

```
╭──┬───────────────────────────────────┬─────────────────────╮
│ #│ Name                              │ Created             │
├──┼───────────────────────────────────┼─────────────────────┤
│ 1│ jdoe-investigation-2025-03        │ 2025-03-14 18:42:01 │
│ 2│ acme-corp-recon                   │ 2025-03-10 09:15:22 │
│ 3│ phishing-campaign-leak            │ 2025-02-28 23:11:09 │
╰──┴───────────────────────────────────┴─────────────────────╯
```

Pick by ID; results and findings are restored, the Findings Hub is refilled, and the analysis menu opens.

### Updating

After loading a case, run additional searches. New results are merged. Type `save` again to update.

### Deleting

```bash
python main.py --delete-case oldcase
```

Or via TUI: Main menu → **Delete Saved Case** (or **Load Saved Case** → pick → delete).

---

## 15. Export Formats

### Excel (`.xlsx`)

```bash
python main.py -q "query" --excel results.xlsx
```

Features:
- Styled header row (bold, coloured background)
- Alternating row colours for readability
- Clickable hyperlinks in URL column
- Auto-fit column widths
- Saved to `outputs/reports/`

### CSV (`.csv`)

```bash
python main.py -q "query" --csv results.csv
```

Plain comma-separated. Opens cleanly in Excel, LibreOffice, pandas, R.

### JSON (`.json`)

```bash
python main.py -q "query" --json results.json
```

Structured array of objects:

```json
[
  {"id": 1, "title": "…", "description": "…", "link": "https://…"},
  {"id": 2, ...}
]
```

### HTML (`.html`)

```bash
python main.py -q "query" --html report.html
```

Self-contained styled report. No external assets — share it via email.

### Multiple at once

```bash
python main.py -q "query" --excel out.xlsx --json out.json --html out.html
```

### Deep searches

With `--deep`, `-e`, `-t` or `-p`, exports also include every value found, with its category, confidence, source page, tool and date. Excel and CSV add the SHA-256 of the text it came from:

| Format | Where the extracted values go |
|---|---|
| Excel | `Extracted` sheet |
| HTML | `Extracted data` section |
| JSON | `{"results": [...], "extracted": [...]}` instead of the plain result list |
| CSV | A second file, `<name>_extracted.csv` |

These files can hold personal data and leaked secrets in plain text, so store and share them with care. If the search fails, nothing is exported.

---

## 16. Cache Management

### Inspect

```bash
python main.py --cache-stats
```

Shows hits, misses, hit ratio, row counts per namespace, DB file size.

### Clear

```bash
python main.py --cache-clear              # everything
python main.py --cache-clear search       # just SERPs
python main.py --cache-clear http_text    # just page content
python main.py --cache-clear hibp_account # invalidate breach lookups
python main.py --cache-clear wayback      # rare — archives are immutable
```

### Bypass

```bash
SCANNUS_CACHE_DISABLE=1 python main.py …
```

When the env var is set:
- All `get()` returns `None` (cache miss)
- All `set()` is a no-op
- Network calls always execute

### Programmatic access

```python
from core.cache import get_cache, cached_call

cache = get_cache()
cache.set("custom", "key1", {"data": "…"}, ttl=3600)
value = cache.get("custom", "key1")

# High-level helper
result = cached_call(
    "namespace",
    ["key", "parts"],
    lambda: expensive_function(),
    ttl=86400,
)
```

---

## 17. Investigation Recipes

End-to-end workflows combining multiple ScannUs features.

### Recipe 1: Investigating a leaked employee email

Goal: someone sent you `target@acme.com` as a phishing lead. Find out who they are, what they have access to, whether their credentials have leaked.

```bash
# 1. Has the email been in any breach?
python main.py --hibp-account target@acme.com

# 2. What's the company's security posture?
python main.py --recon acme.com

# 3. Are there other emails in the same pattern?
python main.py -q '"target" site:acme.com' --deep

# 4. Find the person's social accounts
python main.py --username-enum target

# 5. Save everything
python main.py -i      # → save → "target-acme-investigation"
```

Or let the AI planner orchestrate it:

```bash
python main.py -p "Investigate target@acme.com — breaches, social presence, company security posture, related PII"
```

### Recipe 2: Reconnaissance for a security engagement

```bash
python main.py --recon target.com --json recon.json
python main.py --hibp-domain target.com
python main.py -q "site:target.com filetype:pdf" --pages 3 --excel pdfs.xlsx
python main.py -q "site:target.com inurl:admin OR inurl:login"
```

### Recipe 3: Historic page recovery

A page has been edited; find what was removed.

```bash
python main.py -i
# Main menu → Direct Search → "site:target.com/team"
# Pick result → Wayback Machine history → note two interesting timestamps
# Use AI Query Planner with goal:
#   "Diff the team page between 2018 and now and extract any PII from the older version"
```

The planner will invoke `wayback_diff` and `wayback_extract` in sequence.

### Recipe 4: Verify a suspicious image

Someone sent you a photo of "[Person X]". Verify whether it is original or reused elsewhere, or compare it directly against a known reference photo.

```bash
# Public URL quick reverse lookup
python main.py -rev https://example.com/suspicious.jpg

# Local photo web facial hunt with local ArcFace + PDQ Dihedral verification
python main.py --vision-web-search ./suspicious.jpg --vision-hint "Person X" --vision-report verify.html

# Direct 1:1 forensic comparison against a known reference portrait
python main.py --vision-compare ./suspicious.jpg ./known_reference.jpg --vision-report compare.html
```

Multi-engine reverse search surfaces prior appearances (with timestamps when available), while `--vision-web-search` and `--vision-compare` verify identity locally using 256-bit `PDQ` Dihedral D4 and ArcFace flip-augmentation.

### Recipe 5: Password hygiene audit

For a list of your own old passwords (stored offline), check each against HIBP without ever sending them anywhere:

```bash
for pw in "p1" "p2" "p3"; do
  echo "$pw" | python main.py --hibp-password
done
```

Each invocation hashes locally and only sends the 5-char prefix.

### Recipe 6: Investigation handoff

You've done some work. Now hand it off to a colleague.

```bash
python main.py -i
# Run searches, deep-extract URLs, build PII tables
# → save → "case-2025-03-acme"

# Then export everything for the colleague:
python main.py -q "<original query>" --excel handoff.xlsx --html handoff.html --json handoff.json
```

The colleague can later `--load-case` to pick up exactly where you left off.

### Recipe 7: Tracking a handle rename & alias network

Goal: a subject used `@old_handle` on one platform; trace renamed accounts, linked personas, and cross-case overlaps.

```bash
python main.py --identity-graph old_handle --max-pivots 2 --cross-cases --ai
```

Inspect the Noisy-OR evidence table in the terminal and open the interactive Pyvis HTML graph written to `outputs/graphs/`.

### Recipe 8: Hunting a subject's photos online & monitoring a site/RSS feed

```bash
# 1. Ingest reference photos into a case and pin the primary cluster to the Watchlist
python main.py --vision-ingest ./subject_refs --vision-case case-alpha
python main.py --vision-clusters --vision-case case-alpha
python main.py --vision-watch-add cluster:1 --vision-watch-label "Subject Alpha"

# 2. Hunt across reverse-image engines & web search with local biometric verification
python main.py --vision-web-search cluster:1 --vision-hint "Subject Alpha" \
  --vision-case case-alpha --vision-report web_hunt.html

# 3. Scan an organisation's site or RSS feed for matching appearances
python main.py --vision-crawl-domain https://example.org --vision-target cluster:1 --vision-max-depth 2
python main.py --vision-crawl-rss https://example.org/news.xml --vision-target cluster:1

# 4. Identify recurring co-appearing associates & export a single offline HTML dossier
python main.py --vision-associates cluster:1 --vision-case case-alpha --vision-report dossier.html
```

---

## 18. Troubleshooting

### "Firefox not found" / "geckodriver missing"

Selenium needs Firefox + geckodriver in `PATH`. On Linux:

```bash
sudo apt install firefox-esr
# geckodriver: download from github.com/mozilla/geckodriver/releases
# place in /usr/local/bin/
```

On Termux:

```bash
pkg install firefox geckodriver
```

ScannUs will look for geckodriver at `/data/data/com.termux/files/usr/bin/geckodriver` first; otherwise it falls back to PATH-based discovery.

### "Playwright Chromium not installed"

```bash
playwright install chromium
```

If you can't install Playwright (e.g. Termux), ScannUs falls back to Selenium Firefox automatically.

### "GOOGLE_API_KEY_FOR_GEMINI is missing"

Run the wizard:

```bash
python main.py -c
```

Or edit `.env` directly. Get a free key at https://aistudio.google.com.

### "Ollama daemon not reachable at http://localhost:11434"

Start the daemon:

```bash
ollama serve &
ollama pull llama3      # if you haven't already
```

Or point to a remote Ollama:

```bash
export OLLAMA_HOST=http://10.0.0.5:11434
python main.py -i
```

### "ANTHROPIC_API_KEY not set"

```bash
python main.py -c
# (enter your key in the Anthropic section)
```

Or:

```bash
export ANTHROPIC_API_KEY=sk-ant-…
python main.py -i
```

### Cache returning stale data

```bash
python main.py --cache-clear <namespace>
```

Or bypass entirely:

```bash
SCANNUS_CACHE_DISABLE=1 python main.py …
```

### "Module not found: phonenumbers" / "Module not found: pycryptodome"

```bash
pip install -e .
```

If you're on Termux and a wheel won't build, try:

```bash
pip install --no-build-isolation phonenumbers
```

### Selenium tests open a browser window

Make sure you're not setting `MOZ_HEADLESS=0`. Headless is the default; if it's been overridden, unset:

```bash
unset MOZ_HEADLESS
```

### "Maigret installation fails"

Maigret pins `aiohttp==3.8.x` which has no aarch64-android wheels. **Use Sherlock instead on Termux**:

```bash
python main.py --username-enum jdoe88 --enum-backend sherlock
```

### Excessive log output

ScannUs is intentionally verbose for transparency. To quiet it:

```bash
python main.py … 2>/dev/null         # suppress warnings
python main.py … 2>&1 | tail -n 20   # last 20 lines only
```

### "Visual Intelligence optional dependencies not installed"

Install the `vision` extra and pre-fetch verified ONNX weights:

```bash
pip install -e ".[vision]"
python main.py --vision-pull-models
```

### Video keyframes are skipped during `--vision-ingest`

Install `ffmpeg` on your `PATH` (e.g. `sudo apt install ffmpeg` or `brew install ffmpeg`). Images do not require `ffmpeg`.

### "Blocked private/loopback URL" (SSRF protection)

By default ScannUs blocks outbound HTTP fetches to private, loopback, and link-local addresses (`127.0.0.0/8`, `10.0.0.0/8`, `169.254.0.0/16`, etc.). If you are intentionally inspecting a local test server or lab host, pass `--allow-private`.

---

## 19. FAQ

**Q: Is ScannUs legal to use?**

A: ScannUs only queries publicly accessible data: search engines, the Internet Archive, public CT logs, public WHOIS records, etc. Whether your *use* is legal depends on your jurisdiction and the purpose. Authorised security testing, journalism, lawful OSINT, and personal account-hygiene audits are typical fair uses. Targeting individuals or systems without authorisation may violate computer-misuse, anti-stalking, or data-protection laws in your country. **You are responsible for compliance.**

**Q: Does ScannUs store my queries or send them to a server?**

A: No. ScannUs runs entirely on your machine. The only outbound traffic is:
- Your direct queries to the search engines you've configured
- HIBP API requests (for breach lookups)
- Wayback Machine requests
- Optional AI provider calls (Gemini/OpenAI/Claude) if you use AI features
- Optional Ollama calls (local, your daemon)

No telemetry, no analytics, no "phone home."

**Q: How much do API costs add up to?**

Rough estimates for moderate use (50 investigations/month):

| Service | Cost |
|---|---|
| Gemini | Free (Free tier has generous limits) |
| OpenAI GPT-4o | ~$2-5/month |
| Anthropic Claude | ~$2-5/month |
| Ollama | $0 (local) |
| HIBP (paid) | $3.50/month flat |
| Brave Search | $5 free credit per month (about 1,000 queries), then $5 per 1,000 |
| Tavily | 1,000 free credits a month; each ScannUs search spends 1 |
| Exa | $10 free credit a month; $0.007 per search of up to 10 results and $0.001 per extra result |
| Shodan | $59/month for the basic plan |
| SerpApi (optional) | Free tier (100 searches/month) for Google Lens reverse image & web face hunt |
| Visual Intelligence (local) | $0 — ONNX faces, PDQ, CLIP, compare, sociometrics, watchlist & crawls run locally |

You can run ScannUs with **zero paid services** by sticking to DuckDuckGo + free HIBP endpoints + local Visual Intelligence + Ollama for AI.

**Q: Will the cache make me miss new results?**

Default TTLs are conservative:
- 24h for SERPs (search results don't drift fast)
- 6h for page content
- 1h for DNS

If you suspect stale data, `--cache-clear <namespace>` and re-run. Wayback snapshots are cached for 30 days because they're immutable by design.

**Q: Can I run ScannUs in a Docker container?**

There's no official Dockerfile yet, but a minimal one works:

```dockerfile
FROM python:3.12-slim
RUN apt-get update && apt-get install -y firefox-esr
RUN wget https://github.com/mozilla/geckodriver/releases/download/v0.34.0/geckodriver-v0.34.0-linux64.tar.gz \
    && tar -xzf geckodriver-v0.34.0-linux64.tar.gz \
    && mv geckodriver /usr/local/bin/
WORKDIR /app
COPY . .
RUN pip install .
RUN python -m spacy download en_core_web_lg
CMD ["python", "main.py", "-i"]
```

**Q: How do I add a new search engine?**

Implement a class in `search/engines/` that exposes:

```python
def search(query: str, pages: int, start_page: int, lang: str) -> list[dict]:
    # return [{"title": ..., "link": ..., "description": ...}, ...]
```

Register it in `cli/actions.py:get_search_engine()` and `cli/menus.py:_ENGINE_CHOICES`.

**Q: How do I add a new AI provider?**

Implement a class with `generate(prompt)` + `stream(prompt, render)` in `core/providers.py` (re-exported via `core/ai_agent.py`). Register it in `cli/menus.py:select_ia_agent()`. The provider must:

1. Yield text chunks from `stream()`
2. Return the joined string from `generate()`

**Q: How do I add a new tool to the AI Query Planner?**

1. Implement the function in the appropriate module (`analysis/`, `search/`, etc.)
2. Add a catalog entry in `core/planner.py:TOOL_CATALOG` with `desc` and `args`
3. Write a `_dispatch_<name>(args, ia_agent)` function that returns `{status, summary, data}`
4. Register it in `core/planner.py:TOOL_DISPATCH`

That's it — the planner will auto-discover it from `TOOL_CATALOG`.

**Q: Can I script ScannUs from Python?**

Yes:

```python
from analysis.hibp import check_account
from analysis.domain_osint import domain_recon
from analysis.advanced_osint import wayback_fetch_snapshot

# Use any module function directly
result = check_account("target@example.com")
recon  = domain_recon("example.com")
snap   = wayback_fetch_snapshot("https://example.com", "2020")
```

All cached calls work transparently — no need to wire up the cache yourself.

---

## 20. Glossary

| Term | Definition |
|---|---|
| **ArcFace / SCRFD** | ONNX face detector (SCRFD) and 512-D face recognition embedder (ArcFace) run locally for biometric verification and clustering |
| **CDX** | Internet Archive's snapshot index API |
| **CLIP** | Contrastive Language-Image Pretraining — local vision-text embedding model used for natural-language image search and 0-face visual fallback |
| **CT log** | Certificate Transparency log — public, append-only registry of issued TLS certs. crt.sh is a frontend. |
| **Deep search** | ScannUs's `--deep` mode: search, then crawl each result URL and extract PII |
| **Dihedral D4** | The 8 planar symmetry orientations of an image (rotations and horizontal/vertical reflections), used by `PDQ` to catch mirrored or rotated reposts |
| **DKIM** | DomainKeys Identified Mail — email authentication via DNS-published public keys |
| **Dork** | A search query using advanced operators (`site:`, `filetype:`, etc.) to find non-obvious content |
| **EIP-55** | Ethereum address mixed-case checksum scheme |
| **HIBP** | Have I Been Pwned — Troy Hunt's breach intelligence database |
| **k-anonymity** | Privacy-preserving lookup: send a hash prefix, match the suffix locally. Used by Pwned Passwords. |
| **MIH256** | Multi-Index Hashing over 256-bit binary `PDQ` hashes (16 × 16-bit buckets) for fast exact-radius near-duplicate lookups |
| **Noisy-OR** | Probabilistic aggregation formula `1 - prod(1 - w_i)` used by `IdentityGraph` to combine independent correlation signals transparently |
| **OSINT** | Open-Source Intelligence: gathering info from public sources |
| **PDQ** | Meta's 256-bit perceptual image hash robust to resizing, recompression, and minor edits |
| **PEM** | Privacy-Enhanced Mail — text format for cryptographic keys (`-----BEGIN…-----` blocks) |
| **PII** | Personally Identifiable Information |
| **Plan** | A step-by-step investigation run by the AI Query Planner |
| **PWA / SPA** | Single-Page Application — JS-rendered site that static HTTP can't see |
| **ReAct** | Reasoning + Acting: an LLM agent pattern that interleaves planning, action, and observation |
| **SAN** | Subject Alternative Name — additional hostnames covered by a TLS cert |
| **SPF / DMARC** | Email authentication via DNS TXT records |
| **SSRF** | Server-Side Request Forgery — mitigated by blocking private/loopback/link-local outbound targets unless `--allow-private` is passed |
| **TUI** | Text User Interface (the interactive menu) |
| **WAL** | Write-Ahead Log — SQLite journal mode that enables concurrent reads |
| **Wayback** | The Internet Archive's snapshot service |

---

<div align="center">

**Happy investigating.**

For bug reports and feature requests, see the [GitHub repository](https://github.com/kahz12/scannus/issues).

</div>
