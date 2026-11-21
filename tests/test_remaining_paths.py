"""
The paths left after the module-level suites: CLI actions and help, the
Gemini and Ollama providers, the cache and the case database when SQLite
fails, the rate limiter's retries, and DuckDuckGo's paging.
"""

import asyncio
import sqlite3
from types import SimpleNamespace

import pytest
import requests

from cli import actions
from cli.parser import get_parser, show_custom_help
from core import state, throttle
from core.cache import SQLiteCache
from core.database import DBManager
from core.findings import FindingsHub
from core.providers import GeminiGenerator, OllamaGenerator, ProviderError
from search.engines.duckduckgosearch import DuckDuckGoSearch


@pytest.fixture
def flat(capsys):
    return lambda: " ".join(capsys.readouterr().out.split())


@pytest.fixture
def session(monkeypatch):
    hub = FindingsHub()
    monkeypatch.setattr(actions, "get_hub", lambda: hub)
    monkeypatch.setattr(state, "LAST_RESULTS", [])
    monkeypatch.setattr(state, "CURRENT_CASE",
                        {"search_params": {}, "results": [], "evidence": [], "investigation": None})
    return hub


# ---------------------------------------------------------------------------
# CLI actions and help
# ---------------------------------------------------------------------------

class TestActions:
    ROWS = [{"title": "A", "description": "d", "link": "https://acme.test/a"}]

    def test_deep_search_shows_twenty_values_per_category(self, session, monkeypatch, flat):
        page = " ".join(f"user{n}@acme.test" for n in range(25))
        monkeypatch.setattr(actions, "get_search_engine", lambda *args: self.ROWS)
        monkeypatch.setattr(actions, "get_text_from_url", lambda url: page)

        actions.do_deep_search("acme", "duckduckgo", 1, 1)

        assert "(+5 more — saved in case/export)" in flat()
        assert len(state.CURRENT_CASE["evidence"]) == 25

    def test_interactive_search_opens_the_results_browser(self, session, monkeypatch,
                                                          record, flat):
        browser = record()
        monkeypatch.setattr(actions, "get_search_engine", lambda *args: self.ROWS)
        monkeypatch.setattr("cli.menus.interactive_analysis_menu", browser)

        actions.do_search("acme", "duckduckgo", 1, 1, interactive=True, ia_agent=None)

        assert browser.calls == [((self.ROWS, None), {})]
        assert "No AI agent selected" in flat()

    @pytest.mark.parametrize("agent, goal, message", [
        (None, None, ""),
        ("agent", "", "Goal cannot be empty"),
    ])
    def test_planner_needs_an_agent_and_a_goal(self, monkeypatch, flat, agent, goal, message):
        monkeypatch.setattr("cli.menus.select_ia_agent", lambda: agent)
        monkeypatch.setattr("cli.ui.ask", lambda question, default="": goal)

        assert actions.do_query_planner() is None
        assert message in flat()


class TestDorkGenerator:
    @pytest.fixture
    def typed(self, monkeypatch):
        holder = SimpleNamespace(lines=[])
        monkeypatch.setattr(actions.console, "input", lambda prompt="": holder.lines.pop(0))
        return holder

    def agent(self, dork):
        return SimpleNamespace(generate_gdork=lambda description: dork)

    def test_no_agent(self, monkeypatch, typed):
        monkeypatch.setattr("cli.menus.select_ia_agent", lambda: None)

        assert actions.do_generate_dork_ia() is None

    def test_empty_description(self, monkeypatch, typed, flat):
        monkeypatch.setattr("cli.menus.select_ia_agent", lambda: self.agent("x"))
        typed.lines = [" "]

        actions.do_generate_dork_ia()

        assert "Description cannot be empty" in flat()

    @pytest.mark.parametrize("answers, engine", [(["y", ""], "duckduckgo"), (["s", "Brave"], "brave"),
                                                 (["n"], None)])
    def test_dork_can_be_searched_right_away(self, monkeypatch, typed, record, flat,
                                             answers, engine):
        search = record()
        monkeypatch.setattr("cli.menus.select_ia_agent", lambda: self.agent("site:acme.test pdf"))
        monkeypatch.setattr(actions, "do_search", search)
        typed.lines = ["acme reports", *answers]

        actions.do_generate_dork_ia()

        assert "Dork Generated" in flat()
        if engine:
            assert search.calls[0][1]["engine"] == engine
            assert search.calls[0][1]["query"] == "site:acme.test pdf"
        else:
            assert search.calls == []

    def test_failed_dork(self, monkeypatch, typed, flat):
        monkeypatch.setattr("cli.menus.select_ia_agent", lambda: self.agent(None))
        typed.lines = ["acme reports"]

        actions.do_generate_dork_ia()

        assert "Failed to generate a dork" in flat()


