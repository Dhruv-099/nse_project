# NSE Lakehouse on the Homelab

Date: 2026-11-15 · Status: draft for approval · Combines `homelab-data-platform.md` (brief by @charlie, 2026-11-10, originally `Homelab Data Platform Stack & NSE Bhavcopy Project.md`) and `design.md` (design, 2026-11-14)

## 1. Purpose

Build a small lakehouse-style data platform on the homelab, fed by real NSE (India) end-of-day data. It covers the skills that keep appearing in data engineering listings and that the day job does not exercise: Spark, a columnar OLAP warehouse (ClickHouse) and S3-style object storage (RustFS). Airflow, data quality and monitoring are already familiar from work, so here they run on a multi-system pipeline.

| Skill | Already have from work | Gained here |
| --- | --- | --- |
| Orchestration | Airflow, SSIS | Airflow driving a multi-system pipeline |
| Object storage / data lake | — | RustFS with the S3 API |
| Distributed processing | — | PySpark on a standalone cluster |
| OLAP warehouse | TimescaleDB, Postgres | ClickHouse, columnar modelling |
| Data quality | CME secdef vs PDS checks | Validation inside the pipeline |
| Monitoring | Alert routing | Grafana dashboards on pipeline and data |

**What the finished project shows** (the owner must be able to explain all of it in an interview):

- An end-to-end batch pipeline across object storage, Spark and an OLAP warehouse
- Data quality checks built into the pipeline, not bolted on
- Schema and partition design in ClickHouse for time-series market data
- Backfills, idempotent reruns and run logging
- Observability of both the data and the pipeline

The owner and Claude build it together, over VS Code Remote-SSH on the VM, with Claude Code running on the VM.

## 2. Scope

**Datasets (all real NSE data):**

1. Equities (cash) bhavcopy: daily OHLC, volume, turnover per symbol and series.
2. F&O bhavcopy: futures and options per symbol, expiry, strike and option type, with open interest.
3. Delivery position data (delivery quantity and percentage per equity).
4. Index data (daily index values).
5. Bulk and block deals.
6. Corporate actions (splits, bonuses, dividends), used to build adjusted price series.

