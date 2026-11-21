"""
Holehe email enumeration, with Holehe's service checks and the cache replaced
by fakes. The checks run through Holehe's own launch_module under trio.
"""

import pytest
import trio

from core import planner, throttle
from core.findings import FindingsHub
from search import email_enum as ee


EMAIL = "alice@acme-corp.io"


def row(name, exists=False, rate_limit=False):
    """A row as a Holehe service check appends it."""
    return {"name": name, "domain": f"{name}.com", "method": "register",
            "frequent_rate_limit": False, "rateLimit": rate_limit, "exists": exists,
            "emailrecovery": None, "phoneNumber": None, "others": None}


MIXED = [row("twitter", exists=True), row("amazon"), row("instagram", rate_limit=True)]
NONE_CHECKED = [row("twitter", rate_limit=True), row("amazon", rate_limit=True)]


def check_for(answer, seen):
    """A Holehe-style check named after the service that appends *answer*."""
    async def check(email, client, out):
        seen.append((email, client))
        out.append(answer)

    check.__name__ = answer["name"]
    return check


class FakeCache:
    def __init__(self):
        self.store = {}

    @staticmethod
    def make_key(*parts):
        return "|".join(str(p) for p in parts)

    def get(self, namespace, key):
        return self.store.get((namespace, key))

    def set(self, namespace, key, value, ttl=None):
        self.store[(namespace, key)] = value


class NoWait:
    def wait(self):
        pass


@pytest.fixture
def holehe(monkeypatch, tmp_path):
    """Fakes Holehe's checks; set ``.rows`` to what they append. Each run is recorded."""
    runs = type("Runs", (list,), {})()
    runs.rows = MIXED
    runs.seen = []
    runs.cache = FakeCache()

    def checks():
        runs.append(EMAIL)
        return [check_for(answer, runs.seen) for answer in runs.rows]

    def no_cli(*args, **kwargs):
        raise AssertionError("the holehe command line was started")

    monkeypatch.setattr(ee, "_holehe_checks", checks)
    monkeypatch.setattr("subprocess.run", no_cli)
    monkeypatch.setenv("SCANNUS_CACHE_DISABLE", "1")
    monkeypatch.setattr(ee, "get_cache", lambda: runs.cache, raising=False)
    monkeypatch.setattr(ee, "HOLEHE_AVAILABLE", True)
    monkeypatch.setattr(ee, "DIR_REPORTS", str(tmp_path))
    monkeypatch.setattr(throttle, "get_bucket", lambda namespace, rate=None: NoWait())
    return runs


def test_checks_get_a_numeric_request_timeout(holehe):
    ee.enumerate_email(EMAIL)

    email, client = holehe.seen[0]
    assert email == EMAIL
    assert client.timeout.read == ee._HOLEHE_REQUEST_TIMEOUT == 10


def test_a_check_that_raises_counts_as_unchecked(holehe, monkeypatch):
    async def twitter(email, client, out):
        raise RuntimeError("blocked")

    # launch_module reads the service name from repr(check), as for a module-level function.
    twitter.__qualname__ = "twitter"
    monkeypatch.setattr(ee, "_holehe_checks", lambda: [twitter])

    rows = ee.enumerate_email(EMAIL)

    assert [(r["service"], r["domain"], r["status"]) for r in rows] == [
        ("twitter", "twitter.com", "unchecked")]


def test_one_unknown_check_does_not_cancel_the_others(holehe, monkeypatch):
    async def newsite(email, client, out):
        raise RuntimeError("blocked")

    newsite.__qualname__ = "newsite"   # missing from launch_module's domain table
    monkeypatch.setattr(ee, "_holehe_checks",
                        lambda: [newsite, check_for(row("amazon", exists=True), [])])

    rows = ee.enumerate_email(EMAIL)

    assert {r["service"]: r["status"] for r in rows} == {"amazon": "claimed",
                                                         "newsite": "unchecked"}


def test_checks_still_running_at_the_time_limit_count_as_unchecked(holehe, monkeypatch):
    async def slow(email, client, out):
        await trio.sleep(30)

    monkeypatch.setattr(ee, "_HOLEHE_RUN_TIMEOUT", 0.05)
    monkeypatch.setattr(ee, "_holehe_checks",
                        lambda: [check_for(row("twitter", exists=True), []), slow])

    rows = ee.enumerate_email(EMAIL)

    assert {r["service"]: r["status"] for r in rows} == {"twitter": "claimed",
                                                         "slow": "unchecked"}


