-- Phase 1 DDL. Later phases add fo_daily, delivery_daily, load_log, views, etc.
-- Init scripts in this folder run once when the ClickHouse data volume is new.

CREATE DATABASE IF NOT EXISTS nse;

CREATE TABLE IF NOT EXISTS nse.eq_daily
(
    trade_date  Date                  CODEC(ZSTD(1)),
    symbol      String                CODEC(ZSTD(1)),
    series      LowCardinality(String),
    open        Float64               CODEC(ZSTD(1)),
    high        Float64               CODEC(ZSTD(1)),
    low         Float64               CODEC(ZSTD(1)),
    close       Float64               CODEC(ZSTD(1)),
    volume      UInt64                CODEC(ZSTD(1)),
    turnover    Float64               CODEC(ZSTD(1))
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(trade_date)
ORDER BY (symbol, trade_date)
SETTINGS index_granularity = 8192;
