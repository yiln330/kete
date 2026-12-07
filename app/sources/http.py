from __future__ import annotations

import threading
import time

USER_AGENT = "Kete/0.1 (personal self-hosted rental research; rate-limited)"
_lock = threading.Lock()
_last_fetch = 0.0

# Checked against the start of the document only. A full-page scan false-positives
# on ordinary pages that mention reCAPTCHA in their config.
BLOCK_MARKERS = (
    "just a moment",
    "cf-browser-verification",
    "access denied",
    "pardon our interruption",
    "request blocked",
    "are you a human",
)


def polite_wait(delay_seconds: float) -> None:
    """Shared gap between live requests, at least one second."""
    global _last_fetch
    delay = max(1.0, float(delay_seconds or 1))
    with _lock:
        wait = delay - (time.monotonic() - _last_fetch)
        if wait > 0:
            time.sleep(wait)
        _last_fetch = time.monotonic()


def is_blocked(html: str) -> bool:
    if not html or len(html) < 400:
        return True
    head = html[:4000].lower()
    return any(marker in head for marker in BLOCK_MARKERS)


def fetch_html(url: str, timeout: float = 12) -> str:
    """Fetch a page with Scrapling's HTTP fetcher. httpx is only used when
    Scrapling's fetcher cannot be imported."""
    try:
        return _scrapling_get(url, timeout)
    except (ImportError, ModuleNotFoundError):
        return _httpx_get(url, timeout)


def _scrapling_get(url: str, timeout: float) -> str:
    from scrapling.fetchers import Fetcher

    # One attempt. Scrapling's default is several 30s tries, which makes a
    # blocked or offline network look like a hung search before fixtures load.
    page = Fetcher.get(
        url,
        stealthy_headers=True,
        timeout=timeout,
        retries=0,
        retry_delay=0,
        follow_redirects=True,
    )
    status = int(getattr(page, "status", 200) or 200)
    html = str(getattr(page, "html_content", "") or "")
    if status >= 400:
        raise RuntimeError(f"HTTP {status} for {url}")
    return html


def _httpx_get(url: str, timeout: float) -> str:
    import httpx

    response = httpx.get(
        url,
        timeout=timeout,
        follow_redirects=True,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
    )
    response.raise_for_status()
    return response.text
