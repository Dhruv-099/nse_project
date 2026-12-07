#!/usr/bin/env python3
"""Land NSE history in the RustFS `raw` bucket, unchanged. Resumable.

Run through scripts/backfill_raw.sh (loads .env, logs to var/backfill.log).

Order (each step is skipped item by item where already done):
  1. cm_bhavcopy        every calendar day since 1994-11-03; the days that
                        exist ARE the trading calendar for the steps below
  2. corporate_actions  complete months since 1994-11 (JSON)
  3. bulk_deals         complete months since 2000-01 (CSV export)
  4. block_deals        complete months since 2000-01 (CSV export)
  5. fo_bhavcopy, ind_close_all, mto, sec_bhavdata_full
                        trading days from each dataset's first published
                        day, found by binary search over the calendar

Progress is appended to var/backfill_state.jsonl (fsync'd per line), so a
power cut loses at most the request in flight. Outcomes per item:
  ok             stored in raw/
  not_published  404 on a calendar day: no trading that day (cm only)
  missing        404 on a trading day after the dataset's start: a gap
  not_yet        404 within RECENT_DAYS of today: may still be published
  failed         retries exhausted; retried on the next run
Stops at once on HTTP 403 (exit 2) or after MAX_CONSECUTIVE_FAILURES (exit 3).
"""

from __future__ import annotations

import argparse
import csv
import fcntl
import io
import json
import logging
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from nse_lake import sources
from nse_lake.client import Blocked, FetchFailed, NotPublished, NseClient
from nse_lake.raw_store import RawStore, date_partition, month_partition, raw_key, s3_from_env

log = logging.getLogger("backfill")

NSE_FIRST_DAY = date(1994, 11, 3)
CA_FIRST_MONTH = date(1994, 11, 1)
DEALS_FIRST_MONTH = date(2000, 1, 1)
RECENT_DAYS = 3
MAX_CONSECUTIVE_FAILURES = 10
API_DATASETS = {"corporate_actions", "bulk_deals", "block_deals"}  # JSON/API exports, where NSE caps at 70
# empty_at_source: NSE answers 200 with an empty body on every try (1995-09-06),
# set by hand after checking; terminal so reruns stop asking.
TERMINAL = {"ok", "not_published", "missing", "empty_at_source"}

DAILY = {
    "fo_bhavcopy": sources.fo_bhavcopy,
    "ind_close_all": sources.ind_close_all,
    "mto": sources.mto,
    "sec_bhavdata_full": sources.sec_bhavdata_full,
}
STEPS = ["cm_bhavcopy", "corporate_actions", "bulk_deals", "block_deals", *DAILY]


class Abort(Exception):
    def __init__(self, msg, code):
        super().__init__(msg)
        self.code = code


class State:
    """Append-only JSONL of outcomes; the last line per item wins."""

    def __init__(self, path: Path):
        self.path = path
        self.last: dict[tuple[str, str], dict] = {}
        if path.exists():
            raw = path.read_bytes()
            for line in raw.splitlines():
                try:
                    rec = json.loads(line)
                except ValueError:
                    continue  # line cut short by a power loss
                self.last[(rec["dataset"], rec["partition"])] = rec
            needs_newline = bool(raw) and not raw.endswith(b"\n")
        else:
            needs_newline = False
        self.f = open(path, "a", encoding="utf-8")
        if needs_newline:
            self.f.write("\n")

    def get(self, dataset, partition):
        return self.last.get((dataset, partition))

    def record(self, dataset, partition, status, **extra):
        rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
               "dataset": dataset, "partition": partition, "status": status, **extra}
        self.f.write(json.dumps(rec) + "\n")
        self.f.flush()
        os.fsync(self.f.fileno())
        self.last[(dataset, partition)] = rec

    def statuses(self, dataset):
        return {p: r["status"] for (d, p), r in self.last.items() if d == dataset}


def body_note(kind: str, content: bytes) -> str | None:
    """Flag a body that is not what the URL says. Seen: sec_bhavdata_full
    2022-08-08 is an Excel workbook (.xlsx, a zip) served under a .csv name.
    The file is kept as NSE sent it; the parser must deal with it."""
    if kind == "csv" and content.startswith(b"PK"):
        return "xlsx body under a .csv name"
    return None


def count_rows(kind: str, content: bytes) -> int | None:
    """Rows in a CSV/JSON body, for the summary. Informational only: never
    raises, so an odd body cannot stop the backfill after it is stored."""
    try:
        if kind == "json":
            data = json.loads(content)
            return len(data) if isinstance(data, list) else None
        if kind == "csv" and not content.startswith(b"PK"):
            text = content.decode("utf-8-sig", errors="replace")
            rows = list(csv.reader(io.StringIO(text, newline="")))
            return max(0, len([r for r in rows if r]) - 1)
    except (ValueError, csv.Error):
        return None
    return None


