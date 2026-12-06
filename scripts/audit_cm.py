#!/usr/bin/env python3
"""Run the equities parser over every cm_bhavcopy file in raw/ and report.

Read-only. Shows what real NSE data looks like across all format eras, so
validation rules are set from evidence: parse failures, date mismatches,
duplicate keys, zero/negative prices, high < low, OHLC outside the range,
zero volume, missing ISINs, and rows per file by year.

    set -a; . ./.env; set +a
    PYTHONPATH=src .venv/bin/python scripts/audit_cm.py [--state var/backfill_state.jsonl]
"""

from __future__ import annotations

import argparse
import collections
import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from nse_lake.parsers import ParseError
from nse_lake.parsers.cm import parse_cm
from nse_lake.raw_store import s3_from_env

PRICE_FIELDS = ("open", "high", "low", "close", "last", "prev_close")


def stored_files(state_path: Path) -> list[tuple[date, str]]:
    last = {}
    for line in state_path.read_text().splitlines():
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if rec["dataset"] == "cm_bhavcopy":
            last[rec["partition"]] = rec
    return sorted((date.fromisoformat(p.removeprefix("date=")), r["key"])
                  for p, r in last.items() if r["status"] == "ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", type=Path, default=Path("var/backfill_state.jsonl"))
    args = ap.parse_args()
    s3 = s3_from_env()
    files = stored_files(args.state)

    issues = collections.Counter()          # issue -> number of rows
    issue_files = collections.defaultdict(set)
    examples = collections.defaultdict(list)
    fmt_years = collections.defaultdict(collections.Counter)
    rows_by_year = collections.defaultdict(list)
    series_by_fmt = collections.defaultdict(collections.Counter)
    zero_vol_with_prices = collections.Counter()
    parse_errors = []

    def note(issue, d, row=None):
        issues[issue] += 1
        issue_files[issue].add(d)
        if len(examples[issue]) < 3:
            examples[issue].append((d.isoformat(), row and (row.symbol, row.series,
                                    str(row.open), str(row.high), str(row.low), str(row.close),
                                    row.volume, str(row.turnover))))

    for n, (d, key) in enumerate(files, 1):
        body = s3.get_object(Bucket="raw", Key=key)["Body"].read()
        try:
            rows = parse_cm(body)
        except ParseError as exc:
            parse_errors.append((d.isoformat(), str(exc)[:200]))
            continue
        fmt = rows[0].source_format if rows else "empty"
        fmt_years[d.year][fmt] += 1
        rows_by_year[d.year].append(len(rows))
        keys = collections.Counter((r.symbol, r.series) for r in rows)
        for k, v in keys.items():
            if v > 1:
                note("duplicate (symbol, series)", d)
        for r in rows:
            series_by_fmt[fmt][r.series] += 1
            if r.trade_date != d:
                note("trade_date != file date", d, r)
            if r.last is None:
                note("last is None (no last traded price)", d, r)
            for f in PRICE_FIELDS:
                v = getattr(r, f)
                if v is None:
                    continue
                if v < 0:
                    note(f"{f} < 0", d, r)
                elif v == 0:
                    note(f"{f} == 0", d, r)
            if r.high < r.low:
                note("high < low", d, r)
            if r.low > 0 and not (r.low <= r.open <= r.high):
                note("open outside [low, high]", d, r)
            if r.low > 0 and not (r.low <= r.close <= r.high):
                note("close outside [low, high]", d, r)
            if r.volume == 0:
                note("volume == 0", d, r)
                if r.close > 0:
                    zero_vol_with_prices[fmt] += 1
            if r.volume > 0 and r.low > 0:
                vwap = r.turnover / r.volume
                if not (r.low * Decimal("0.99") <= vwap <= r.high * Decimal("1.01")):
                    note("turnover/volume outside [low, high] +-1%", d, r)
            if r.source_format != "cm_legacy_v1" and not r.isin:
                note("isin missing (v2/udiff)", d, r)
            if not r.symbol or not r.series:
                note("blank symbol or series", d, r)
        if n % 1000 == 0:
            print(f"... {n}/{len(files)}", flush=True)

    print(f"\nfiles audited: {len(files)} ({files[0][0]} .. {files[-1][0]})")
    print(f"parse errors: {len(parse_errors)}")
    for e in parse_errors[:10]:
        print("   ", e)
    print("\nformat by year / rows per file (min, median, max):")
    for y in sorted(fmt_years):
        rs = sorted(rows_by_year[y])
        print(f"  {y}: {dict(fmt_years[y])}  rows {rs[0]}, {rs[len(rs) // 2]}, {rs[-1]}")
    print("\nissues (rows affected, files affected, first examples):")
    for issue, cnt in issues.most_common():
        print(f"  {issue:42} {cnt:8} rows in {len(issue_files[issue]):5} files  e.g. {examples[issue][:2]}")
    print("\nzero-volume rows that still carry a close price, by format:", dict(zero_vol_with_prices))
    print("\ntop series by format:")
    for fmt, c in series_by_fmt.items():
        print(f"  {fmt}: {len(c)} distinct; {c.most_common(10)}")


if __name__ == "__main__":
    main()
