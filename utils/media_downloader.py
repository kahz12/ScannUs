import os
import re
import json
import shutil
import hashlib
import asyncio
import tempfile
import zipfile
import time
import subprocess
import requests
from urllib.parse import urljoin, urlparse
from bs4 import BeautifulSoup
from concurrent.futures import ThreadPoolExecutor, as_completed
from rich.progress import (
    Progress, BarColumn,
    TransferSpeedColumn, TimeRemainingColumn, TaskProgressColumn, TextColumn
)
from rich.table import Table
from rich.box import ROUNDED
from cli.ui import console, THEME, print_info, print_warn, print_success
from core.config import DIR_MEDIA
from core.logging_setup import get_logger
from core.net_safety import UnsafeURLError, validate_target_url
from core.throttle import _parse_retry_after
from utils.browser import headless_firefox, scroll_to_bottom

_log = get_logger(__name__)

# aiohttp is optional — fall back to ThreadPoolExecutor if absent.
try:
    import aiohttp  # type: ignore
    _HAS_AIOHTTP = True
except ImportError:
    _HAS_AIOHTTP = False

# Minimum file size in bytes to filter out tracking pixels, spacers, and favicons.
MIN_FILE_SIZE_BYTES = 5 * 1024  # 5 KB

# Maps MIME type prefixes to (subdirectory, file extension) tuples.
MIME_MAP = {
    'image/jpeg':       ('images', '.jpg'),
    'image/png':        ('images', '.png'),
    'image/gif':        ('images', '.gif'),
    'image/webp':       ('images', '.webp'),
    'image/svg+xml':    ('images', '.svg'),
    'image/bmp':        ('images', '.bmp'),
    'image/tiff':       ('images', '.tiff'),
    'video/mp4':        ('videos', '.mp4'),
    'video/webm':       ('videos', '.webm'),
    'video/ogg':        ('videos', '.ogv'),
    'video/quicktime':  ('videos', '.mov'),
    'audio/mpeg':       ('audio',  '.mp3'),
    'audio/ogg':        ('audio',  '.ogg'),
    'audio/wav':        ('audio',  '.wav'),
    'audio/webm':       ('audio',  '.weba'),
    'application/pdf':  ('docs',   '.pdf'),
}


def _safe_mime_ext(mime: str, fallback_ext: str) -> str:
    """Extracts a filesystem-safe extension from a MIME subtype."""
    parts = mime.split("/", 1)
    if len(parts) < 2:
        return fallback_ext
    subtype = parts[1].split("+", 1)[0]
    cleaned = re.sub(r"[^a-z0-9-]+", "", subtype).strip("-")[:16]
    return f".{cleaned}" if cleaned else fallback_ext


def _safe_filename_part(name: str, fallback: str = "media") -> str:
    """Strips path separators and unsafe characters from a filename stem."""
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name or "").strip("._")
    if not cleaned or cleaned in (".", ".."):
        return fallback
    return cleaned[:120]


def _resolve_mime_info(content_type: str, fallback_ext: str = '.bin') -> tuple[str, str]:
    """
    Resolves the target subdirectory and file extension from a Content-Type header.

    Args:
        content_type: Raw Content-Type string (e.g., 'image/png; charset=utf-8').
        fallback_ext:  Extension to use if no MIME mapping is found.

    Returns:
        Tuple of (subdirectory_name, file_extension).
    """
    if not content_type:
        return 'other', fallback_ext

    # Normalize: strip parameters like '; charset=utf-8'
    mime = content_type.split(';')[0].strip().lower()

    if mime in MIME_MAP:
        return MIME_MAP[mime]

    # Generic fallback by major type (sanitised against path traversal / junk)
    if mime.startswith('image/'):
        return 'images', _safe_mime_ext(mime, fallback_ext)
    if mime.startswith('video/'):
        return 'videos', _safe_mime_ext(mime, fallback_ext)
    if mime.startswith('audio/'):
        return 'audio', _safe_mime_ext(mime, fallback_ext)

    return 'other', fallback_ext


def _build_filename(media_url: str, content_type: str) -> tuple[str, str]:
    """
    Derives a filesystem-safe filename and target subdirectory from the media URL
    and its Content-Type header.

    Args:
        media_url:    Fully-qualified URL of the media asset.
        content_type: Content-Type value from the HTTP response headers.

    Returns:
        Tuple of (subdirectory_name, filename_with_extension).
    """
    parsed = urlparse(media_url)
    base_name = os.path.basename(parsed.path.rstrip("/"))

    # Strip existing extension to allow MIME-derived extension to take precedence
    raw_stem, raw_ext = os.path.splitext(base_name)
    stem = _safe_filename_part(raw_stem, fallback="media")
    clean_ext = re.sub(r"[^A-Za-z0-9-]+", "", raw_ext.lstrip(".")).lower()[:12]
    existing_ext = f".{clean_ext}" if clean_ext else ""

    subdir, mime_ext = _resolve_mime_info(content_type, fallback_ext=existing_ext or '.bin')

    # Keep URL-derived name if it already has a valid extension, otherwise apply MIME ext
    final_ext = existing_ext if existing_ext else mime_ext
    file_name = stem + final_ext

    return subdir, file_name


