"""
utils/browser.py — Shared headless Firefox (Selenium) lifecycle and scrolling.

Centralises the Selenium/geckodriver boilerplate (including Termux path
detection, headless options, page-load timeouts and safe ``driver.quit()``
cleanup) used by screenshots, dynamic DOM scraping, media scraping and Yandex
reverse image search.
"""

from __future__ import annotations

import os
import time
from contextlib import contextmanager
from typing import Callable, Iterator, Sequence

from core.logging_setup import get_logger

_log = get_logger(__name__)

TERMUX_GECKODRIVER = "/data/data/com.termux/files/usr/bin/geckodriver"


@contextmanager
def headless_firefox(
    *,
    timeout: int | None = 45,
    extra_args: Sequence[str] = (),
) -> Iterator:
    """
    Context manager yielding a configured headless Firefox WebDriver and
    guaranteeing ``driver.quit()`` on exit.

    Raises ``ImportError`` if ``selenium`` is not installed.
    """
    from selenium import webdriver
    from selenium.webdriver.firefox.options import Options
    from selenium.webdriver.firefox.service import Service

    options = Options()
    options.add_argument("--headless")
    for arg in extra_args:
        options.add_argument(arg)

    service = (
        Service(executable_path=TERMUX_GECKODRIVER)
        if os.path.exists(TERMUX_GECKODRIVER)
        else None
    )

    driver = None
    try:
        driver = (
            webdriver.Firefox(options=options, service=service)
            if service
            else webdriver.Firefox(options=options)
        )
        if timeout is not None and hasattr(driver, "set_page_load_timeout"):
            driver.set_page_load_timeout(timeout)
        yield driver
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                _log.debug("selenium driver.quit() failed during cleanup", exc_info=True)


def scroll_to_bottom(
    driver,
    *,
    max_scrolls: int = 4,
    pause: float = 2.0,
    stop_when_unchanged: bool = True,
    sleep_fn: Callable[[float], None] = time.sleep,
) -> None:
    """Incrementally scrolls *driver* to trigger lazy-loaded page content."""
    last_height = (
        driver.execute_script("return document.body.scrollHeight")
        if stop_when_unchanged
        else None
    )
    for _ in range(max_scrolls):
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        sleep_fn(pause)
        if stop_when_unchanged:
            new_height = driver.execute_script("return document.body.scrollHeight")
            if new_height == last_height:
                break
            last_height = new_height
