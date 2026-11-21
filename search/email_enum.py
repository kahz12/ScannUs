"""
search/email_enum.py — Email-to-service enumeration via Holehe.

Holehe probes ~120 services (Instagram, Twitter, Pinterest, Spotify, …) using
their password-reset flows to detect whether a target email is registered,
*without sending any email to the address*. It is the email-side counterpart
to Sherlock/Maigret (which enumerate usernames).

Where this fits in the ScannUs OSINT chain:
  - HIBP tells you where an email has been **leaked** (breach corpus).
  - email_enum tells you where the email is currently **registered** (live
    services). The two are complementary, not redundant.

Backend invocation: Holehe runs in-process. ScannUs imports its service
checks and awaits them with Holehe's own ``launch_module`` under trio, so
the ``holehe`` command line never starts. That command line runs
``pip3 install --upgrade holehe`` whenever PyPI has a newer release, which
would replace the version pinned in requirements.txt. Results are unified
into a stable schema, rendered as a Rich table, persisted as a JSON report
to ``DIR_REPORTS``, and cached in the persistent SQLite cache under the
``email_enum`` namespace (12h TTL) so repeat investigations on the same
address are instant.

Every service ends up ``claimed``, ``available`` or ``unchecked``. Holehe
reports a rate limit and a failed request the same way, so ``unchecked``
means the answer is unknown, not that the email is absent there.

Public API:
  enumerate_email(email) -> list[dict]
  email_enum(email, only_used=True, save_json=True) -> list[dict] | None
"""

import importlib.util
import json
import logging
import os
from contextlib import contextmanager

from cli.ui import (
    console, THEME,
    print_info, print_warn, print_error, print_success, make_table,
)
from core.config import DIR_REPORTS
from core.cache import get_cache
from core.throttle import throttled


# ---------------------------------------------------------------------------
# Backend detection (resolved at import time)
# ---------------------------------------------------------------------------

HOLEHE_AVAILABLE = importlib.util.find_spec("holehe") is not None

# Seconds each request may take, the value Holehe's command line uses.
_HOLEHE_REQUEST_TIMEOUT = 10
# Seconds the whole run may take; checks still pending then count as unchecked.
_HOLEHE_RUN_TIMEOUT = 1200


# ---------------------------------------------------------------------------
# Holehe backend
# ---------------------------------------------------------------------------

def _holehe_checks() -> list:
    """Every Holehe service check, as the coroutine functions its command line runs."""
    from holehe.core import get_functions, import_submodules
    return get_functions(import_submodules("holehe.modules"))


async def _holehe_run_checks(email: str, checks: list) -> list[dict]:
    """
    Awaits every check concurrently, as Holehe's command line does, and
    returns the rows they appended before ``_HOLEHE_RUN_TIMEOUT``.
    """
    import httpx
    import trio
    from holehe.core import launch_module

    rows: list[dict] = []

    async def run(check) -> None:
        # launch_module turns a check that raises into a rate-limited row, but
        # it raises itself when the service is missing from its domain table.
        # In a trio nursery that would cancel every other check, so the check
        # is left without a row instead and counts as unchecked.
        try:
            await launch_module(check, email, client, rows)
        except Exception:
            pass

    client = httpx.AsyncClient(timeout=_HOLEHE_REQUEST_TIMEOUT)
    try:
        with trio.move_on_after(_HOLEHE_RUN_TIMEOUT):
            async with trio.open_nursery() as nursery:
                for check in checks:
                    nursery.start_soon(run, check)
    finally:
        await client.aclose()
    return rows


def _one_row_per_service(rows: list[dict]) -> list[dict]:
    """
    Keeps one row per service, the most definite one: registered, then not
    registered, then unchecked. A check can append more than one row; the
    strava check records its failed token request and then the answer to its
    second request.
    """
    def rank(row: dict) -> int:
        if row.get("exists"):
            return 0
        return 2 if row.get("rateLimit") else 1

    best: dict[str, dict] = {}
    for row in rows:
        name = row.get("name")
        if name not in best or rank(row) < rank(best[name]):
            best[name] = row
    return list(best.values())


@contextmanager
def _quiet_page_decoding_logs():
    """
    Holds back BeautifulSoup's warnings while the checks parse service pages.
    Nothing configures the root logger, so Python would print them on stderr,
    in the middle of the TUI.
    """
    logger = logging.getLogger("bs4")
    level = logger.level
    logger.setLevel(logging.ERROR)
    try:
        yield
    finally:
        logger.setLevel(level)


def _service_row(email: str, raw: dict) -> dict:
    """One Holehe row in the schema shared with :mod:`search.username_enum`."""
    claimed = bool(raw.get("exists"))
    unchecked = not claimed and bool(raw.get("rateLimit"))
    return {
        "service":        raw.get("name") or "?",
        "domain":         raw.get("domain") or "",
        "email":          email,
        "status":         "claimed" if claimed else "unchecked" if unchecked else "available",
        "email_recovery": str(raw.get("emailrecovery") or "").strip(),
        "phone_number":   str(raw.get("phoneNumber") or "").strip(),
        "rate_limited":   unchecked,
        "others":         str(raw.get("others") or "").strip(),
    }