def test_help_lists_every_option_group(flat):
    show_custom_help(get_parser())

    out = flat()
    for flag in ("--plan", "--recon", "--hibp-account", "--cache-clear", "--excel"):
        assert flag in out


# ---------------------------------------------------------------------------
# Providers
# ---------------------------------------------------------------------------

class TestGemini:
    @pytest.fixture
    def gemini(self, monkeypatch):
        monkeypatch.delenv("GEMINI_MODEL", raising=False)
        monkeypatch.delenv("GOOGLE_API_KEY_FOR_GEMINI", raising=False)
        return GeminiGenerator()

    def test_client_without_http_options(self, monkeypatch):
        made = []

        def client(api_key, **kwargs):
            if kwargs:
                raise TypeError("unexpected keyword argument 'http_options'")
            made.append(api_key)
            return SimpleNamespace()

        monkeypatch.setenv("GOOGLE_API_KEY_FOR_GEMINI", "key")
        monkeypatch.setattr("google.genai.Client", client)

        assert GeminiGenerator().client is not None
        assert made == ["key"]

    def test_client_that_cannot_start(self, monkeypatch, flat):
        def client(**kwargs):
            raise ValueError("bad key format")

        monkeypatch.setenv("GOOGLE_API_KEY_FOR_GEMINI", "key")
        monkeypatch.setattr("google.genai.Client", client)

        assert GeminiGenerator().client is None
        assert "Gemini init error: bad key format" in flat()

    def test_system_instruction_is_sent_apart(self, gemini):
        sent = []
        gemini.client = SimpleNamespace(models=SimpleNamespace(
            generate_content_stream=lambda **kw: sent.append(kw) or iter([SimpleNamespace(text="ok")])))

        assert list(gemini.stream("prompt", system="rules")) == ["ok"]
        assert sent[0]["config"] == {"system_instruction": "rules"}

    def test_sdk_without_streaming(self, gemini, capsys):
        sent = []
        gemini.client = SimpleNamespace(models=SimpleNamespace(
            generate_content=lambda **kw: sent.append(kw) or SimpleNamespace(text="whole")))

        assert gemini.generate("prompt", system="rules") == "whole"
        assert sent[0]["config"] == {"system_instruction": "rules"}
        assert "whole" in capsys.readouterr().out

    def test_sdk_without_streaming_that_fails(self, gemini):
        def broken(**kwargs):
            raise RuntimeError("quota")

        gemini.client = SimpleNamespace(models=SimpleNamespace(generate_content=broken))

        with pytest.raises(ProviderError, match="^Gemini: quota"):
            list(gemini.stream("prompt"))


