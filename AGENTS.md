# AGENTS.md

NSE end-of-day lakehouse on the homelab VM `spark` (Docker Compose: RustFS, ClickHouse, Airflow 3.4, Postgres). Design doc: `docs/project.md` (phase checkboxes + decision log in §12–14). Verified NSE URLs/formats/quirks: `docs/nse-sources.md` — trust these over guesses.

## Hard rules (owner's, non-negotiable)

- **No synthetic, simulated, replayed or jittered data anywhere**, including tests and benchmarks. Test fixtures are *real NSE files*: only `tests/fixtures/nse/SHA256SUMS` is in git; the files live in RustFS bucket `fixtures` (prefix `nse/`) and are fetched by `scripts/fetch_fixtures.py`. Never commit data files.
- Raw files are stored **unchanged** (zip as published) under `raw/<dataset>/date=YYYY-MM-DD/`. Reruns overwrite the same key; every stage must be idempotent per date.
- New NSE formats must **fail loudly**: parsers pick the format from the file header (never the date) and raise `ParseError` on an unknown header.
- **Never hammer NSE**: ≥1 s between requests, GET-only (HEAD returns 503 for files that exist), redirects followed only within NSE hosts. HTTP 403 means blocked — stop, do not retry.
- Secrets only in `.env` (git-ignored, required — Compose refuses to start without it). Never commit them.

## Commands

```bash
.venv/bin/pytest                      # unit tests; fixture-dependent, needs .env-loaded RustFS
.venv/bin/pytest tests/test_parse_cm.py -k 2020     # single test
NSE_LIVE=1 .venv/bin/pytest -m live   # 3 real NSE requests; skipped otherwise
```

Host-side env (once): `python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt`.

Scripts that touch RustFS need the env loaded and `src` on the path:

```bash
set -a; . ./.env; set +a; PYTHONPATH=src .venv/bin/python scripts/fetch_fixtures.py        # fixture data
set -a; . ./.env; set +a; PYTHONPATH=src .venv/bin/python scripts/audit_cm.py              # read-only parser audit over raw/
scripts/backfill_raw.sh                # resumable raw backfill (loads .env itself, logs to var/backfill.log)
scripts/backfill_raw.sh --summary-only  # progress report only
```

Backfill exits: `2` = HTTP 403 (blocked), `3` = consecutive failures. State is `var/backfill_state.jsonl` (gitignored); statuses `ok/not_published/missing/empty_at_source` are terminal, `failed` is retried on the next run. Do not raise the request rate to "speed things up".

Docker (Compose stack in `compose.yaml`): `sg docker -c 'docker compose ps'` if a long-lived shell lacks the docker group; `sg docker -c 'docker compose run --rm airflow-cli python /opt/airflow/scripts/check_connections.py'` is the stack smoke check.

## Environment quirks (hard-won)

- **Airflow image**: its `pip` wrapper refuses root — install extra packages as the default `airflow` user in `airflow/Dockerfile`, and pin `apache-airflow==<image version>` in `airflow/requirements.txt` so conflicts fail loudly.
- **ClickHouse image**: ships no `curl`; healthcheck must use `clickhouse-client --query "SELECT 1"`. Image defaults also log ~1 GB/45 min — `clickhouse/config.d/nse.xml` caps that; keep it mounted.
- RustFS owns host port 9000; ClickHouse native is published as **9002**; ClickHouse HTTP is 8123 (what the Airflow provider uses).
- UIs bind to `BIND_HOST` from `.env` (`0.0.0.0` = LAN-only; never port-forward).
- Airflow 3.x: `dag-processor` is a separate required service; operators import from `airflow.providers.standard`; DAGs use `schedule=` (not `schedule_interval`), timezone-aware `start_date`, and `Asset` (not Dataset).

## Where things live

- `src/nse_lake/` — `client.py` (download semantics, retries, 403 policy), `sources.py` (pure URL builders, one per dataset), `raw_store.py` (S3 layout, idempotent writes), `parsers/cm.py` (all four equities format versions in one parser).
- Bhavcopies have two eras: legacy files end 2024-07-05, UDiFF starts 2024-01-01; **in the overlap take UDiFF** so each date has exactly one file. Several quirks are catalogued in `docs/nse-sources.md` (two-digit-year TIMESTAMP, nested zip path, xlsx served under a `.csv` name, the 1995-09-06 empty body) — check it before "fixing" a parser.
- `var/` — local run state (backfill progress, logs); gitignored.
- `tests/fixtures/nse/` — real NSE files, gitignored; a test needing a missing file skips with the `fetch_fixtures.py` hint.

## Git

Branch `main`, push to **both** remotes after committing: `git push forgejo main && git push github main`. Resolve open decisions as strikethroughs in `docs/project.md` §14, with evidence recorded in `docs/nse-sources.md`.
