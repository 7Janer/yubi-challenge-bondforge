"""Expose the source-layout package when running from a repository checkout."""
from pathlib import Path as _Path

__path__ = [str(_Path(__file__).resolve().parents[1] / "src" / "bondforge")]

from ._version import VERSION