class TestOllama:
    @pytest.fixture
    def ollama(self, monkeypatch):
        ollama = OllamaGenerator(model_name="qwen2.5:3b", host="http://ollama.test")
        monkeypatch.setattr(ollama, "_ping", lambda: True)
        return ollama

    def serve(self, monkeypatch, ollama, lines, status_fails=None):
        def post(url, json, timeout, stream):
            def check():
                if status_fails:
                    raise status_fails
            return SimpleNamespace(raise_for_status=check,
                                   iter_lines=lambda decode_unicode=True: iter(lines))

        monkeypatch.setattr(ollama._requests, "post", post)

    def test_blank_and_unreadable_lines_are_skipped(self, monkeypatch, ollama, capsys):
        self.serve(monkeypatch, ollama, ["", "not json", '{"response": "Hel"}',
                                         '{"response": "lo", "done": true}', '{"response": "x"}'])

        assert ollama.generate("prompt") == "Hello"
        assert "Hello" in capsys.readouterr().out

    def test_http_failure(self, monkeypatch, ollama):
        self.serve(monkeypatch, ollama, [], status_fails=requests.HTTPError("404 model"))

        with pytest.raises(ProviderError, match="^Ollama: 404 model"):
            list(ollama.stream("prompt"))

    def test_ping(self, monkeypatch):
        ollama = OllamaGenerator(host="http://ollama.test")

        def refused(url, timeout):
            raise ConnectionError("refused")

        monkeypatch.setattr(ollama._requests, "get", refused)
        assert ollama._ping() is False

        monkeypatch.setattr(ollama._requests, "get",
                            lambda url, timeout: SimpleNamespace(status_code=200))
        assert ollama._ping() is True


# ---------------------------------------------------------------------------
# SQLite: cache and cases
# ---------------------------------------------------------------------------

def broken_connection(*args, **kwargs):
    raise sqlite3.OperationalError("database is locked")


class TestCacheFailures:
    @pytest.fixture
    def cache(self, tmp_path, monkeypatch):
        monkeypatch.delenv("SCANNUS_CACHE_DISABLE", raising=False)
        return SQLiteCache(str(tmp_path / "cache.db"))

    def test_locked_database_is_a_miss_and_writes_are_dropped(self, cache, monkeypatch):
        cache.set("ns", "k", {"v": 1})
        monkeypatch.setattr(cache, "_connect", broken_connection)

        assert cache.get("ns", "k") is None
        cache.set("ns", "k2", 1)
        cache.invalidate("ns", "k")
        assert cache.clear() == 0

    def test_expired_and_corrupt_rows_are_misses(self, cache, tmp_path):
        cache.set("ns", "old", 1, ttl=-10)
        cache.set("ns", "bad", 1)
        with sqlite3.connect(str(tmp_path / "cache.db")) as conn:
            conn.execute("UPDATE cache SET value_json = '{oops' WHERE key = 'bad'")
        conn.close()

        assert cache.get("ns", "old") is None
        assert cache.get("ns", "bad") is None

    def test_purge_skips_while_another_thread_purges(self, cache, monkeypatch):
        purged = []
        monkeypatch.setattr(cache, "purge_expired", lambda: purged.append(1) or 0)
        cache._next_purge = 0
        assert cache._purge_lock.acquire()
        try:
            cache._maybe_purge()
        finally:
            cache._purge_lock.release()

        assert purged == []


class TestCaseDatabaseFailures:
    @pytest.fixture
    def db(self, tmp_path):
        return DBManager(str(tmp_path / "cases.db"))

    CASE = {"search_params": {}, "results": [{"title": "A", "link": "https://acme.test"}],
            "evidence": [], "investigation": None}

    def test_init_failure_is_reported(self, tmp_path, monkeypatch, flat):
        def refuse(path, mode):
            raise PermissionError("read-only")

        monkeypatch.setattr("core.database.os.chmod", refuse)

        DBManager(str(tmp_path / "cases.db"))

        assert "DB init error: read-only" in flat()

    def test_save_failure(self, db, monkeypatch):
        def broken(*args):
            raise sqlite3.IntegrityError("constraint")

        monkeypatch.setattr(db, "_insert_results", broken)

        assert db.save_case("acme", self.CASE) == (False, "Error saving case: constraint", False)

    def test_unknown_names(self, db):
        assert db.update_case("ghost", self.CASE) == (False, "No case named 'ghost' found.")
        assert db.delete_case("ghost") == (False, "No case named 'ghost' found.")
        assert db.get_case_by_id(999) is None

    def test_locked_database(self, db, monkeypatch, flat):
        monkeypatch.setattr(db, "_connect", broken_connection)

        assert db.get_all_cases() == []
        assert db.delete_case("acme") == (False, "Error deleting case: database is locked")
        assert db.get_case_by_id(1) is None
        assert "Error fetching cases" in flat()


