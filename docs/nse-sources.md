# NSE data sources: what was verified

Probed from the VM on 2026-12-06 with curl (browser User-Agent, `Referer: https://www.nseindia.com/`, 2 s between requests). Samples in this doc come from real downloaded files. Resolves part of open decision 1 and decision 5 in `project.md`.

## Access rules learned

- Host for all daily files: `https://nsearchives.nseindia.com`. No cookies needed.
- **HEAD requests are unreliable**: `content/historical/...` returns 503 to HEAD but 200 to GET. Probe with `GET` + `Range: bytes=0-0` (206 = exists, 404 = missing).
- `https://www.nseindia.com/` (homepage) returns 403 to curl, so cookie sessions are not an option.
- **JSON APIs need no cookies** (verified 2026-12-06): every `www.nseindia.com/api/...` call 301-redirects to `www.nseindia.in/api/...`, which answers with a browser User-Agent and `Referer` alone. Follow redirects (`curl -L`, `requests` default). Holidays, corporate actions and bulk/block deals all work this way.

## Equities (CM) bhavcopy: two format eras

| Era | URL | Coverage verified |
| --- | --- | --- |
| Legacy | `/content/historical/EQUITIES/{YYYY}/{MON}/cm{DD}{MON}{YYYY}bhav.csv.zip` (MON upper-case, e.g. `JUN`) | 1994-11-03 to 2024-07-05; 404 from 2024-07-12 |
| UDiFF | `/content/cm/BhavCopy_NSE_CM_0_0_0_{YYYYMMDD}_F_0000.csv.zip` | 2024-01-01 to today; 404 on 2023-12-29 |

**Jan to Jul 2024 exist in both formats**, which gives real data to reconcile the two parsers against.

Legacy columns (2000/2006): `SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,` (trailing comma = empty last column). `TIMESTAMP` is `D-MON-YYYY` (`2-JAN-2006`).

**Equities format versions, from running the parser over every stored file** (`scripts/audit_cm.py`, 6,451 files, Dec 2000 to Dec 2026, 0 parse errors; parser in `src/nse_lake/parsers/cm.py`):

| Version | Dates | Header |
| --- | --- | --- |
| `cm_legacy_v1` | .. 2011-06-21 | 11 columns above |
| `cm_legacy_v2` | 2011-06-22 .. 2024-07-05 | adds `TOTALTRADES,ISIN` |
| `cm_udiff_v1` | 2024-01-01 .. 2024-06-20 | UDiFF, reserved columns `Rsvd01..Rsvd04`, header ends with a comma but rows do not |
| `cm_udiff_v2` | 2024-06-21 .. | UDiFF, `Rsvd1..Rsvd4` |

- Legacy and UDiFF agree on every row and field on 2024-06-28 (2,765 rows); turnover is in rupees in both.
- 2020-07-13 writes `TIMESTAMP` with a two-digit year (`13-Jul-20`) and nests the CSV inside the zip as `cm13JUL2020bhav.csv/cm13JUL2020bhav.csv`.
- No last traded price: legacy writes `LAST=0`, UDiFF leaves `LastPric` blank (seen on NCD series). Parsed as `None`.
- Special Sunday sessions are small, complete files: 2010-05-16 (7 rows), 2012-11-11 (14 rows).
- Real data that validation must tolerate (counts over all files): 555 rows with open/high/low = 0 but a close and volume (no normal-market trade, mostly `BE`); 219 rows with close outside [low, high] (mostly the `T0` series from 2024); 11 rows with `prev_close` = 0 (new listings); 2 rows where turnover/volume falls outside [low, high]. No duplicate (symbol, series), no negative prices, no high < low, no zero-volume rows.

UDiFF columns (shared with F&O): `TradDt,BizDt,Sgmt,Src,FinInstrmTp,FinInstrmId,ISIN,TckrSymb,SctySrs,XpryDt,FininstrmActlXpryDt,StrkPric,OptnTp,FinInstrmNm,OpnPric,HghPric,LwPric,ClsPric,LastPric,PrvsClsgPric,UndrlygPric,SttlmPric,OpnIntrst,ChngInOpnIntrst,TtlTradgVol,TtlTrfVal,TtlNbOfTxsExctd,SsnId,NewBrdLotQty,Rmks,Rsvd1..4`. Dates ISO.

Row counts: 2000-01-03: 1188 · 2006-01-02: 876 · 2024-06-28: 2765 · 2026-12-04: 3732.

## F&O bhavcopy

| Era | URL | Coverage verified |
| --- | --- | --- |
| Legacy | `/content/historical/DERIVATIVES/{YYYY}/{MON}/fo{DD}{MON}{YYYY}bhav.csv.zip` | 2000-06-12 and 2024-06-28 exist; 404 on 2024-07-12 |
| UDiFF | `/content/fo/BhavCopy_NSE_FO_0_0_0_{YYYYMMDD}_F_0000.csv.zip` | 2024-01-01 onward; 404 on 2023-01-03 |

