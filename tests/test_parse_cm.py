"""Equities bhavcopy parser, on real NSE files (fetched from RustFS, not in git).

Expected values are copied from the CSV text of each file, not from the
parser. Error-path inputs are real files with one deliberate defect.
"""

import io
import zipfile
from datetime import date
from decimal import Decimal as D

import pytest

from fixture_files import fixture_bytes
from nse_lake.parsers import ParseError
from nse_lake.parsers.cm import EqRow, parse_cm

CASES = {
    # file: (trade date, format, rows)
    "cm03JAN2000bhav.csv.zip": (date(2000, 1, 3), "cm_legacy_v1", 1188),
    "cm02JAN2006bhav.csv.zip": (date(2006, 1, 2), "cm_legacy_v1", 876),
    "cm11NOV2012bhav.csv.zip": (date(2012, 11, 11), "cm_legacy_v2", 14),   # Sunday special session
    "cm13JUL2020bhav.csv.zip": (date(2020, 7, 13), "cm_legacy_v2", 2001),  # '13-Jul-20', nested zip path
    "BhavCopy_NSE_CM_0_0_0_20240101_F_0000.csv.zip": (date(2024, 1, 1), "cm_udiff_v1", 2683),
    "cm28JUN2024bhav.csv.zip": (date(2024, 6, 28), "cm_legacy_v2", 2765),
    "BhavCopy_NSE_CM_0_0_0_20240628_F_0000.csv.zip": (date(2024, 6, 28), "cm_udiff_v2", 2765),
    "BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip": (date(2026, 12, 4), "cm_udiff_v2", 3732),
}


def parse(name):
    return parse_cm(fixture_bytes(name))


def find(rows, symbol, series):
    (row,) = [r for r in rows if r.symbol == symbol and r.series == series]
    return row


@pytest.mark.parametrize("name", CASES)
def test_every_format_parses_completely(name):
    day, fmt, count = CASES[name]
    rows = parse(name)
    assert len(rows) == count
    assert {r.source_format for r in rows} == {fmt}
    assert {r.trade_date for r in rows} == {day}
    assert len({(r.symbol, r.series) for r in rows}) == count  # no duplicate keys


def test_legacy_v1_row_values():
    # 21STCENMGM,EQ,20,24.6,20,24.55,24.6,19.65,54000,1271385,3-JAN-2000,
    r = find(parse("cm03JAN2000bhav.csv.zip"), "21STCENMGM", "EQ")
    assert r == EqRow(date(2000, 1, 3), "21STCENMGM", "EQ", None, D("20"), D("24.6"), D("20"),
                      D("24.55"), D("24.6"), D("19.65"), 54000, D("1271385"), None, "cm_legacy_v1")


def test_legacy_v2_row_values():
    # KFINTECH,EQ,706.55,706.8,699.3,700.2,700.9,699.6,309376,216677545.75,28-JUN-2024,9218,INE138Y01010,
    r = find(parse("cm28JUN2024bhav.csv.zip"), "KFINTECH", "EQ")
    assert (r.isin, r.open, r.close, r.last, r.volume, r.turnover, r.trades) == (
        "INE138Y01010", D("706.55"), D("700.2"), D("700.9"), 309376, D("216677545.75"), 9218)


def test_udiff_v2_row_values():
    # ...,IN0020200104,SGBJUN28,GB,...,12600.00,12640.00,12499.99,12529.30,12520.00,12639.14,,
    #    12527.78,,,1458,18306771.74,115,F1,1,...
    r = find(parse("BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip"), "SGBJUN28", "GB")
    assert r == EqRow(date(2026, 12, 4), "SGBJUN28", "GB", "IN0020200104", D("12600.00"),
                      D("12640.00"), D("12499.99"), D("12529.30"), D("12520.00"), D("12639.14"),
                      1458, D("18306771.74"), 115, "cm_udiff_v2")


