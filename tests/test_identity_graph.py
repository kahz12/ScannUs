"""Offline tests for ``analysis.profile_extractor``, ``analysis.identity_graph`` and cross-case persistence."""

import io
import sys
from types import SimpleNamespace

import pytest

from analysis import identity_graph as ig
from analysis import profile_extractor as pe
from core import state
from core.cache import SQLiteCache
from core.database import DBManager
from core.findings import FindingsHub


@pytest.fixture
def isolated_env(tmp_path, monkeypatch):
    cache = SQLiteCache(str(tmp_path / "cache.db"))
    hub = FindingsHub()
    db_path = str(tmp_path / "cases.db")
    monkeypatch.setattr("core.cache.get_cache", lambda: cache)
    monkeypatch.setattr(ig, "get_hub", lambda: hub)
    monkeypatch.setattr(ig, "DIR_GRAPHS", str(tmp_path / "graphs"))
    monkeypatch.setattr(ig, "DIR_REPORTS", str(tmp_path / "reports"))
    monkeypatch.setattr(state, "LAST_RESULTS", [])
    monkeypatch.setattr(state, "CURRENT_CASE", {
        "search_params": {}, "results": [], "evidence": [],
        "investigation": None, "identity_graph": None,
    })
    return SimpleNamespace(cache=cache, hub=hub, db_path=db_path, tmp=tmp_path)


# ---------------------------------------------------------------------------
# Universal profile URL & text extraction
# ---------------------------------------------------------------------------

