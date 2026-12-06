"""What to download from NSE: one function per dataset, returning a Source.

Pure functions, no network. Every URL pattern and era boundary here was
verified against NSE on 2026-12-06; see docs/nse-sources.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

ARCHIVE = "https://nsearchives.nseindia.com"
API = "https://www.nseindia.com/api"

# CM and F&O bhavcopies exist in two formats. UDiFF files start on
# 2024-01-01; legacy files stop after 2024-07-05. In the overlap we take
# UDiFF so each date has exactly one raw file and one parser.
UDIFF_START = date(2024, 1, 1)

# Fixed table instead of strftime("%b"), which depends on the locale.
_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN",
           "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")

DEAL_KINDS = ("bulk_deals", "block_deals")


@dataclass(frozen=True)
class Source:
    """One downloadable file.

    dataset:  logical dataset name, also the raw/ prefix (raw/<dataset>/...)
    url:      where to fetch it
    filename: name to store it under in raw/, NSE's own name where it has one
    kind:     body type the client checks for: "zip", "csv" or "json"
    fmt:      parser format id, so the transform picks the right parser
    """

    dataset: str
    url: str
    filename: str
    kind: str
    fmt: str


def _ddmmyyyy(d: date) -> str:
    return f"{d:%d%m%Y}"


def _api_date(d: date) -> str:
    return f"{d:%d-%m-%Y}"


def _legacy_parts(d: date) -> tuple[str, str]:
    mon = _MONTHS[d.month - 1]
    return mon, f"{d.day:02d}{mon}{d.year}"


def _check_range(start: date, end: date) -> None:
    if start > end:
        raise ValueError(f"start {start} is after end {end}")


def cm_bhavcopy(d: date) -> Source:
    """Equities (cash market) bhavcopy for one trade date."""
    if d >= UDIFF_START:
        name = f"BhavCopy_NSE_CM_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
        return Source("cm_bhavcopy", f"{ARCHIVE}/content/cm/{name}", name, "zip", "cm_udiff")
    mon, stamp = _legacy_parts(d)
    name = f"cm{stamp}bhav.csv.zip"
    url = f"{ARCHIVE}/content/historical/EQUITIES/{d.year}/{mon}/{name}"
    return Source("cm_bhavcopy", url, name, "zip", "cm_legacy")


def fo_bhavcopy(d: date) -> Source:
    """F&O bhavcopy for one trade date."""
    if d >= UDIFF_START:
        name = f"BhavCopy_NSE_FO_0_0_0_{d:%Y%m%d}_F_0000.csv.zip"
        return Source("fo_bhavcopy", f"{ARCHIVE}/content/fo/{name}", name, "zip", "fo_udiff")
    mon, stamp = _legacy_parts(d)
    name = f"fo{stamp}bhav.csv.zip"
    url = f"{ARCHIVE}/content/historical/DERIVATIVES/{d.year}/{mon}/{name}"
    return Source("fo_bhavcopy", url, name, "zip", "fo_legacy")


def sec_bhavdata_full(d: date) -> Source:
    """Full equities bhavcopy with delivery quantity and percentage."""
    name = f"sec_bhavdata_full_{_ddmmyyyy(d)}.csv"
    return Source("sec_bhavdata_full", f"{ARCHIVE}/products/content/{name}", name, "csv",
                  "sec_bhavdata_full")


def mto(d: date) -> Source:
    """Security-wise delivery position (MTO), longer history than sec_bhavdata_full."""
    name = f"MTO_{_ddmmyyyy(d)}.DAT"
    return Source("mto", f"{ARCHIVE}/archives/equities/mto/{name}", name, "csv", "mto")


def ind_close_all(d: date) -> Source:
    """Closing values of all NSE indices for one date."""
    name = f"ind_close_all_{_ddmmyyyy(d)}.csv"
    return Source("ind_close_all", f"{ARCHIVE}/content/indices/{name}", name, "csv",
                  "ind_close_all")


def deals(kind: str, start: date, end: date) -> Source:
    """Bulk or block deals between two dates (inclusive), as CSV.

    Always the CSV export: the JSON form of this API silently stops at
    70 rows with no paging. The daily bulk.csv/block.csv only hold the
    latest day, so this one endpoint serves both daily runs and backfill.
    """
    if kind not in DEAL_KINDS:
        raise ValueError(f"kind must be one of {DEAL_KINDS}, got {kind!r}")
    _check_range(start, end)
    url = (f"{API}/historicalOR/bulk-block-short-deals?optionType={kind}"
           f"&from={_api_date(start)}&to={_api_date(end)}&csv=true")
    name = f"{kind}_{start:%Y%m%d}_{end:%Y%m%d}.csv"
    return Source(kind, url, name, "csv", f"{kind}_csv")


def corporate_actions(start: date, end: date) -> Source:
    """Corporate actions with ex-date between two dates (inclusive), as JSON."""
    _check_range(start, end)
    url = (f"{API}/corporates-corporateActions?index=equities"
           f"&from_date={_api_date(start)}&to_date={_api_date(end)}")
    name = f"corporate_actions_{start:%Y%m%d}_{end:%Y%m%d}.json"
    return Source("corporate_actions", url, name, "json", "corporate_actions_json")


def holidays() -> Source:
    """Trading holidays for the current year, all segments."""
    return Source("holidays", f"{API}/holiday-master?type=trading",
                  "holiday-master_trading.json", "json", "holiday_master")
