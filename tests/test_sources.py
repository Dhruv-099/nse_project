from datetime import date
from pathlib import Path

import pytest

from nse_lake import sources

FIXTURES = Path(__file__).parent / "fixtures" / "nse"


# Each fixture was downloaded from the URL the builder must produce, and is
# stored under NSE's own file name, so the names double as a URL check.
# (The 2024-06-28 legacy fixtures are parser fixtures only: that date is in
# the overlap, where the builders choose UDiFF; see test_era_switch.)
@pytest.mark.parametrize(
    "builder, day, fmt",
    [
        (sources.cm_bhavcopy, date(2000, 1, 3), "cm_legacy"),
        (sources.cm_bhavcopy, date(2006, 1, 2), "cm_legacy"),
        (sources.cm_bhavcopy, date(2026, 12, 4), "cm_udiff"),
        (sources.fo_bhavcopy, date(2026, 12, 4), "fo_udiff"),
        (sources.sec_bhavdata_full, date(2026, 12, 4), "sec_bhavdata_full"),
        (sources.mto, date(2026, 12, 4), "mto"),
        (sources.ind_close_all, date(2026, 12, 4), "ind_close_all"),
    ],
)
def test_filename_matches_real_fixture(builder, day, fmt):
    src = builder(day)
    assert src.fmt == fmt
    assert (FIXTURES / src.filename).is_file(), src.filename
    assert src.url.endswith("/" + src.filename)


def test_legacy_urls_match_verified_paths():
    assert sources.cm_bhavcopy(date(2006, 1, 2)).url == (
        "https://nsearchives.nseindia.com/content/historical/EQUITIES/2006/JAN/"
        "cm02JAN2006bhav.csv.zip")
    assert sources.fo_bhavcopy(date(2023, 12, 29)).url == (
        "https://nsearchives.nseindia.com/content/historical/DERIVATIVES/2023/DEC/"
        "fo29DEC2023bhav.csv.zip")


def test_udiff_url_matches_verified_path():
    assert sources.cm_bhavcopy(date(2026, 12, 4)).url == (
        "https://nsearchives.nseindia.com/content/cm/"
        "BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip")


@pytest.mark.parametrize("builder", [sources.cm_bhavcopy, sources.fo_bhavcopy])
def test_era_switch_on_udiff_start(builder):
    assert builder(date(2023, 12, 29)).fmt.endswith("_legacy")
    assert builder(date(2024, 1, 1)).fmt.endswith("_udiff")


def test_deals_always_uses_csv_export():
    src = sources.deals("bulk_deals", date(2026, 12, 4), date(2026, 12, 4))
    assert src.url.endswith("&csv=true")
    assert "optionType=bulk_deals&from=04-12-2026&to=04-12-2026" in src.url
    assert src.kind == "csv"
    assert src.filename == "bulk_deals_20261204_20261204.csv"


def test_deals_rejects_unknown_kind_and_reversed_range():
    with pytest.raises(ValueError):
        sources.deals("short_deals", date(2026, 1, 1), date(2026, 1, 2))
    with pytest.raises(ValueError):
        sources.deals("bulk_deals", date(2026, 1, 2), date(2026, 1, 1))
    with pytest.raises(ValueError):
        sources.corporate_actions(date(2026, 1, 2), date(2026, 1, 1))


def test_corporate_actions_url():
    src = sources.corporate_actions(date(2015, 1, 1), date(2015, 12, 31))
    assert src.url == ("https://www.nseindia.com/api/corporates-corporateActions"
                       "?index=equities&from_date=01-01-2015&to_date=31-12-2015")
    assert src.kind == "json"
