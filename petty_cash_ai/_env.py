"""Load `.env` from workspace root or this package directory (first wins for each key)."""

from __future__ import annotations

from pathlib import Path


def load_dotenv_files() -> None:
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    pkg = Path(__file__).resolve().parent
    root = pkg.parent
    for path in (root / ".env", pkg / ".env"):
        if path.is_file():
            load_dotenv(path, override=True)
