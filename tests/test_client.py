"""NseClient behaviour, with no network.

Response bodies are the real NSE fixture files (fetched from RustFS, not in
git; see fixture_files.py); the only
non-NSE bodies are error pages, which carry no market data.
"""

import hashlib
from datetime import date

import pytest
import requests

from fixture_files import fixture_bytes
from nse_lake import sources
from nse_lake.client import Blocked, FetchFailed, NotPublished, NseClient

CM_ZIP = fixture_bytes("BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip", module_level=True)
HOLIDAYS = fixture_bytes("holiday-master_trading_2026.json", module_level=True)
SEC_FULL = fixture_bytes("sec_bhavdata_full_04122026.csv", module_level=True)
ERROR_PAGE = b"<!DOCTYPE html><html><title>Nse India</title>Unable to process</html>"

CM = sources.cm_bhavcopy(date(2026, 12, 4))


class FakeResponse:
    def __init__(self, status, content=b"", url=None, history=(), headers=None):
        self.status_code = status
        self.content = content
        self.url = url
        self.history = list(history)
        self.headers = headers or {}


class FakeSession:
    """Returns queued responses (or raises queued exceptions) in order."""

    def __init__(self, *responses):
        self.queue = list(responses)
        self.calls = []

    def get(self, url, headers, timeout, allow_redirects):
        self.calls.append({"url": url, "headers": headers})
        item = self.queue.pop(0)
        if isinstance(item, Exception):
            raise item
        if item.url is None:
            item.url = url
        return item


class FakeTime:
    def __init__(self):
        self.now = 1000.0
        self.sleeps = []

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def make_client(*responses, **kwargs):
    session, t = FakeSession(*responses), FakeTime()
    client = NseClient(session=session, sleep=t.sleep, clock=t.clock, **kwargs)
    return client, session, t


def test_fetch_returns_body_and_checksum():
    client, session, _ = make_client(FakeResponse(200, CM_ZIP))
    got = client.fetch(CM)
    assert got.content == CM_ZIP
    assert got.sha256 == hashlib.sha256(CM_ZIP).hexdigest()
    assert got.attempts == 1
    headers = session.calls[0]["headers"]
    assert headers["User-Agent"].startswith("Mozilla/5.0")
    assert headers["Referer"] == "https://www.nseindia.com/"


def test_404_is_not_published_and_not_retried():
    client, session, _ = make_client(FakeResponse(404, b"Not Found"))
    with pytest.raises(NotPublished):
        client.fetch(CM)
    assert len(session.calls) == 1


def test_503_then_success_backs_off_and_retries():
    client, session, t = make_client(FakeResponse(503), FakeResponse(200, CM_ZIP),
                                     backoff_base=5.0)
    assert client.fetch(CM).attempts == 2
    assert len(session.calls) == 2
    assert 5.0 in t.sleeps


def test_gives_up_after_max_retries():
    client, session, t = make_client(*[FakeResponse(503)] * 4, max_retries=3,
                                     backoff_base=5.0, backoff_max=12.0)
    with pytest.raises(FetchFailed, match="gave up after 4 attempts"):
        client.fetch(CM)
    assert len(session.calls) == 4
    assert t.sleeps == [5.0, 10.0, 12.0]  # exponential, capped at backoff_max


def test_403_is_not_retried():
    client, session, _ = make_client(FakeResponse(403, ERROR_PAGE))
    with pytest.raises(Blocked, match="403"):
        client.fetch(CM)
    assert len(session.calls) == 1


def test_html_error_page_with_200_is_retried_then_accepted():
    client, session, _ = make_client(FakeResponse(200, ERROR_PAGE), FakeResponse(200, CM_ZIP))
    assert client.fetch(CM).content == CM_ZIP
    assert len(session.calls) == 2


def test_truncated_zip_is_rejected():
    client, _, _ = make_client(*[FakeResponse(200, CM_ZIP[:5000])] * 2, max_retries=1)
    with pytest.raises(FetchFailed, match="zip"):
        client.fetch(CM)


def test_csv_html_and_json_checks():
    csv_src = sources.sec_bhavdata_full(date(2026, 12, 4))
    client, _, _ = make_client(FakeResponse(200, SEC_FULL))
    assert client.fetch(csv_src).content == SEC_FULL

    hol = sources.holidays()
    client, _, _ = make_client(FakeResponse(200, ERROR_PAGE), FakeResponse(200, HOLIDAYS))
    assert client.fetch(hol).content == HOLIDAYS


def test_connection_error_is_retried():
    client, session, _ = make_client(requests.ConnectionError("reset"), FakeResponse(200, CM_ZIP))
    assert client.fetch(CM).attempts == 2


def test_redirect_within_nse_is_allowed():
    hop = FakeResponse(301, url="https://www.nseindia.com/api/holiday-master?type=trading")
    final = FakeResponse(200, HOLIDAYS, url="https://www.nseindia.in/api/holiday-master?type=trading",
                         history=[hop])
    client, _, _ = make_client(final)
    assert client.fetch(sources.holidays()).final_url.startswith("https://www.nseindia.in/")


def test_redirect_off_nse_is_refused_without_retry():
    hop = FakeResponse(302, url=CM.url)
    final = FakeResponse(200, CM_ZIP, url="https://example.net/file.zip", history=[hop])
    client, session, _ = make_client(final)
    with pytest.raises(FetchFailed, match="non-NSE host"):
        client.fetch(CM)
    assert len(session.calls) == 1


def test_requests_are_spaced_by_min_interval():
    client, _, t = make_client(FakeResponse(200, CM_ZIP), FakeResponse(200, CM_ZIP),
                               min_interval=2.0)
    client.fetch(CM)
    t.now += 0.5  # caller spends 0.5 s between calls
    client.fetch(CM)
    assert t.sleeps == [1.5]


def test_retry_after_header_is_honoured():
    client, _, t = make_client(FakeResponse(429, headers={"Retry-After": "30"}),
                               FakeResponse(200, CM_ZIP), backoff_base=5.0)
    client.fetch(CM)
    assert 30.0 in t.sleeps


def test_exists_uses_one_byte_range_get():
    client, session, _ = make_client(FakeResponse(206, CM_ZIP[:1]), FakeResponse(404))
    assert client.exists(CM) is True
    assert session.calls[0]["headers"]["Range"] == "bytes=0-0"
    assert client.exists(sources.cm_bhavcopy(date(2026, 12, 5))) is False
