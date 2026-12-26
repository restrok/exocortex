"""Exocortex package."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("exocortex")
except PackageNotFoundError:
    __version__ = "0.2.1"
