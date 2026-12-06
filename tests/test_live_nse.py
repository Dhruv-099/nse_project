"""Live checks against NSE. Skipped unless NSE_LIVE=1. Makes 3 requests.

    NSE_LIVE=1 .venv/bin/pytest -m live
"""

import hashlib
import os
from datetime import date
from pathlib import Path

import pytest

from nse_lake import sources
from nse_lake.client import NseClient

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(os.environ.get("NSE_LIVE") != "1", reason="set NSE_LIVE=1 to hit NSE"),
]

FIXTURES = Path(__file__).parent / "fixtures" / "nse"


@pytest.fixture(scope="module")
def client():
    return NseClient()


def test_download_matches_fixture_byte_for_byte(client):
    src = sources.cm_bhavcopy(date(2026, 12, 4))
    got = client.fetch(src)
    expected = (FIXTURES / src.filename).read_bytes()
    assert got.sha256 == hashlib.sha256(expected).hexdigest()


def test_saturday_is_not_published(client):
    assert client.exists(sources.cm_bhavcopy(date(2026, 12, 5))) is False


def test_legacy_archive_exists(client):
    assert client.exists(sources.cm_bhavcopy(date(2006, 1, 2))) is True