def test_udiff_v1_blank_last_price_is_none():
    # IIFL NT (an NCD) on 2024-01-01: LastPric is blank
    rows = parse("BhavCopy_NSE_CM_0_0_0_20240101_F_0000.csv.zip")
    ncd = find(rows, "IIFL", "NT")
    assert ncd.last is None and ncd.close == D("1000.00") and ncd.volume == 386
    assert find(rows, "ZOTA", "EQ").last == D("480.95")


def test_legacy_zero_last_price_is_none():
    # SRTRANSFIN,YT,1115,1135,1115,1135,0,1115,150,169509.9,13-Jul-20,7,INE721A07OG8
    r = find(parse("cm13JUL2020bhav.csv.zip"), "SRTRANSFIN", "YT")
    assert r.last is None and r.close == D("1135")


def test_two_digit_year_is_20xx():
    # 20MICRONS,EQ,...,13-Jul-20,1382,INE144J01027
    r = find(parse("cm13JUL2020bhav.csv.zip"), "20MICRONS", "EQ")
    assert r.trade_date == date(2020, 7, 13) and r.trades == 1382


def test_legacy_and_udiff_agree_on_overlap_day():
    """2024-06-28 exists in both formats: every row must match except the format tag."""
    def key(rows):
        return {(r.symbol, r.series): r.__dict__ | {"source_format": None} for r in rows}
    legacy = key(parse("cm28JUN2024bhav.csv.zip"))
    udiff = key(parse("BhavCopy_NSE_CM_0_0_0_20240628_F_0000.csv.zip"))
    assert legacy.keys() == udiff.keys()
    assert [k for k in legacy if legacy[k] != udiff[k]] == []


def test_plain_csv_without_zip():
    raw = fixture_bytes("cm02JAN2006bhav.csv.zip")
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        csv_bytes = zf.read(zf.namelist()[0])
    assert parse_cm(csv_bytes) == parse_cm(raw)


# -- refusals: real files with one deliberate defect ---------------------------

def csv_text(name):
    with zipfile.ZipFile(io.BytesIO(fixture_bytes(name))) as zf:
        return zf.read(zf.namelist()[0]).decode()


def test_unknown_header_is_refused():
    text = csv_text("cm02JAN2006bhav.csv.zip").replace("TOTTRDVAL", "TOTTRDVAL_LAKHS", 1)
    with pytest.raises(ParseError, match="unknown equities bhavcopy header"):
        parse_cm(text.encode())


def test_short_row_is_refused():
    lines = csv_text("cm02JAN2006bhav.csv.zip").splitlines()
    lines[5] = ",".join(lines[5].split(",")[:-3])
    with pytest.raises(ParseError, match="line 6"):
        parse_cm("\n".join(lines).encode())


def test_extra_non_empty_cell_is_refused():
    lines = csv_text("cm02JAN2006bhav.csv.zip").splitlines()
    lines[5] += "UNEXPECTED"
    with pytest.raises(ParseError, match="line 6"):
        parse_cm("\n".join(lines).encode())


def test_blank_required_field_is_refused():
    lines = csv_text("cm02JAN2006bhav.csv.zip").splitlines()
    cells = lines[5].split(",")
    cells[5] = ""  # CLOSE
    lines[5] = ",".join(cells)
    with pytest.raises(ParseError, match="CLOSE is blank"):
        parse_cm("\n".join(lines).encode())


def test_bad_zip_and_multi_member_zip_are_refused():
    raw = fixture_bytes("cm02JAN2006bhav.csv.zip")
    with pytest.raises(ParseError, match="zip"):
        parse_cm(raw[:4000])
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.csv", csv_text("cm02JAN2006bhav.csv.zip"))
        zf.writestr("b.csv", csv_text("cm03JAN2000bhav.csv.zip"))
    with pytest.raises(ParseError, match="one file"):
        parse_cm(buf.getvalue())
