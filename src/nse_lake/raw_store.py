"""The raw layer: NSE files stored unchanged in the RustFS `raw` bucket.

Key layout: <dataset>/<partition>/<NSE file name>
  per-day files:          cm_bhavcopy/date=2026-12-04/BhavCopy_NSE_CM_..._20261204_F_0000.csv.zip
  range fetches (deals,
  corporate actions):     bulk_deals/month=2015-06/bulk_deals_20150601_20150630.csv

Writing the same key again overwrites it, so a rerun for a date replaces
that date's file and nothing else (project.md section 6, idempotency rule).
"""

from __future__ import annotations

import os
from datetime import date

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from nse_lake.client import Fetched
from nse_lake.sources import Source

_CONTENT_TYPE = {"zip": "application/zip", "csv": "text/csv", "json": "application/json"}


def date_partition(d: date) -> str:
    return f"date={d:%Y-%m-%d}"


def month_partition(d: date) -> str:
    return f"month={d:%Y-%m}"


def raw_key(source: Source, partition: str) -> str:
    return f"{source.dataset}/{partition}/{source.filename}"


def s3_from_env(endpoint: str | None = None):
    """S3 client for RustFS from RUSTFS_* environment variables (.env)."""
    return boto3.client(
        "s3",
        endpoint_url=endpoint or os.environ.get("RUSTFS_ENDPOINT", "http://127.0.0.1:9000"),
        aws_access_key_id=os.environ["RUSTFS_ACCESS_KEY"],
        aws_secret_access_key=os.environ["RUSTFS_SECRET_KEY"],
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 5}),
    )


class RawStore:
    def __init__(self, s3, bucket: str = "raw"):
        self.s3 = s3
        self.bucket = bucket

    def exists(self, key: str) -> bool:
        try:
            self.s3.head_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("404", "NoSuchKey", "NotFound"):
                return False
            raise
        return True

    def put(self, key: str, fetched: Fetched) -> None:
        """Store the body byte for byte, with where and when it came from."""
        self.s3.put_object(
            Bucket=self.bucket,
            Key=key,
            Body=fetched.content,
            ContentType=_CONTENT_TYPE[fetched.source.kind],
            Metadata={
                "source-url": fetched.source.url,
                "final-url": fetched.final_url,
                "sha256": fetched.sha256,
                "fetched-at": fetched.fetched_at.isoformat(timespec="seconds"),
                "nse-format": fetched.source.fmt,
            },
        )