class TestProfileExtractor:
    @pytest.mark.parametrize("url, expected", [
        ("https://github.com/alice_dev", ("github", "alice_dev")),
        ("https://x.com/AliceDev", ("twitter", "AliceDev")),
        ("https://www.reddit.com/user/alice_99/", ("reddit", "alice_99")),
        ("https://www.linkedin.com/in/alice-lee", ("linkedin", "alice-lee")),
        ("https://steamcommunity.com/id/alice_gm", ("steam", "alice_gm")),
        ("https://youtube.com/@alicecodes", ("youtube", "alicecodes")),
        ("https://mastodon.social/@alice_fed", ("mastodon.social", "alice_fed")),
        ("https://bsky.app/profile/alice.bsky.social", ("bluesky", "alice")),
        ("https://alice.carrd.co/", ("carrd", "alice")),
        ("https://alice.github.io/", ("github", "alice")),
        ("https://x.com/AlejoOficial_", ("twitter", "AlejoOficial_")),
        ("https://github.com/login", None),
        ("https://dev.to/llms.txt", None),
        ("https://dev.to/code-of-conduct", None),
        ("https://ko-fi.com/promote", None),
        ("https://x.com/explore", None),
        ("https://example.com/about.html", None),
        ("ftp://github.com/alice", None),
    ])
    def test_extract_handle_from_url(self, url, expected):
        assert pe.extract_handle_from_url(url) == expected

    def test_extract_rename_mentions_english_and_spanish(self):
        text = (
            "Hello! Formerly @alice_old, moved to @alice_new. "
            "También como @alicia_dev y antes era @alicia98. "
            "Ignore formerly @the."
        )
        found = [m["handle"] for m in pe.extract_rename_mentions(text)]
        assert found == ["alice_old", "alice_new", "alicia_dev", "alicia98"]

    def test_parse_profile_html_extracts_all_universal_signals(self):
        html = """<!doctype html>
        <html>
          <head>
            <title>Alice Dev</title>
            <link rel="canonical" href="https://github.com/alice_renamed">
            <link rel="me" href="https://mastodon.social/@alice_fed">
            <meta property="og:title" content="Alice Dev">
            <meta property="og:description" content="Formerly @alice_v1 · contact alice@acme.io">
            <meta property="og:image" content="/avatar.png">
            <meta property="profile:username" content="alice_renamed">
            <script type="application/ld+json">
              {
                "@type": "Person",
                "alternateName": ["alice_alt"],
                "identifier": "424242",
                "sameAs": ["https://x.com/alice_tw", "https://alicedev.example"]
              }
            </script>
          </head>
          <body>
            <a href="https://t.me/alice_tg">Telegram</a>
            <a href="https://alicedev.example/blog">Site</a>
          </body>
        </html>"""

        meta = pe.parse_profile_html(
            "https://github.com/alice_old",
            html,
            final_url="https://github.com/alice_renamed",
            redirect_chain=["https://github.com/alice_old", "https://github.com/alice_renamed"],
        )

        assert meta["redirect_rename"]["from_handle"] == "alice_old"
        assert meta["redirect_rename"]["to_handle"] == "alice_renamed"
        assert meta["canonical_rename"]["to_handle"] == "alice_renamed"
        assert {p["handle"] for p in meta["declared_profiles"]} == {"alice_fed", "alice_tw"}
        assert any(s["handle"] == "alice_tg" for s in meta["social_links"])
        assert "alicedev.example" in meta["personal_domains"]
        assert "alice@acme.io" in meta["selectors"]["emails"]
        assert any(m["handle"] == "alice_v1" for m in meta["rename_mentions"])
        assert meta["avatar_url"] == "https://github.com/avatar.png"
        assert meta["is_dot_truncated_fp"] is False

    def test_parse_profile_ignores_org_jsonld_chrome_subdomains_and_dot_truncation(self):
        html = """<!doctype html>
        <html>
          <head>
            <link rel="canonical" href="https://ko-fi.com/alejo">
            <script type="application/ld+json">
              {
                "@graph": [
                  {
                    "@type": "Organization",
                    "name": "Ko-fi",
                    "sameAs": ["https://twitter.com/kofi_button", "https://instagram.com/kofi_button"]
                  },
                  {
                    "@type": "ProfilePage",
                    "mainEntity": {
                      "@type": "Person",
                      "sameAs": ["https://github.com/real_person"]
                    }
                  }
                ]
              }
            </script>
          </head>
          <body>
            <header><a href="https://dev.to/enter">Sign in</a></header>
            <nav><a href="https://ko-fi.com/R6R21RXQN">Featured</a></nav>
            <main>
              <a href="https://help.ko-fi.com/support">Help</a>
              <a href="https://myportfolio.example">Portfolio</a>
            </main>
            <footer>
              <a href="https://twitter.com/kofi_button">Platform Twitter</a>
              <a href="https://algolia.com">Search by Algolia</a>
            </footer>
          </body>
        </html>"""

        meta = pe.parse_profile_html("https://ko-fi.com/alejo.az", html)

        # ASP.NET/Rails dot-truncation detected — NOT a canonical rename
        assert meta["is_dot_truncated_fp"] is True
        assert meta["canonical_rename"] is None
        # Platform Organization JSON-LD ignored, Person inside ProfilePage kept
        assert [p["handle"] for p in meta["declared_profiles"]] == ["real_person"]
        # Footer/nav/header chrome and sibling subdomains stripped
        social_handles = {s["handle"] for s in meta["social_links"]}
        assert "kofi_button" not in social_handles
        assert "R6R21RXQN" not in social_handles
        assert "enter" not in social_handles
        assert "help.ko-fi.com" not in meta["personal_domains"]
        assert "algolia.com" not in meta["personal_domains"]
        assert "myportfolio.example" in meta["personal_domains"]

    def test_fetch_profile_follows_public_redirect_and_blocks_private(self, monkeypatch):
        replies = [
            SimpleNamespace(status_code=301, headers={"Location": "https://github.com/alice_new"},
                            close=lambda: None),
            SimpleNamespace(status_code=200, headers={"content-type": "text/html"},
                            text="<html><title>Alice New</title></html>", close=lambda: None),
        ]
        monkeypatch.setattr(pe.requests, "get", lambda *a, **k: replies.pop(0))

        fetched = pe._fetch_profile_with_redirects("https://github.com/alice_old")
        assert fetched is not None
        final_url, chain, html = fetched
        assert final_url == "https://github.com/alice_new"
        assert chain == ["https://github.com/alice_old", "https://github.com/alice_new"]
        assert "Alice New" in html

        # Private SSRF blocked immediately
        assert pe._fetch_profile_with_redirects("http://127.0.0.1/admin") is None

    def test_avatar_fingerprint_sha256_and_optional_dhash(self, monkeypatch):
        raw = b"\x89PNG\r\n\x1a\nfake-bytes"
        fp = pe.compute_avatar_fingerprint(raw)
        assert fp["size"] == len(raw)
        assert len(fp["sha256"]) == 64

        # Graceful fallback when Pillow is absent
        monkeypatch.setitem(sys.modules, "PIL", None)
        monkeypatch.setitem(sys.modules, "PIL.Image", None)
        assert pe.compute_avatar_fingerprint(raw)["dhash"] is None
        assert pe.hamming_distance("ffffffffffffffff", "fffffffffffffff0") == 4

    def test_avatar_dhash_when_pillow_available(self):
        pil_image = pytest.importorskip("PIL.Image")
        img1 = pil_image.new("RGB", (32, 32))
        img2 = pil_image.new("RGB", (64, 64))
        for y in range(32):
            for x in range(32):
                img1.putpixel((x, y), (x * 8, y * 8, 128))
        for y in range(64):
            for x in range(64):
                img2.putpixel((x, y), (x * 4, y * 4, 128))
        b1, b2 = io.BytesIO(), io.BytesIO()
        img1.save(b1, format="PNG")
        img2.save(b2, format="JPEG", quality=60)

        fp1 = pe.compute_avatar_fingerprint(b1.getvalue())
        fp2 = pe.compute_avatar_fingerprint(b2.getvalue())
        assert fp1["sha256"] != fp2["sha256"]
        assert fp1["dhash"] is not None and fp2["dhash"] is not None
        assert pe.hamming_distance(fp1["dhash"], fp2["dhash"]) <= pe.DHASH_MAX_DISTANCE

    def test_fetch_avatar_fingerprint_caches_and_rejects_non_image(self, isolated_env, monkeypatch):
        calls = []

        def fake_get(url, **kwargs):
            calls.append(url)
            if "notimg" in url:
                return SimpleNamespace(status_code=200, headers={"content-type": "text/html"},
                                       content=b"<html>", close=lambda: None)
            return SimpleNamespace(status_code=200, headers={"content-type": "image/png"},
                                   content=b"avatar-bytes", close=lambda: None)

        monkeypatch.setattr(pe.requests, "get", fake_get)

        assert pe.fetch_avatar_fingerprint("https://cdn.acme.test/notimg") is None
        # Second call for failed non-image hits the negative cache (no extra HTTP call)
        assert pe.fetch_avatar_fingerprint("https://cdn.acme.test/notimg") is None
        assert calls.count("https://cdn.acme.test/notimg") == 1
        first = pe.fetch_avatar_fingerprint("https://cdn.acme.test/a.png")
        second = pe.fetch_avatar_fingerprint("https://cdn.acme.test/a.png")
        assert first == second and first["sha256"]
        assert calls.count("https://cdn.acme.test/a.png") == 1

    def test_wayback_negative_lookup_is_cached(self, isolated_env, monkeypatch):
        cdx_calls = []

        def fake_resolve(url, when="earliest"):
            cdx_calls.append(url)
            return None

        monkeypatch.setattr("analysis.advanced_osint.wayback_resolve_timestamp", fake_resolve)

        assert pe.compare_wayback_links("https://example.test/none", []) is None
        assert pe.compare_wayback_links("https://example.test/none", []) is None
        assert len(cdx_calls) == 1

    def test_serp_mentions_stops_immediately_when_search_blocked(self, monkeypatch):
        from search.engines.duckduckgosearch import SearchBlockedError

        seen = []

        def blocked(engine, pages, start_page, query):
            seen.append(query)
            raise SearchBlockedError("captcha")

        monkeypatch.setattr("cli.actions._search_with_or", blocked)
        assert pe.search_handle_mentions("alice_old") == []
        assert len(seen) == 1

    def test_compare_wayback_links_detects_handle_transition(self, isolated_env, monkeypatch):
        archived_html = (
            '<a href="https://x.com/alice_old">Twitter</a>'
            '<a href="https://github.com/alice_gh">GitHub</a>'
            '<p>Moved to @alice_extra</p>'
        )
        monkeypatch.setattr("analysis.advanced_osint.wayback_resolve_timestamp",
                            lambda url, when="earliest": "20220101000000")
        monkeypatch.setattr(
            pe.requests, "get",
            lambda *a, **k: SimpleNamespace(
                status_code=200, text=archived_html,
                raise_for_status=lambda: None, close=lambda: None,
            ),
        )

        current_links = [
            {"platform": "twitter", "handle": "alice_new", "url": "https://x.com/alice_new"},
            {"platform": "github", "handle": "alice_gh", "url": "https://github.com/alice_gh"},
        ]
        wb = pe.compare_wayback_links("https://linktr.ee/alice", current_links)

        assert wb is not None
        assert wb["transitions"] == [{
            "platform": "twitter",
            "old_handle": "alice_old",
            "new_handle": "alice_new",
            "snapshot_date": "2022-01-01 00:00:00",
            "archive_url": "https://web.archive.org/web/20220101000000id_/https://linktr.ee/alice",
        }]
        assert any(m["handle"] == "alice_extra" for m in wb["mentions"])

    def test_handle_similarity_and_serp_mentions(self, monkeypatch):
        assert pe.handle_similarity("juan.dev", "juandev_99") >= 0.72
        assert pe.handle_similarity("juan.dev", "completely_other") < 0.5
        assert pe.handle_similarity("", "abc") == 0.0

        monkeypatch.setattr(
            "cli.actions._search_with_or",
            lambda engine, pages, start_page, query: [
                {
                    "title": "Alice (@alice_old) formerly @alice_2020",
                    "description": "Now posting as @alice_old and @alice_new on forums",
                    "link": "https://github.com/alice_gh",
                },
                {
                    # Fuzzy semantic hit that does NOT mention alice_old — must be ignored
                    "title": "Random Alice Smith",
                    "description": "Profile in Mexico",
                    "link": "https://www.linkedin.com/in/random-alice-999",
                },
                {
                    # Own indexed profile for alice_old
                    "title": "Alice (@alice_old)",
                    "description": "Official profile",
                    "link": "https://x.com/alice_old",
                },
            ],
        )
        leads = pe.search_handle_mentions("alice_old")
        handles = {item["handle"] for item in leads}
        assert {"alice_2020", "alice_gh", "alice_new"} <= handles
        assert "random-alice-999" not in handles
        assert any(item["kind"] == "serp_own_profile" and item["source"] == "https://x.com/alice_old"
                   for item in leads)


