"""Tests for outbound URL safety (SSRF / scheme guards) and bounded HTTP streaming."""

import asyncio
from types import SimpleNamespace

import pytest

from analysis import advanced_osint as ao
from analysis import domain_osint as do
from analysis import tech_scanner as ts
from analysis import web_analyzer as wa
from core import net_safety as ns
from utils import file_download as fd
from utils import media_downloader as md


@pytest.fixture(autouse=True)
def reset_private_flag(monkeypatch):
    ns.set_allow_private(False)
    monkeypatch.delenv("SCANNUS_ALLOW_PRIVATE", raising=False)
    yield
    ns.set_allow_private(False)


class TestUrlValidation:
    @pytest.mark.parametrize("url", [
        "",
        "   ",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "ftp://example.com/file.txt",
        "gopher://127.0.0.1:6379/_INFO",
        "http:///no-host",
        "http://localhost/admin",
        "https://sub.localhost/api",
        "http://printer.local/status",
        "http://metadata.google.internal/computeMetadata/v1/",
        "http://127.0.0.1:11434/api/tags",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.1/",
        "http://192.168.1.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
    ])
    def test_unsafe_urls_are_rejected(self, url):
        with pytest.raises(ns.UnsafeURLError):
            ns.validate_target_url(url, resolve=False)

    def test_public_urls_pass(self):
        assert ns.validate_target_url("https://acme.test/path", resolve=False) == (
            "https://acme.test/path"
        )
        assert ns.validate_target_url("http://93.184.216.34/", resolve=False) == (
            "http://93.184.216.34/"
        )

    def test_dns_resolving_to_private_ip_is_blocked(self, monkeypatch):
        monkeypatch.setattr(
            ns.socket, "getaddrinfo",
            lambda host, port, type=None: [(2, 1, 6, "", ("127.0.0.1", 0))],
        )
        with pytest.raises(ns.UnsafeURLError, match="127.0.0.1"):
            ns.validate_target_url("https://rebind.acme.test/")

    def test_allow_private_permits_private_ip_but_still_blocks_file_scheme(self):
        ns.set_allow_private(True)
        assert ns.validate_target_url("http://127.0.0.1:8080/health") == (
            "http://127.0.0.1:8080/health"
        )
        with pytest.raises(ns.UnsafeURLError, match="scheme"):
            ns.validate_target_url("file:///etc/passwd")

    def test_env_allow_private(self, monkeypatch):
        monkeypatch.setenv("SCANNUS_ALLOW_PRIVATE", "1")
        assert ns.allow_private() is True
        assert ns.validate_target_url("http://10.1.2.3/") == "http://10.1.2.3/"


class TestRedirectsAndStreaming:
    def test_redirect_to_private_host_is_blocked_before_request(self):
        called = []

        def fake_get(url, **kwargs):
            called.append(url)
            assert kwargs["allow_redirects"] is False
            return SimpleNamespace(
                status_code=302,
                headers={"Location": "http://169.254.169.254/latest/meta-data/"},
                close=lambda: None,
            )

        with pytest.raises(ns.UnsafeURLError, match="169.254.169.254"):
            ns.safe_requests_get(fake_get, "https://acme.test/redirect")

        assert called == ["https://acme.test/redirect"]

    def test_redirect_to_public_host_succeeds_and_too_many_redirects_fails(self):
        replies = [
            SimpleNamespace(status_code=301, headers={"Location": "/final"}, close=lambda: None),
            SimpleNamespace(status_code=200, headers={}, text="ok"),
        ]
        seen = []

        def fake_get(url, **kwargs):
            seen.append(url)
            return replies.pop(0)

        resp = ns.safe_requests_get(fake_get, "https://acme.test/start")
        assert resp.text == "ok"
        assert seen == ["https://acme.test/start", "https://acme.test/final"]

        loop = lambda url, **kw: SimpleNamespace(
            status_code=302, headers={"Location": "https://acme.test/loop"}, close=lambda: None
        )
        with pytest.raises(ns.UnsafeURLError, match="Too many redirects"):
            ns.safe_requests_get(loop, "https://acme.test/loop", max_redirects=2)

    def test_read_bounded_rejects_declared_and_streamed_oversize(self):
        huge_header = SimpleNamespace(headers={"Content-Length": "99999999"})
        assert ns.read_bounded_bytes(huge_header, 1024) is None
        assert ns.read_bounded_text(huge_header, 1024) is None

        chunks_read = 0

        class StreamResp:
            headers = {}
            encoding = "utf-8"

            def iter_content(self, chunk_size):
                nonlocal chunks_read
                for _ in range(100):
                    chunks_read += 1
                    yield b"a" * 512

        assert ns.read_bounded_text(StreamResp(), 1024) is None
        assert chunks_read == 3  # stopped immediately once 1536 > 1024

    def test_web_analyzer_checks_ctype_before_streaming_body(self, monkeypatch):
        read_called = False

        class NonHtmlStream:
            status_code = 200
            headers = {"content-type": "application/octet-stream"}
            closed = False

            def raise_for_status(self):
                pass

            def iter_content(self, chunk_size):
                nonlocal read_called
                read_called = True
                yield b"huge binary"

            def close(self):
                self.closed = True

        resp = NonHtmlStream()
        monkeypatch.setattr(wa.requests, "get", lambda *a, **k: resp)

        assert wa._fetch_and_clean("https://acme.test/dump.bin") is None
        assert read_called is False
        assert resp.closed is True

    def test_web_analyzer_skips_oversized_html(self, monkeypatch):
        class OversizedHtml:
            status_code = 200
            headers = {"content-type": "text/html", "content-length": str(ns.MAX_HTML_BYTES + 1)}
            closed = False

            def raise_for_status(self):
                pass

            def close(self):
                self.closed = True

        resp = OversizedHtml()
        monkeypatch.setattr(wa.requests, "get", lambda *a, **k: resp)

        assert wa._fetch_and_clean("https://acme.test/huge.html") is None
        assert resp.closed is True

    def test_wayback_skips_oversized_snapshot(self, monkeypatch):
        class HugeArchive:
            status_code = 200
            headers = {"Content-Type": "text/html",
                       "Content-Length": str(ns.MAX_ARCHIVE_BYTES + 1)}
            closed = False

            def raise_for_status(self):
                pass

            def close(self):
                self.closed = True

        resp = HugeArchive()
        monkeypatch.setattr(ao.requests, "get", lambda *a, **k: resp)

        assert ao._wayback_fetch_uncached.__wrapped__("https://acme.test", "20240101000000") is None
        assert resp.closed is True


class TestIntegrationsBlockUnsafeUrls:
    def test_tools_reject_file_and_loopback_urls(self, tmp_path):
        assert wa._fetch_and_clean("http://127.0.0.1:11434/api/tags") is None
        assert ao.take_screenshot("file:///etc/passwd", output_dir=str(tmp_path)) is None
        assert ao.get_dynamic_text_from_url("file:///etc/passwd") is None
        assert ts.detect_technologies("http://169.254.169.254/latest") == ("none", [])
        assert fd.FileDownload(str(tmp_path)).download_file("file:///etc/passwd") is None
        assert md.download_media("http://127.0.0.1/media") is False
        assert "_error" in do._http_headers_fetch("http://127.0.0.1/")
        assert "_error" in asyncio.run(do._http_headers_fetch_async("http://127.0.0.1/"))