def _fetch_with_retry(url: str, headers: dict, max_retries: int = 3,
                      base_delay: float = 1.0, timeout: int = 20) -> requests.Response:
    """
    Performs an HTTP GET with exponential backoff retry on transient failures.

    Retry is triggered for connection failures and 429, 500, 502, 503 and 504
    status codes. Any other failure status is permanent and raised at once.

    Args:
        url:         Target URL.
        headers:     HTTP headers for the request.
        max_retries: Maximum number of retry attempts (not counting the first try).
        base_delay:  Base wait time in seconds for the first retry (doubles each time).
        timeout:     Per-request timeout in seconds.

    Returns:
        The successful Response object.

    Raises:
        requests.exceptions.RequestException: On a permanent failure, or when
        all attempts are exhausted.
    """
    retryable_status_codes = {429, 500, 502, 503, 504}

    for attempt in range(max_retries + 1):
        response = None
        try:
            response = requests.get(url, headers=headers, stream=True, timeout=timeout)
            response.raise_for_status()
            return response

        except requests.exceptions.RequestException:
            permanent = response is not None and response.status_code not in retryable_status_codes
            if permanent or attempt == max_retries:
                raise
            retry_hdr = (
                response.headers.get("Retry-After")
                if response is not None and getattr(response, "headers", None)
                else None
            )
            wait = _parse_retry_after(retry_hdr, base_delay * (2 ** attempt))
            console.print(
                f"  [dim]Retry {attempt + 1}/{max_retries} for {url[:60]}… "
                f"waiting {wait:.0f}s[/dim]"
            )
            time.sleep(wait)


def _parse_content_length(headers) -> int:
    """Safely parses a Content-Length header, returning 0 if missing or invalid."""
    raw = headers.get("content-length") if headers else None
    if not raw:
        return 0
    try:
        return max(0, int(str(raw).strip()))
    except (TypeError, ValueError):
        return 0


def _open_unique_binary(directory: str, file_name: str):
    """
    Atomically opens a new binary file in ``directory`` without clobbering
    existing files (safe under concurrent threads/tasks). Returns ``(file, path)``.
    """
    stem, ext = os.path.splitext(file_name)
    candidate = os.path.join(directory, file_name)
    suffix = 0
    while True:
        try:
            return open(candidate, "xb"), candidate
        except FileExistsError:
            suffix += 1
            candidate = os.path.join(directory, f"{stem}_{suffix}{ext}")


def _extract_media_urls_from_html(html: str, base_url: str, media_type: str) -> list[str]:
    """Extracts and deduplicates media URLs from HTML markup."""
    soup = BeautifulSoup(html, "html.parser")
    media_urls: list[str] = []

    tag_map = {
        "images": ["img"],
        "videos": ["video", "source"],
        "audio":  ["audio", "source"],
        "all":    ["img", "video", "audio", "source"],
    }
    tags_to_find = tag_map.get(media_type, tag_map["all"])

    for tag in soup.find_all(tags_to_find):
        for attr in ("src", "data-src", "data-lazy-src"):
            src = tag.get(attr)
            if src and not src.startswith("data:"):
                media_urls.append(urljoin(base_url, src))

        # srcset="img-400.jpg 400w, img-800.jpg 800w" — pick the highest resolution
        srcset = tag.get("srcset")
        if srcset:
            candidates = [s.strip().split()[0] for s in srcset.split(",") if s.strip()]
            if candidates:
                media_urls.append(urljoin(base_url, candidates[-1]))

    if media_type in ("images", "all"):
        css_url_pattern = re.compile(r'url\(["\']?([^"\')\s]+)["\']?\)', re.IGNORECASE)
        for tag in soup.find_all(style=True):
            for match in css_url_pattern.finditer(tag["style"]):
                raw = match.group(1)
                if not raw.startswith("data:"):
                    media_urls.append(urljoin(base_url, raw))

    return list(dict.fromkeys(media_urls))