# ---------------------------------------------------------------------------
# IdentityGraph model, Noisy-OR scoring, correlation & Pyvis export
# ---------------------------------------------------------------------------

class TestIdentityGraphModel:
    def test_noisy_or_scoring_and_bands(self):
        assert ig.combine_weights([]) == 0.0
        assert ig.combine_weights([0.80]) == 0.80
        # 1 - (1 - 0.50) * (1 - 0.50) = 0.75
        assert ig.combine_weights([0.50, 0.50]) == 0.75
        assert ig.confidence_band(0.85) == "high"
        assert ig.confidence_band(0.60) == "medium"
        assert ig.confidence_band(0.25) == "low"

    def test_shared_selector_avatar_and_similarity_correlation(self):
        g = ig.IdentityGraph("alice_dev")
        g.link_artifact("alice_dev", "email", "alice@acme.test", source="https://github.com/alice_dev")
        g.link_artifact("alice.dev99", "email", "alice@acme.test", source="https://gitlab.com/alice.dev99")
        g.link_artifact("alice_dev", "avatar", "sha_a", meta={"sha256": "sha_a", "dhash": "00ff00ff00ff00ff"})
        g.link_artifact("alice_alt", "avatar", "sha_b", meta={"sha256": "sha_b", "dhash": "00ff00ff00ff00fe"})

        g.correlate_shared_artifacts()
        candidates = {c["handle"]: c for c in g.rank_alias_candidates("alice_dev")}

        assert "alice.dev99" in candidates
        assert candidates["alice.dev99"]["confidence"] == "high"
        # Both shared_selector (0.85) and handle_similarity (0.20) -> 1 - 0.15*0.80 = 0.88
        assert candidates["alice.dev99"]["score"] == pytest.approx(0.88, abs=0.01)

        assert "alice_alt" in candidates
        assert candidates["alice_alt"]["confidence"] == "medium"
        assert any("dHash" in r for r in candidates["alice_alt"]["reasons"])

    def test_round_trip_and_self_contained_pyvis_export(self, isolated_env, monkeypatch):
        workdir = isolated_env.tmp / "cwd"
        workdir.mkdir()
        monkeypatch.chdir(workdir)

        g = ig.IdentityGraph("alice_old")
        g.add_evidence_edge(
            "username", "alice_old", "username", "alice_new",
            signal="wayback_rename",
            source="https://web.archive.org/...",
            detail="Wayback twitter: @alice_old -> @alice_new",
            relation="renamed_to",
        )
        restored = ig.IdentityGraph.from_dict(g.to_dict())
        assert restored.rank_alias_candidates()[0]["handle"] == "alice_new"
        assert restored.rank_alias_candidates()[0]["relation"] == "renamed_to"

        html_path = restored.export_html()
        html = open(html_path, encoding="utf-8").read()
        assert "alice_old" in html and "alice_new" in html
        assert "lib/vis-" not in html and not (workdir / "lib").exists()

    def test_ai_rename_hints_verifies_handles_and_redacts_pii(self):
        prompts = []

        class FakeAgent:
            def __init__(self, reply):
                self.generator = SimpleNamespace(
                    generate=lambda p: prompts.append(p) or reply
                )

        snippets = [{
            "source": "https://bio.test",
            "text": "My new handle is @alice_2026. Card 4111 1111 1111 1111.",
        }]
        agent = FakeAgent('[{"handle": "alice_2026", "reason": "stated"}, '
                          '{"handle": "invented_ghost", "reason": "hallucinated"}]')

        hints = ig.extract_ai_rename_hints("alice_old", snippets, agent)

        assert hints == [{"handle": "alice_2026", "reason": "stated"}]
        assert "[withheld: credit_cards]" in prompts[0]
        assert "4111 1111 1111 1111" not in prompts[0]
        assert "<page_text>" in prompts[0]

    def test_quiet_model_call_and_summary_without_alias_candidates(self):
        calls = []

        class StreamAgent:
            def _ask_model(self, prompt):
                calls.append(prompt)
                return "- Verified 1 profile; no aliases found."

        g = ig.IdentityGraph("alejo.az")
        g.link_artifact("alejo.az", "profile", "https://www.duolingo.com/profile/alejo.az")
        g.skipped_false_positives.append({
            "url": "https://ko-fi.com/alejo.az",
            "canonical_url": "https://ko-fi.com/alejo",
            "reason": "dot-extension truncation false positive",
        })

        summary = ig.summarize_identity_graph(g, StreamAgent())
        assert summary == "- Verified 1 profile; no aliases found."
        assert "duolingo.com/profile/alejo.az" in calls[0]
        assert "ko-fi.com/alejo.az" in calls[0]