Legacy columns: `INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYP,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,OPEN_INT,CHG_IN_OI,TIMESTAMP,`. Futures use `STRIKE_PR=0`, `OPTION_TYP=XX`. **Units differ from UDiFF** (`VAL_INLAKH` = value in lakh vs `TtlTrfVal` in rupees; `CONTRACTS` vs `TtlTradgVol`); confirm on the overlap period before mapping.

Rows: 2024-06-28 legacy 41,519 · 2026-12-04 UDiFF 38,892.

## Other datasets

| Dataset | URL | Format | Notes |
| --- | --- | --- | --- |
| Full bhavcopy + delivery | `/products/content/sec_bhavdata_full_{DDMMYYYY}.csv` | CSV, `, ` separated (comma + space) | `SYMBOL, SERIES, DATE1, PREV_CLOSE, OPEN_PRICE, HIGH_PRICE, LOW_PRICE, LAST_PRICE, CLOSE_PRICE, AVG_PRICE, TTL_TRD_QNTY, TURNOVER_LACS, NO_OF_TRADES, DELIV_QTY, DELIV_PER`. 2020-01-03 exists, 2010-01-04 404: start date TBD |
| Delivery (MTO) | `/archives/equities/mto/MTO_{DDMMYYYY}.DAT` | 4 header lines, then `20,SrNo,Symbol,Series,Qty,DelivQty,DelivPct` | 2006-01-02 exists. Longer history than `sec_bhavdata_full` |
| Index close | `/content/indices/ind_close_all_{DDMMYYYY}.csv` | `Index Name,Index Date,Open..,High..,Low..,Closing..,Points Change,Change(%),Volume,Turnover (Rs. Cr.),P/E,P/B,Div Yield`; date `DD-MM-YYYY` | 170 indices on 2026-12-04. Exists 2015-01-01 and 2018-01-02; 404 on 2012-01-02 and 2010-01-04. **Starts between 2012 and 2015**; exact date TBD |
| Bulk deals | `/content/equities/bulk.csv` | `Date,Symbol,Security Name,Client Name,Buy/Sell,Quantity Traded,Trade Price / Wght. Avg. Price,Remarks` | Latest day only, no date in the URL. Use the API below for history |
| Block deals | `/content/equities/block.csv` | same minus `Remarks` | Latest day only |
| Bulk / block deals history | `www.nseindia.com/api/historicalOR/bulk-block-short-deals?optionType={bulk_deals\|block_deals}&from=DD-MM-YYYY&to=DD-MM-YYYY&csv=true` | UTF-8 BOM, quoted, padded headers (`"Date ",...`); quantities **and prices** use Indian thousands separators (`"2,38,000"`, `"2,216.50"`) | **Must use `&csv=true`.** Without it the JSON response is silently capped at 70 rows, no paging. CSV export verified uncapped: 5-week range = 2,855 rows (max 194/day); 2026-12-04 export = 179 rows, identical to `bulk.csv` after stripping separators. JSON goes back to at least 2005-01-03 |
| Corporate actions | `www.nseindia.com/api/corporates-corporateActions?index=equities&from_date=DD-MM-YYYY&to_date=DD-MM-YYYY` | JSON list: `symbol,series,comp,isin,faceVal,subject,exDate,recDate,bcStartDate,bcEndDate,ndStartDate,ndEndDate,caBroadcastDate,ind` | History to at least 1998. Not capped: 2015 full year = 1,911 rows. Purpose text is in `subject`, free-form across eras (`"Bonus 1:1 / Face Value Split From Rs 10/- Per Share To Rs 2/- Per Share"`, `"Agm/Dividend - 22%"`); 65 split/bonus rows in 2015 |
| Holidays | `www.nseindia.in/api/holiday-master?type=trading` | JSON keyed by segment (`CM`, `FO`, ...) | Current year only |

## Trading calendar: the holiday list is not enough

Verified against UDiFF CM files:

| Date | Holiday list says | File exists |
| --- | --- | --- |
| Sun 2026-02-01 (Budget) | not listed (weekend) | **yes** |
| Sun 2026-11-08 (Diwali, Muhurat) | holiday | **yes** |
| Sat 2026-12-05 | not listed (weekend) | no |
| Tue 2026-11-24 | holiday | no |

Proposed rule:
- **Expected trading day** = weekday not in the holiday list. Missing file = failure, retry (per `project.md` §7).
- **Any other day** = check once. File present means ingest it (special session). 404 means no trading, logged as `skipped`, not a failure.
- **Backfill**: the holiday API only covers the current year, so for history the archive itself is the calendar. Probe each calendar day; 404 on a past date = no trading. Cross-check gaps against MTO / index files.

## Size (revises `project.md` §9)