def test_holehe_that_cannot_load_is_reported(holehe, monkeypatch, capsys):
    def broken():
        raise ImportError("trio missing")

    monkeypatch.setattr(ee, "_holehe_checks", broken)

    assert ee.email_enum(EMAIL, save_json=False) is None
    assert "Holehe could not run: trio missing" in capsys.readouterr().out


def test_each_service_is_claimed_available_or_unchecked(holehe):
    rows = ee.enumerate_email(EMAIL)

    assert {r["service"]: r["status"] for r in rows} == {
        "twitter": "claimed", "amazon": "available", "instagram": "unchecked",
    }
    assert [r["service"] for r in rows if r["rate_limited"]] == ["instagram"]


def test_only_used_still_returns_every_service(holehe):
    rows = ee.email_enum(EMAIL, only_used=True, save_json=False)

    assert len(rows) == 3


def test_saved_report_holds_the_shown_rows(holehe, tmp_path):
    ee.email_enum(EMAIL, only_used=True)

    saved = (tmp_path / "email_alice_acme_corp_io.json").read_text(encoding="utf-8")
    assert '"twitter"' in saved
    assert '"amazon"' not in saved


@pytest.mark.parametrize("rows", [NONE_CHECKED, []])
def test_no_service_checked_is_a_failure(holehe, rows):
    holehe.rows = rows

    assert ee.email_enum(EMAIL, save_json=False) is None


def test_runs_where_no_service_answered_are_not_cached(holehe):
    holehe.rows = NONE_CHECKED
    ee.enumerate_email(EMAIL)
    ee.enumerate_email(EMAIL)

    assert len(holehe) == 2
    assert holehe.cache.store == {}


def test_answered_runs_are_cached(holehe):
    first = ee.enumerate_email(EMAIL)
    second = ee.enumerate_email(EMAIL)

    assert len(holehe) == 1
    assert second == first


def test_hub_takes_only_the_services_where_the_email_is_registered(holehe):
    hub = FindingsHub()

    added = hub.ingest_email_enum(ee.enumerate_email(EMAIL))

    assert added == 1
    assert [f.value for f in hub.of_kind("domain")] == ["twitter.com"]


class TestPlannerTool:
    @pytest.fixture(autouse=True)
    def own_hub(self, monkeypatch):
        monkeypatch.setattr(planner, "get_hub", FindingsHub)

    def test_summary_counts_the_unchecked_services(self, holehe):
        result = planner.TOOL_DISPATCH["email_enum"]({"email": EMAIL}, None)

        assert result["status"] == "ok"
        assert result["summary"].startswith(f"email_enum: 1 service registration(s) found for {EMAIL}")
        assert "1 of 3 service(s) could not be checked" in result["summary"]
        assert result["data"]["unchecked"] == 1
        assert [r["service"] for r in result["data"]["records"]] == ["twitter"]

    def test_no_service_checked_is_reported_as_a_failure(self, holehe):
        holehe.rows = NONE_CHECKED

        result = planner.TOOL_DISPATCH["email_enum"]({"email": EMAIL}, None)

        assert result["status"] == "error"
        assert "could not check any service" in result["summary"]


@pytest.mark.parametrize("answers, status", [
    ([row("strava", rate_limit=True), row("strava", exists=True)], "claimed"),
    ([row("strava", rate_limit=True), row("strava")], "available"),
    ([row("strava"), row("strava", rate_limit=True)], "available"),
    ([row("strava", rate_limit=True), row("strava", rate_limit=True)], "unchecked"),
])
def test_a_service_with_several_rows_keeps_its_most_definite_answer(holehe, answers, status):
    holehe.rows = answers

    rows = ee.enumerate_email(EMAIL)

    assert [(r["service"], r["status"]) for r in rows] == [("strava", status)]


def test_page_decoding_warnings_stay_off_the_terminal(holehe, monkeypatch):
    import logging

    levels = []

    async def parses_a_page(email, client, out):
        levels.append(logging.getLogger("bs4.dammit").getEffectiveLevel())
        out.append(row("parses_a_page"))

    monkeypatch.setattr(ee, "_holehe_checks", lambda: [parses_a_page])

    ee.enumerate_email(EMAIL)

    assert levels == [logging.ERROR]
    assert logging.getLogger("bs4").level == logging.NOTSET


def test_a_check_that_appends_nothing_counts_as_unchecked(holehe, monkeypatch):
    async def quiet(email, client, out):
        return None

    monkeypatch.setattr(ee, "_holehe_checks",
                        lambda: [quiet, check_for(row("amazon", exists=True), [])])

    rows = ee.enumerate_email(EMAIL)

    assert {r["service"]: r["status"] for r in rows} == {"amazon": "claimed",
                                                         "quiet": "unchecked"}