# ---------------------------------------------------------------------------
# End-to-end offline investigation + SQLite cross-case matching
# ---------------------------------------------------------------------------

class TestInvestigateAndCrossCases:
    def test_two_hop_investigation_with_cross_case_and_db_persistence(
            self, isolated_env, monkeypatch):
        # Seed a previously saved case sharing an email and an avatar SHA-256
        db = DBManager(isolated_env.db_path)
        prev_graph = ig.IdentityGraph("prior_user")
        prev_graph.link_artifact("prior_user", "avatar", "deadbeef" * 8,
                                 meta={"sha256": "deadbeef" * 8})
        ok, _, _ = db.save_case("older_case", {
            "search_params": {"type": "identity-graph", "value": "prior_user"},
            "results": [],
            "evidence": [{"category": "emails", "value": "alice@acme.test",
                          "confidence": "high", "source": "https://old.test", "tool": "test"}],
            "investigation": None,
            "identity_graph": prev_graph.to_dict(),
        })
        assert ok is True
        monkeypatch.setattr("core.database.DBManager", lambda: DBManager(isolated_env.db_path))

        # Mock enumeration, profile fetch, avatar fetch, Wayback and SERP
        def fake_enum(handle, backend="auto", timeout=20):
            if handle == "alice_old":
                return [{"site": "GitHub", "url": "https://github.com/alice_old"}]
            if handle == "alice_new":
                return [{"site": "GitLab", "url": "https://gitlab.com/alice_new"}]
            return []

        def fake_profile(url):
            if url == "https://github.com/alice_old":
                return pe.parse_profile_html(
                    url,
                    '<html><head>'
                    '<link rel="canonical" href="https://github.com/alice_new">'
                    '<meta property="og:image" content="https://cdn.test/av.png">'
                    '</head><body>alice@acme.test</body></html>',
                    final_url="https://github.com/alice_new",
                )
            return pe.parse_profile_html(
                url,
                '<html><head><meta property="og:image" content="https://cdn.test/av.png">'
                '</head><body>alice@acme.test</body></html>',
            )

        monkeypatch.setattr("search.username_enum.enumerate_username", fake_enum)
        monkeypatch.setattr(ig, "fetch_profile_metadata", fake_profile)
        monkeypatch.setattr(ig, "fetch_avatar_fingerprint",
                            lambda u: {"url": u, "sha256": "deadbeef" * 8, "dhash": None, "size": 100})
        monkeypatch.setattr(ig, "compare_wayback_links", lambda u, links: None)
        monkeypatch.setattr(ig, "search_handle_mentions", lambda h, engine="duckduckgo": [])

        picked = []

        def choose(cands):
            picked.extend(c["handle"] for c in cands)
            return ["alice_new"]

        report = ig.investigate_username_identity(
            "alice_old",
            select_pivots=choose,
            cross_cases=True,
        )

        assert report is not None
        assert picked == ["alice_new"]
        assert report["expanded_handles"] == ["alice_old", "alice_new"]
        top = report["candidates"][0]
        assert top["handle"] == "alice_new"
        assert top["relation"] == "renamed_to"
        assert top["confidence"] == "high"
        assert {m["kind"] for m in report["cross_case_matches"]} == {"email", "avatar"}
        assert all(m["case_name"] == "older_case" for m in report["cross_case_matches"])
        assert report["html_path"] and report["json_path"]
        assert "alice_new" in [f.value for f in isolated_env.hub.of_kind("username")]

        # Persist and reload through DBManager
        ok, _, _ = db.save_case("current_case", state.CURRENT_CASE)
        assert ok is True
        loaded = db.get_case_by_name("current_case")
        assert loaded["identity_graph"]["seed_handle"] == "alice_old"

    def test_empty_handle_returns_none(self, isolated_env):
        assert ig.investigate_username_identity("  ") is None

    def test_dot_truncated_and_same_platform_links_are_not_ingested(self, isolated_env, monkeypatch):
        monkeypatch.setattr(
            "search.username_enum.enumerate_username",
            lambda h, backend="auto", timeout=10: [
                {"site": "kofi", "url": "https://ko-fi.com/alejo.az"},
                {"site": "devto", "url": "https://dev.to/alejo.az"},
            ],
        )

        def fake_profile(url):
            if "ko-fi.com" in url:
                return pe.parse_profile_html(
                    url,
                    '<html><head><link rel="canonical" href="https://ko-fi.com/alejo"></head>'
                    '<body><a href="https://x.com/someone_else">X</a></body></html>',
                )
            return pe.parse_profile_html(
                url,
                '<html><body>'
                '<a href="https://dev.to/some_other_author">Other</a>'
                '<a href="https://github.com/real_alejo_gh">GH</a>'
                '</body></html>',
            )

        monkeypatch.setattr(ig, "fetch_profile_metadata", fake_profile)
        monkeypatch.setattr(ig, "fetch_avatar_fingerprint", lambda u: None)
        monkeypatch.setattr(ig, "compare_wayback_links", lambda u, links: None)
        monkeypatch.setattr(ig, "search_handle_mentions", lambda h, engine="duckduckgo": [])

        report = ig.investigate_username_identity("alejo.az", max_pivots=0, save_html=False, save_json=False)
        cand_handles = {c["handle"] for c in report["candidates"]}
        assert "alejo" not in cand_handles
        assert "someone_else" not in cand_handles
        assert "some_other_author" not in cand_handles
        assert "real_alejo_gh" in cand_handles
        assert len(report["skipped_false_positives"]) == 1
        assert report["skipped_false_positives"][0]["url"] == "https://ko-fi.com/alejo.az"