def _download_single(media_url: str, temp_dir: str, headers: dict,
                     progress: Progress, overall_task_id,
                     min_size: int = MIN_FILE_SIZE_BYTES,
                     max_retries: int = 3,
                     force_subdir: str | None = None) -> tuple[bool, str]:
    """
    Downloads a single media asset to a temporary directory with size filtering
    and automatic retry with exponential backoff.

    Args:
        media_url:       URL of the asset to fetch.
        temp_dir:        Local directory to write the downloaded file into.
        headers:         HTTP headers to send with the request.
        progress:        Shared Rich Progress instance for updating the global bar.
        overall_task_id: ID of the overall progress task to advance.
        min_size:        Minimum acceptable file size in bytes.
        max_retries:     Maximum number of retry attempts on transient failures.
        force_subdir:    Optional subdirectory override (e.g. ``"videos"``).

    Returns:
        Tuple of (success: bool, message: str).
    """
    try:
        # Transient failures (connection, 429, 5xx) are retried with
        # exponential backoff inside _fetch_with_retry.
        response = _fetch_with_retry(media_url, headers, max_retries=max_retries)

        content_type = response.headers.get('content-type', '')
        content_length = _parse_content_length(response.headers)

        # Minimum size filter, against tracking pixels, spacers and favicons.
        # A declared Content-Length below the threshold is rejected before the
        # body is read; an undeclared size is checked on disk after download.
        if content_length and content_length < min_size:
            progress.advance(overall_task_id)
            return False, f"Skipped (too small: {content_length}B < {min_size}B): {media_url}"

        subdir, file_name = _build_filename(media_url, content_type)
        subdir = force_subdir or subdir

        # Ensure subdirectory exists inside temp_dir (e.g., temp/images/, temp/videos/)
        subdir_path = os.path.join(temp_dir, subdir)
        os.makedirs(subdir_path, exist_ok=True)

        f, file_path = _open_unique_binary(subdir_path, file_name)
        try:
            with f:
                for chunk in response.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)
        except BaseException:
            try:
                os.unlink(file_path)
            except OSError:
                pass
            raise

        # Post-download size check for assets with no Content-Length header
        actual_size = os.path.getsize(file_path)
        if actual_size < min_size:
            os.remove(file_path)
            progress.advance(overall_task_id)
            return False, f"Skipped (too small after download: {actual_size}B): {media_url}"

        progress.advance(overall_task_id)
        return True, file_path

    except requests.exceptions.RequestException as e:
        progress.advance(overall_task_id)
        return False, f"Download failed for {media_url}: {e}"
    except Exception as e:
        progress.advance(overall_task_id)
        return False, f"Unexpected error for {media_url}: {e}"


# ---------------------------------------------------------------------------
# Content-based deduplication (SHA-256)
# ---------------------------------------------------------------------------