@throttled(namespace="holehe")
def _run_holehe(email: str) -> list[dict]:
    """Run every Holehe check on *email* and return one result dict per service.

    A check that left no row is reported as unchecked, since its answer is
    unknown: it had not finished when the run timed out, or it returned
    without appending one, as the xnxx check does on some answers.

    Rate-limited via the shared ``holehe`` token bucket. Note this sits
    *inside* the cache lookup (see ``enumerate_email``), so a cache hit skips
    the bucket entirely — only real runs are throttled.
    """
    import trio

    try:
        checks = _holehe_checks()
        with _quiet_page_decoding_logs():
            raw = trio.run(_holehe_run_checks, email, checks)
    except Exception as e:
        print_error(f"Holehe could not run: {e}")
        return []
    answered = {row.get("name") for row in raw}
    raw += [{"name": check.__name__, "rateLimit": True}
            for check in checks if check.__name__ not in answered]
    return [_service_row(email, row) for row in _one_row_per_service(raw)]


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def _save_results_json(email: str, results: list[dict]) -> str | None:
    """Persist results to ``DIR_REPORTS``; returns the saved path or None."""
    if not results:
        return None
    os.makedirs(DIR_REPORTS, exist_ok=True)
    safe_name = "".join(c if c.isalnum() else "_" for c in email)
    path = os.path.join(DIR_REPORTS, f"email_{safe_name}.json")
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(
                {
                    "email":   email,
                    "backend": "holehe",
                    "count":   len(results),
                    "results": results,
                },
                f, indent=2, ensure_ascii=False,
            )
        return path
    except OSError:
        return None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def enumerate_email(email: str) -> list[dict]:
    """Enumerate ``email`` across services using Holehe.

    A run is cached only when at least one service answered, so a run that a
    network failure or a rate limit spoiled is tried again next time.

    Args:
        email: Address to look up.

    Returns:
        One result dict per service, each with a ``status`` of ``claimed``,
        ``available`` or ``unchecked``. Empty if Holehe is missing or wrote
        no results.
    """
    if not email or not email.strip():
        return []
    if not HOLEHE_AVAILABLE:
        return []

    email = email.strip()
    cache = get_cache()
    key = cache.make_key(email, "all-services")
    hit = cache.get("email_enum", key)
    if hit is not None:
        return hit

    print_info(f"Running holehe on '{email}'…")
    results = _run_holehe(email)
    if any(r["status"] != "unchecked" for r in results):
        cache.set("email_enum", key, results)
    return results


def email_enum(email: str, only_used: bool = True,
               save_json: bool = True) -> list[dict] | None:
    """Run Holehe and render a Rich table + optionally persist a JSON report.

    Args:
        email:     Address to look up.
        only_used: Show and save only the services where the email is claimed.
        save_json: Write the shown rows to ``DIR_REPORTS``.

    Returns:
        Every service row, whatever ``only_used`` says, so callers can count
        the unchecked ones. ``None`` if Holehe is not installed or could not
        check a single service.
    """
    if not email or not email.strip():
        print_error("Email cannot be empty.")
        return None

    if not HOLEHE_AVAILABLE:
        print_error(
            "Holehe is not installed. Install it with:\n"
            "    pip install holehe"
        )
        return None

    results = enumerate_email(email)
    unchecked = sum(1 for r in results if r["status"] == "unchecked")

    if unchecked == len(results):
        print_error(
            f"Holehe could not check any of the {len(results)} services for '{email}' "
            "(rate limits or failed requests). Try again later."
            if results else
            f"Holehe returned no results for '{email}'."
        )
        return None

    results_sorted = sorted(results, key=lambda r: r["service"].lower())
    shown = ([r for r in results_sorted if r["status"] == "claimed"]
             if only_used else results_sorted)
    claimed = sum(1 for r in results_sorted if r["status"] == "claimed")

    console.print()
    if shown:
        tbl = make_table(
            f"Email Enumeration  [{THEME['DIM']}]{email} · via holehe[/]",
            ("Service", THEME["PRIMARY"]),
            ("Domain",  THEME["LINK"]),
            ("Status",  "green"),
            ("Recovery hint", THEME["DIM"]),
            show_lines=False,
        )
        for r in shown:
            recovery = r["email_recovery"] or r["phone_number"] or ""
            tbl.add_row(r["service"], r["domain"], r["status"], recovery)
        console.print(tbl)
    else:
        print_warn(f"No service registrations found for '{email}'.")

    console.print(
        f"  [{THEME['DIM']}]Total: {claimed} claimed · {unchecked} unchecked · "
        f"{len(results_sorted)} services · backend: holehe[/]"
    )
    if unchecked:
        print_warn(
            f"{unchecked} service(s) could not be checked (rate limit or failed "
            "request), so the email may still be registered there."
        )

    if save_json:
        path = _save_results_json(email.strip(), shown)
        if path:
            print_success(f"Results saved → {path}")

    return results_sorted