def month_starts(first: date, last: date):
    d = first.replace(day=1)
    while d <= last:
        yield d
        d = (d.replace(day=28) + timedelta(days=4)).replace(day=1)


def month_end(d: date) -> date:
    return (d.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


class Backfill:
    def __init__(self, client: NseClient, store: RawStore, state: State, end: date, since: date):
        self.client, self.store, self.state = client, store, state
        self.end, self.since = end, since
        self.today = date.today()
        self.consecutive_failures = 0
        self.fetched = 0
        self.started = time.monotonic()

    # -- one item -----------------------------------------------------------

    def item(self, dataset: str, partition: str, source, *, on_404: str, day: date) -> str:
        prev = self.state.get(dataset, partition)
        if prev and prev["status"] in TERMINAL:
            return prev["status"]
        key = raw_key(source, partition)
        if self.store.exists(key):
            self.state.record(dataset, partition, "ok", key=key, note="already in raw")
            return "ok"
        try:
            got = self.client.fetch(source)
        except NotPublished:
            status = "not_yet" if (self.today - day).days <= RECENT_DAYS else on_404
            self.state.record(dataset, partition, status, url=source.url)
            self.consecutive_failures = 0
            return status
        except Blocked as exc:
            self.state.record(dataset, partition, "failed", url=source.url, error=str(exc))
            raise Abort(f"blocked by NSE: {exc}", 2) from exc
        except FetchFailed as exc:
            self.state.record(dataset, partition, "failed", url=source.url, error=str(exc))
            self.consecutive_failures += 1
            if self.consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
                raise Abort(f"{self.consecutive_failures} failures in a row; last: {exc}", 3) from exc
            return "failed"
        self.store.put(key, got)
        self.fetched += 1
        self.consecutive_failures = 0
        extra = {}
        rows = count_rows(source.kind, got.content)
        if rows is not None:
            extra["rows"] = rows
        note = body_note(source.kind, got.content)
        if note:
            extra["note"] = note
            log.warning("%s %s: %s", dataset, partition, note)
        self.state.record(dataset, partition, "ok", key=key, bytes=len(got.content),
                          sha256=got.sha256, attempts=got.attempts, **extra)
        return "ok"

    def run_items(self, dataset, items):
        """items: list of (partition, source, on_404, day)."""
        counts: dict[str, int] = {}
        total = len(items)
        for i, (partition, source, on_404, day) in enumerate(items, 1):
            status = self.item(dataset, partition, source, on_404=on_404, day=day)
            counts[status] = counts.get(status, 0) + 1
            if i % 250 == 0 or i == total:
                log.info("%s: %d/%d %s | %d downloaded this run, %.0f min elapsed",
                         dataset, i, total, counts, self.fetched,
                         (time.monotonic() - self.started) / 60)
        return counts

    # -- steps --------------------------------------------------------------

    def cm(self):
        days, d = [], self.end
        while d >= max(NSE_FIRST_DAY, self.since):
            days.append(d)
            d -= timedelta(days=1)
        items = [(date_partition(d), sources.cm_bhavcopy(d), "not_published", d) for d in days]
        return self.run_items("cm_bhavcopy", items)

    def trading_days(self) -> list[date]:
        st = self.state.statuses("cm_bhavcopy")
        unknown = [p for p, s in st.items() if s in ("failed", "not_yet")]
        if unknown:
            log.warning("calendar has %d cm days not settled (failed/not_yet): %s",
                        len(unknown), sorted(unknown)[:10])
        days = sorted(date.fromisoformat(p.removeprefix("date=")) for p, s in st.items() if s == "ok")
        return [d for d in days if self.since <= d <= self.end]

    def find_start(self, dataset, builder, days) -> date | None:
        cached = self.state.get(dataset, "_start")
        if cached and cached.get("since") == self.since.isoformat():
            return date.fromisoformat(cached["start"]) if cached["start"] else None
        probe = lambda i: self.client.exists(builder(days[i]))  # noqa: E731
        # The search needs a known-present upper bound: the newest day that exists.
        hi = next((i for i in range(len(days) - 1, max(-1, len(days) - 6), -1) if probe(i)), None)
        if hi is None:
            log.warning("%s: none of the last 5 trading days exist; skipping dataset", dataset)
            self.state.record(dataset, "_start", "start", start=None, since=self.since.isoformat())
            return None
        while True:
            lo = 0
            while lo < hi:  # first index whose file exists, assuming no gaps
                mid = (lo + hi) // 2
                if probe(mid):
                    hi = mid
                else:
                    lo = mid + 1
            # Guard against an early gap fooling the search: probe further back.
            earlier = [hi - k for k in (1, 5, 20, 60, 250, 1000) if hi - k >= 0]
            found = next((i for i in earlier if probe(i)), None)
            if found is None:
                break
            log.info("%s: %s exists before the found start %s; searching again",
                     dataset, days[found], days[hi])
            hi = found
        start = days[hi]
        log.info("%s: first published trading day %s", dataset, start)
        self.state.record(dataset, "_start", "start", start=start.isoformat(),
                          since=self.since.isoformat())
        return start

    def daily(self, dataset):
        builder, days = DAILY[dataset], self.trading_days()
        if not days:
            log.warning("%s: no trading calendar yet (run cm_bhavcopy first)", dataset)
            return {}
        start = self.find_start(dataset, builder, days)
        if start is None:
            return {}
        items = [(date_partition(d), builder(d), "missing", d) for d in reversed(days) if d >= start]
        return self.run_items(dataset, items)

    def monthly(self, dataset, first_month, make_source):
        last_complete = self.end if month_end(self.end) == self.end else \
            self.end.replace(day=1) - timedelta(days=1)
        items = []
        for m in month_starts(max(first_month, self.since.replace(day=1)), last_complete):
            items.append((month_partition(m), make_source(m, month_end(m)), "missing", month_end(m)))
        return self.run_items(dataset, list(reversed(items)))

    def run_step(self, step):
        log.info("=== %s ===", step)
        if step == "cm_bhavcopy":
            return self.cm()
        if step == "corporate_actions":
            return self.monthly(step, CA_FIRST_MONTH, sources.corporate_actions)
        if step in ("bulk_deals", "block_deals"):
            return self.monthly(step, DEALS_FIRST_MONTH,
                                lambda a, b: sources.deals(step, a, b))
        return self.daily(step)


def summary(state: State):
    log.info("=== summary ===")
    for ds in STEPS:
        recs = [r for (d, p), r in state.last.items() if d == ds and p != "_start"]
        if not recs:
            continue
        by = {}
        for r in recs:
            by[r["status"]] = by.get(r["status"], 0) + 1
        size = sum(r.get("bytes", 0) for r in recs)
        start = state.get(ds, "_start")
        log.info("%-18s %s | %.1f MB downloaded%s", ds, by, size / 1e6,
                 f" | starts {start['start']}" if start else "")
        missing = sorted(r["partition"] for r in recs if r["status"] == "missing")
        if missing:
            log.info("%-18s missing (%d): %s%s", ds, len(missing), ", ".join(missing[:15]),
                     " ..." if len(missing) > 15 else "")
        empty = sorted(r["partition"] for r in recs if r["status"] == "empty_at_source")
        if empty:
            log.info("%-18s empty at source (%d): %s", ds, len(empty), ", ".join(empty))
        failed = sorted(r["partition"] for r in recs if r["status"] == "failed")
        if failed:
            log.info("%-18s failed (%d): %s", ds, len(failed), ", ".join(failed[:15]))
        capped = sorted(r["partition"] for r in recs if r.get("rows") == 70) \
            if ds in API_DATASETS else []
        if capped:
            log.warning("%-18s exactly 70 rows (possible API cap): %s", ds, ", ".join(capped))


def wait_for_store(store: RawStore, timeout=300):
    deadline = time.monotonic() + timeout
    while True:
        try:
            store.s3.head_bucket(Bucket=store.bucket)
            return
        except Exception as exc:  # noqa: BLE001 - RustFS may still be starting after a reboot
            if time.monotonic() > deadline:
                raise
            log.info("waiting for RustFS: %s", exc)
            time.sleep(10)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--end", type=date.fromisoformat, default=date.today() - timedelta(days=1))
    ap.add_argument("--since", type=date.fromisoformat, default=NSE_FIRST_DAY,
                    help="ignore anything before this date (for test runs)")
    ap.add_argument("--only", nargs="+", choices=STEPS, help="run only these steps")
    ap.add_argument("--min-interval", type=float, default=1.0)
    ap.add_argument("--state", type=Path, default=Path("var/backfill_state.jsonl"))
    ap.add_argument("--summary-only", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(level=logging.INFO, stream=sys.stdout,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("nse_lake.client").setLevel(logging.WARNING)  # per-request lines are noise here

    args.state.parent.mkdir(parents=True, exist_ok=True)
    lock = open(args.state.with_suffix(".lock"), "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        log.info("another backfill holds %s; exiting", lock.name)
        return 0

    state = State(args.state)
    if args.summary_only:
        summary(state)
        return 0

    store = RawStore(s3_from_env())
    wait_for_store(store)
    bf = Backfill(NseClient(min_interval=args.min_interval), store, state, args.end, args.since)
    log.info("backfill start: end=%s since=%s steps=%s", args.end, args.since, args.only or STEPS)
    try:
        for step in args.only or STEPS:
            bf.run_step(step)
    except Abort as exc:
        log.error("ABORTED: %s", exc)
        summary(state)
        return exc.code
    summary(state)
    log.info("backfill finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())
