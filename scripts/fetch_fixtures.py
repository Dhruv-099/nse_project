#!/usr/bin/env python3
"""Get the real NSE test fixtures from RustFS. Data is never committed to git.

The files live in the RustFS bucket `fixtures` under nse/. Only their
checksums are in git: tests/fixtures/nse/SHA256SUMS. Every file is checked
against that list, so a test can never run on a changed file.

    set -a; . ./.env; set +a
    PYTHONPATH=src .venv/bin/python scripts/fetch_fixtures.py           # download
    PYTHONPATH=src .venv/bin/python scripts/fetch_fixtures.py --upload  # seed bucket from local files

Each file came unchanged from NSE; see docs/nse-sources.md for the source URLs.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

from botocore.exceptions import ClientError

from nse_lake.raw_store import s3_from_env

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / "tests" / "fixtures" / "nse"
SUMS = LOCAL / "SHA256SUMS"
BUCKET, PREFIX = "fixtures", "nse/"


def expected() -> dict[str, str]:
    out = {}
    for line in SUMS.read_text().splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            out[name.lstrip("*")] = digest
    return out


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def upload(s3, want) -> int:
    try:
        s3.head_bucket(Bucket=BUCKET)
    except ClientError:
        s3.create_bucket(Bucket=BUCKET)
    for name, digest in want.items():
        data = (LOCAL / name).read_bytes()
        if sha256(data) != digest:
            print(f"FAIL  {name}: local file does not match SHA256SUMS; not uploading")
            return 1
        s3.put_object(Bucket=BUCKET, Key=PREFIX + name, Body=data, Metadata={"sha256": digest})
        print(f"up    {name}")
    return 0


def download(s3, want) -> int:
    bad = 0
    for name, digest in want.items():
        path = LOCAL / name
        if path.exists() and sha256(path.read_bytes()) == digest:
            print(f"ok    {name} (already here)")
            continue
        data = s3.get_object(Bucket=BUCKET, Key=PREFIX + name)["Body"].read()
        if sha256(data) != digest:
            print(f"FAIL  {name}: checksum mismatch, not written")
            bad += 1
            continue
        path.write_bytes(data)
        print(f"got   {name}")
    return 1 if bad else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upload", action="store_true", help="seed the bucket from local files")
    args = ap.parse_args()
    s3, want = s3_from_env(), expected()
    return upload(s3, want) if args.upload else download(s3, want)


if __name__ == "__main__":
    sys.exit(main())
