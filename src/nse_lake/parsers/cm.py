"""Equities (cash market) bhavcopy parser: every NSE format -> EqRow.

Three formats, picked by the file's header (never guessed from the date):

  cm_legacy_v1  cmDDMONYYYYbhav.csv, 1994 .. 2011-06-21
                SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,
  cm_legacy_v2  same file name, 2011-06-22 .. 2024-07-05: adds TOTALTRADES,ISIN
  cm_udiff_v1   BhavCopy_NSE_CM_0_0_0_YYYYMMDD_F_0000.csv, 2024-01-01 .. 2024-06-20:
                reserved columns named Rsvd01..Rsvd04, plus a trailing comma
  cm_udiff_v2   same file name, 2024-06-21 ..: Rsvd1..Rsvd4, no trailing comma

Found by running every stored file through this parser (scripts/audit_cm.py):
- 2020-07-13 writes TIMESTAMP with a two-digit year ('13-Jul-20') and keeps
  the CSV under a nested path inside the zip. Two-digit years read as 20xx.
- Special Sunday sessions (2010-05-16: 7 rows, 2012-11-11: 14 rows) are
  real, complete files, not truncated ones.

Verified 2026-12-06: on 2024-06-28 (in both eras) legacy and UDiFF agree on
all 2,765 rows and every field, turnover in rupees in both. So no unit
conversion is needed. An unknown header raises ParseError: a new NSE
format must fail loudly, not load wrong.

Validation (row counts, positive prices, high >= low, ...) is separate: this
module only turns bytes into rows, or refuses.
"""

from __future__ import annotations

import csv
import io
import zipfile
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

from nse_lake.parsers import ParseError

