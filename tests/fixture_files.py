"""Real NSE fixture files: kept out of git, fetched from RustFS.

Only tests/fixtures/nse/SHA256SUMS is committed. Get the files with
scripts/fetch_fixtures.py; tests that need a missing file skip with that hint.
"""

from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures" / "nse"
HINT = "real NSE fixture not present (data is not in git); run scripts/fetch_fixtures.py"


def fixture_path(name: str, *, module_level: bool = False) -> Path:
    path = FIXTURES / name
    if not path.is_file():
        pytest.skip(f"{name}: {HINT}", allow_module_level=module_level)
    return path


def fixture_bytes(name: str, *, module_level: bool = False) -> bytes:
    return fixture_path(name, module_level=module_level).read_bytes()