# ---------------------------------------------------------------------------
# Rate limiter retries
# ---------------------------------------------------------------------------

class TestRetries:
    @pytest.fixture(autouse=True)
    def no_waiting(self, monkeypatch):
        throttle.reset_buckets()
        waits = []
        monkeypatch.setattr(throttle.time, "sleep", waits.append)

        async def no_sleep(seconds):
            waits.append(seconds)

        monkeypatch.setattr(throttle.asyncio, "sleep", no_sleep)
        return waits

    def test_transport_failures_are_retried_then_reported(self):
        def call():
            raise throttle.TransientError("reset")

        assert throttle.retry_http_sync(call, namespace="t1", max_retries=2) == (
            0, "transport: TransientError after retries")

    def test_busy_status_on_the_last_attempt_is_returned(self, no_waiting):
        answers = iter([(503, "busy", "not-a-number"), (503, "still busy", "2")])

        assert throttle.retry_http_sync(lambda: next(answers), namespace="t2",
                                        max_retries=1) == (503, "still busy")
        assert len(no_waiting) == 1

    @pytest.mark.parametrize("value, seconds", [(None, 4.0), ("", 4.0), ("2.5", 2.5),
                                                ("-3", 0.0), ("Wed, 21 Oct", 4.0)])
    def test_retry_after(self, value, seconds):
        assert throttle._parse_retry_after(value, 4.0) == seconds

    def test_decorators_give_up_after_their_retries(self):
        calls = []

        @throttle.throttled("t3", max_retries=1)
        def flaky():
            calls.append(1)
            raise throttle.TransientError("reset")

        @throttle.throttled_async("t4", max_retries=1)
        async def flaky_async():
            calls.append(2)
            raise throttle.TransientError("reset")

        with pytest.raises(throttle.TransientError):
            flaky()
        with pytest.raises(throttle.TransientError):
            asyncio.run(flaky_async())
        assert calls == [1, 1, 2, 2]


# ---------------------------------------------------------------------------
# DuckDuckGo paging
# ---------------------------------------------------------------------------

def ddg_page(*links):
    rows = "".join(
        f'<div class="result"><h2 class="result__title">T</h2>'
        f'<a class="result__a" href="{link}">T</a>'
        f'<a class="result__snippet">s</a></div>' for link in links)
    return SimpleNamespace(text=f"<html>{rows}</html>", status_code=200,
                           raise_for_status=lambda: None)


class TestDuckDuckGo:
    @pytest.fixture(autouse=True)
    def no_cache(self, tmp_path, monkeypatch):
        cache = SQLiteCache(str(tmp_path / "cache.db"))
        monkeypatch.setattr("search.engines.cache.get_cache", lambda: cache)

    def test_paging_stops_when_a_page_only_repeats(self, monkeypatch):
        pages = iter([ddg_page("https://a.test/1", "https://a.test/2"),
                      ddg_page("https://a.test/2", "https://a.test/1"),
                      ddg_page("https://a.test/3")])
        sent = []
        monkeypatch.setattr("requests.Session.post",
                            lambda self, url, data, timeout: sent.append(data) or next(pages))

        results = DuckDuckGoSearch().search("acme", pages=3)

        assert [r["link"] for r in results] == ["https://a.test/1", "https://a.test/2"]
        assert len(sent) == 2

    def test_network_failure_names_the_page(self, monkeypatch):
        def refused(self, url, data, timeout):
            raise requests.exceptions.ConnectionError("refused")

        monkeypatch.setattr("requests.Session.post", refused)

        with pytest.raises(RuntimeError, match=r"Network error searching DuckDuckGo \(page 1\)"):
            DuckDuckGoSearch().search("acme")

    @pytest.mark.parametrize("raw, clean", [
        ("/l/?kh=-1&uddg=https%3A%2F%2Facme.test%2Fa&rut=abc", "https://acme.test/a"),
        ("/l/?kh=-1", None),
        ("https://acme.test/b", "https://acme.test/b"),
    ])
    def test_redirect_links(self, raw, clean):
        assert DuckDuckGoSearch().clean_link(raw) == clean