_MONTHS = {m: i for i, m in enumerate(
    ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"), 1)}

_LEGACY_V1 = ("SYMBOL", "SERIES", "OPEN", "HIGH", "LOW", "CLOSE", "LAST", "PREVCLOSE",
              "TOTTRDQTY", "TOTTRDVAL", "TIMESTAMP")
_LEGACY_V2 = _LEGACY_V1 + ("TOTALTRADES", "ISIN")
_UDIFF_COMMON = ("TradDt", "BizDt", "Sgmt", "Src", "FinInstrmTp", "FinInstrmId", "ISIN",
                 "TckrSymb", "SctySrs", "XpryDt", "FininstrmActlXpryDt", "StrkPric", "OptnTp",
                 "FinInstrmNm", "OpnPric", "HghPric", "LwPric", "ClsPric", "LastPric",
                 "PrvsClsgPric", "UndrlygPric", "SttlmPric", "OpnIntrst", "ChngInOpnIntrst",
                 "TtlTradgVol", "TtlTrfVal", "TtlNbOfTxsExctd", "SsnId", "NewBrdLotQty", "Rmks")
_UDIFF_V1 = _UDIFF_COMMON + ("Rsvd01", "Rsvd02", "Rsvd03", "Rsvd04")
_UDIFF_V2 = _UDIFF_COMMON + ("Rsvd1", "Rsvd2", "Rsvd3", "Rsvd4")

FORMATS = {_LEGACY_V1: "cm_legacy_v1", _LEGACY_V2: "cm_legacy_v2",
           _UDIFF_V1: "cm_udiff_v1", _UDIFF_V2: "cm_udiff_v2"}


@dataclass(frozen=True)
class EqRow:
    trade_date: date
    symbol: str
    series: str
    isin: str | None          # None before 2011-06-22 (cm_legacy_v1)
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    last: Decimal | None      # None = no last traded price (legacy writes 0, UDiFF leaves it blank)
    prev_close: Decimal
    volume: int               # shares traded
    turnover: Decimal         # rupees
    trades: int | None        # None before 2011-06-22
    source_format: str


def parse_cm(content: bytes) -> list[EqRow]:
    """Parse an equities bhavcopy, zipped as NSE publishes it, or the CSV inside."""
    text = _decode(_unzip(content))
    rows = [r for r in csv.reader(io.StringIO(text)) if any(c.strip() for c in r)]
    if not rows:
        raise ParseError("empty file")
    header = rows[0]
    names = _header_names(header)
    fmt = FORMATS.get(names)
    if fmt is None:
        raise ParseError(f"unknown equities bhavcopy header: {','.join(header)}")
    idx = {n: i for i, n in enumerate(names)}
    parse_row = _udiff_row if fmt.startswith("cm_udiff") else _legacy_row
    out = []
    n = len(names)
    for line_no, raw in enumerate(rows[1:], start=2):
        # Trailing commas differ between header and rows in some eras (UDiFF
        # v1: header has one, rows do not), so compare against the named
        # columns and allow only empty cells past them.
        if len(raw) < n or any(c.strip() for c in raw[n:]):
            raise ParseError(f"line {line_no}: {len(raw)} fields, expected {n} named columns")
        cells = [c.strip() for c in raw[:n]]
        try:
            out.append(parse_row(cells, idx, fmt))
        except (ValueError, InvalidOperation) as exc:
            raise ParseError(f"line {line_no}: {exc}: {raw}") from exc
    return out


# -- helpers -------------------------------------------------------------------

def _unzip(content: bytes) -> bytes:
    if not content.startswith(b"PK"):
        return content
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            members = [n for n in zf.namelist() if not n.endswith("/")]
            if len(members) != 1:
                raise ParseError(f"expected one file in the zip, found {members}")
            return zf.read(members[0])
    except zipfile.BadZipFile as exc:
        raise ParseError(f"not a valid zip: {exc}") from exc


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ParseError(f"not UTF-8 text: {exc}") from exc


def _header_names(header: list[str]) -> tuple[str, ...]:
    names = [h.strip() for h in header]
    while names and names[-1] == "":   # legacy files end every line with a comma
        names.pop()
    return tuple(names)


def _dec(value: str, field: str) -> Decimal:
    if value == "":
        raise ValueError(f"{field} is blank")
    return Decimal(value)


def _last(value: str) -> Decimal | None:
    """LAST/LastPric: legacy writes 0 and UDiFF leaves blank when there is no
    last traded price (seen on debt series such as NCDs). Both become None;
    the two eras agree on this on 2024-06-28."""
    if value == "":
        return None
    d = Decimal(value)
    return None if d == 0 else d


def _int(value: str, field: str) -> int:
    if value == "":
        raise ValueError(f"{field} is blank")
    d = Decimal(value)
    if d != d.to_integral_value():
        raise ValueError(f"{field} is not a whole number: {value}")
    return int(d)


def _legacy_date(value: str) -> date:
    """'2-JAN-2006', '28-JUN-2024', and once '13-Jul-20' (2020-07-13).

    Fixed month table: strptime's %b is locale-dependent. A two-digit year
    is read as 20xx; NSE's legacy files start in 1994, so 19xx never occurs
    with two digits in practice, and the file-date check catches any slip.
    """
    try:
        day, mon, year = value.split("-")
        y = int(year)
        if len(year) == 2:
            y += 2000
        elif len(year) != 4:
            raise ValueError
        return date(y, _MONTHS[mon.upper()], int(day))
    except (ValueError, KeyError) as exc:
        raise ValueError(f"bad TIMESTAMP {value!r}") from exc


def _legacy_row(c: list[str], i: dict[str, int], fmt: str) -> EqRow:
    v2 = fmt == "cm_legacy_v2"
    return EqRow(
        trade_date=_legacy_date(c[i["TIMESTAMP"]]),
        symbol=c[i["SYMBOL"]],
        series=c[i["SERIES"]],
        isin=(c[i["ISIN"]] or None) if v2 else None,
        open=_dec(c[i["OPEN"]], "OPEN"),
        high=_dec(c[i["HIGH"]], "HIGH"),
        low=_dec(c[i["LOW"]], "LOW"),
        close=_dec(c[i["CLOSE"]], "CLOSE"),
        last=_last(c[i["LAST"]]),
        prev_close=_dec(c[i["PREVCLOSE"]], "PREVCLOSE"),
        volume=_int(c[i["TOTTRDQTY"]], "TOTTRDQTY"),
        turnover=_dec(c[i["TOTTRDVAL"]], "TOTTRDVAL"),
        trades=_int(c[i["TOTALTRADES"]], "TOTALTRADES") if v2 else None,
        source_format=fmt,
    )


def _udiff_row(c: list[str], i: dict[str, int], fmt: str) -> EqRow:
    if c[i["Sgmt"]] != "CM":
        raise ValueError(f"segment {c[i['Sgmt']]!r} is not CM")
    return EqRow(
        trade_date=date.fromisoformat(c[i["TradDt"]]),
        symbol=c[i["TckrSymb"]],
        series=c[i["SctySrs"]],
        isin=c[i["ISIN"]] or None,
        open=_dec(c[i["OpnPric"]], "OpnPric"),
        high=_dec(c[i["HghPric"]], "HghPric"),
        low=_dec(c[i["LwPric"]], "LwPric"),
        close=_dec(c[i["ClsPric"]], "ClsPric"),
        last=_last(c[i["LastPric"]]),
        prev_close=_dec(c[i["PrvsClsgPric"]], "PrvsClsgPric"),
        volume=_int(c[i["TtlTradgVol"]], "TtlTradgVol"),
        turnover=_dec(c[i["TtlTrfVal"]], "TtlTrfVal"),
        trades=_int(c[i["TtlNbOfTxsExctd"]], "TtlNbOfTxsExctd"),
        source_format=fmt,
    )
