import os
import subprocess
import sys
from pathlib import Path

import requests
from requests.structures import CaseInsensitiveDict

from analysis import tech_scanner


URL = "https://test.invalid/"


def test_wappalyzer_backend_is_installed():
    assert tech_scanner._HAS_WAPPALYZER is True


def test_importing_the_scanner_leaves_playwright_for_the_scan():
    result = subprocess.run(
        [sys.executable, "-c", "import sys, analysis.tech_scanner; "
                               "print(sorted(m for m in ('wappalyzer', 'playwright') "
                               "if m in sys.modules))"],
        cwd=Path(tech_scanner.__file__).resolve().parent.parent,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "[]"


def test_importing_the_scanner_prints_no_library_warnings():
    result = subprocess.run(
        [sys.executable, "-c", "import analysis.tech_scanner"],
        cwd=Path(tech_scanner.__file__).resolve().parent.parent,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0
    assert "Warning" not in result.stderr


def test_webtech_loads_on_a_system_without_a_data_folder(tmp_path):
    env = {key: value for key, value in os.environ.items() if key != "XDG_DATA_HOME"}
    env["HOME"] = str(tmp_path)

    result = subprocess.run(
        [sys.executable, "-c", "from analysis import tech_scanner; "
                               "print(tech_scanner._HAS_WEBTECH)"],
        cwd=Path(tech_scanner.__file__).resolve().parent.parent,
        env=env,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[-1] == "True"


def test_wappalyzer_http_scan_reads_headers_and_scripts(monkeypatch):
    """The installed wappalyzer package, offline: its signatures and row shape."""
    html = '<html><script src="/js/jquery-1.8.2.min.js"></script></html>'

    def fake_get(url, **kwargs):
        response = requests.Response()
        response.url, response.status_code, response.encoding = url, 200, "utf-8"
        response._content = html.encode()
        response.headers = CaseInsensitiveDict({"Server": "nginx", "Content-Type": "text/html"})
        return response

    monkeypatch.setattr("requests.get", fake_get)

    detected = {name: (version, category)
                for name, version, category in tech_scanner._wappalyzer_scan(URL, "fast")}

    assert "Nginx" in detected and "Web servers" in detected["Nginx"][1]
    assert detected["jQuery"][0] == "1.8.2"


def test_webtech_is_asked_for_json_and_its_report_is_parsed(monkeypatch):
    seen = {}

    class FakeWebTech:
        def __init__(self, options):
            seen["options"] = options

        def start_from_url(self, url, timeout):
            return {
                "tech": [{"name": "Nginx", "version": None}, {"name": "PHP", "version": "8.3"}],
                "headers": [{"name": "x-custom", "value": "1"}],
            }

    monkeypatch.setattr(tech_scanner, "WebTech", FakeWebTech)

    assert tech_scanner._detect_webtech(URL) == [
        ("Nginx", "", "Web Server"),
        ("PHP", "8.3", "Programming Language"),
    ]
    assert seen["options"]["json"] is True


def test_legacy_webtech_dict_report_is_still_parsed():
    assert tech_scanner._parse_webtech_report({"WordPress": "6.5"}) == [
        ("WordPress", "6.5", "CMS"),
    ]


def test_falls_back_to_webtech_when_wappalyzer_finds_nothing(monkeypatch):
    found = [("Nginx", "", "Web Server")]
    monkeypatch.setattr(tech_scanner, "_HAS_WAPPALYZER", True)
    monkeypatch.setattr(tech_scanner, "_detect_wappalyzer", lambda url: ("full", []))
    monkeypatch.setattr(tech_scanner, "_detect_webtech", lambda url: found)

    assert tech_scanner.detect_technologies(URL) == ("WebTech", found)
