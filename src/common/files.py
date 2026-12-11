"""CSV and file helpers shared by PRISM pipelines.

All values are read and written as text: no type guessing, no NaN, empty stays "".
Output is byte-for-byte deterministic for the same frame (UTF-8, ``\\n`` line ends,
minimal quoting), so file hashes can be compared between runs.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pandas as pd

ENCODING = "utf-8"


def read_csv(path: str | Path) -> pd.DataFrame:
    """Read a CSV with every column as ``str`` and empty cells as ``""``."""
    return pd.read_csv(path, dtype=str, keep_default_na=False, na_filter=False, encoding=ENCODING)


def to_csv_bytes(df: pd.DataFrame) -> bytes:
    """Serialise a frame to CSV bytes (no index)."""
    buffer = io.StringIO()
    df.to_csv(buffer, index=False, lineterminator="\n")
    return buffer.getvalue().encode(ENCODING)


def write_csv(df: pd.DataFrame, path: str | Path) -> str:
    """Write a frame to ``path`` and return the SHA-256 of the bytes written."""
    return write_bytes(to_csv_bytes(df), path)


def write_bytes(data: bytes, path: str | Path) -> str:
    """Write bytes to ``path`` (creating folders) and return their SHA-256."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return sha256_bytes(data)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