**Targets (to be confirmed against what NSE's archives provide):** equities as far back as the archive allows (aim for about 20 years), F&O 3 years first and then extended, other datasets as far back as they are published.

## 3. Goals, non-goals, anti-goals

**Goals**
- A daily Airflow DAG per dataset (or one DAG with dataset task groups) that lands raw files, validates, transforms with Spark, loads ClickHouse and logs the run.
- Raw files kept unchanged in RustFS so any day can be reprocessed from source.
- Idempotent reruns and an Airflow backfill that works over years of history.
- ClickHouse tables and views that support the dashboards in section 10.
- Grafana dashboards for market data and pipeline health, and an alert on failed runs.
- Everything in one Git repo, with the VM able to be rebuilt from it.

**Non-goals**
- Streaming, Kafka or Redpanda. NSE's free data is end-of-day only.
- Paid data vendors or broker APIs.
- Any trading signal, recommendation or advice. This is a data engineering project.
- High availability, multi-node clusters or production-grade security beyond the LAN rules below.

**Anti-goals (a failure even if it technically works)**
- **No synthetic, simulated, replayed or jittered data, anywhere**, including benchmarks. This is a firm rule from the owner.
- A pipeline that cannot be rerun safely, or that silently loads bad data.
- Hammering NSE's servers or getting the VM's IP blocked.
- Exposing any UI or SSH to the internet.

## 4. Constraints

- **Host:** one Ubuntu VM on the Proxmox EliteDesk, hostname `spark`, LAN address 192.168.1.15, user `dhruv`, separate from AdGuard Home and Nginx Proxy Manager on `containers.bobalhouse`. Currently 11 GiB RAM (about 9.8 GiB available with nothing running) and a 95 GB root volume with about 82 GB free. Docker 29.9.3 and Compose v5.7.1 are installed. vCPU count not yet checked. The brief's ideal was 16 GB, 4+ vCPUs and 100 GB disk.
- **RAM is the binding constraint.** Component estimates add up to roughly 10–13 GB if everything runs at once.
- **Network:** LAN-only. UIs (Airflow, RustFS console, Grafana) go through Nginx Proxy Manager on internal hostnames. Nothing goes through cloudflared (if that ever changes, put auth in front first).
- **NSE access:** NSE blocks plain scripted requests. Use a browser-like User-Agent, a low request rate, retries with backoff, and cache every downloaded file in RustFS so it is fetched once.
- **Image versions pinned**, especially RustFS (1.0 is new).
- **Secrets** live in `.env` (git-ignored), never in committed files.

## 5. Stack

### Core (all in Docker Compose)

Object storage is RustFS, not MinIO: MinIO's open-source repo was archived in April 2026, and RustFS 1.0 (GA September 2026) is the closest replacement, with the same 9000/9001 ports and a web console.

| Component | What it is | Role in this project | What to learn |
| --- | --- | --- | --- |
| RustFS | S3-compatible object storage | Data lake: raw and cleaned files in buckets | Buckets, S3 API via boto3, access keys, lifecycle rules, built-in Iceberg REST catalog |
| Apache Spark | Distributed processing engine | Clean, enrich and aggregate the raw files | PySpark DataFrames, partitioning, Parquet on S3 (s3a), spark-submit |
| ClickHouse | Columnar OLAP database | Warehouse that serves analytical queries | MergeTree engines, ORDER BY and partition keys, materialized views, bulk inserts |
| Apache Airflow | Workflow orchestrator | Schedules and runs each daily stage | DAG design, sensors, retries, backfills, connections to RustFS and ClickHouse |

Suggested images: `rustfs/rustfs`, `bitnami/spark` (or `apache/spark`), `clickhouse/clickhouse-server`, and the official `apache/airflow` Compose setup. Pin version tags, not `latest`. If an S3 compatibility bug blocks Spark or ClickHouse, fall back to SeaweedFS.

### Optional, once the core pipeline runs end to end

| Component | Why add it | Fits where |
| --- | --- | --- |
| Apache Iceberg or Delta Lake | Table format on object storage; the "lakehouse" pattern in senior roles | Spark writes clean data as Iceberg tables in RustFS via its built-in REST catalog, instead of plain Parquet |
| dbt | SQL transformations with tests and docs | Builds marts in ClickHouse (dbt-clickhouse adapter) |
| Grafana + Prometheus | Dashboards and metrics | Charts on ClickHouse data; container and pipeline health |

### Approaches considered

| Approach | Trade-off | Verdict |
| --- | --- | --- |
| A. RustFS + Spark + ClickHouse + Airflow in Compose, plain Parquet clean layer, Iceberg and dbt later | Covers every target skill. Fits the VM if Spark runs on demand. | **Chosen** |
| B. Replace Spark with ClickHouse-only transforms | Much lighter, but drops the main skill the project exists to teach. | Rejected |
| C. Kubernetes or a multi-worker Spark cluster | Resume-friendly, but the VM cannot spare the RAM and it adds unrelated operations work. | Rejected |

| How it gets built | Trade-off | Verdict |
| --- | --- | --- |
| Repo written locally and copied to the VM | Simple, but runtime errors reach the builder second-hand. | Rejected |
| Claude Code on the VM over SSH, VS Code Remote-SSH from the PC | Each phase is tested on the real stack. Light on RAM, key-based auth. | **Chosen** |
| code-server (VS Code in the browser) | Adds a web service and a password-protected shell, and costs RAM. | Rejected for now |

## 6. Architecture

```
NSE site → Airflow (download) → RustFS raw/  → validate → Spark → RustFS clean/ (Parquet)
                                                                       ↓
                                              Grafana ← ClickHouse ← load (+ views)
Airflow triggers every hop and writes load_log.
```

**Buckets and layout**
- `raw/<dataset>/date=YYYY-MM-DD/<original file>`: unchanged downloads, kept zipped as published.
- `clean/<dataset>/date=YYYY-MM-DD/`: Spark output as Parquet, partitioned by date.
- Example for equities: `raw/bhavcopy/date=YYYY-MM-DD/` and `clean/bhavcopy/` (the brief's original names).
- Corporate actions are stored by announcement date, not trade date.

**Idempotency rule:** every stage can be rerun for a date and produce the same result. Raw: overwrite the same key. Spark: overwrite the date partition. ClickHouse: replace the date's data (drop and re-insert the partition, or `ReplacingMergeTree` with a version column). The builder picks one, documents it and tests a double run.

## 7. Pipeline stages (per dataset, per trading day)

1. **Ingest:** download after market close, write unchanged to `raw/`. Skip weekends and exchange holidays using NSE's holiday list, not a hard-coded one. A missing file on a trading day is a failure to retry, not a silent skip.
2. **Validate:** row count in an expected range, required columns present, no duplicate keys, prices positive, high ≥ low, plus dataset-specific checks (for example, option rows have a strike and type). Failure fails the run, writes `load_log` and alerts.
3. **Transform (Spark):** parse types, standardise symbols and series, compute daily return and turnover where relevant, write Parquet to `clean/`.
4. **Load:** insert the day into ClickHouse.
5. **Aggregate:** materialized views (or dbt) for returns and breadth; derivatives joined to equities.
6. **Serve:** Grafana reads ClickHouse.

**Format risk.** NSE changed the equities bhavcopy format in 2024, and older years use older formats. Each dataset gets its own parser with a version switch by date. No parser is written until its source URL and columns are verified on NSE's site.

## 8. ClickHouse model

Grain and ordering are starting points; the builder refines them against real column sets. Use ZSTD codecs and `LowCardinality` for repeated strings.

| Table | Grain | Ordering / notes |
| --- | --- | --- |
| `eq_daily` | symbol × series × day (trade_date, symbol, series, open, high, low, close, volume, turnover) | `MergeTree`, `PARTITION BY toYYYYMM(trade_date)`, `ORDER BY (symbol, trade_date)` |
| `fo_daily` | symbol × expiry × strike × option type × day (futures have no strike/type) | partition by month; `ORDER BY (symbol, expiry_date, strike, option_type, trade_date)`; `LowCardinality` on symbol, instrument, option type; includes open interest and change in OI |
| `delivery_daily` | symbol × day | delivery quantity and percentage |
| `index_daily` | index × day | index OHLC and related fields |
| `bulk_block_deals` | deal row | date, symbol, client, buy/sell, quantity, price |
| `corporate_actions` | action row | symbol, ex-date, type, ratio or amount, raw purpose text, parse status |
| `adj_factors` / `eq_daily_adjusted` | symbol × day | derived from `corporate_actions` and `eq_daily` |
| `eq_daily_returns` | symbol × day (trade_date, symbol, return_pct, turnover) | materialized view on `eq_daily` |
| `market_breadth` | day (advances, declines, unchanged, total_turnover) | materialized view or dbt model |
| `load_log` | run × stage | run_date, dataset, stage, rows_in, rows_out, status, duration_s, error; `ORDER BY run_date` |

**Corporate actions are the riskiest part.** NSE publishes splits and bonuses as announcement text (for example a "purpose" string like "Bonus 1:1"). A parser turns the text into adjustment factors. Rows the parser cannot read are written with `parse_status = 'review'` and listed on a dashboard panel; they are never silently dropped or guessed. Adjusted prices are built only from cleanly parsed rows, and the dashboard shows how many are unresolved.

## 9. Resource plan (11 GiB RAM, 95 GB disk)

| Component | Rough RAM (estimates, to be measured) |
| --- | --- |
| Airflow (LocalExecutor rather than Celery, with Postgres metadata DB) | 3 GB (brief: 3–4 GB) |
| Spark master + 1 worker, on demand | 3–4 GB, only during transforms; cap executor memory, start near 2 GB and tune from real runs |
| ClickHouse | 2–3 GB (brief: 2–4 GB); set the memory limit explicitly (start near 3 GB) |
| RustFS | ~1 GB |
| Grafana | under 0.5 GB |

- Spark is started by a DAG task or manually for the transform step, not left running.
- Add 2–4 GB swap as a safety net.
- **Disk:** estimated 45–60 GB for 20 years of equities plus 5 years of F&O and the smaller datasets (raw 30 GB, Parquet 6 GB, ClickHouse 7 GB, estimated), plus Docker images and logs. Start with 3 years of F&O, measure real disk use per year, and extend history only if it fits with headroom. Growing the Proxmox disk later is an option.
- Take a Proxmox snapshot before each phase.

## 10. Dashboards and alerts

- Top gainers and losers by day.
- Market breadth (advances vs declines) over time.
- Turnover leaders and volume spikes against the 20-day average.
- Delivery percentage leaders.
- Futures and options view for a chosen underlying: open interest by expiry and strike.
- Unresolved corporate actions.
- Pipeline health from `load_log`: rows per run, duration, failures, data freshness (latest loaded date per dataset).
- Alert on failed runs and on stale data. Channel to be chosen (Teams, Telegram or email); default to email or Telegram, whichever is already set up.

## 11. Repo layout

```
nse_project/
  compose.yaml            .env (git-ignored)     .env.example
  airflow/dags/ plugins/  spark/jobs/
  clickhouse/init/        grafana/provisioning/
  tests/                  docs/
```

Version control from the first commit. A CI step that lints the DAGs and runs a test DAG is a stretch goal.

## 12. Build phases

Each phase ends with something working and verified, so the project is useful even if it stops partway. Snapshot the VM first.

- [ ] **1. Foundation:** (VM and Docker already in place) compose with RustFS (`raw`, `clean` buckets, access key), ClickHouse (init DDL, `eq_daily`) and Airflow (LocalExecutor, connections to RustFS and ClickHouse). Check S3 access from boto3.
- [ ] **2. Equities, no Spark:** DAG downloads one day to RustFS, validates with clear failure messages, loads ClickHouse with a Python task, writes `load_log` on every run.
- [ ] **3. Spark:** master and worker; PySpark job reads raw from RustFS via `s3a` (needs `hadoop-aws` and AWS SDK jars matching the Spark version, and path-style access) and writes partitioned Parquet; Airflow triggers it; ClickHouse loads from Parquet. Then backfill equities over multiple years and measure.
- [ ] **4. F&O:** ingest, validate, transform, load, join to equities. Start with 3 years.
- [ ] **5. Supporting datasets:** delivery, index, bulk and block deals.
- [ ] **6. Corporate actions:** ingest, parse, review table, adjustment factors, adjusted series.
- [ ] **7. Serve and monitor:** materialized views, Grafana dashboards, failure and staleness alerts, pipeline-health panels.
- [ ] **8. Optional:** Iceberg tables for the clean layer (RustFS has a built-in REST catalog), dbt for marts with tests, and a ClickHouse vs TimescaleDB timing comparison on real data only.

If RustFS has an S3 compatibility problem that blocks Spark or ClickHouse, fall back to SeaweedFS.

## 13. Testing and verification

- Unit tests for parsers (one fixture per format version, taken from real downloaded files) and for each validation rule.
- A double-run test per dataset proving idempotency (row counts and checksums unchanged).
- A failed-validation test proving the run fails, logs and alerts.
- Row-count reconciliation across raw, Parquet and ClickHouse for sampled dates.
- Nothing is called done without running it and showing the output.

## 14. Decisions left open (resolve during the build)

1. Exact NSE download URLs, file names and columns for each dataset and format era, and how far back each archive goes.
2. Alert channel (Teams, Telegram, email).
3. vCPU count of the VM, and whether to grow the disk before the full backfill. Related open question from the brief: how much RAM the EliteDesk has free after current Proxmox guests.
4. ClickHouse idempotency method (partition replace vs `ReplacingMergeTree`).
5. Holiday calendar source and how the DAG handles NSE special sessions.
6. Hostnames for the Nginx Proxy Manager entries.

## 15. Calls made in this design (to be checked by the owner)

- Corporate actions with unparseable text are quarantined for review instead of guessed.
- F&O history starts at 3 years and is extended only after disk use is measured.
- Spark runs on demand, not continuously.
- One repo, one Compose file, on the VM.
- A ClickHouse vs TimescaleDB comparison is optional and uses real data only.
- Raw files are kept zipped as published.
