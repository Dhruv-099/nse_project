"""How to download from NSE: polite, retrying, and strict about what it accepts.

Rules (docs/nse-sources.md, project.md section 4):
- Browser-like User-Agent and an NSE Referer; no cookies are needed.
- At least `min_interval` seconds between any two requests from one client.
- GET only. NSE's archive answers HEAD with 503 for files that exist, so
  `exists()` uses a one-byte range GET.
- 404 means "not published" and raises NotPublished at once. The caller
  decides whether that is a failure (expected trading day) or a skip.
- 429, 5xx, timeouts, connection errors and bodies of the wrong type (NSE
  sometimes sends an HTML error page with status 200) are retried with
  exponential backoff. 403 is not retried: it means we are blocked, and
  retrying would make it worse.
- Redirects are followed only within NSE's own hosts
  (www.nseindia.com/api redirects to www.nseindia.in).

One client per task/thread: the rate limiter is not thread-safe.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import urlsplit

import requests

from nse_lake.sources import Source

log = logging.getLogger(__name__)

USER_AGENT = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
ALLOWED_HOSTS = frozenset({"nsearchives.nseindia.com", "www.nseindia.com", "www.nseindia.in"})
RETRY_STATUS = frozenset({429, 500, 502, 503, 504})

_ACCEPT = {
    "json": "application/json, text/plain, */*",
    "zip": "application/zip, application/octet-stream, */*",
    "csv": "text/csv, text/plain, */*",
}


class NseError(Exception):
    """Base class for NSE download errors."""


class NotPublished(NseError):
    """NSE answered 404: the file does not exist (yet, or ever)."""


class FetchFailed(NseError):
    """The download did not succeed after retries, or must not be retried."""


class Blocked(FetchFailed):
    """NSE answered 403: it is refusing this client. Stop all requests."""


class _Retryable(Exception):
    """Internal: this attempt failed in a way worth retrying."""

    def __init__(self, reason: str, wait: float | None = None):
        super().__init__(reason)
        self.wait = wait


@dataclass(frozen=True)
class Fetched:
    source: Source
    content: bytes
    final_url: str
    status: int
    sha256: str
    fetched_at: datetime
    attempts: int


class NseClient:
    def __init__(
        self,
        *,
        min_interval: float = 2.0,
        max_retries: int = 4,
        backoff_base: float = 5.0,
        backoff_max: float = 120.0,
        timeout: tuple[float, float] = (10.0, 60.0),
        max_bytes: int = 100 * 1024 * 1024,
        session: requests.Session | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.min_interval = min_interval
        self.max_retries = max_retries
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.timeout = timeout
        self.max_bytes = max_bytes
        self._session = session or requests.Session()
        self._sleep = sleep
        self._clock = clock
        self._last_request: float | None = None

    # -- public API -------------------------------------------------------

    def fetch(self, source: Source) -> Fetched:
        """Download a source and check its body matches source.kind."""
        resp, attempts = self._request(
            source.url, self._headers(source.kind), lambda r: _check_body(source.kind, r.content)
        )
        content = resp.content
        return Fetched(
            source=source,
            content=content,
            final_url=resp.url,
            status=resp.status_code,
            sha256=hashlib.sha256(content).hexdigest(),
            fetched_at=datetime.now(timezone.utc),
            attempts=attempts,
        )

    def exists(self, source: Source) -> bool:
        """True if NSE has the file. Costs one tiny range request, no body check."""
        headers = self._headers(source.kind) | {"Range": "bytes=0-0"}
        try:
            self._request(source.url, headers, None)
        except NotPublished:
            return False
        return True

    # -- internals --------------------------------------------------------

    def _headers(self, kind: str) -> dict[str, str]:
        return {
            "User-Agent": USER_AGENT,
            "Referer": "https://www.nseindia.com/",
            "Accept": _ACCEPT[kind],
            "Accept-Language": "en-US,en;q=0.9",
        }

    def _throttle(self) -> None:
        if self._last_request is not None:
            wait = self._last_request + self.min_interval - self._clock()
            if wait > 0:
                self._sleep(wait)
        self._last_request = self._clock()

    def _backoff(self, attempt: int, hint: float | None) -> float:
        wait = min(self.backoff_max, self.backoff_base * 2 ** attempt)
        if hint is not None:
            wait = min(self.backoff_max, max(wait, hint))
        return wait

    def _request(self, url, headers, check_body):
        last = "no attempt made"
        for attempt in range(self.max_retries + 1):
            if attempt:
                self._sleep(self._backoff(attempt - 1, getattr(last, "wait", None)))
            self._throttle()
            try:
                resp = self._attempt(url, headers, check_body)
            except _Retryable as exc:
                last = exc
                log.warning("NSE %s: attempt %d/%d failed: %s",
                            url, attempt + 1, self.max_retries + 1, exc)
                continue
            log.info("NSE %s: %d, %d bytes, attempt %d",
                     url, resp.status_code, len(resp.content), attempt + 1)
            return resp, attempt + 1
        raise FetchFailed(f"{url}: gave up after {self.max_retries + 1} attempts: {last}")

    def _attempt(self, url, headers, check_body):
        try:
            resp = self._session.get(url, headers=headers, timeout=self.timeout,
                                     allow_redirects=True)
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise _Retryable(f"{type(exc).__name__}: {exc}") from exc

        for hop in [*resp.history, resp]:
            host = urlsplit(hop.url).hostname
            if host not in ALLOWED_HOSTS:
                raise FetchFailed(f"{url}: redirected to non-NSE host {host!r}")

        status = resp.status_code
        if status == 404:
            log.info("NSE %s: 404, not published", url)
            raise NotPublished(url)
        if status in RETRY_STATUS:
            raise _Retryable(f"HTTP {status}", wait=_retry_after(resp))
        if status == 403:
            raise Blocked(f"{url}: HTTP 403, NSE is refusing this client; not retrying")
        if status not in (200, 206):
            raise FetchFailed(f"{url}: unexpected HTTP {status}")
        if len(resp.content) > self.max_bytes:
            raise FetchFailed(f"{url}: body is {len(resp.content)} bytes, over {self.max_bytes}")
        if check_body is not None:
            try:
                check_body(resp)
            except ValueError as exc:
                raise _Retryable(f"bad body: {exc}") from exc
        return resp


def _retry_after(resp) -> float | None:
    value = resp.headers.get("Retry-After", "")
    return float(value) if value.strip().isdigit() else None


def _check_body(kind: str, content: bytes) -> None:
    """Raise ValueError if the body is not the expected type of file."""
    if not content:
        raise ValueError("empty body")
    head = content[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith((b"<!doctype", b"<html", b"<?xml")):
        raise ValueError("got an HTML page instead of data")
    if kind == "zip":
        try:
            with zipfile.ZipFile(io.BytesIO(content)) as zf:
                if not zf.namelist():
                    raise ValueError("zip has no members")
                bad = zf.testzip()
        except zipfile.BadZipFile as exc:
            raise ValueError(f"not a valid zip: {exc}") from exc
        if bad is not None:
            raise ValueError(f"zip member {bad!r} fails its CRC check")
    elif kind == "json":
        try:
            json.loads(content)
        except ValueError as exc:
            raise ValueError(f"not valid JSON: {exc}") from exc
