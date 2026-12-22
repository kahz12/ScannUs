"""
core/net_safety.py — Outbound URL validation (SSRF / scheme guard) and bounded
HTTP response streaming.

External URLs come from untrusted search results, page links, HTTP redirects,
and LLM planner steps. Every network/browser fetch of a target URL passes
through :func:`validate_target_url` so:

  - Non-HTTP(S) schemes (``file://``, ``javascript:``, ``gopher://``, …) are
    rejected before reaching ``requests``, ``aiohttp``, Playwright or Selenium.
  - Loopback, link-local (cloud metadata ``169.254.169.254``), private RFC1918
    and reserved addresses are blocked by default unless the user explicitly
    opts in via ``--allow-private`` or ``SCANNUS_ALLOW_PRIVATE=1``.
  - HTTP responses are read incrementally with a hard byte ceiling so a huge
    file or endless stream cannot exhaust memory before ``Content-Type`` or
    size checks run.
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urljoin, urlparse

MAX_HTML_BYTES = 5 * 1024 * 1024       # 5 MiB cap for HTML / web text extraction
MAX_ARCHIVE_BYTES = 10 * 1024 * 1024   # 10 MiB cap for Wayback archived pages
_MAX_REDIRECTS = 5
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
_ALLOWED_SCHEMES = frozenset({"http", "https"})
_BLOCKED_HOSTNAMES = frozenset({"localhost", "metadata.google.internal"})
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")

_ALLOW_PRIVATE = False


class UnsafeURLError(ValueError):
    """Raised when a URL fails scheme or public-network safety validation."""


def set_allow_private(enabled: bool) -> None:
    """Enable or disable access to private/loopback addresses for this process."""
    global _ALLOW_PRIVATE
    _ALLOW_PRIVATE = bool(enabled)


def allow_private() -> bool:
    """True when private/loopback targets were explicitly opted into."""
    if _ALLOW_PRIVATE:
        return True
    return os.getenv("SCANNUS_ALLOW_PRIVATE", "").strip().lower() in ("1", "true", "yes")


def _is_non_public_ip(raw_ip: str) -> bool:
    """True when *raw_ip* is loopback, private, link-local, reserved or multicast."""
    try:
        ip = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_target_url(
    url: str,
    *,
    resolve: bool = True,
    allow_private_override: bool | None = None,
) -> str:
    """
    Validates *url* before an outbound HTTP or browser request.

    Checks:
      1. Scheme must be ``http`` or ``https`` with a non-empty hostname.
      2. Unless private access is enabled, rejects localhost / ``.local`` /
         ``.internal`` names, non-public IP literals, and hostnames that DNS
         resolves to a non-public IP.

    If DNS resolution fails (e.g. offline tests or nonexistent domains), the
    call does not fail here and lets the HTTP client surface the transport error.
    """
    cleaned = (url or "").strip()
    if not cleaned:
        raise UnsafeURLError("URL cannot be empty.")

    try:
        parsed = urlparse(cleaned)
    except ValueError as e:
        raise UnsafeURLError(f"Invalid URL '{cleaned}': {e}") from e

    scheme = (parsed.scheme or "").lower()
    if scheme not in _ALLOWED_SCHEMES:
        raise UnsafeURLError(
            f"Blocked URL scheme '{scheme or 'none'}': only http:// and https:// are allowed."
        )

    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise UnsafeURLError(f"URL has no host: '{cleaned}'.")

    permitted = allow_private() if allow_private_override is None else allow_private_override
    if permitted:
        return cleaned

    if host in _BLOCKED_HOSTNAMES or host.endswith(_BLOCKED_SUFFIXES):
        raise UnsafeURLError(
            f"Blocked local/internal host '{host}' (pass --allow-private to override)."
        )

    if _is_non_public_ip(host):
        raise UnsafeURLError(
            f"Blocked non-public IP '{host}' (pass --allow-private to override)."
        )

    if resolve:
        try:
            infos = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
        except OSError:
            infos = []
        for info in infos:
            addr = info[4][0]
            if _is_non_public_ip(addr):
                raise UnsafeURLError(
                    f"Blocked host '{host}' resolving to non-public IP {addr} "
                    "(pass --allow-private to override)."
                )

    return cleaned


def safe_requests_get(
    request_fn,
    url: str,
    *,
    headers: dict | None = None,
    timeout: float = 15,
    stream: bool = True,
    max_redirects: int = _MAX_REDIRECTS,
):
    """
    Performs an HTTP GET via *request_fn* (typically ``requests.get``),
    validating the initial URL and every redirect target before following it.
    """
    current = validate_target_url(url)
    for _ in range(max_redirects + 1):
        resp = request_fn(
            current,
            headers=headers,
            timeout=timeout,
            stream=stream,
            allow_redirects=False,
        )
        status = getattr(resp, "status_code", 200)
        resp_headers = getattr(resp, "headers", None) or {}
        location = resp_headers.get("Location") or resp_headers.get("location")
        if status in _REDIRECT_STATUSES and location:
            if hasattr(resp, "close"):
                resp.close()
            current = validate_target_url(urljoin(current, location))
            continue
        return resp
    raise UnsafeURLError(f"Too many redirects (>{max_redirects}) for {url}.")


def _declared_content_length(response) -> int | None:
    headers = getattr(response, "headers", None) or {}
    raw = headers.get("content-length") or headers.get("Content-Length")
    if not raw:
        return None
    try:
        val = int(str(raw).strip())
        return val if val >= 0 else None
    except (TypeError, ValueError):
        return None


def read_bounded_bytes(response, max_bytes: int) -> bytes | None:
    """
    Reads up to *max_bytes* from *response* (streaming when supported).
    Returns ``None`` if the response declares or exceeds *max_bytes*.
    """
    declared = _declared_content_length(response)
    if declared is not None and declared > max_bytes:
        return None

    if hasattr(response, "iter_content"):
        buf = bytearray()
        for chunk in response.iter_content(chunk_size=16_384):
            if not chunk:
                continue
            buf.extend(chunk)
            if len(buf) > max_bytes:
                return None
        return bytes(buf)

    raw = getattr(response, "content", None)
    if isinstance(raw, (bytes, bytearray)):
        return None if len(raw) > max_bytes else bytes(raw)
    text = getattr(response, "text", "") or ""
    encoded = text.encode("utf-8", errors="replace")
    return None if len(encoded) > max_bytes else encoded


def read_bounded_text(response, max_bytes: int) -> str | None:
    """
    Reads up to *max_bytes* from *response* and decodes to ``str``.
    Returns ``None`` if the payload exceeds *max_bytes*.
    """
    # Fast path for simple test stubs that expose only `.text` without `.iter_content`
    if not hasattr(response, "iter_content") and not isinstance(
        getattr(response, "content", None), (bytes, bytearray)
    ):
        declared = _declared_content_length(response)
        if declared is not None and declared > max_bytes:
            return None
        text = getattr(response, "text", "") or ""
        return None if len(text.encode("utf-8", errors="replace")) > max_bytes else text

    data = read_bounded_bytes(response, max_bytes)
    if data is None:
        return None
    encoding = getattr(response, "encoding", None) or "utf-8"
    try:
        return data.decode(encoding, errors="replace")
    except LookupError:
        return data.decode("utf-8", errors="replace")