def _sha256(path: str, chunk_size: int = 1024 * 1024) -> str:
    """Computes the SHA-256 hex digest of a file by streaming 1 MB chunks."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _dedupe_by_content_hash(root_dir: str) -> int:
    """
    Walks ``root_dir`` recursively and removes files whose SHA-256 digest has
    already been seen. The first occurrence of each digest is preserved.

    Returns the number of duplicate files removed.
    """
    seen: dict[str, str] = {}
    removed = 0
    for root, _, files in os.walk(root_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            try:
                digest = _sha256(full)
            except OSError:
                continue
            if digest in seen:
                try:
                    os.remove(full)
                    removed += 1
                except OSError:
                    pass
            else:
                seen[digest] = full
    return removed


# ---------------------------------------------------------------------------
# Video metadata via ffprobe
# ---------------------------------------------------------------------------

def _ffprobe_metadata(path: str) -> dict | None:
    """
    Runs ``ffprobe`` on a media file and returns a dict with the most relevant
    technical metadata. Returns None if ffprobe is unavailable or the file
    cannot be parsed.
    """
    if shutil.which("ffprobe") is None:
        return None
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-print_format", "json",
             "-show_streams", "-show_format", path],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout or "{}")
    except (subprocess.TimeoutExpired, json.JSONDecodeError, OSError):
        return None

    fmt = data.get("format", {}) or {}
    streams = data.get("streams", []) or []
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    audio_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)

    meta = {
        "duration": fmt.get("duration"),
        "size":     fmt.get("size"),
        "bitrate":  fmt.get("bit_rate"),
        "format":   fmt.get("format_name"),
    }
    if video_stream:
        meta["video_codec"] = video_stream.get("codec_name")
        meta["width"]       = video_stream.get("width")
        meta["height"]      = video_stream.get("height")
        meta["fps"]         = video_stream.get("r_frame_rate")
    if audio_stream:
        meta["audio_codec"] = audio_stream.get("codec_name")
        meta["sample_rate"] = audio_stream.get("sample_rate")
    return meta


def _print_video_metadata_table(video_dir: str) -> None:
    """Renders an ffprobe metadata table for every video file in ``video_dir``."""
    if not os.path.isdir(video_dir):
        return
    video_files = [
        os.path.join(video_dir, f) for f in sorted(os.listdir(video_dir))
        if os.path.isfile(os.path.join(video_dir, f))
    ]
    if not video_files:
        return

    rows: list[tuple[str, dict]] = []
    for path in video_files:
        meta = _ffprobe_metadata(path)
        if meta:
            rows.append((os.path.basename(path), meta))

    if not rows:
        return

    tbl = Table(title="Video Metadata (ffprobe)", box=ROUNDED,
                header_style=f"bold {THEME['PRIMARY']}")
    tbl.add_column("File", style="cyan", overflow="fold")
    tbl.add_column("Resolution", style="green")
    tbl.add_column("Duration", style="green")
    tbl.add_column("Video", style=THEME["DIM"])
    tbl.add_column("Audio", style=THEME["DIM"])

    for name, meta in rows:
        w, h = meta.get("width"), meta.get("height")
        resolution = f"{w}x{h}" if w and h else "—"
        duration = meta.get("duration")
        try:
            duration = f"{float(duration):.1f}s" if duration else "—"
        except (TypeError, ValueError):
            duration = str(duration or "—")
        tbl.add_row(
            name, resolution, duration,
            meta.get("video_codec") or "—",
            meta.get("audio_codec") or "—",
        )
    console.print(tbl)


# ---------------------------------------------------------------------------
# Asynchronous download path (aiohttp)
# ---------------------------------------------------------------------------

async def _async_download_single(
    session, media_url: str, temp_dir: str, headers: dict,
    progress: Progress, overall_task_id, min_size: int,
    max_retries: int = 3, base_delay: float = 1.0,
) -> tuple[bool, str]:
    """aiohttp variant of ``_download_single`` — streams a single asset with retry."""
    retryable_status_codes = {429, 500, 502, 503, 504}
    req_timeout = aiohttp.ClientTimeout(total=20)
    last_error = ""

    for attempt in range(max_retries + 1):
        try:
            async with session.get(media_url, headers=headers, timeout=req_timeout) as resp:
                if resp.status >= 400:
                    last_error = f"HTTP {resp.status} for {media_url}"
                    if resp.status in retryable_status_codes and attempt < max_retries:
                        retry_hdr = resp.headers.get("Retry-After") if resp.headers else None
                        await asyncio.sleep(_parse_retry_after(retry_hdr, base_delay * (2 ** attempt)))
                        continue
                    progress.advance(overall_task_id)
                    return False, last_error

                content_type = resp.headers.get("content-type", "")
                content_length = _parse_content_length(resp.headers)

                if content_length and content_length < min_size:
                    progress.advance(overall_task_id)
                    return False, f"Skipped (too small: {content_length}B): {media_url}"

                subdir, file_name = _build_filename(media_url, content_type)
                subdir_path = os.path.join(temp_dir, subdir)
                os.makedirs(subdir_path, exist_ok=True)
                f, file_path = _open_unique_binary(subdir_path, file_name)

                try:
                    with f:
                        async for chunk in resp.content.iter_chunked(8192):
                            if chunk:
                                f.write(chunk)
                except BaseException:
                    try:
                        os.unlink(file_path)
                    except OSError:
                        pass
                    raise

            actual_size = os.path.getsize(file_path)
            if actual_size < min_size:
                os.remove(file_path)
                progress.advance(overall_task_id)
                return False, f"Skipped (too small after download: {actual_size}B): {media_url}"

            progress.advance(overall_task_id)
            return True, file_path

        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            last_error = f"Async error for {media_url}: {e}"
            if attempt < max_retries:
                await asyncio.sleep(base_delay * (2 ** attempt))
                continue
            progress.advance(overall_task_id)
            return False, last_error
        except Exception as e:
            progress.advance(overall_task_id)
            return False, f"Async error for {media_url}: {e}"

    progress.advance(overall_task_id)
    return False, last_error or f"Async download failed for {media_url}"


async def _download_media_async(
    media_urls: list[str], temp_dir: str, headers: dict,
    progress: Progress, overall_task_id, min_size: int,
    max_concurrent: int = 16,
    verify_ssl: bool = True,
) -> tuple[int, int, int]:
    """
    aiohttp-based concurrent downloader. Returns (success, skip, failure) counts.
    """
    timeout = aiohttp.ClientTimeout(total=None, sock_connect=15, sock_read=30)
    connector = aiohttp.TCPConnector(limit=max_concurrent, ssl=verify_ssl)
    sem = asyncio.Semaphore(max_concurrent)

    async with aiohttp.ClientSession(connector=connector, timeout=timeout) as session:
        async def bounded(url):
            async with sem:
                return await _async_download_single(
                    session, url, temp_dir, headers,
                    progress, overall_task_id, min_size,
                )

        results = await asyncio.gather(*(bounded(u) for u in media_urls),
                                       return_exceptions=True)

    success = skip = error = 0
    for r in results:
        if isinstance(r, Exception):
            error += 1
            continue
        ok, msg = r
        if ok:
            success += 1
        elif "Skipped" in msg:
            skip += 1
            console.print(f"  [dim]{msg}[/dim]")
        else:
            error += 1
            console.print(f"  [yellow]{msg}[/yellow]")
    return success, skip, error


def _download_videos_ytdlp(url: str, output_dir: str) -> list[str]:
    """
    Downloads videos from a URL using yt-dlp.

    yt-dlp handles 1000+ sites natively, including:
    - YouTube, Vimeo, Dailymotion, Twitch, TikTok, Instagram, Twitter/X
    - HLS (.m3u8) and DASH (.mpd) adaptive streams
    - Embedded players and lazy-loaded video elements

    No login or cookies are passed, so private, password-protected and
    age-gated videos are not downloaded.

    Args:
        url:        Target page URL.
        output_dir: Local directory to save downloaded video files.

    Returns:
        List of absolute paths to downloaded video files.
    """
    try:
        import yt_dlp
    except ImportError:
        print_warn("yt-dlp not installed. Run: pip install yt-dlp")
        return []

    downloaded_files: list[str] = []
    output_template = os.path.join(output_dir, "%(title)s.%(ext)s")

    ydl_opts = {
        # --- Output ---
        "outtmpl":          output_template,
        "format":           "bestvideo[ext=mp4]+bestaudio[ext=m4a]/best[ext=mp4]/best",
        "merge_output_format": "mp4",

        # --- Network ---
        "retries":          3,
        "fragment_retries": 5,
        "socket_timeout":   30,

        # --- Quiet output (ScannUs prints its own progress) ---
        "quiet":            True,
        "no_warnings":      True,
        "ignoreerrors":     True,       # skip failed fragments/playlists

        # --- Progress hooks: record each file as it finishes ---
        "progress_hooks":   [
            lambda d: downloaded_files.append(d["filename"])
            if d["status"] == "finished" else None
        ],
    }

    print_info(f"Trying yt-dlp for: {url}")
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if info is None:
                return []

            # Some extractors return a playlist of entries
            entries = info.get("entries") or [info]
            for entry in entries:
                if entry and entry.get("requested_downloads"):
                    for rd in entry["requested_downloads"]:
                        fp = rd.get("filepath") or rd.get("filename")
                        if fp and os.path.exists(fp):
                            downloaded_files.append(fp)

    except Exception as e:
        print_warn(f"yt-dlp could not extract {url}: {e}")

    # Deduplicate (hooks may fire multiple times)
    return list(dict.fromkeys(f for f in downloaded_files if os.path.exists(f)))


def _extract_video_urls_selenium_interaction(url: str) -> list[str]:
    """
    Selenium fallback: clicks all visible play buttons, waits for the player
    to populate the video src attribute, then collects the resolved URLs.

    This covers sites where yt-dlp has no extractor and the video src is
    injected dynamically after user interaction.

    Strategy:
      1. Load the page and scroll to trigger lazy-loading.
      2. Find and click every candidate play-button element.
      3. Wait 2 seconds (typical player init time).
      4. Re-read the DOM to capture newly populated <video src> attributes.
      5. Also scan for HLS/DASH manifest URLs (.m3u8 / .mpd) in page source.

    Returns:
        List of discovered video URLs (src attributes or manifest URLs).
    """
    try:
        from selenium.webdriver.common.by import By
    except ImportError:
        print_warn("Selenium not available for interactive video extraction.")
        return []

    video_urls: list[str] = []

    try:
        print_info("Launching headless browser for interactive video extraction…")
        with headless_firefox(timeout=45) as driver:
            driver.get(url)

            # Scroll to trigger lazy-loading
            scroll_to_bottom(driver, max_scrolls=4, pause=1.5,
                             stop_when_unchanged=False, sleep_fn=time.sleep)

            # Click play buttons — common CSS selectors for video players
            PLAY_SELECTORS = [
                "[class*='play']",
                "[aria-label*='Play']",
                "[data-testid*='play']",
                "button[class*='play']",
                ".vjs-big-play-button",          # Video.js
                ".ytp-large-play-button",         # YouTube
                ".plyr__control--overlaid",       # Plyr.io
                ".jwplayer .jw-icon-display",     # JW Player
                "video",                          # Click the video element directly
            ]

            clicked = 0
            for selector in PLAY_SELECTORS:
                try:
                    elements = driver.find_elements(By.CSS_SELECTOR, selector)
                    for el in elements[:5]:   # limit to first 5 per selector
                        try:
                            driver.execute_script("arguments[0].scrollIntoView(true);", el)
                            driver.execute_script("arguments[0].click();", el)
                            clicked += 1
                        except Exception:
                            _log.debug("play-element click failed (selector=%s)", selector,
                                       exc_info=True)
                except Exception:
                    _log.debug("play-selector scan failed (selector=%s)", selector, exc_info=True)

            if clicked:
                print_info(f"  Clicked {clicked} play element(s). Waiting for player init…")
                time.sleep(2)   # time most players need to set <video src> after a click
            else:
                print_info("  No play buttons found — reading DOM directly.")

            # Collect <video src> from the live DOM
            page_source = driver.page_source
            videos = driver.find_elements(By.TAG_NAME, "video")
            for v in videos:
                src = v.get_attribute("src") or v.get_attribute("currentSrc")
                if src and not src.startswith("blob:") and not src.startswith("data:"):
                    video_urls.append(src)
                # Check child <source> elements
                sources = v.find_elements(By.TAG_NAME, "source")
                for s in sources:
                    s_src = s.get_attribute("src")
                    if s_src and not s_src.startswith("blob:"):
                        video_urls.append(urljoin(url, s_src))

            # Scan page source for HLS/DASH manifest URLs
            hls_dash = re.findall(
                r'https?://[^\s\'"<>]+\.(?:m3u8|mpd)(?:[^\s\'"<>]*)?',
                page_source
            )
            video_urls.extend(hls_dash)

    except ImportError:
        print_warn("Selenium not available for interactive video extraction.")
        return []
    except Exception as e:
        print_warn(f"Interactive Selenium extraction failed: {e}")

    return list(dict.fromkeys(video_urls))


def _scrape_media_urls_static(url: str, headers: dict, media_type: str) -> list[str] | None:
    """
    Extracts media URLs from a page using static HTML parsing via BeautifulSoup.
    Handles <img>, <video>, <source>, <audio> tags and inline CSS background-image.

    Args:
        url:        Target page URL.
        headers:    HTTP headers for the request.
        media_type: 'images', 'videos', 'audio', or 'all'.

    Returns:
        Deduplicated list of absolute media URLs, or None when the page
        could not be read.
    """
    try:
        response = requests.get(url, headers=headers, timeout=20)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        console.print(f"[bold red]Error accessing URL:[/bold red] {e}")
        return None

    return _extract_media_urls_from_html(response.text, url, media_type)


def _scrape_media_urls_dynamic(url: str, media_type: str) -> list[str] | None:
    """
    Extracts media URLs from a JavaScript-rendered page using Selenium.
    Scrolls the page to trigger lazy-loading before extracting the DOM.

    Args:
        url:        Target page URL.
        media_type: 'images', 'videos', 'audio', or 'all'.

    Returns:
        Deduplicated list of absolute media URLs found in the rendered DOM,
        or None when the page could not be rendered.
    """
    try:
        console.print("[cyan]Launching headless browser for JS rendering...[/cyan]")
        with headless_firefox(timeout=45) as driver:
            driver.get(url)
            scroll_to_bottom(driver, max_scrolls=4, pause=2, sleep_fn=time.sleep)
            html = driver.page_source

    except ImportError:
        console.print("[bold red]Selenium is not installed. Cannot use dynamic scraping.[/bold red]")
        return None
    except Exception as e:
        console.print(f"[bold red]Selenium error:[/bold red] {e}")
        return None

    return _extract_media_urls_from_html(html, url, media_type)


def _download_batch_sync(
    urls: list[str], temp_dir: str, headers: dict,
    min_size: int, max_workers: int, label: str,
    *, force_subdir: str | None = None, verbose: bool = False,
) -> tuple[int, int, int]:
    """Downloads a batch of URLs concurrently via ThreadPoolExecutor."""
    success = skip = error = 0
    with Progress(
        TextColumn("[progress.description]{task.description}"),
        BarColumn(), TaskProgressColumn(),
        "•", TransferSpeedColumn(),
        "•", TimeRemainingColumn(),
        console=console,
    ) as progress:
        task = progress.add_task(label, total=len(urls))
        workers = max(1, min(max_workers, len(urls)))
        with ThreadPoolExecutor(max_workers=workers) as ex:
            futures = {
                ex.submit(
                    _download_single, u, temp_dir, headers, progress, task,
                    min_size, 3, force_subdir,
                ): u
                for u in urls
            }
            for future in as_completed(futures):
                ok, msg = future.result()
                if ok:
                    success += 1
                elif "Skipped" in msg:
                    skip += 1
                    if verbose:
                        console.print(f"  [dim]{msg}[/dim]")
                else:
                    error += 1
                    if verbose:
                        console.print(f"  [yellow]{msg}[/yellow]")
    return success, skip, error


def _persist_temp_to_store(
    temp_dir: str,
    store_dir: str,
    *,
    source_url: str = "",
    index_vision: bool = False,
    case_name: str = "",
) -> list[str]:
    """
    Copy deduplicated files from *temp_dir* into the content-addressed store
    ``<store_dir>/<sha256[:2]>/<sha256><ext>`` (``0o700``/``0o600``).
    Optionally ingests every persisted asset into :class:`VisionPipeline`.
    """
    from analysis.vision.hashing import persist_to_content_store

    stored_paths: list[str] = []
    for root, _, files in os.walk(temp_dir):
        for name in sorted(files):
            full = os.path.join(root, name)
            try:
                _, stored, _ = persist_to_content_store(full, store_dir)
                stored_paths.append(stored)
            except OSError as exc:
                _log.debug("Could not persist %s to content store: %s", full, exc)

    if index_vision and stored_paths:
        try:
            from analysis.vision.config import VisionConfig
            from analysis.vision.pipeline import VisionPipeline

            cfg = VisionConfig(store_dir=store_dir)
            pipe = VisionPipeline(cfg)
            for path in stored_paths:
                try:
                    pipe.ingest_file(path, case_name=case_name, source_url=source_url)
                except Exception as exc:
                    _log.debug("Vision ingest skipped for %s: %s", path, exc)
            print_info(f"Registered {len(stored_paths)} asset(s) in Visual Intelligence store.")
        except Exception as exc:
            print_warn(f"Visual Intelligence indexing skipped: {exc}")

    return stored_paths


def download_media(
    url:           str,
    output_path:   str | None = "media_download.zip",
    media_type:    str  = "all",
    use_selenium:  bool = False,
    max_workers:   int  = 8,
    min_size:      int  = MIN_FILE_SIZE_BYTES,
    use_async:     bool = False,
    verify_ssl:    bool = True,
    *,
    persist_store: bool = True,
    create_zip:    bool | None = None,
    index_vision:  bool = False,
    case_name:     str = "",
) -> bool:
    """
    Orchestrates media scraping and parallel downloading from a target URL.

    Video download strategy (three tiers):
      1. yt-dlp  — primary method. Handles 1000+ sites, HLS, DASH,
                   lazy-loaded players, and embedded iframes.
      2. Selenium click-play — fallback for sites with custom players
                   not supported by yt-dlp. Clicks play buttons, waits
                   2 s, then reads the populated <video src>.
      3. Static HTML scraping — last resort for simple direct-linked videos.

    Images and audio are found by static HTML parsing, or by the Selenium
    scroll when ``use_selenium`` is set, and then downloaded in parallel.

    Args:
        url:          Target webpage URL.
        output_path:  Filename for the output ZIP archive.
        media_type:   'images', 'videos', 'audio', or 'all'.
        use_selenium: If True, forces Selenium for non-video scraping.
        max_workers:  Parallel download threads (applies to image/audio).
        min_size:     Minimum file size in bytes (default 5 KB).
        use_async:    If True and ``aiohttp`` is installed, uses an asyncio
                      downloader instead of ``ThreadPoolExecutor`` for the
                      image/audio pipeline.

    Returns:
        True when the page was processed, even if it held no media or every
        asset was below ``min_size``. False when nothing was downloaded
        because the page could not be read or the downloads failed. A run
        that saved at least one file is True despite other failures.
    """
    try:
        url = validate_target_url(url)
    except UnsafeURLError as e:
        console.print(f"[bold red]Media scrape blocked:[/bold red] {e}")
        return False

    want_zip = bool(output_path) if create_zip is None else bool(create_zip)
    output_zip_path = (
        os.path.join(DIR_MEDIA, os.path.basename(output_path))
        if output_path
        else os.path.join(DIR_MEDIA, "media_download.zip")
    )

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }

    with tempfile.TemporaryDirectory() as temp_dir:
        success_count = 0
        skip_count    = 0
        error_count   = 0
        page_unreadable = False

        # ── VIDEO DOWNLOAD — Three-tier strategy ───────────────────────────
        if media_type in ("videos", "all"):
            print_info(f"Starting video extraction for: {url}")

            video_subdir = os.path.join(temp_dir, "videos")
            os.makedirs(video_subdir, exist_ok=True)

            # Tier 1: yt-dlp
            ytdlp_files = _download_videos_ytdlp(url, video_subdir)
            success_count += len(ytdlp_files)

            if ytdlp_files:
                print_success(
                    f"yt-dlp downloaded {len(ytdlp_files)} video(s): "
                    + ", ".join(os.path.basename(f) for f in ytdlp_files)
                )
            else:
                print_warn("yt-dlp found no videos — trying Selenium click-play…")

                # Tier 2: Selenium interaction
                video_urls = _extract_video_urls_selenium_interaction(url)

                if video_urls:
                    print_info(f"Selenium found {len(video_urls)} video URL(s) — downloading…")
                    s, k, e = _download_batch_sync(
                        video_urls, temp_dir, headers, min_size, max_workers,
                        "[cyan]Downloading videos…", force_subdir="videos",
                    )
                    success_count += s
                    skip_count    += k
                    error_count   += e

                else:
                    # Tier 3: Static scraping
                    print_warn(
                        "No video URLs from interactive extraction — "
                        "falling back to static HTML scraping."
                    )
                    static_video_urls = _scrape_media_urls_static(url, headers, "videos")
                    if static_video_urls is None:
                        page_unreadable = True
                    elif static_video_urls:
                        print_info(f"Static scraping found {len(static_video_urls)} URL(s).")
                        s, k, e = _download_batch_sync(
                            static_video_urls, temp_dir, headers, min_size, max_workers,
                            "[cyan]Downloading…", force_subdir="videos",
                        )
                        success_count += s
                        skip_count    += k
                        error_count   += e
                    else:
                        print_warn("No videos found on the page through any method.")

        # ── IMAGE / AUDIO DOWNLOAD — discovery, then parallel download ─────
        if media_type in ("images", "audio", "all"):
            img_audio_type = media_type if media_type != "all" else "all"

            if use_selenium:
                print_info("Using Selenium for JS-rendered image/audio scraping…")
                media_urls = _scrape_media_urls_dynamic(url, img_audio_type)
            else:
                media_urls = _scrape_media_urls_static(url, headers, img_audio_type)

            if media_urls is None:
                page_unreadable = True
                media_urls = []

            # Filter out video URLs — they're handled above
            media_urls = [
                u for u in media_urls
                if not any(u.lower().endswith(ext)
                           for ext in (".mp4", ".webm", ".ogv", ".mov", ".m3u8", ".mpd"))
            ]

            if media_urls:
                # Discovery summary table
                tbl = Table(
                    title=f"Discovered Assets ({len(media_urls)})",
                    box=ROUNDED, header_style="bold blue", title_style="bold magenta",
                )
                tbl.add_column("#", style="dim", width=4)
                tbl.add_column("URL", style="cyan")
                for i, u in enumerate(media_urls[:30], 1):   # cap preview at 30
                    tbl.add_row(str(i), u)
                if len(media_urls) > 30:
                    tbl.add_row("…", f"[dim]+{len(media_urls) - 30} more[/dim]")
                console.print(tbl)

                if use_async and _HAS_AIOHTTP:
                    with Progress(
                        TextColumn("[progress.description]{task.description}"),
                        BarColumn(), TaskProgressColumn(),
                        "•", TransferSpeedColumn(),
                        "•", TimeRemainingColumn(),
                        console=console,
                    ) as progress:
                        overall = progress.add_task(
                            f"[cyan]Downloading {len(media_urls)} assets…",
                            total=len(media_urls),
                        )
                        print_info("Using aiohttp async downloader.")
                        s, k, e = asyncio.run(_download_media_async(
                            media_urls, temp_dir, headers,
                            progress, overall, min_size,
                            max_concurrent=max(max_workers, 8),
                            verify_ssl=verify_ssl,
                        ))
                else:
                    if use_async and not _HAS_AIOHTTP:
                        print_warn("aiohttp not installed — falling back to ThreadPoolExecutor.")
                    s, k, e = _download_batch_sync(
                        media_urls, temp_dir, headers, min_size, max_workers,
                        f"[cyan]Downloading {len(media_urls)} assets…",
                        verbose=True,
                    )
                success_count += s
                skip_count    += k
                error_count   += e

        # ── Summary ────────────────────────────────────────────────────────
        console.print(
            f"\n  [{THEME['SUCCESS']}]✔[/]  Downloaded: [green]{success_count}[/green]  "
            f"  ⏩ Skipped: [yellow]{skip_count}[/yellow]  "
            f"  [{THEME['ERROR']}]✘[/]  Errors: [red]{error_count}[/red]"
        )

        if success_count == 0:
            print_warn("No files were downloaded. ZIP archive will not be created.")
            return not (page_unreadable or error_count)

        # Content-based deduplication across all downloaded assets
        removed = _dedupe_by_content_hash(temp_dir)
        if removed:
            print_info(f"Removed {removed} duplicate file(s) by SHA-256 content hash.")
            success_count -= removed

        # Video metadata via ffprobe (best-effort)
        if media_type in ("videos", "all"):
            _print_video_metadata_table(os.path.join(temp_dir, "videos"))

        # Persist deduplicated files in content-addressed store for deferred vision queues
        if persist_store:
            store_dir = os.path.join(DIR_MEDIA, "store")
            stored = _persist_temp_to_store(
                temp_dir,
                store_dir,
                source_url=url,
                index_vision=index_vision,
                case_name=case_name,
            )
            if stored and not want_zip:
                print_success(f"{len(stored)} file(s) saved to content store → {store_dir}")

        if want_zip:
            # Compress all assets preserving subdirectory structure
            print_info(f"Compressing → {output_zip_path}")
            with zipfile.ZipFile(output_zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zipf:
                for root, _, files in os.walk(temp_dir):
                    for file in files:
                        full_path = os.path.join(root, file)
                        arcname   = os.path.relpath(full_path, temp_dir)
                        zipf.write(full_path, arcname=arcname)

            print_success(f"{success_count} file(s) archived → {output_zip_path}")
        return True
