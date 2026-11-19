"""Phase 1 smoke check: RustFS (boto3) + ClickHouse + Airflow connections.

Run inside the Airflow container so service names resolve on the Compose network:

    docker compose run --rm airflow-cli python /opt/airflow/scripts/check_connections.py

Read-only: it lists buckets and tables, writes nothing.
"""

import os
import sys

import boto3
import clickhouse_connect
from botocore.config import Config
from airflow.sdk.bases.hook import BaseHook


def check(label, fn):
    try:
        result = fn()
    except Exception as exc:  # noqa: BLE001 - smoke check wants the full error
        print(f"FAIL  {label}: {type(exc).__name__}: {exc}")
        return False
    print(f"OK    {label}: {result}")
    return True


def main():
    ok = True

    # 1. Airflow can parse the connection env vars declared in compose.yaml.
    for conn_id in ("rustfs_s3", "clickhouse_default"):
        ok &= check(
            f"airflow connection {conn_id}",
            lambda cid=conn_id: (
                lambda c: f"{c.conn_type} -> {c.host or c.extra_dejson.get('endpoint_url')}"
            )(BaseHook.get_connection(cid)),
        )

    # 2. boto3 can reach RustFS using path-style addressing and SigV4.
    s3 = boto3.client(
        "s3",
        endpoint_url="http://rustfs:9000",
        aws_access_key_id=os.environ["RUSTFS_ACCESS_KEY"],
        aws_secret_access_key=os.environ["RUSTFS_SECRET_KEY"],
        region_name="us-east-1",
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    ok &= check("boto3 list_buckets", lambda: [b["Name"] for b in s3.list_buckets()["Buckets"]])
    for bucket in ("raw", "clean"):
        ok &= check(f"boto3 head_bucket {bucket}", lambda b=bucket: s3.head_bucket(Bucket=b)["ResponseMetadata"]["HTTPStatusCode"])

    # 3. clickhouse-connect can query the server and the init DDL produced eq_daily.
    ch = clickhouse_connect.get_client(
        host="clickhouse",
        port=8123,
        username=os.environ["CLICKHOUSE_USER"],
        password=os.environ["CLICKHOUSE_PASSWORD"],
        database=os.environ["CLICKHOUSE_DB"],
    )
    db = os.environ["CLICKHOUSE_DB"]
    ok &= check("clickhouse version", lambda: ch.query("SELECT version()").result_rows[0][0])
    ok &= check(
        f"clickhouse tables in {db}",
        lambda: [r[0] for r in ch.query(f"SELECT name FROM system.tables WHERE database = '{db}' ORDER BY name").result_rows],
    )
    ok &= check("eq_daily row count", lambda: ch.query(f"SELECT count() FROM {db}.eq_daily").result_rows[0][0])
    ch.close()

    print("\nPhase 1 connection check:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