Zipped per day: legacy CM 26–108 KB, UDiFF CM ~208 KB, legacy F&O ~600 KB, UDiFF F&O ~1.2 MB. Rough totals: all CM history 1994–2026 (~8,000 days) under 1 GB; 3 years F&O ~0.9 GB. The 30 GB raw estimate is far too high; disk is not the constraint for ingest.

## Full-history backfill result (finished 2026-12-07)

Run at 1 request/s (`scripts/backfill_raw.py`); state in `var/backfill_state.jsonl`. About 4.0 GB in `raw/`.

| Dataset | Stored | First date | Gaps at NSE |
| --- | --- | --- | --- |
| cm_bhavcopy | 7,980 trading days (3,739 calendar days with no file) | 1994-11-03 | 1995-09-06: empty body (see below) |
| fo_bhavcopy | 6,567 days, 2.65 GB | 2000-06-12 | 21 days, all in Jul–Sep 2000 |
| ind_close_all | 3,653 days | 2012-02-21 | 13 days: 2012-11-11, 2013-10-09, 2014-03-19, 2014-12-15, 2015-02-02, 2015-03-12, 2015-03-13, 2015-05-19, 2015-07-08, 2015-09-04, 2015-10-16, 2015-12-01, 2016-06-20 |
| mto | 6,193 days | 2002-01-01 | 6 days: 2002-03-11, 2002-04-16, 2002-04-24, 2002-09-27, 2002-11-01, 2003-10-25 |
| sec_bhavdata_full | 1,783 days | 2019-09-30 | none |
| corporate_actions | 385 months (JSON, uncapped) | 1994-11 | none |
| bulk_deals / block_deals | 323 months each (CSV export) | 2000-01 | none |

A gap means a 404 on a day the equities file exists. These are left as `missing`, are not retried, and are listed in the summary.

Oddities found:
- **cm 1995-09-06**: HTTP 200 with a 0-byte body on every try (2026-12-06 and 2026-12-07). Recorded as `empty_at_source`, a terminal status, so reruns skip it.
- **sec_bhavdata_full 2022-08-08** is an Excel workbook (.xlsx) served under the `.csv` name. It is stored as served, with a `note` in the state file. Its parser must read xlsx or flag it.
- **Exactly 70 rows** in corporate_actions 2013-11 and 2020-10, and in bulk_deals 2004-07. These were checked by re-fetching each month as two halves: the halves' rows add up to the same 70, so they are genuine, not the API cap. `ind_close_all` 2017 days with 70 rows are just 70 indices in a plain CSV. The cap check now covers API datasets only.

## Still open

- Corporate actions: Q1 2005 returned only 12 rows, all of 1998 returned 242. Check year-by-year counts for gaps before trusting older adjusted prices.

## Test fixtures

Real files from the probe, unchanged, under NSE's own file names. **Data is never committed to git:** the files live in the RustFS bucket `fixtures` (prefix `nse/`) and only `tests/fixtures/nse/SHA256SUMS` is in git. `scripts/fetch_fixtures.py` downloads them into the git-ignored `tests/fixtures/nse/` and checks each against the checksums; tests that need a missing file skip with that hint. One per format version:

| File | Format era | Trade date |
| --- | --- | --- |
| `cm03JAN2000bhav.csv.zip`, `cm02JAN2006bhav.csv.zip` | CM legacy, original 11 columns | 2000-01-03, 2006-01-02 |
| `cm11NOV2012bhav.csv.zip` | CM legacy v2, Sunday special session (14 rows) | 2012-11-11 |
| `cm13JUL2020bhav.csv.zip` | CM legacy v2, two-digit year, nested zip path | 2020-07-13 |
| `BhavCopy_NSE_CM_0_0_0_20240101_F_0000.csv.zip` | CM UDiFF v1 (`Rsvd01..`, blank `LastPric`) | 2024-01-01 |
| `cm28JUN2024bhav.csv.zip`, `BhavCopy_NSE_CM_0_0_0_20240628_F_0000.csv.zip` | CM legacy v2 and UDiFF v2, same day | 2024-06-28 |
| `BhavCopy_NSE_CM_0_0_0_20261204_F_0000.csv.zip` | CM UDiFF v2 | 2026-12-04 |
| `fo28JUN2024bhav.csv.zip` | F&O legacy | 2024-06-28 |
| `BhavCopy_NSE_FO_0_0_0_20261204_F_0000.csv.zip` | F&O UDiFF | 2026-12-04 |
| `sec_bhavdata_full_04122026.csv`, `MTO_04122026.DAT` | Delivery | 2026-12-04 |
| `ind_close_all_04122026.csv` | Index close | 2026-12-04 |
| `bulk_20261204.csv`, `block_20261204.csv` | Bulk/block deals (renamed: NSE's name carries no date) | 2026-12-04 |
| `holiday-master_trading_2026.json` | Holiday API response | 2026 |
